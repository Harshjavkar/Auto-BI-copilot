# API contract: simple cleaning (CSV only)

| Method | Path | Body | Success |
|---|---|---|---|
| POST | `/api/datasets/{id}/cleaning/preview` | `{"fixes": [...]}` (may be empty) | 200 `CleaningPreview`, nothing is stored |
| POST | `/api/datasets/{id}/cleaning` | `{"fixes": [...]}` (at least one) | 201 `DatasetUploadResponse`: a NEW dataset named `<name> (cleaned).csv` |

Errors: 422 `validation_error`, 404 `not_found`, 422 `cannot_clean` (SQLite, or a CSV that cannot be read
row by row the way the app reads it), 422 `nothing_to_clean`, plus the upload errors.

`CleaningPreview`: `{"rows": 500, "rows_after": 495, "fixes": [{"fix": "trim", "count": 24, "columns": [{"name": "notes", "count": 24}]}]}`.
It always lists all four fixes. `count` is the number of cells changed, or rows removed for `duplicates`. A chosen
fix is counted as it will be applied; one that is not chosen, as if it were added to the chosen ones.

Fixes run in this order:

1. `trim`: spaces at the start and end of a cell. A cell with only spaces becomes empty.
2. `case`: in a text column with at most 100 different values, spellings that differ only in letter case become the
   most frequent one (on a tie, the first in the file).
3. `numbers`: a column becomes numeric when every filled cell is a number after removing one currency sign
   (`$ € £ ₹`, the same in the whole column) and thousands commas (`1,234,567` or `12,34,567`). A column with
   a leading zero (`0042`) or a comma that cannot be a thousands comma (`1,5`) is left alone.
4. `duplicates`: rows equal to an earlier row in every column, after the other fixes.

- The uploaded file never changes (G14, G45). All other cells keep their exact text.
- The response holds column names and counts, never cell values (G46).
