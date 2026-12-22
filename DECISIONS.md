# Decisions

## Phase 2A

### Phone PII detection (plain 10-digit numbers)
- **Decision:** Plain 10-digit local numbers (no separators/country code/parens) are treated as phone PII only when the column name suggests a phone field (`phone`, `tel`, `mobile`, `contact`) and >= 60% of sampled non-null values match `^\d{10}$`.
- **Why:** Generic 10-digit values also appear as order IDs, quantities, ZIP/postal-like codes, and other identifiers. The strict regex requires separators/parens/country code for non-name-hinted columns, preventing false positives while still detecting formatted numbers like `+91 98765 43210`, `(022) 2345-6789`, `98765-43210`, `+1 (415) 555-0132`.
- **Tradeoff:** A phone column named ambiguously (e.g. `value`) with only plain 10-digit numbers may be missed; this is preferred over leaking/misflagging unrelated numeric IDs.

### Identifier detection threshold
- **Decision:** Restored identifier uniqueness threshold to 95% (`_IDENTIFIER_MIN_UNIQUE_PCT = 0.95`).
- **Why:** The 90% threshold was not justified by evidence in-repo. 95% is conservative and reduces false positives where a mostly-unique non-key column (e.g. near-unique codes with some repeats) would be mislabeled as an identifier. Boundary tests were added at 89/90/94/96% uniqueness.
