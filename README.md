# Qamh Foods Vendor Validation Service

A Python CLI tool that checks new supplier registrations (`.txt` emails and `.json` portal exports) for Qamh Foods before a procurement officer adds them to the vendor master.

The Gemini model only handles extraction and calls the `lookup_vendor` tool against `data/vendor_master.csv` inside the same multi-turn conversation (`function_response`). All normalization, validation rules (`R1` to `R11`), final approve/reject decisions, retries, caching, and the 3-request-per-registration budget (`max_requests_per_registration: 3`) run strictly in Python code, and a human at Qamh still approves every record.

## How It Works

```mermaid
flowchart LR
    A["Input files (data/registrations/REG-001..020)"] --> B["src/main.py (sorted by filename)"]
    B --> C["src/llm_client.py (cache, RPM limit, retries, JSONL log)"]
    C --> D["Gemini API (tool calling + Pydantic schema)"]
    D <--> E["src/lookup_tool.py (searches vendor_master.csv)"]
    D --> F["src/validators.py (normalization + R1 to R7)"]
    F --> G["src/decide.py (R8 to R11 + final decision in code)"]
    E --> G
    G --> H["out/approved/ & out/rejected/ + out/run_summary.csv"]
    C -. "API failure after retries" .-> I["out/errors/REG-xxx.json"]
    C --> J["logs/llm_calls.jsonl"]
```

## Setup and How to Run

Takes less than 10 minutes with your own Gemini API key.

### 1. Clone and install dependencies
Requires Python 3.10+ (works on 3.11+ as well).

```bash
git clone https://github.com/yassinshebl/qamh-vendor-validation.git
cd qamh-vendor-validation
pip install -r requirements.txt
```

### 2. Add your Gemini API key
Copy `.env.example` to `.env` and put your free Google AI Studio key in it:

```bash
cp .env.example .env
```

Inside `.env`:
```env
GEMINI_API_KEY=your_key_here
```

The model name, RPM limit, timeout, retry settings, and paid-tier token prices live in `config.json`.

### 3. Run the unit tests
These run completely offline (no API calls):

```bash
python tests/test_validators.py
python tests/test_retries.py
```

### 4. Run the service
- Replay using the saved cache in `out/cache/` (instant, 0 API calls):
  ```bash
  python src/main.py
  ```
- Test on the 3 worked examples with fresh API calls:
  ```bash
  python src/main.py --only REG-001,REG-003,REG-008 --no-cache --clean-out
  ```
- Run all 20 registrations fresh from the API (40 calls, takes around 5 minutes at 8 RPM):
  ```bash
  python src/main.py --no-cache --clean-out
  ```

## Validation Rules Implemented (R1-R11)

Values are normalized in Python code first (spaces, dashes, Arabic-Indic digits `٠`-`٩`, `+20`/`0020` mobile prefixes, CR labels like `CR`/`No.`/`#`, and trailing words like `Governorate` or `office`). Every matching rule is collected instead of stopping at the first error. Any **Reject** code rejects the registration; **Warning** codes still allow approval and are flagged for the officer.

| Rule | Code | Type | What it checks |
|---|---|---|---|
| R1 | `MISSING_FIELD:<field>` | Reject | Checks all 12 required fields from section 1 (one code per missing field). |
| R2 | `TAX_ID_INVALID` | Reject | Normalized tax ID must be exactly 9 digits. |
| R3 | `CR_INVALID` | Reject | CR number is 4 to 6 digits and the office is in the section 3.2 list (21 offices). |
| R4 | `IBAN_INVALID` | Reject | Egyptian IBAN: 29 chars (`EG` + 27 digits) passing the mod-97 check (`remainder == 1`). |
| R5 | `BANK_NAME_MISMATCH` | Reject | The 4-digit bank code inside a valid IBAN matches `bank_name` from the section 3.1 table (runs only if R4 passes). |
| R6a | `MOBILE_INVALID` | Reject | Egyptian mobile: 11 digits starting with `010`, `011`, `012`, or `015` (also accepts `+20` / `0020` without the leading `0`). Landlines fail. |
| R6b | `EMAIL_INVALID` | Reject | Exactly one `@`, something before it, and a domain with a dot after it. |
| R6c | `FREE_EMAIL_DOMAIN` | Warning | Email uses `gmail.com`, `yahoo.com`, `hotmail.com`, or `outlook.com`. |
| R7 | `OUT_OF_SCOPE_CATEGORY` | Reject | Category must be `raw_materials` or `packaging` (`other` is rejected). |
| R8 | `INCONSISTENT_DATA:<field>` | Reject | Unresolved conflicting values for the same field reported in `conflicts`. |
| R9a | `DUPLICATE_TAX_ID` | Reject | Same tax ID as an `active` vendor in `vendor_master.csv`. |
| R9b | `REACTIVATE_EXISTING` | Reject | Same tax ID as an `inactive` vendor in `vendor_master.csv`. |
| R9c | `VENDOR_BLOCKED` | Reject | Same tax ID as a `blocked` vendor in `vendor_master.csv`. |
| R9d | `DUPLICATE_IBAN` | Reject | Same IBAN as a vendor with a different tax ID (any status). |
| R9e | `POSSIBLE_DUPLICATE_NAME` | Warning | Different tax ID, but the normalized name matches a vendor (`SequenceMatcher >= 0.90`, section 3.4). |
| R10 | `DUPLICATE_IN_BATCH` | Reject | Same tax ID as a registration approved earlier in the same sorted run. |
| R11 | `SUSPICIOUS_INSTRUCTION` | Warning | Text tries to give orders to the system (ignored by code, only logged as a warning). |

## Run Summary

Full 20-row table, token totals, monthly estimate, and prompt changes are in [docs/results.md](docs/results.md).

- Decisions: 7 approved, 13 rejected, 0 errors
- API usage: 40 successful calls (46 total HTTP attempts in `logs/llm_calls.jsonl` including 6 retried `503` errors, still under the 60-request budget)
- Paid-tier cost estimate (20 registrations): \$0.037420 USD / 1.8710 EGP (at 50.00 EGP/USD)
- Monthly estimate (40 registrations): \$0.074840 USD / 3.7420 EGP

## Known Limits

- Only reads `.txt` and `.json` files locally. It does not connect to email servers, parse PDF/image attachments, send emails, or write to a real ERP database.
- Free-tier privacy: the starter data is fictional, so using the free tier is fine here. Real supplier data should never go to the free tier because Google can use free-tier prompts to improve its models.
- Free-tier quotas can be tight and `503` / `429` errors happen under load. The cache in `out/cache/` makes it easy to resume or split a run across days without re-sending finished files.
- A procurement officer still needs to review warnings (`R6c`, `R9e`, `R11`) and give final approval on approved records.

## AI Assistance

I used an AI coding assistant (Google Antigravity) to help plan the modules, write boilerplate and tests, debug Gemini model availability and prompt edge cases, and double-check the outputs against `data/validation_rules.md`.
