"""Vendor master lookup tool with normalized tax ID, IBAN, and name matching."""

import csv
import difflib
import re
from pathlib import Path
from typing import Any, Dict, List, Optional

from src.validators import is_empty, normalize_iban, normalize_tax_id

DEFAULT_VENDOR_MASTER_PATH = (
    Path(__file__).resolve().parent.parent / "data" / "vendor_master.csv"
)

NAME_STOP_WORDS = frozenset({
    "sae",
    "llc",
    "co",
    "company",
    "trading",
    "for",
    "el",
    "al",
    "and",
})

NAME_SIMILARITY_THRESHOLD = 0.90


def normalize_company_name(name: Optional[str]) -> str:
    """Normalize a company name according to validation_rules.md section 3.4."""
    if is_empty(name):
        return ""
    text = str(name).lower()
    # Handle "S.A.E." / "S.A.E" before punctuation removal so dots don't split it into "s a e"
    text = re.sub(r"\bs\.?\s*a\.?\s*e\.?\b", " ", text)
    # Replace hyphens and all punctuation (including '&') with spaces
    text = re.sub(r"[^\w\s]|_", " ", text)
    tokens = [tok for tok in text.split() if tok not in NAME_STOP_WORDS]
    return " ".join(tokens)


def names_match(name_a: Optional[str], name_b: Optional[str]) -> bool:
    """Return True if two company names match under section 3.4 rules."""
    norm_a = normalize_company_name(name_a)
    norm_b = normalize_company_name(name_b)
    if not norm_a or not norm_b:
        return False
    if norm_a == norm_b:
        return True
    return difflib.SequenceMatcher(None, norm_a, norm_b).ratio() >= NAME_SIMILARITY_THRESHOLD


def load_vendor_master(csv_path: Path = DEFAULT_VENDOR_MASTER_PATH) -> List[Dict[str, str]]:
    """Load all rows from vendor_master.csv."""
    with open(csv_path, mode="r", encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def lookup_vendor(
    tax_id: str = "",
    iban: str = "",
    name: str = "",
) -> Dict[str, Any]:
    """Search Qamh Foods vendor_master.csv for existing suppliers matching tax_id, iban, or name.

    Args:
        tax_id: Supplier tax registration number (any format; pass empty string if unavailable).
        iban: Supplier IBAN (with or without spaces; pass empty string if unavailable).
        name: Supplier legal name (pass empty string if unavailable).

    Returns:
        Dictionary containing a list of every matching vendor record (vendor_id, legal_name,
        status, matched_on, tax_id, iban) and match_count.
    """
    norm_tax = normalize_tax_id(tax_id)
    norm_iban = normalize_iban(iban)
    norm_name = normalize_company_name(name)

    matches: List[Dict[str, Any]] = []
    for row in load_vendor_master():
        row_tax = normalize_tax_id(row.get("tax_id"))
        row_iban = normalize_iban(row.get("iban"))
        row_legal_name = row.get("legal_name", "")
        row_trade_name = row.get("trade_name", "")

        matched_on: List[str] = []
        if norm_tax and row_tax and norm_tax == row_tax:
            matched_on.append("tax_id")
        if norm_iban and row_iban and norm_iban == row_iban:
            matched_on.append("iban")
        if norm_name and (
            names_match(name, row_legal_name)
            or (not is_empty(row_trade_name) and names_match(name, row_trade_name))
        ):
            matched_on.append("name")

        if matched_on:
            matches.append(
                {
                    "vendor_id": row["vendor_id"].strip(),
                    "legal_name": row_legal_name.strip(),
                    "status": row["status"].strip().lower(),
                    "matched_on": matched_on,
                    "tax_id": row_tax,
                    "iban": row_iban,
                }
            )

    return {"matches": matches, "match_count": len(matches)}
