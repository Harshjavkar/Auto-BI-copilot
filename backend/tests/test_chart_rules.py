"""G33: backend chart rules override the model (docs/contract/phase4.md)."""

import pytest
from app.services.chart_rules import apply_chart_rules
from app.services.chat_checks import validate_chart_spec
from app.services.sql_types import QueryResult, ResultColumn


def rule(spec, columns, rows, masked=()):
    result = QueryResult(
        columns=[ResultColumn(c, "X") for c in columns],
        rows=rows,
        row_count=len(rows),
        truncated=False,
        elapsed_ms=1,
        masked_columns=list(masked),
    )
    return apply_chart_rules(validate_chart_spec(spec, columns), result)


def spec(kind, **extra):
    return {"type": kind, "x": "a", "y": "b", **extra}


def test_good_specs_are_kept():
    dates = [["2025-01-01", 1], ["2025-02-01", 2.5], ["2025-03-01", None]]
    assert rule(spec("line"), ["a", "b"], dates) == spec("line")
    assert rule(spec("bar"), ["a", "b"], [["x", 1]]) == spec("bar")
    assert rule(spec("scatter"), ["a", "b"], [[1, 2], [2, 3]]) == spec("scatter")
    assert rule(spec("pie"), ["a", "b"], [["x", 1], ["y", 3]]) == spec("pie")
    assert rule({"type": "histogram", "x": "a"}, ["a"], [[1], [2]]) == {
        "type": "histogram",
        "x": "a",
    }
    assert rule({"type": "table"}, ["a"], [["x"]]) == {"type": "table"}


@pytest.mark.parametrize("x", ["2025", "2025-03", "2025-Q1", "2025-W07", "2025-03-04T10:00:00"])
def test_line_accepts_date_like_text(x):
    assert rule(spec("line"), ["a", "b"], [[x, 1], [x, 2]]) == spec("line")


@pytest.mark.parametrize("x", [["North", "South"], ["2025-01-01", "later"], ["99", "Jan"]])
def test_line_without_an_ordered_axis_becomes_bar(x):
    assert rule(spec("line"), ["a", "b"], [[v, 1] for v in x]) == spec("bar")


def test_one_row_line_becomes_bar():
    assert rule(spec("line"), ["a", "b"], [["2025-01-01", 1]]) == spec("bar")


@pytest.mark.parametrize("kind", ["bar", "line", "scatter", "pie"])
@pytest.mark.parametrize("y", ["text", None, True])
def test_non_numeric_y_falls_back_to_the_table(kind, y):
    assert rule(spec(kind), ["a", "b"], [[1, y], [2, y]]) is None


def test_non_numeric_histogram_and_empty_result_fall_back_to_the_table():
    assert rule({"type": "histogram", "x": "a"}, ["a"], [["x"]]) is None
    assert rule(spec("bar"), ["a", "b"], []) is None


def test_scatter_with_text_x_becomes_bar():
    assert rule(spec("scatter"), ["a", "b"], [["x", 1], ["y", 2]]) == spec("bar")


@pytest.mark.parametrize(
    "rows",
    [
        [[f"c{i}", 1] for i in range(9)],
        [["x", -1], ["y", 2]],
        [["x", 1], ["x", 2]],
        [["x", 1]],
        [["x", 0], ["y", 0]],
        [["x", 1], ["y", None]],
    ],
    ids=["many", "negative", "repeated", "one", "zero", "null"],
)
def test_unsuitable_pie_becomes_bar(rows):
    assert rule(spec("pie"), ["a", "b"], rows) == spec("bar")


def test_missing_repeated_or_masked_columns_fall_back_to_the_table():
    assert rule(spec("bar", x="nope"), ["a", "b"], [["x", 1]]) is None
    assert rule(spec("bar"), ["a", "b", "b"], [["x", 1, 2]]) is None
    assert rule(spec("bar"), ["a", "b"], [["[pii:email]", 1]], masked=["a"]) is None


def test_series_is_dropped_when_masked_or_too_many():
    cols, rows = ["a", "b", "s"], [["x", 1, "p"], ["y", 2, "q"]]
    assert rule(spec("bar", series="s"), cols, rows) == spec("bar", series="s")
    assert rule(spec("bar", series="s"), cols, rows, masked=["s"]) == spec("bar")
    many = [["x", 1, f"s{i}"] for i in range(9)]
    assert rule(spec("bar", series="s"), cols, many) == spec("bar")
