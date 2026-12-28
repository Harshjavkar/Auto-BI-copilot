# Paper claims, features and tests

DONE means the feature works and the named tests pass. Numbers are in [EVALUATION.md](EVALUATION.md).
Backend tests are in `backend/tests`, browser tests in `frontend/e2e`.

| Claim | Feature | Tests | Status |
|---|---|---|---|
| CSV upload | Upload with size, type and content checks | `test_datasets.py`, `verification/test_api.py` | DONE |
| SQLite upload | Same, opened read-only, several tables | `test_datasets.py`, `workspace.spec.ts` "switches between the tables" | DONE |
| Missing-value check | Empty and blank cells, counted per column | `test_profiling.py`, evaluation (recall by form) | DONE for empty and blank cells. NOT DONE for texts such as "N/A": recall is 0% |
| Duplicate check | Exact duplicate rows and repeated identifiers | `test_profiling.py`, evaluation | DONE for exact copies. Near copies are not detected |
| Schema check | Column types, numbers and dates stored as text, mixed types | `test_profiling.py`, `test_phase2_contract.py` | DONE |
| Data cleaning | Trim spaces, unify letter case, number-like text to numbers, remove exact duplicates; counts first, saved as a new dataset | `test_cleaning.py`, `cleaning.test.tsx`, `workspace.spec.ts` "cleans a copy" | DONE for these four fixes, CSV only. Nothing fills in missing values |
| Natural language to SQL | Ask tab: model writes SQL, guard checks it, read-only run, follow-up questions | `test_chat_engine.py`, `test_chat_api.py`, `test_sql_guard.py`, `verification/phase3`, `ask.spec.ts` with a fake model; `pytest -m live`, evaluation and 7 questions in the interface with the real one | DONE. Baseline 30 of 30 right (95% interval 88.6 to 100), on generated data |
| Natural language to Python | None. The app writes SQL only | None | NOT DONE, out of scope |
| Trends | Mann-Kendall test and straight-line fit per period | `test_insights.py`, evaluation | DONE. Weak trends are often missed |
| Patterns | Correlations, largest shares, columns missing together | `test_insights.py`, evaluation | DONE |
| Statistics | Minimum, maximum, mean, median, quartiles per numeric column | `test_profiling.py` | DONE in the profile API; the interface shows types, missing and distinct counts only |
| Outliers | IQR and robust z-score together | `test_insights.py`, evaluation | DONE |
| Interactive charts | Bar, line, scatter, histogram, pie with hover values | `test_chart_rules.py`, `chart.test.tsx`, `ask.spec.ts` | DONE |
| Explanations | Text under each answer, withheld if it has a number that is not in the result; fixed text for insights | `test_chat_engine.py`, `test_insights.py` `test_g39_*` | DONE. The model may leave the text out (1 of 7 live answers). Whether the text is good was NOT measured |
| Exportable reports | PDF and Markdown of pinned items | `test_reports.py`, `report.spec.ts` | DONE |
| Evaluation: detection, insights, attacks | `evaluation/run.py` | `evaluation/test_evaluation.py` | DONE, on generated data |
| Evaluation: SQL accuracy, latency, retry rate, comparison of setups | 30 questions with checked gold SQL, four setups | `evaluation/test_evaluation.py`, run `20261228-150441` | DONE. Too few and too easy questions to show accuracy differences between setups; no answer needed a retry |

The model is Nemotron 3.5 Super 120B (`nvidia/nemotron-3.5-super-vl-120b-a12b`). The paper must name it, not Nemotron 3 Ultra.

What the paper can not claim: that one setup is more accurate than another, that the retries help, or any result on
real-world data. Thinking off was faster (median 2.5 s against 7.0 s).
