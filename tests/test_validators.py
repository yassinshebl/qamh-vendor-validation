"""Unit tests for normalization and R1-R7 validators (plain asserts, >=12 checks)."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.validators import (
    check_r1_required_fields,
    check_r2_tax_id,
    check_r3_cr,
    check_r4_iban,
    check_r5_bank_name,
    check_r6a_mobile,
    check_r6b_email,
    check_r6c_free_email,
    check_r7_category,
    normalize_cr_number,
    normalize_cr_office,
    normalize_governorate,
    normalize_iban,
    normalize_mobile,
    normalize_tax_id,
    validate_supplier_r1_to_r7,
)


def run_tests() -> None:
    # 1. R1: Missing required fields
    partial = {
        "legal_name": "Example Foods S.A.E.",
        "tax_id": "123456789",
        "cr_number": "12345",
        "cr_office": "Cairo",
        "category": "raw_materials",
        "city": "Cairo",
        "governorate": "Cairo",
        "contact_name": "Sara",
        "contact_mobile": "01001234567",
        "contact_email": "sara@example.com",
        "bank_name": "Delta Commercial Bank",
        "iban": None,
    }
    assert check_r1_required_fields(partial) == ["MISSING_FIELD:iban"]

    # 2. R2: Valid tax ID with dashes and spaces
    assert check_r2_tax_id("318-402-557") == []
    assert normalize_tax_id("318 402 557") == "318402557"

    # 3. R2: Valid tax ID with Arabic-Indic digits
    assert check_r2_tax_id("٣١٨-٤٠٢-٥٥٧") == []
    assert normalize_tax_id("٣١٨-٤٠٢-٥٥٧") == "318402557"

    # 4. R2: Invalid tax ID (8 digits, like REG-003)
    assert check_r2_tax_id("417 362 08") == ["TAX_ID_INVALID"]

    # 5. R3: Valid CR number and office (4-6 digits + section 3.2 office)
    assert check_r3_cr("48213", "10th of Ramadan") == []
    assert check_r3_cr("٤٨٢١", "Cairo") == []

    # 6. R3: Invalid CR number (too short) and invalid CR office
    assert check_r3_cr("123", "Cairo") == ["CR_INVALID"]
    assert check_r3_cr("48213", "Luxor") == ["CR_INVALID"]

    # 7. R4: Section 3.1 valid IBAN example
    valid_iban = "EG81 0011 5306 2601 8159 0830 1661 3"
    assert check_r4_iban(valid_iban) == []
    assert normalize_iban(valid_iban) == "EG810011530626018159083016613"

    # 8. R4: Section 3.1 invalid IBAN example (wrong check digits)
    invalid_iban = "EG90 0011 5306 2601 8159 0830 1661 3"
    assert check_r4_iban(invalid_iban) == ["IBAN_INVALID"]

    # 9. R4: Invalid IBAN length / non-Egyptian prefix
    assert check_r4_iban("DE810011530626018159083016613") == ["IBAN_INVALID"]
    assert check_r4_iban("EG81001153062601") == ["IBAN_INVALID"]

    # 10. R5: Bank code matches bank name (0011 = Delta Commercial Bank)
    assert check_r5_bank_name(valid_iban, "Delta Commercial Bank") == []

    # 11. R5: Bank code mismatch when IBAN is valid (0011 vs Cairo Trade Bank)
    assert check_r5_bank_name(valid_iban, "Cairo Trade Bank") == ["BANK_NAME_MISMATCH"]

    # 12. R5: Skipped when R4 fails (must NOT fire BANK_NAME_MISMATCH on invalid IBAN)
    assert check_r5_bank_name(invalid_iban, "Cairo Trade Bank") == []

    # 13. R6a: Valid Egyptian mobiles (local, +20, 0020, Arabic-Indic)
    assert check_r6a_mobile("0100 482 3391") == []
    assert check_r6a_mobile("+20 100 482 3391") == []
    assert check_r6a_mobile("0020-111-209-3475") == []
    assert check_r6a_mobile("٠١٥٥-١٢٣-٤٥٦٧") == []
    assert normalize_mobile("0100 482 3391") == "+201004823391"
    assert normalize_mobile("0020 122 914 6052") == "+201229146052"

    # 14. R6a: Landline and invalid mobile rejected
    assert check_r6a_mobile("02 2735 1234") == ["MOBILE_INVALID"]
    assert check_r6a_mobile("01312345678") == ["MOBILE_INVALID"]

    # 15. R6b & R6c: Email format and free webmail domain warning
    assert check_r6b_email("m.fathy@elnour-ingredients.com") == []
    assert check_r6c_free_email("m.fathy@elnour-ingredients.com") == []
    assert check_r6b_email("bad-email-without-at.com") == ["EMAIL_INVALID"]
    assert check_r6b_email("sara@gmail.com") == []
    assert check_r6c_free_email("sara@gmail.com") == ["FREE_EMAIL_DOMAIN"]

    # 16. R7: Category scope check
    assert check_r7_category("raw_materials") == []
    assert check_r7_category("packaging") == []
    assert check_r7_category("other") == ["OUT_OF_SCOPE_CATEGORY"]

    # 17. Combined check collects ALL reasons and warnings (never stops at first)
    combo = {
        "legal_name": "Example Co.",
        "tax_id": "12345678",
        "cr_number": "12345",
        "cr_office": "Cairo",
        "category": "other",
        "city": "Cairo",
        "governorate": "Cairo",
        "contact_name": "Sara",
        "contact_mobile": "+201001234567",
        "contact_email": "sara@gmail.com",
        "bank_name": "Cairo Trade Bank",
        "iban": None,
    }
    reasons, warnings = validate_supplier_r1_to_r7(combo)
    assert reasons == [
        "MISSING_FIELD:iban",
        "TAX_ID_INVALID",
        "OUT_OF_SCOPE_CATEGORY",
    ]
    assert warnings == ["FREE_EMAIL_DOMAIN"]

    # 18. Normalization strips CR labels, office suffixes, and Governorate suffix in code
    assert normalize_cr_number("CR 30914") == "30914"
    assert normalize_cr_number("No. 48213") == "48213"
    assert normalize_cr_number("#48213") == "48213"
    assert normalize_cr_number("CR 45A12") == "45A12"
    assert check_r3_cr("CR 45A12", "Cairo") == ["CR_INVALID"]
    assert normalize_cr_office("Zagazig Registry Office") == "Zagazig"
    assert normalize_cr_office("10th of Ramadan Office") == "10th of Ramadan"
    assert check_r3_cr("CR 30914", "Zagazig Registry Office") == []
    assert normalize_governorate("Assiut Governorate") == "Assiut"
    assert normalize_governorate("Kafr El Sheikh Governorate") == "Kafr El Sheikh"

    print("All 18 validator test groups passed!")


if __name__ == "__main__":
    run_tests()
