# Decisions

## Phase 2A

### Phone PII detection (plain 10-digit numbers)
- **Decision:** Plain 10-digit local numbers (no separators/country code/parens) are treated as phone PII only when the column name suggests a phone field (`phone`, `tel`, `mobile`, `contact`) and >= 60% of sampled non-null values match `^\d{10}$`.
- **Why:** Generic 10-digit values also appear as order IDs, quantities, ZIP/postal-like codes, and other identifiers. The strict regex requires separators/parens/country code for non-name-hinted columns, preventing false positives while still detecting formatted numbers like `+91 98765 43210`, `(022) 2345-6789`, `98765-43210`, `+1 (415) 555-0132`.
- **Tradeoff:** A phone column named ambiguously (e.g. `value`) with only plain 10-digit numbers may be missed; this is preferred over leaking/misflagging unrelated numeric IDs.

### Identifier detection threshold
- **Decision:** Restored identifier uniqueness threshold to 95% (`_IDENTIFIER_MIN_UNIQUE_PCT = 0.95`).
- **Why:** The 90% threshold was not justified by evidence in-repo. 95% is conservative and reduces false positives where a mostly-unique non-key column (e.g. near-unique codes with some repeats) would be mislabeled as an identifier. Boundary tests were added at 89/90/94/96% uniqueness.

### Preview masking fails closed
- **Decision:** Preview computes the profile first when there is no fresh one. Columns it did not cover (column cap, timeout) are masked as `[pii:unchecked]`.
- **Why:** Preview used to mask only if a profile was already cached, so the first preview returned raw emails.
- **Tradeoff:** The first preview of a dataset pays for the profile. Refresh the profile to recover from a timeout.

### Emails and card numbers are scrubbed from every emitted value
- **Decision:** Besides column-level masking, any email or 16-digit card number inside a cell is replaced. Min/max stats are dropped for PII columns.
- **Known gap:** Phone numbers, national IDs and names are only masked when most of the column looks like them, so a stray one in a notes column is shown.

### CSV types are inferred from the whole file
- **Decision:** `sample_size=-1`, through one shared reader (`read_csv_sql`).
- **Why:** With DuckDB's default sample, a text value far down a numeric column passed upload and then crashed profile and preview.

## Phase 3

### Empty model output is a bad answer, not an outage
- **Decision:** Empty text counts as one validation attempt. Only a response without choices, HTTP errors and timeouts fail over and start a cooldown.
- **Why:** The contract (G24) says any invalid output is a validation attempt. Treating it as an outage cooled down a healthy provider and turned later questions into `model_unavailable`.

### `truncated` means the app's cap cut the result
- **Decision:** `LIMIT 5` on a larger table is not truncated; hitting `CHAT_MAX_ROWS` is.
- **Why:** The UI warns about truncated results. "Top 5" is what the user asked for.

### Thinking off is sent explicitly
- **Decision:** The primary model always receives `enable_thinking` true or false.
- **Why:** NVIDIA's guide says reasoning is on by default for these models, so leaving the switch out would make "thinking off" do nothing. Fallbacks get it only with `supports_thinking`.

### Deleting a dataset deletes its chat
- **Decision:** Sessions and stored questions go with the dataset.

### Product, place and category columns are not person names
- **Decision:** The person-name check is skipped when the last word of the header (before an optional "name") is product, item, category, subcategory, brand, city, state, country, region, segment or department. All other checks still run on them. Every other header keeps the check.
- **Why:** The check matches any two alphabetic words, so "Desk Lamp" and "New York" were masked everywhere. The evaluation's gold SQL showed it: two correct answers came back masked. Fixed before any model was measured.
- **Tradeoff:** Person names stored under such a header (a `region` column that holds sales people) are no longer masked.

### Large CSVs keep a typed copy next to the source
- **Decision:** After the first full read of a CSV of 1 MB or more, the typed table is kept as Parquet in the dataset's folder. Profile, preview, insights and queries read it. Its name holds the source's size and time, so a copy is never stale; it is only used when names and types survive unchanged; deleting the dataset deletes it.
- **Why:** Types are inferred from the whole file, on every query. With 850,000 rows (50 MB) a simple query took 9.6 s of the 10 s limit; it now takes 1.5 s. Inferring from a sample would be faster but can read 03/04/2024 the wrong way round.
- **Tradeoff:** A second copy of the user's data on the same disk, in the same folder.

### Model evaluation uses one provider and no fallback
- **Decision:** `evaluation/run.py` clears `LLM_FALLBACKS`. Provider outages are asked again, up to twice, and are never counted as wrong answers.
- **Why:** Otherwise a fallback's answer would be counted for the main model.

### Report snapshots are made by running the stored SQL again
- **Decision:** The browser sends only an id. The server runs the stored query through the guard, the executor and masking, and keeps the masked rows.
- **Why:** Chat history holds no rows, and rows sent by a browser could be anything. The source never changes, so the result is the same.

### Outliers need both IQR and a robust z-score
- **Decision:** A value counts when it is outside 1.5 IQR and past a z limit that grows with the sample; skewed positive columns are judged on a log scale.
- **Why:** The usual 1.5 IQR or 3 sigma rule flags normal values in any large column (precision 0.16 on planted data).

### Cleaning is strict about numbers
- **Decision:** A column is converted only when every filled cell is clearly a number. `0042`, `1,5` and mixed currencies are left alone.
- **Why:** Codes and European decimals would silently turn into wrong values.

### The model is Nemotron 3.5 Super 120B, not Nemotron 3 Ultra
- **Decision (user, 2026-12-28):** `nvidia/nemotron-3.5-super-vl-120b-a12b` is the default model and the one that is evaluated.
- **Why:** The provider answers 404 "not found for account" for Ultra with the user's key. Super was the largest Nemotron that answered. Papers and docs must name Super.
