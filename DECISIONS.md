# Decisions

## Phase 2A

### Phone PII detection (plain 10-digit numbers)
- **Decision:** Plain 10-digit local numbers (no separators/country code/parens) are treated as phone PII only when the column name suggests a phone field (`phone`, `tel`, `mobile`, `contact`) and >= 60% of sampled non-null values match `^\d{10}$`.
- **Why:** Generic 10-digit values also appear as order IDs, quantities, ZIP/postal-like codes, and other identifiers. The strict regex requires separators/parens/country code for non-name-hinted columns, preventing false positives while still detecting formatted numbers like `+91 98765 43210`, `(022) 2345-6789`, `98765-43210`, `+1 (415) 555-0132`.
- **Tradeoff:** A phone column named ambiguously (e.g. `value`) with only plain 10-digit numbers may be missed; this is preferred over leaking/misflagging unrelated numeric IDs.
