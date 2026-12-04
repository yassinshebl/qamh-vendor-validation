"""Tests for LLMClient retry logic: backoff on 429/5xx, no retry on 400."""

import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from google.genai import errors
from src.llm_client import LLMClient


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


def run_tests() -> None:
    test_retries_two_failures_then_succeeds()
    test_does_not_retry_400_error()
    test_stops_after_max_attempts()
    print("All retry tests passed!")


if __name__ == "__main__":
    run_tests()
