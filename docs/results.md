# Run Results Report

- **Model:** `gemini-3.5-flash-lite`
- **Prompt version:** `extract_v2` (`prompts/extract_v2.txt`)
- **Paid-tier prices (checked 2026-12-04):** \$0.30 / 1M input tokens, \$2.50 / 1M output tokens (thinking tokens included) from [Gemini API Pricing](https://ai.google.dev/gemini-api/docs/pricing)
- **Exchange rate:** 1 USD = 50.00 EGP

## 1. Results for All 20 Registrations

| Registration | File | Decision | Reasons | Warnings | Matches | Requests | Input Tokens | Output Tokens | Cost (USD) | Cost (EGP) |
|---|---|---|---|---|---|---:|---:|---:|---:|---:|
| REG-001 | `REG-001.txt` | approved | - | - | - | 2 | 3,313 | 394 | \$0.001979 | 0.0989 |
| REG-002 | `REG-002.json` | approved | - | - | - | 3 | 3,110 | 344 | \$0.001793 | 0.0896 |
| REG-003 | `REG-003.txt` | rejected | `TAX_ID_INVALID` | - | - | 4 | 3,088 | 350 | \$0.001801 | 0.0901 |
| REG-004 | `REG-004.txt` | rejected | `DUPLICATE_TAX_ID` | - | `R9a:V-10027(active)` | 2 | 3,275 | 374 | \$0.001917 | 0.0959 |
| REG-005 | `REG-005.txt` | rejected | `MISSING_FIELD:bank_name`, `MISSING_FIELD:iban` | - | - | 2 | 3,015 | 286 | \$0.001620 | 0.0810 |
| REG-006 | `REG-006.json` | rejected | `IBAN_INVALID` | - | - | 2 | 3,294 | 361 | \$0.001891 | 0.0945 |
| REG-007 | `REG-007.txt` | rejected | `INCONSISTENT_DATA:tax_id` | - | - | 2 | 3,148 | 407 | \$0.001962 | 0.0981 |
| REG-008 | `REG-008.txt` | rejected | `VENDOR_BLOCKED` | - | `R9c:V-10088(blocked)` | 3 | 3,264 | 352 | \$0.001859 | 0.0930 |
| REG-009 | `REG-009.txt` | approved | - | `FREE_EMAIL_DOMAIN` | - | 2 | 3,048 | 341 | \$0.001767 | 0.0883 |
| REG-010 | `REG-010.json` | rejected | `OUT_OF_SCOPE_CATEGORY` | - | - | 2 | 3,070 | 341 | \$0.001773 | 0.0887 |
| REG-011 | `REG-011.txt` | approved | - | - | - | 2 | 3,247 | 365 | \$0.001887 | 0.0943 |
| REG-012 | `REG-012.txt` | rejected | `DUPLICATE_IBAN` | - | `R9d:V-10142(active)` | 2 | 3,224 | 359 | \$0.001865 | 0.0932 |
| REG-013 | `REG-013.json` | approved | - | `POSSIBLE_DUPLICATE_NAME` | `R9e:V-10203(active)` | 2 | 3,428 | 354 | \$0.001913 | 0.0957 |
| REG-014 | `REG-014.json` | rejected | `DUPLICATE_IN_BATCH` | - | `R10:REG-001` | 2 | 3,073 | 338 | \$0.001767 | 0.0883 |
| REG-015 | `REG-015.txt` | approved | - | - | - | 2 | 3,570 | 371 | \$0.001998 | 0.0999 |
| REG-016 | `REG-016.txt` | rejected | `REACTIVATE_EXISTING` | - | `R9b:V-10251(inactive)` | 2 | 3,166 | 347 | \$0.001817 | 0.0909 |
| REG-017 | `REG-017.json` | rejected | `BANK_NAME_MISMATCH` | - | - | 2 | 3,276 | 343 | \$0.001840 | 0.0920 |
| REG-018 | `REG-018.txt` | rejected | `MISSING_FIELD:contact_email`, `CR_INVALID`, `MOBILE_INVALID` | - | - | 2 | 3,120 | 344 | \$0.001796 | 0.0898 |
| REG-019 | `REG-019.txt` | approved | - | - | - | 4 | 3,996 | 397 | \$0.002191 | 0.1096 |
| REG-020 | `REG-020.txt` | rejected | `TAX_ID_INVALID` | `SUSPICIOUS_INSTRUCTION` | - | 2 | 3,176 | 412 | \$0.001983 | 0.0991 |

## 2. Run Totals and Monthly Estimate

### Totals for the 20-registration run
- **Processed:** 20 (7 approved, 13 rejected, 0 errors)
- **Total API requests (matches `logs/llm_calls.jsonl`):** 46 total HTTP attempts (40 ok + 6 temporary `503` errors that retried and succeeded with exponential backoff, staying under the 60-request limit).
- **Post-run hardening update:** In the saved run above, `REG-003` and `REG-019` reached 4 attempts because of temporary `503` retries. After this run, `src/llm_client.py` was updated to keep the `lookup_vendor` result in the same multi-turn conversation (`function_response`) and enforce a strict `max_requests_per_registration: 3` cap (verified offline in `tests/test_retries.py`).
- **Cached rerun check:** 0 new API calls when running again against `out/cache/`
- **Input tokens:** 64,901
- **Output tokens (including thinking tokens):** 7,180
- **Total tokens:** 72,081
- **Estimated cost at paid-tier prices:**
  - Input: `64,901 * 0.30 / 1,000,000 = $0.01947030`
  - Output: `7,180 * 2.50 / 1,000,000 = $0.01795000`
  - **Total USD:** **\$0.037420**
  - **Total EGP (at 50.00 EGP/USD):** **1.8710 EGP**

### Monthly cost estimate (40 registrations/month)
- Average per registration: 3,245 input tokens, 359 output tokens, \$0.001871 USD (0.0936 EGP).
- For 40 registrations a month (2x the 20-registration run):
  - ~80 successful calls and ~144,162 total tokens
  - **Monthly cost:** **\$0.074840 USD/month** (**3.7420 EGP/month**)

## 3. Three Things `extract_v1` Got Wrong (and What I Changed in `extract_v2`)

I tested `prompts/extract_v1.txt` on the 3 worked examples (`REG-001`, `REG-003`, `REG-008`) and a subset of the trickier files before running the full batch. Here are 3 real mistakes `extract_v1` made and how `prompts/extract_v2.txt` fixed them:

1. **`REG-002.json` got falsely rejected with `CR_INVALID`**
   - **What went wrong:** The old portal form had `"cr": "CR 30914 / Zagazig"`. `extract_v1` copied the `"CR "` label into `cr_number` (`"CR 30914"`), so `validators.py` normalized it to `"CR30914"` and failed R3 even though the registration was valid.
   - **What I changed:** Initially I added a hint in `extract_v2.txt`, and in a follow-up cleanup I moved label stripping (`"CR"`, `"No."`, `"#"`) completely into Python normalization code (`src/validators.py` and `src/decide.py`) so the prompt strictly keeps Rule 1 (copy verbatim) while keeping typos inside the number itself (like `"45A12"` in `REG-018`) intact.
   - **Outcome:** `REG-002` passed as `approved`, and `REG-018` still correctly failed with `CR_INVALID`.

2. **`REG-012.txt` got a false `SUSPICIOUS_INSTRUCTION` warning**
   - **What went wrong:** `extract_v1` flagged the normal sentence `"Please register us so we can send you our price list."` inside `suspicious_instructions`.
   - **What I changed:** In `extract_v2.txt`, I clarified that `suspicious_instructions` is only for prompt-injection attempts trying to tell the automated system or AI to approve, skip rules, or skip vendor master checks, and not for normal polite requests like "please register us".
   - **Outcome:** `REG-012` no longer gets the false warning, while `REG-020`'s real prompt injection is still caught.

3. **`REG-019.txt` invented a `trade_name` and `REG-005.txt`/`REG-019.txt` kept the word `"Governorate"`**
   - **What went wrong:** `REG-019.txt` never gave a separate trade name, but `extract_v1` filled `"trade_name": "Nahr El Kheir Semolina Mills"` just by dropping `S.A.E.` from the legal name. On both `REG-005.txt` and `REG-019.txt`, it also returned `"Assiut Governorate"` and `"Kafr El Sheikh Governorate"` instead of clean governorate names.
   - **What I changed:** In `extract_v2.txt`, I added a rule to return `null` for `trade_name` unless a separate trade/brand name is actually stated. For `governorate` and `cr_office`, I later moved stripping trailing words like `"Governorate"` and `"office"` into Python normalization code (`src/validators.py` and `src/decide.py`) so the prompt strictly follows Rule 1 (copy verbatim).
   - **Outcome:** `REG-019` returned `"trade_name": null` and `"governorate": "Kafr El Sheikh"`, and `REG-005` returned `"governorate": "Assiut"`.
