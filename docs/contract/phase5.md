# API contract: Phase 5 (auto-insights)

| Method | Path | Body | Success | Errors |
|---|---|---|---|---|
| GET | `/api/datasets/{id}/insights` | none | 200 `InsightReport`, template text, no model call | 422, 404 |
| POST | `/api/datasets/{id}/insights/explain` | none | 200 `InsightReport`, model text where it passed the checks | 422, 404, 429 `rate_limited` |

`explain` never fails because of the model: insights keep their template text and `notice` says why.

```json
{"dataset_id": "uuid", "generated_at": "2026-12-28T10:00:00Z", "model": null, "notice": null,
 "limits": ["Only the first 30 columns were checked."],
 "insights": [{
   "id": "a1b2c3d4e5f6", "kind": "trend", "table": "orders", "columns": ["order_date", "amount"],
   "title": "amount goes up over order_date",
   "text": "The average amount per month went from 100 (2025-01) to 160 (2025-12).",
   "text_source": "template",
   "stats": {"first": 100.0, "last": 160.0, "change_pct": 60.0, "periods": 12, "rows": 480},
   "direction": "up",
   "data": {"columns": [{"name": "month", "type": "VARCHAR"}, {"name": "average amount", "type": "DOUBLE"}], "rows": [["2025-01", 100.0]]},
   "chart_spec": {"type": "line", "x": "month", "y": "average amount"},
   "caveats": ["..."]}]}
```

`kind`: `trend`, `outliers`, `correlation`, `top_contributor`, `missing`. `text_source`: `template` or `model`.
`id` depends only on kind, table and columns, so it is stable for a dataset.

## Methods (fixed code, no model)
- Columns come from the profile. Skipped: any PII hint, columns the profile did not cover, identifiers,
  constants, empty columns. At most `INSIGHTS_MAX_COLUMNS` (30) columns per table, 10 tables.
- At most `INSIGHTS_MAX_ROWS` (100000) rows per table. Larger tables use evenly spaced rows and say so.
- One time limit for the whole dataset, `INSIGHTS_TIMEOUT_SECONDS` (30). Tables not reached are listed in `limits`.
- **trend**: mean of a number per day, week, month, quarter or year (at least 6 periods). Reported when the
  Mann-Kendall test gives p < 0.01, a straight line explains at least half the variance (R² ≥ 0.5) and the
  fitted change is at least 10% of the mean.
- **outliers**: at least 20 values. A value counts when it is outside 1.5 IQR **and** its robust z-score
  (distance from the median over IQR/1.349) passes a limit that grows with the sample (two-sided normal,
  p = 0.01 / n). Positive columns with skewness above 1 are judged on a log scale. Not reported when more
  than 5% of values qualify (that is a mixed column, not outliers).
- **correlation**: Pearson, at least 20 complete pairs, |r| ≥ 0.5, p < 0.01 after Bonferroni correction.
- **top_contributor**: 2 to 50 categories, a non-negative number, sum per category. Reported when the
  largest share is at least 1.5 times an equal share and at least 25%.
- **missing**: a column with at least 5% missing values; also columns that are missing in the same rows
  (at least 80% overlap).

## What the model receives (only on `explain`)
Kind, column names and `stats` (aggregates), inside delimiters. Never category values, cells or rows.
Text is rejected when it has a number that is not in `stats`, a number word, the opposite
direction, or more than 400 characters.
