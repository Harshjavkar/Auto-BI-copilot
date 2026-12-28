# API contract: Phase 4 (charts)

Adds to `phase3.md`; endpoints and events are unchanged.

`chart_spec` is `{"type": "bar"|"line"|"scatter"|"histogram"|"pie"|"table", "x"?, "y"?, "series"?}` or null.
`histogram` has `x` only. The model suggests a chart; the backend decides (G33):

1. Every named column must exist exactly once in the result, else the spec is null.
2. A chart on a masked column, on an empty result, or without a numeric `y` (numeric `x` for
   `histogram`) is dropped: null, and the UI shows the table.
3. `line` needs a date, date-like text or numeric `x` and at least 2 rows, else it becomes `bar`.
4. `scatter` needs a numeric `x`, else it becomes `bar`.
5. `pie` needs at least 2 rows, at most 8, distinct `x`, no negative and some positive `y`, else `bar`.
6. `series` must be a non-masked column with at most 8 values, not `x` or `y`, and only on bar, line
   and scatter, else it is dropped.

The UI always shows the result table next to the chart, and escapes every name and value before
Plotly sees it (Plotly renders some HTML tags in labels) (G34).

The question box and an on-screen notice state that questions and column names go to the
configured model provider. New sessions default to `schema_only` (G35).
