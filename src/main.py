"""CLI entrypoint for the Qamh Foods Vendor Validation Service."""

from __future__ import annotations

import argparse
import csv
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.decide import decide_registration, write_decision_record, write_error_record
from src.llm_client import LLMClient

REGISTRATIONS_DIR = PROJECT_ROOT / "data" / "registrations"
OUT_DIR = PROJECT_ROOT / "out"
SUMMARY_CSV_PATH = OUT_DIR / "run_summary.csv"

SUMMARY_COLUMNS = [
    "registration_id",
    "source_file",
    "decision",
    "reasons",
    "warnings",
    "matches",
    "requests",
    "input_tokens",
    "output_tokens",
    "est_cost_usd",
    "est_cost_egp",
]


def format_match_for_csv(match: Dict[str, Any]) -> str:
    """Format a single match dictionary compactly for run_summary.csv."""
    rule = match.get("rule", "")
    if "vendor_id" in match:
        return f"{rule}:{match['vendor_id']}({match.get('status', '')})"
    if "registration_id" in match:
        return f"{rule}:{match['registration_id']}"
    return str(match)


def clear_decision_outputs(out_dir: Path) -> None:
    """Remove stale decision JSON files from approved/, rejected/, and errors/."""
    for sub in ("approved", "rejected", "errors"):
        folder = out_dir / sub
        if folder.exists():
            for path in folder.glob("*.json"):
                path.unlink()


def run_pipeline(
    only_ids: Optional[List[str]] = None,
    prompt_version: Optional[str] = None,
    use_cache: bool = True,
    clean_out: bool = False,
) -> List[Dict[str, Any]]:
    """Process registrations in file-name order, write JSON records and run_summary.csv."""
    if clean_out:
        clear_decision_outputs(OUT_DIR)

    client = LLMClient()
    active_prompt = prompt_version or client.config.get("prompt_version", "extract_v1")

    # Sort strictly by file name so R10 (batch duplicate check) is deterministic
    files = sorted(
        p for p in REGISTRATIONS_DIR.iterdir()
        if p.is_file() and p.suffix.lower() in {".txt", ".json"}
    )
    if only_ids:
        wanted = {rid.strip().upper() for rid in only_ids if rid.strip()}
        files = [p for p in files if p.stem.upper() in wanted]

    approved_tax_ids: Dict[str, str] = {}
    summary_rows: List[Dict[str, Any]] = []

    total_requests = 0
    total_input_tokens = 0
    total_output_tokens = 0
    total_cost_usd = 0.0
    total_cost_egp = 0.0

    for file_path in files:
        reg_id = file_path.stem
        source_file = file_path.name
        content = file_path.read_text(encoding="utf-8")

        try:
            llm_result = client.extract_and_lookup(
                registration_id=reg_id,
                source_file=source_file,
                file_content=content,
                prompt_version=active_prompt,
                use_cache=use_cache,
            )
            record = decide_registration(
                registration_id=reg_id,
                source_file=source_file,
                extracted=llm_result.extracted,
                tool_matches=llm_result.tool_matches,
                approved_tax_ids=approved_tax_ids,
                prompt_version=llm_result.prompt_version,
                model=llm_result.model,
            )
            write_decision_record(record, OUT_DIR)

            # Register tax_id for R10 only if this registration was approved
            if record["decision"] == "approved":
                tax_id = record["supplier"].get("tax_id")
                if tax_id:
                    approved_tax_ids[tax_id] = reg_id

            total_requests += llm_result.requests
            total_input_tokens += llm_result.input_tokens
            total_output_tokens += llm_result.output_tokens
            total_cost_usd += llm_result.est_cost_usd
            total_cost_egp += llm_result.est_cost_egp

            row = {
                "registration_id": reg_id,
                "source_file": source_file,
                "decision": record["decision"],
                "reasons": "|".join(record["reasons"]),
                "warnings": "|".join(record["warnings"]),
                "matches": "|".join(format_match_for_csv(m) for m in record["matches"]),
                "requests": llm_result.requests,
                "input_tokens": llm_result.input_tokens,
                "output_tokens": llm_result.output_tokens,
                "est_cost_usd": f"{llm_result.est_cost_usd:.6f}",
                "est_cost_egp": f"{llm_result.est_cost_egp:.4f}",
            }
            summary_rows.append(row)

            cache_tag = " [CACHE]" if llm_result.cache_hit else ""
            print(
                f"{reg_id} ({source_file}): {record['decision'].upper()}"
                f" | reasons={record['reasons'] or 'none'}"
                f" | warnings={record['warnings'] or 'none'}"
                f" | matches={[format_match_for_csv(m) for m in record['matches']] or 'none'}"
                f"{cache_tag}"
            )
        except Exception as exc:
            write_error_record(reg_id, source_file, exc, OUT_DIR)
            summary_rows.append(
                {
                    "registration_id": reg_id,
                    "source_file": source_file,
                    "decision": "error",
                    "reasons": f"API_ERROR:{type(exc).__name__}",
                    "warnings": "",
                    "matches": "",
                    "requests": 0,
                    "input_tokens": 0,
                    "output_tokens": 0,
                    "est_cost_usd": "0.000000",
                    "est_cost_egp": "0.0000",
                }
            )
            print(f"{reg_id} ({source_file}): ERROR ({type(exc).__name__}: {exc})")

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    with open(SUMMARY_CSV_PATH, mode="w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=SUMMARY_COLUMNS)
        writer.writeheader()
        writer.writerows(summary_rows)

    approved_count = sum(1 for r in summary_rows if r["decision"] == "approved")
    rejected_count = sum(1 for r in summary_rows if r["decision"] == "rejected")
    error_count = sum(1 for r in summary_rows if r["decision"] == "error")

    print("\n--- Run Totals ---")
    print(f"Processed: {len(summary_rows)} (approved={approved_count}, rejected={rejected_count}, errors={error_count})")
    print(f"Model: {client.model} | Prompt: {active_prompt}")
    print(f"Total API requests: {total_requests}")
    print(f"Total tokens: input={total_input_tokens:,}, output={total_output_tokens:,} (thinking included), total={total_input_tokens + total_output_tokens:,}")
    print(f"Estimated cost: ${total_cost_usd:.6f} USD / {total_cost_egp:.4f} EGP (at {client.usd_to_egp:.2f} EGP/USD)")

    return summary_rows


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Qamh Foods Supplier Validation Service")
    parser.add_argument(
        "--only",
        type=str,
        default=None,
        help="Comma-separated registration IDs to process (e.g. REG-001,REG-003,REG-008).",
    )
    parser.add_argument(
        "--prompt",
        type=str,
        default=None,
        help="Prompt version name in prompts/ without .txt (defaults to config.json prompt_version).",
    )
    parser.add_argument(
        "--no-cache",
        action="store_true",
        help="Ignore cached LLM responses and make fresh API calls.",
    )
    parser.add_argument(
        "--clean-out",
        action="store_true",
        help="Clear existing files in out/approved, out/rejected, and out/errors before running.",
    )
    return parser.parse_args()


if __name__ == "__main__":
    args = parse_args()
    ids = args.only.split(",") if args.only else None
    run_pipeline(
        only_ids=ids,
        prompt_version=args.prompt,
        use_cache=not args.no_cache,
        clean_out=args.clean_out,
    )
