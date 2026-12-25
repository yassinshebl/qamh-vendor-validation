"""Normalization helpers and validation rules R1 through R7 for Qamh Foods."""

from __future__ import annotations

import re
from typing import Dict, List, Optional, Tuple

REQUIRED_FIELDS: Tuple[str, ...] = (
    "legal_name",
    "tax_id",
    "cr_number",
    "cr_office",
    "category",
    "city",
    "governorate",
    "contact_name",
    "contact_mobile",
    "contact_email",
    "bank_name",
    "iban",
)

BANK_CODES: Dict[str, str] = {
    "0011": "Delta Commercial Bank",
    "0023": "Nile Capital Bank",
    "0037": "Cairo Trade Bank",
    "0042": "Suez Union Bank",
    "0056": "Alexandria Gulf Bank",
    "0068": "Misr Heritage Bank",
}

VALID_CR_OFFICES: Tuple[str, ...] = (
    "Cairo",
    "Giza",
    "Alexandria",
    "10th of Ramadan",
    "6th of October",
    "Obour",
    "Sadat City",
    "Badr City",
    "Mansoura",
    "Tanta",
    "Zagazig",
    "Ismailia",
    "Port Said",
    "Suez",
    "Damietta",
    "Fayoum",
    "Beni Suef",
    "Minya",
    "Assiut",
    "Sohag",
    "Kafr El Sheikh",
)

_CR_OFFICES_LOWER = {office.lower(): office for office in VALID_CR_OFFICES}

FREE_EMAIL_DOMAINS = frozenset({
    "gmail.com",
    "yahoo.com",
    "hotmail.com",
    "outlook.com",
})

ALLOWED_CATEGORIES = frozenset({
    "raw_materials",
    "packaging",
})

# Arabic-Indic (U+0660-U+0669) and Extended Arabic-Indic (U+06F0-U+06F9) digits
_DIGIT_TRANSLATION = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")


def to_western_digits(value: str) -> str:
    """Convert Arabic-Indic digits to standard ASCII 0-9 digits."""
    return value.translate(_DIGIT_TRANSLATION)


def is_empty(value: Optional[str]) -> bool:
    """Return True if value is None or blank whitespace."""
    return value is None or (isinstance(value, str) and value.strip() == "")


def normalize_tax_id(value: Optional[str]) -> Optional[str]:
    """Normalize tax ID: convert Arabic-Indic digits and remove spaces/dashes."""
    if is_empty(value):
        return None
    cleaned = to_western_digits(str(value))
    cleaned = re.sub(r"[\s\-–—]+", "", cleaned)
    return cleaned if cleaned else None


def normalize_cr_number(value: Optional[str]) -> Optional[str]:
    """Normalize commercial register number: strip label prefixes (CR/No./#), convert Arabic digits, remove spaces."""
    if is_empty(value):
        return None
    cleaned = to_western_digits(str(value)).strip()
    # Remove common label prefixes like "CR", "C.R.", "Commercial Register", "No.", "#"
    cleaned = re.sub(
        r"^(?:commercial\s+regist(?:er|ry)|c\.?\s*r\.?)\s*",
        "",
        cleaned,
        flags=re.IGNORECASE,
    )
    cleaned = re.sub(r"^(?:no\.?|number|#)\s*[:\-]?\s*", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"^[:\-/#\s]+", "", cleaned)
    cleaned = re.sub(r"\s+", "", cleaned)
    return cleaned if cleaned else None


def normalize_cr_office(value: Optional[str]) -> Optional[str]:
    """Normalize commercial registry office name (strip trailing 'registry office' / 'office' labels)."""
    if is_empty(value):
        return None
    cleaned = re.sub(r"\s+", " ", str(value).strip())
    cleaned = re.sub(
        r"\s+(?:commercial\s+)?(?:registry\s+)?office$",
        "",
        cleaned,
        flags=re.IGNORECASE,
    ).strip()
    return _CR_OFFICES_LOWER.get(cleaned.lower(), cleaned) if cleaned else None


def normalize_governorate(value: Optional[str]) -> Optional[str]:
    """Normalize governorate name (strip trailing 'Governorate' or 'Gov.' label)."""
    if is_empty(value):
        return None
    cleaned = re.sub(r"\s+", " ", str(value).strip())
    cleaned = re.sub(r"\s+(?:governorate|gov\.?)$", "", cleaned, flags=re.IGNORECASE).strip()
    return cleaned if cleaned else None


def normalize_iban(value: Optional[str]) -> Optional[str]:
    """Normalize IBAN: convert Arabic-Indic digits, remove spaces, uppercase."""
    if is_empty(value):
        return None
    cleaned = to_western_digits(str(value))
    cleaned = re.sub(r"\s+", "", cleaned).upper()
    return cleaned if cleaned else None


def normalize_mobile(value: Optional[str]) -> Optional[str]:
    """Normalize an Egyptian mobile number to +20XXXXXXXXXX if valid, else stripped string."""
    if is_empty(value):
        return None
    raw = to_western_digits(str(value)).strip()
    compact = re.sub(r"[\s\-–—]+", "", raw)

    # 11 digits starting with 010, 011, 012, 015
    if re.fullmatch(r"01[0125]\d{8}", compact):
        return "+20" + compact[1:]
    # +20 followed by 10 digits without leading 0
    if re.fullmatch(r"\+201[0125]\d{8}", compact):
        return compact
    # 0020 followed by 10 digits without leading 0
    if re.fullmatch(r"00201[0125]\d{8}", compact):
        return "+20" + compact[4:]

    return raw


def check_r1_required_fields(supplier: Dict[str, Optional[str]]) -> List[str]:
    """R1: Every required field in section 1 must have a non-empty value."""
    reasons: List[str] = []
    for field in REQUIRED_FIELDS:
        if is_empty(supplier.get(field)):
            reasons.append(f"MISSING_FIELD:{field}")
    return reasons


def check_r2_tax_id(tax_id: Optional[str]) -> List[str]:
    """R2: Normalized tax ID must be exactly 9 ASCII digits."""
    if is_empty(tax_id):
        return []
    norm = normalize_tax_id(tax_id)
    if norm is not None and re.fullmatch(r"\d{9}", norm):
        return []
    return ["TAX_ID_INVALID"]


def check_r3_cr(cr_number: Optional[str], cr_office: Optional[str]) -> List[str]:
    """R3: CR number is 4-6 digits (no spaces) and office is in section 3.2 list."""
    if is_empty(cr_number) and is_empty(cr_office):
        return []

    invalid = False
    if not is_empty(cr_number):
        norm_num = normalize_cr_number(cr_number)
        if not (norm_num is not None and re.fullmatch(r"\d{4,6}", norm_num)):
            invalid = True

    if not is_empty(cr_office):
        norm_office = normalize_cr_office(cr_office)
        office_key = norm_office.lower() if norm_office else ""
        if office_key not in _CR_OFFICES_LOWER:
            invalid = True

    return ["CR_INVALID"] if invalid else []


def check_r4_iban(iban: Optional[str]) -> List[str]:
    """R4: Egyptian IBAN (29 chars: EG + 27 digits) with mod-97 remainder == 1."""
    if is_empty(iban):
        return []
    norm = normalize_iban(iban)
    if norm is None or len(norm) != 29 or not norm.startswith("EG") or not norm[2:].isdigit():
        return ["IBAN_INVALID"]

    # ISO 13616 / Section 3.1: move first 4 chars to end, E -> 14, G -> 16, mod 97 == 1
    rearranged = norm[4:] + norm[:4]
    numeric_str = rearranged.replace("E", "14").replace("G", "16")
    if int(numeric_str) % 97 != 1:
        return ["IBAN_INVALID"]
    return []


def check_r5_bank_name(iban: Optional[str], bank_name: Optional[str]) -> List[str]:
    """R5: Bank code in a valid IBAN must match bank_name (checked only when R4 passes)."""
    if is_empty(iban) or is_empty(bank_name):
        return []
    if check_r4_iban(iban):
        return []

    norm_iban = normalize_iban(iban)
    assert norm_iban is not None
    bank_code = norm_iban[4:8]
    expected_bank = BANK_CODES.get(bank_code)
    actual_bank = re.sub(r"\s+", " ", str(bank_name).strip()).lower()

    if expected_bank is None or actual_bank != expected_bank.lower():
        return ["BANK_NAME_MISMATCH"]
    return []


def check_r6a_mobile(mobile: Optional[str]) -> List[str]:
    """R6a: Valid Egyptian mobile (010/011/012/015, or +20 / 0020 without leading 0)."""
    if is_empty(mobile):
        return []
    norm = normalize_mobile(mobile)
    if norm is not None and re.fullmatch(r"\+201[0125]\d{8}", norm):
        return []
    return ["MOBILE_INVALID"]


def check_r6b_email(email: Optional[str]) -> List[str]:
    """R6b: Exactly one @, non-empty local part, domain with a dot after it."""
    if is_empty(email):
        return []
    cleaned = str(email).strip()
    if " " in cleaned or cleaned.count("@") != 1:
        return ["EMAIL_INVALID"]
    local, domain = cleaned.split("@", 1)
    if not local or "." not in domain:
        return ["EMAIL_INVALID"]
    if domain.startswith(".") or domain.endswith(".") or ".." in domain:
        return ["EMAIL_INVALID"]
    return []


def check_r6c_free_email(email: Optional[str]) -> List[str]:
    """R6c (Warning): Email domain is a free webmail provider (section 3.3)."""
    if is_empty(email) or check_r6b_email(email):
        return []
    domain = str(email).strip().split("@", 1)[1].lower()
    if domain in FREE_EMAIL_DOMAINS:
        return ["FREE_EMAIL_DOMAIN"]
    return []


def check_r7_category(category: Optional[str]) -> List[str]:
    """R7: Category must be raw_materials or packaging."""
    if is_empty(category):
        return []
    if str(category).strip().lower() in ALLOWED_CATEGORIES:
        return []
    return ["OUT_OF_SCOPE_CATEGORY"]


def validate_supplier_r1_to_r7(
    supplier: Dict[str, Optional[str]],
) -> Tuple[List[str], List[str]]:
    """Run all R1-R7 rules and return (reject_reasons, warnings)."""
    reasons: List[str] = []
    warnings: List[str] = []

    reasons.extend(check_r1_required_fields(supplier))
    reasons.extend(check_r2_tax_id(supplier.get("tax_id")))
    reasons.extend(check_r3_cr(supplier.get("cr_number"), supplier.get("cr_office")))
    reasons.extend(check_r4_iban(supplier.get("iban")))
    reasons.extend(check_r5_bank_name(supplier.get("iban"), supplier.get("bank_name")))
    reasons.extend(check_r6a_mobile(supplier.get("contact_mobile")))
    reasons.extend(check_r6b_email(supplier.get("contact_email")))
    warnings.extend(check_r6c_free_email(supplier.get("contact_email")))
    reasons.extend(check_r7_category(supplier.get("category")))

    return reasons, warnings
