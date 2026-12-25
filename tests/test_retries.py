"""Tests for LLMClient retry logic: backoff on 429/5xx, no retry on 400."""

import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from google.genai import errors, types
from src.llm_client import LLMClient
from src.schema import SupplierExtraction


def _make_fake_response(input_tokens: int = 100, output_tokens: int = 50, thinking_tokens: int = 20):
    return SimpleNamespace(
        text='{"ok": true}',
        usage_metadata=SimpleNamespace(
            prompt_token_count=input_tokens,
            candidates_token_count=output_tokens,
            thoughts_token_count=thinking_tokens,
        ),
    )


def test_retries_two_failures_then_succeeds() -> None:
    """Fake 2 transient failures (429 then 503) and verify the 3rd attempt succeeds."""
    sleeps = []
    attempts = {"count": 0}

    def flaky_call():
        attempts["count"] += 1
        if attempts["count"] == 1:
            raise errors.APIError(429, {"error": {"message": "Rate limit exceeded"}})
        if attempts["count"] == 2:
            raise errors.APIError(503, {"error": {"message": "Service unavailable"}})
        return _make_fake_response(input_tokens=120, output_tokens=60, thinking_tokens=15)

    with tempfile.TemporaryDirectory() as tmpdir:
        tmp = Path(tmpdir)
        client = LLMClient(
            cache_dir=tmp / "cache",
            log_path=tmp / "llm_calls.jsonl",
            sleep_fn=lambda sec: sleeps.append(sec),
        )
        # Disable RPM pacing delay so sleeps[] only records retry backoffs
        client.requests_per_minute = 0

        resp, log_rec = client.call_with_retry(flaky_call, "REG-TEST", "extract")

        assert attempts["count"] == 3, f"Expected 3 attempts, got {attempts['count']}"
        assert sleeps == [2.0, 4.0], f"Expected backoff [2.0, 4.0], got {sleeps}"
        assert resp.text == '{"ok": true}'
        assert log_rec["attempt"] == 3
        assert log_rec["status"] == "ok"
        assert log_rec["input_tokens"] == 120
        assert log_rec["output_tokens"] == 75  # 60 candidates + 15 thinking tokens

        log_lines = (tmp / "llm_calls.jsonl").read_text(encoding="utf-8").strip().splitlines()
        assert len(log_lines) == 3, f"Expected 3 logged attempts, got {len(log_lines)}"


def test_does_not_retry_400_error() -> None:
    """HTTP 400 Bad Request must NOT be retried."""
    sleeps = []
    attempts = {"count": 0}

    def bad_request_call():
        attempts["count"] += 1
        raise errors.APIError(400, {"error": {"message": "Invalid argument"}})

    with tempfile.TemporaryDirectory() as tmpdir:
        tmp = Path(tmpdir)
        client = LLMClient(
            cache_dir=tmp / "cache",
            log_path=tmp / "llm_calls.jsonl",
            sleep_fn=lambda sec: sleeps.append(sec),
        )
        client.requests_per_minute = 0

        raised = False
        try:
            client.call_with_retry(bad_request_call, "REG-400", "extract")
        except errors.APIError as exc:
            raised = True
            assert exc.code == 400

        assert raised, "Expected APIError(400) to be raised"
        assert attempts["count"] == 1, f"Expected 1 attempt (no retries), got {attempts['count']}"
        assert sleeps == [], f"Expected no backoff sleeps, got {sleeps}"


def test_stops_after_max_attempts() -> None:
    """Stop retrying after max_attempts (4) consecutive 5xx failures."""
    sleeps = []
    attempts = {"count": 0}

    def always_500():
        attempts["count"] += 1
        raise errors.APIError(500, {"error": {"message": "Internal error"}})

    with tempfile.TemporaryDirectory() as tmpdir:
        tmp = Path(tmpdir)
        client = LLMClient(
            cache_dir=tmp / "cache",
            log_path=tmp / "llm_calls.jsonl",
            sleep_fn=lambda sec: sleeps.append(sec),
        )
        client.requests_per_minute = 0

        raised = False
        try:
            client.call_with_retry(always_500, "REG-500", "extract")
        except errors.APIError:
            raised = True

        assert raised
        assert attempts["count"] == 4, f"Expected 4 attempts, got {attempts['count']}"
        assert sleeps == [2.0, 4.0, 8.0], f"Expected backoff [2.0, 4.0, 8.0], got {sleeps}"


def test_extract_continues_same_conversation_and_enforces_budget() -> None:
    """Verify tool_round_1 -> extract continues the SAME conversation with function_response
    and counts retries inside the max_requests_per_registration (3) budget."""
    recorded_calls = []

    fake_fc = SimpleNamespace(
        name="lookup_vendor",
        args={"tax_id": "318402557", "iban": "", "name": "Example Foods S.A.E."},
    )
    model_fc_content = types.Content(
        role="model",
        parts=[
            types.Part.from_function_call(
                name="lookup_vendor",
                args={"tax_id": "318402557", "iban": "", "name": "Example Foods S.A.E."},
            )
        ],
    )
    tool_resp = SimpleNamespace(
        function_calls=[fake_fc],
        candidates=[SimpleNamespace(content=model_fc_content)],
        usage_metadata=SimpleNamespace(
            prompt_token_count=200, candidates_token_count=20, thoughts_token_count=0
        ),
    )
    extracted_obj = SupplierExtraction(
        legal_name="Example Foods S.A.E.",
        tax_id="318402557",
        cr_number="CR 30914",
        cr_office="Zagazig Registry Office",
        category="raw_materials",
        city="Assiut",
        governorate="Assiut Governorate",
    )
    extract_resp = SimpleNamespace(
        parsed=extracted_obj,
        text=extracted_obj.model_dump_json(),
        usage_metadata=SimpleNamespace(
            prompt_token_count=250, candidates_token_count=80, thoughts_token_count=0
        ),
    )

    # Case 1: 1 transient 503 on tool_round_1 (2 attempts) + 1 extract attempt = 3 requests total (within budget)
    attempt_counter = {"n": 0}

    def fake_generate_content(model, contents, config):
        attempt_counter["n"] += 1
        recorded_calls.append({"contents": list(contents), "config": config})
        if attempt_counter["n"] == 1:
            raise errors.APIError(503, {"error": {"message": "Unavailable"}})
        if attempt_counter["n"] == 2:
            return tool_resp
        return extract_resp

    fake_genai_client = SimpleNamespace(
        models=SimpleNamespace(generate_content=fake_generate_content)
    )

    with tempfile.TemporaryDirectory() as tmpdir:
        tmp = Path(tmpdir)
        client = LLMClient(
            cache_dir=tmp / "cache",
            log_path=tmp / "llm_calls.jsonl",
            sleep_fn=lambda _: None,
            client=fake_genai_client,
        )
        client.requests_per_minute = 0

        res = client.extract_and_lookup(
            registration_id="REG-BUDGET",
            source_file="REG-BUDGET.txt",
            file_content="Legal Name: Example Foods S.A.E.",
            prompt_version="extract_v2",
            use_cache=False,
        )

        assert res.requests == 3, f"Expected 3 total requests (including retry), got {res.requests}"
        assert res.extracted.legal_name == "Example Foods S.A.E."

        # Verify the final extract call continued the SAME multi-turn conversation:
        # Turn 0: user registration -> Turn 1: model function_call -> Turn 2: user function_response
        final_contents = recorded_calls[-1]["contents"]
        assert len(final_contents) == 3, f"Expected 3 conversation turns, got {len(final_contents)}"
        assert final_contents[0].role == "user"
        assert final_contents[1].role == "model"
        assert final_contents[2].role == "user"
        assert any(
            getattr(p, "function_response", None) is not None for p in final_contents[2].parts
        ), "Expected function_response part in final extract conversation"

    # Case 2: 2 attempts on tool_round_1 + failing extract must stop at 3 total requests (never 4)
    attempt_counter2 = {"n": 0}

    def fake_exceed_budget(model, contents, config):
        attempt_counter2["n"] += 1
        if attempt_counter2["n"] == 1:
            raise errors.APIError(503, {"error": {"message": "Unavailable"}})
        if attempt_counter2["n"] == 2:
            return tool_resp
        raise errors.APIError(503, {"error": {"message": "Still unavailable"}})

    fake_genai_client2 = SimpleNamespace(
        models=SimpleNamespace(generate_content=fake_exceed_budget)
    )
    with tempfile.TemporaryDirectory() as tmpdir:
        tmp = Path(tmpdir)
        client2 = LLMClient(
            cache_dir=tmp / "cache",
            log_path=tmp / "llm_calls.jsonl",
            sleep_fn=lambda _: None,
            client=fake_genai_client2,
        )
        client2.requests_per_minute = 0
        raised = False
        try:
            client2.extract_and_lookup(
                registration_id="REG-OVER",
                source_file="REG-OVER.txt",
                file_content="Legal Name: Example Foods S.A.E.",
                prompt_version="extract_v2",
                use_cache=False,
            )
        except errors.APIError:
            raised = True
        assert raised, "Expected APIError when budget exhausted"
        assert attempt_counter2["n"] == 3, f"Expected budget cap of 3 calls, got {attempt_counter2['n']}"


def run_tests() -> None:
    test_retries_two_failures_then_succeeds()
    test_does_not_retry_400_error()
    test_stops_after_max_attempts()
    test_extract_continues_same_conversation_and_enforces_budget()
    print("All retry and budget tests passed!")


if __name__ == "__main__":
    run_tests()
