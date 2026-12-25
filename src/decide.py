"""Code-only decision engine applying R1-R11 and writing Section 4 output records."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from src.lookup_tool import lookup_vendor, names_match
from src.schema import SupplierExtraction
from src.validators import (
    is_empty,
    normalize_cr_number,
    normalize_cr_office,
    normalize_governorate,
    normalize_iban,
    normalize_mobile,
    normalize_tax_id,
    validate_supplier_r1_to_r7,
)

CAIRO_TZ = timezone(timedelta(hours=2))


def _clean_str(value: Optional[str]) -> Optional[str]:
    if is_empty(value):
        return None
    return str(value).strip()


def _dedupe_preserve_order(items: List[str]) -> List[str]:
    seen = set()
    out: List[str] = []
    for item in items:
        if item not in seen:
            seen.add(item)
            out.append(item)
    return out


def build_normalized_supplier(extracted: SupplierExtraction) -> Dict[str, Optional[str]]:
    """Build the Section 4 supplier dictionary with normalized tax_id, iban, and contact_mobile."""
    return {
        "legal_name": _clean_str(extracted.legal_name),
        "trade_name": _clean_str(extracted.trade_name),
        "tax_id": normalize_tax_id(extracted.tax_id),
        "cr_number": normalize_cr_number(extracted.cr_number),
        "cr_office": normalize_cr_office(extracted.cr_office),
        "category": _clean_str(extracted.category),
        "products": _clean_str(extracted.products),
        "street_address": _clean_str(extracted.street_address),
        "city": normalize_governorate(extracted.city),
        "governorate": normalize_governorate(extracted.governorate),
        "contact_name": _clean_str(extracted.contact_name),
        "contact_role": _clean_str(extracted.contact_role),
        "contact_mobile": normalize_mobile(extracted.contact_mobile),
        "contact_email": _clean_str(extracted.contact_email),
        "bank_name": _clean_str(extracted.bank_name),
        "iban": normalize_iban(extracted.iban),
        "payment_terms": _clean_str(extracted.payment_terms),
    }


def _merge_vendor_matches(
    tool_matches: List[Dict[str, Any]],
    supplier: Dict[str, Optional[str]],
) -> List[Dict[str, Any]]:
    """Combine model tool_matches with a safety check on extracted normalized values.

    Ensures no vendor match is missed if the model omitted a field in its tool call arguments.
    """
    by_vendor: Dict[str, Dict[str, Any]] = {}

    for m in tool_matches:
        vid = m["vendor_id"]
        by_vendor[vid] = dict(m)

    # Supplement with normalized extracted values so R9 is 100% deterministic in code
    fallback = lookup_vendor(
        tax_id=supplier.get("tax_id") or "",
        iban=supplier.get("iban") or "",
        name=supplier.get("legal_name") or "",
    )
    for m in fallback.get("matches", []):
        vid = m["vendor_id"]
        if vid not in by_vendor:
            by_vendor[vid] = dict(m)
        else:
            existing = set(by_vendor[vid].get("matched_on", []))
            existing.update(m.get("matched_on", []))
            by_vendor[vid]["matched_on"] = sorted(existing)

    return [by_vendor[k] for k in sorted(by_vendor.keys())]


def decide_registration(
    registration_id: str,
    source_file: str,
    extracted: SupplierExtraction,
    tool_matches: List[Dict[str, Any]],
    approved_tax_ids: Dict[str, str],
    prompt_version: str,
    model: str,
) -> Dict[str, Any]:
    """Apply rules R1-R11 strictly in code and return the Section 4 output record."""
    supplier = build_normalized_supplier(extracted)

    # R1 to R7
    reasons, warnings = validate_supplier_r1_to_r7(supplier)
    matches: List[Dict[str, Any]] = []

    # R8: Unresolved conflicts in the registration text
    for conflict in extracted.conflicts:
        field_name = _clean_str(conflict.field)
        if field_name:
            reasons.append(f"INCONSISTENT_DATA:{field_name}")

    # R9a-R9e: Vendor master matches
    reg_tax = supplier.get("tax_id")
    reg_iban = supplier.get("iban")
    reg_name = supplier.get("legal_name")

    all_vendor_matches = _merge_vendor_matches(tool_matches, supplier)
    for vendor in all_vendor_matches:
        vid = vendor["vendor_id"]
        status = str(vendor.get("status", "")).lower()
        v_tax = vendor.get("tax_id")
        v_iban = vendor.get("iban")
        v_name = vendor.get("legal_name")
        matched_on = set(vendor.get("matched_on", []))

        same_tax = bool(reg_tax and v_tax and reg_tax == v_tax)
        if same_tax:
            if status == "active":
                reasons.append("DUPLICATE_TAX_ID")
                matches.append({"rule": "R9a", "vendor_id": vid, "status": status})
            elif status == "inactive":
                reasons.append("REACTIVATE_EXISTING")
                matches.append({"rule": "R9b", "vendor_id": vid, "status": status})
            elif status == "blocked":
                reasons.append("VENDOR_BLOCKED")
                matches.append({"rule": "R9c", "vendor_id": vid, "status": status})
        else:
            # Different tax ID (or missing tax ID): check R9d (same IBAN) and R9e (same name)
            same_iban = bool(reg_iban and v_iban and reg_iban == v_iban)
            if same_iban:
                reasons.append("DUPLICATE_IBAN")
                matches.append({"rule": "R9d", "vendor_id": vid, "status": status})

            same_name = bool(reg_name and (names_match(reg_name, v_name) or "name" in matched_on))
            if same_name:
                warnings.append("POSSIBLE_DUPLICATE_NAME")
                matches.append({"rule": "R9e", "vendor_id": vid, "status": status})

    # R10: Duplicate tax ID vs an earlier approved registration in the same run
    if reg_tax and reg_tax in approved_tax_ids:
        reasons.append("DUPLICATE_IN_BATCH")
        matches.append({"rule": "R10", "registration_id": approved_tax_ids[reg_tax]})

    # R11: Suspicious prompt injection / instruction aimed at automated systems
    suspicious = [s.strip() for s in extracted.suspicious_instructions if not is_empty(s)]
    if suspicious:
        warnings.append("SUSPICIOUS_INSTRUCTION")

    reasons = _dedupe_preserve_order(reasons)
    warnings = _dedupe_preserve_order(warnings)
    decision = "rejected" if reasons else "approved"

    return {
        "registration_id": registration_id,
        "source_file": source_file,
        "decision": decision,
        "reasons": reasons,
        "warnings": warnings,
        "matches": matches,
        "supplier": supplier,
        "prompt_version": prompt_version,
        "model": model,
        "processed_at": datetime.now(CAIRO_TZ).isoformat(timespec="seconds"),
    }


def write_decision_record(record: Dict[str, Any], out_dir: Path) -> Path:
    """Write record to out/approved/REG-xxx.json or out/rejected/REG-xxx.json."""
    subdir = "approved" if record["decision"] == "approved" else "rejected"
    target_dir = out_dir / subdir
    target_dir.mkdir(parents=True, exist_ok=True)
    target_path = target_dir / f"{record['registration_id']}.json"
    with open(target_path, mode="w", encoding="utf-8") as f:
        json.dump(record, f, indent=2, ensure_ascii=False)
    return target_path


def write_error_record(
    registration_id: str,
    source_file: str,
    error: Exception,
    out_dir: Path,
) -> Path:
    """Write unrecoverable API/processing error record to out/errors/REG-xxx.json."""
    errors_dir = out_dir / "errors"
    errors_dir.mkdir(parents=True, exist_ok=True)
    payload = {
        "registration_id": registration_id,
        "source_file": source_file,
        "decision": "error",
        "error_type": type(error).__name__,
        "error_message": str(error),
        "processed_at": datetime.now(CAIRO_TZ).isoformat(timespec="seconds"),
    }
    target_path = errors_dir / f"{registration_id}.json"
    with open(target_path, mode="w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2, ensure_ascii=False)
    return target_path
