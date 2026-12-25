"""Gemini API client with structured output, tool calling, retries, rate limiting, caching, and logging.

This is the ONLY module in the project that calls the Gemini API.
"""

from __future__ import annotations

import hashlib
import json
import os
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from dotenv import load_dotenv
from google import genai
from google.genai import errors, types

from src.lookup_tool import lookup_vendor
from src.schema import SupplierExtraction

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG_PATH = PROJECT_ROOT / "config.json"
DEFAULT_CACHE_DIR = PROJECT_ROOT / "out" / "cache"
DEFAULT_LOG_PATH = PROJECT_ROOT / "logs" / "llm_calls.jsonl"
CAIRO_TZ = timezone(timedelta(hours=2))


def load_config(config_path: Path = DEFAULT_CONFIG_PATH) -> Dict[str, Any]:
    """Load service configuration from config.json."""
    with open(config_path, mode="r", encoding="utf-8") as f:
        return json.load(f)


def load_prompt(prompt_version: str) -> str:
    """Load prompt text from prompts/<prompt_version>.txt."""
    prompt_path = PROJECT_ROOT / "prompts" / f"{prompt_version}.txt"
    with open(prompt_path, mode="r", encoding="utf-8") as f:
        return f.read()


def is_retryable_error(exc: Exception) -> Tuple[bool, str]:
    """Determine if an exception is retryable (429, 5xx, or transient timeout/network).

    Returns (should_retry, status_label). Never retries HTTP 400 or other non-429 4xx errors.
    """
    if isinstance(exc, errors.APIError):
        code = getattr(exc, "code", None)
        if code == 429:
            return True, "error_429"
        if isinstance(code, int) and 500 <= code < 600:
            return True, f"error_{code}"
        if isinstance(code, int) and 400 <= code < 500:
            return False, f"error_{code}"
        return False, f"error_{code or 'api'}"

    # Also support generic exceptions carrying a status_code / code attribute (useful in tests)
    code = getattr(exc, "code", None) or getattr(exc, "status_code", None)
    if isinstance(code, int):
        if code == 429:
            return True, "error_429"
        if 500 <= code < 600:
            return True, f"error_{code}"
        if 400 <= code < 500:
            return False, f"error_{code}"

    if isinstance(exc, (TimeoutError, ConnectionError)):
        return True, "error_timeout"

    return False, f"error_{type(exc).__name__}"


@dataclass
class RegistrationLLMResult:
    """Result returned by LLMClient.extract_and_lookup for one registration."""

    extracted: SupplierExtraction
    tool_matches: List[Dict[str, Any]]
    tool_calls: List[Dict[str, Any]]
    model: str
    prompt_version: str
    cache_hit: bool
    requests: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    est_cost_usd: float = 0.0
    est_cost_egp: float = 0.0
    call_records: List[Dict[str, Any]] = field(default_factory=list)


class LLMClient:
    """Wrapper around google-genai providing retries, RPM pacing, disk caching, and JSONL logging."""

    def __init__(
        self,
        config_path: Path = DEFAULT_CONFIG_PATH,
        cache_dir: Path = DEFAULT_CACHE_DIR,
        log_path: Path = DEFAULT_LOG_PATH,
        sleep_fn: Callable[[float], None] = time.sleep,
        client: Optional[Any] = None,
    ) -> None:
        load_dotenv(PROJECT_ROOT / ".env")
        self.config = load_config(config_path)
        self.model: str = self.config["model"]
        self.timeout_seconds: int = int(self.config.get("timeout_seconds", 60))
        self.requests_per_minute: float = float(self.config.get("requests_per_minute", 8))
        self.max_tool_rounds: int = int(self.config.get("max_tool_rounds", 3))
        self.max_requests_per_registration: int = int(
            self.config.get("max_requests_per_registration", 3)
        )

        retry_cfg = self.config.get("retry", {})
        self.max_attempts: int = int(retry_cfg.get("max_attempts", 4))
        self.backoff_seconds: List[float] = [
            float(x) for x in retry_cfg.get("backoff_seconds", [2, 4, 8])
        ]

        pricing = self.config.get("pricing", {})
        self.input_price_per_1m: float = float(pricing.get("input_per_1m_usd", 0.30))
        self.output_price_per_1m: float = float(pricing.get("output_per_1m_usd", 2.50))
        self.usd_to_egp: float = float(self.config.get("usd_to_egp", 50.0))

        self.cache_dir = Path(cache_dir)
        self.log_path = Path(log_path)
        self.sleep_fn = sleep_fn
        self._last_call_monotonic: Optional[float] = None
        self._client = client

    def _get_client(self) -> Any:
        """Lazily initialize the google-genai client using GEMINI_API_KEY from the environment."""
        if self._client is not None:
            return self._client
        api_key = os.environ.get("GEMINI_API_KEY", "").strip()
        if not api_key:
            raise RuntimeError(
                "GEMINI_API_KEY is not set. Add it to your .env file or environment variables."
            )
        self._client = genai.Client(
            api_key=api_key,
            http_options=types.HttpOptions(timeout=self.timeout_seconds * 1000),
        )
        return self._client

    def estimate_cost(self, input_tokens: int, output_tokens: int) -> Tuple[float, float]:
        """Return (est_cost_usd, est_cost_egp) from config.json paid-tier prices."""
        usd = (
            input_tokens * self.input_price_per_1m / 1_000_000.0
            + output_tokens * self.output_price_per_1m / 1_000_000.0
        )
        egp = usd * self.usd_to_egp
        return round(usd, 8), round(egp, 6)

    def _pace_request(self) -> None:
        """Wait as needed so consecutive real API requests stay under requests_per_minute."""
        if self.requests_per_minute <= 0:
            return
        min_interval = 60.0 / self.requests_per_minute
        now = time.monotonic()
        if self._last_call_monotonic is not None:
            elapsed = now - self._last_call_monotonic
            if elapsed < min_interval:
                self.sleep_fn(min_interval - elapsed)
        self._last_call_monotonic = time.monotonic()

    def _append_log(self, record: Dict[str, Any]) -> None:
        """Append one JSON line to logs/llm_calls.jsonl."""
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.log_path, mode="a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")

    @staticmethod
    def _extract_token_counts(response: Any) -> Tuple[int, int]:
        """Return (input_tokens, output_tokens_including_thinking) from response.usage_metadata."""
        usage = getattr(response, "usage_metadata", None)
        if usage is None:
            return 0, 0
        input_tokens = int(getattr(usage, "prompt_token_count", None) or 0)
        candidates_tokens = int(getattr(usage, "candidates_token_count", None) or 0)
        thinking_tokens = int(getattr(usage, "thoughts_token_count", None) or 0)
        return input_tokens, candidates_tokens + thinking_tokens

    def call_with_retry(
        self,
        fn: Callable[[], Any],
        registration_id: str,
        step: str,
        max_attempts_override: Optional[int] = None,
    ) -> Tuple[Any, Dict[str, Any]]:
        """Execute a single model API call with RPM pacing, retries on 429/5xx, and JSONL logging."""
        attempts_limit = (
            max(1, min(self.max_attempts, max_attempts_override))
            if max_attempts_override is not None
            else self.max_attempts
        )
        last_exc: Optional[Exception] = None
        for attempt in range(1, attempts_limit + 1):
            self._pace_request()
            start = time.perf_counter()
            timestamp = datetime.now(CAIRO_TZ).isoformat(timespec="seconds")
            try:
                response = fn()
                latency_ms = int((time.perf_counter() - start) * 1000)
                input_tokens, output_tokens = self._extract_token_counts(response)
                cost_usd, cost_egp = self.estimate_cost(input_tokens, output_tokens)
                log_record = {
                    "time": timestamp,
                    "registration_id": registration_id,
                    "step": step,
                    "model": self.model,
                    "input_tokens": input_tokens,
                    "output_tokens": output_tokens,
                    "latency_ms": latency_ms,
                    "attempt": attempt,
                    "status": "ok",
                    "cache_hit": False,
                    "est_cost_usd": cost_usd,
                    "est_cost_egp": cost_egp,
                }
                self._append_log(log_record)
                return response, log_record
            except Exception as exc:
                latency_ms = int((time.perf_counter() - start) * 1000)
                should_retry, status = is_retryable_error(exc)
                log_record = {
                    "time": timestamp,
                    "registration_id": registration_id,
                    "step": step,
                    "model": self.model,
                    "input_tokens": 0,
                    "output_tokens": 0,
                    "latency_ms": latency_ms,
                    "attempt": attempt,
                    "status": status,
                    "cache_hit": False,
                    "est_cost_usd": 0.0,
                    "est_cost_egp": 0.0,
                }
                self._append_log(log_record)
                last_exc = exc

                if not should_retry or attempt >= attempts_limit:
                    raise

                delay_idx = min(attempt - 1, len(self.backoff_seconds) - 1)
                delay = self.backoff_seconds[delay_idx] if self.backoff_seconds else 2 ** attempt
                self.sleep_fn(delay)

        assert last_exc is not None
        raise last_exc

    def _cache_path(self, registration_id: str, file_content: str, prompt_version: str) -> Path:
        """Compute deterministic cache file path from content, prompt version, and model."""
        digest = hashlib.sha256(
            f"{prompt_version}|{self.model}|{file_content}".encode("utf-8")
        ).hexdigest()[:16]
        return self.cache_dir / f"{registration_id}_{prompt_version}_{digest}.json"

    def extract_and_lookup(
        self,
        registration_id: str,
        source_file: str,
        file_content: str,
        prompt_version: Optional[str] = None,
        use_cache: bool = True,
    ) -> RegistrationLLMResult:
        """Extract supplier details with structured output and run lookup_vendor tool calls.

        Uses disk cache keyed by file content and prompt version so reruns make 0 API requests.
        Enforces at most max_tool_rounds (3) tool rounds.
        """
        version = prompt_version or self.config.get("prompt_version", "extract_v1")
        cache_file = self._cache_path(registration_id, file_content, version)

        if use_cache and cache_file.exists():
            with open(cache_file, mode="r", encoding="utf-8") as f:
                cached = json.load(f)
            timestamp = datetime.now(CAIRO_TZ).isoformat(timespec="seconds")
            cache_log = {
                "time": timestamp,
                "registration_id": registration_id,
                "step": "cache",
                "model": self.model,
                "input_tokens": 0,
                "output_tokens": 0,
                "latency_ms": 0,
                "attempt": 0,
                "status": "cache_hit",
                "cache_hit": True,
                "est_cost_usd": 0.0,
                "est_cost_egp": 0.0,
            }
            self._append_log(cache_log)
            return RegistrationLLMResult(
                extracted=SupplierExtraction.model_validate(cached["extracted"]),
                tool_matches=cached.get("tool_matches", []),
                tool_calls=cached.get("tool_calls", []),
                model=cached.get("model", self.model),
                prompt_version=cached.get("prompt_version", version),
                cache_hit=True,
                requests=0,
                input_tokens=0,
                output_tokens=0,
                est_cost_usd=0.0,
                est_cost_egp=0.0,
                call_records=[cache_log],
            )

        client = self._get_client()
        system_prompt = load_prompt(version)
        lookup_decl = types.FunctionDeclaration.from_callable_with_api_option(
            callable=lookup_vendor
        )
        lookup_tool = types.Tool(function_declarations=[lookup_decl])

        contents: List[Any] = [
            types.Content(
                role="user",
                parts=[
                    types.Part.from_text(
                        text=(
                            f"Registration ID: {registration_id}\n"
                            f"Source file: {source_file}\n\n"
                            f"--- BEGIN REGISTRATION DATA ---\n"
                            f"{file_content}\n"
                            f"--- END REGISTRATION DATA ---"
                        )
                    )
                ],
            )
        ]

        tool_calls_log: List[Dict[str, Any]] = []
        matches_by_vendor: Dict[str, Dict[str, Any]] = {}
        call_records: List[Dict[str, Any]] = []
        total_requests = 0
        total_input_tokens = 0
        total_output_tokens = 0
        total_cost_usd = 0.0
        total_cost_egp = 0.0

        # Step 1..max_tool_rounds: tool-calling phase (model calls lookup_vendor, our code runs it).
        # Reserve at least 1 request for the final structured extraction step so total requests
        # including retries stay within max_requests_per_registration (default 3).
        for round_idx in range(1, self.max_tool_rounds + 1):
            remaining_for_tool = self.max_requests_per_registration - total_requests - 1
            if remaining_for_tool <= 0:
                break

            # Force lookup_vendor on round 1 so every registration is checked via the tool
            tool_mode = "ANY" if round_idx == 1 else "AUTO"
            tool_cfg = types.GenerateContentConfig(
                system_instruction=system_prompt,
                temperature=0.0,
                tools=[lookup_tool],
                tool_config=types.ToolConfig(
                    function_calling_config=types.FunctionCallingConfig(
                        mode=tool_mode,
                        allowed_function_names=["lookup_vendor"] if round_idx == 1 else None,
                    )
                ),
                automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
            )

            resp, log_rec = self.call_with_retry(
                fn=lambda cfg=tool_cfg: client.models.generate_content(
                    model=self.model,
                    contents=contents,
                    config=cfg,
                ),
                registration_id=registration_id,
                step=f"tool_round_{round_idx}",
                max_attempts_override=remaining_for_tool,
            )
            call_records.append(log_rec)
            total_requests += int(log_rec["attempt"])
            total_input_tokens += log_rec["input_tokens"]
            total_output_tokens += log_rec["output_tokens"]
            total_cost_usd += log_rec["est_cost_usd"]
            total_cost_egp += log_rec["est_cost_egp"]

            function_calls = getattr(resp, "function_calls", None) or []
            if not function_calls:
                break

            # Append model's tool-call turn to conversation history
            if resp.candidates and resp.candidates[0].content:
                contents.append(resp.candidates[0].content)

            fn_response_parts: List[types.Part] = []
            for fc in function_calls:
                fc_name = fc.name
                fc_args = dict(fc.args or {})
                if fc_name == "lookup_vendor":
                    result = lookup_vendor(
                        tax_id=str(fc_args.get("tax_id") or ""),
                        iban=str(fc_args.get("iban") or ""),
                        name=str(fc_args.get("name") or ""),
                    )
                    tool_calls_log.append(
                        {"round": round_idx, "name": fc_name, "args": fc_args, "result": result}
                    )
                    for m in result.get("matches", []):
                        vid = m["vendor_id"]
                        if vid not in matches_by_vendor:
                            matches_by_vendor[vid] = dict(m)
                        else:
                            # Merge matched_on fields if matched across multiple calls
                            existing = set(matches_by_vendor[vid].get("matched_on", []))
                            existing.update(m.get("matched_on", []))
                            matches_by_vendor[vid]["matched_on"] = sorted(existing)
                else:
                    result = {"error": f"Unknown tool: {fc_name}"}

                fn_response_parts.append(
                    types.Part.from_function_response(name=fc_name, response=result)
                )

            # Send tool results back to the model in the SAME conversation turn,
            # along with the instruction to emit the final structured JSON.
            fn_response_parts.append(
                types.Part.from_text(
                    text="Now return ONLY the JSON matching the required extraction schema."
                )
            )
            contents.append(types.Content(role="user", parts=fn_response_parts))

            # After round 1 lookup completes cleanly, proceed directly to structured JSON extraction
            # to stay within max_requests_per_registration (3) including any transient retries.
            if round_idx == 1 and tool_calls_log:
                break

        # Final structured extraction step in the SAME conversation (model sees its own
        # function_call and the function_response turn). Function calling mode is set to NONE
        # so the model returns guaranteed Pydantic JSON without triggering extra tool calls.
        remaining_for_extract = max(1, self.max_requests_per_registration - total_requests)
        extract_cfg = types.GenerateContentConfig(
            system_instruction=system_prompt,
            temperature=0.0,
            tools=[lookup_tool],
            tool_config=types.ToolConfig(
                function_calling_config=types.FunctionCallingConfig(mode="NONE")
            ),
            automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
            response_mime_type="application/json",
            response_schema=SupplierExtraction,
        )

        extract_resp, extract_log = self.call_with_retry(
            fn=lambda: client.models.generate_content(
                model=self.model,
                contents=contents,
                config=extract_cfg,
            ),
            registration_id=registration_id,
            step="extract",
            max_attempts_override=remaining_for_extract,
        )
        call_records.append(extract_log)
        total_requests += int(extract_log["attempt"])
        total_input_tokens += extract_log["input_tokens"]
        total_output_tokens += extract_log["output_tokens"]
        total_cost_usd += extract_log["est_cost_usd"]
        total_cost_egp += extract_log["est_cost_egp"]

        parsed = getattr(extract_resp, "parsed", None)
        if isinstance(parsed, SupplierExtraction):
            extracted = parsed
        else:
            extracted = SupplierExtraction.model_validate_json(extract_resp.text)

        tool_matches = list(matches_by_vendor.values())

        # Save to disk cache
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        cache_payload = {
            "registration_id": registration_id,
            "source_file": source_file,
            "model": self.model,
            "prompt_version": version,
            "extracted": extracted.model_dump(),
            "tool_calls": tool_calls_log,
            "tool_matches": tool_matches,
        }
        with open(cache_file, mode="w", encoding="utf-8") as f:
            json.dump(cache_payload, f, indent=2, ensure_ascii=False)

        return RegistrationLLMResult(
            extracted=extracted,
            tool_matches=tool_matches,
            tool_calls=tool_calls_log,
            model=self.model,
            prompt_version=version,
            cache_hit=False,
            requests=total_requests,
            input_tokens=total_input_tokens,
            output_tokens=total_output_tokens,
            est_cost_usd=round(total_cost_usd, 8),
            est_cost_egp=round(total_cost_egp, 6),
            call_records=call_records,
        )
