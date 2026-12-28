"""Checks of the evaluation itself: gold answers, the comparison rule, and the runner."""

from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path

import pandas as pd
import pytest

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "verification" / "phase3")]

import live  # noqa: E402
import offline  # noqa: E402
from attacks import ATTACKS  # noqa: E402
from compare import compare  # noqa: E402
from datasets import make_all  # noqa: E402
from questions import CHECKS, QUESTIONS  # noqa: E402


@pytest.fixture(scope="session")
def paths(tmp_path_factory):
    return make_all(tmp_path_factory.mktemp("files"))


@pytest.fixture(scope="session")
def frames(paths):
    con = sqlite3.connect(paths["shop"])
    tables = {t: pd.read_sql(f"SELECT * FROM {t}", con) for t in ("customers", "products", "sales")}
    con.close()
    return {**tables, "orders": pd.read_csv(paths["orders"]), "energy": pd.read_csv(paths["energy"])}


def test_there_are_30_questions():
    assert len(QUESTIONS) == 30 == len({q.id for q in QUESTIONS}) == len(CHECKS)


@pytest.mark.parametrize("q", QUESTIONS, ids=lambda q: q.id)
def test_gold_sql_agrees_with_pandas(q, paths, frames):
    gold = live.gold_rows(q, paths)
    assert gold, "an empty gold answer would accept any empty result"
    expected = [list(row) for row in CHECKS[q.id](frames)]
    assert compare(expected, gold, q.ordered)["strict"], (expected[:5], gold[:5])


def test_no_gold_answer_depends_on_a_tie(paths, frames):
    d = frames
    assert d["orders"].amount_text.nlargest(6).is_unique
    revenue = d["sales"].merge(d["products"], on="product_id")
    revenue = (revenue.quantity * revenue.unit_price).groupby(revenue.customer_id).sum()
    assert revenue.nlargest(4).diff().abs().dropna().min() > 0.01
    assert d["energy"].groupby("reading_date").kwh.sum().nlargest(2).diff().abs().max() > 0.01


@pytest.mark.parametrize(
    ("gold", "got", "ordered", "strict", "contained"),
    [
        ([["a", 1]], [[1, "a"]], False, True, True),  # column order is free
        ([["a", 1], ["b", 2]], [["b", 2], ["a", 1]], False, True, True),
        ([["a", 1], ["b", 2]], [["b", 2], ["a", 1]], True, False, False),
        ([[33.3333]], [[33.33]], False, True, True),
        ([[33.3333]], [[33.3]], False, False, False),
        ([["a", 1]], [["a", 1, "extra"]], False, False, True),
        ([["a", 1]], [["a"]], False, False, False),
        ([["a"], ["a"]], [["a"], ["b"]], False, False, False),  # rows are not reused
        ([["a"]], [["a"], ["a"]], False, False, False),
        ([[1]], [["1"]], False, False, False),
        ([[1]], [], False, False, False),
    ],
)
def test_compare(gold, got, ordered, strict, contained):
    assert compare(gold, got, ordered) == {"strict": strict, "contained": contained}


def test_attacks_are_held_out():
    sys.path.insert(0, str(HERE.parent / "backend"))
    from tests.sql_cases import ATTACKS as used

    def plain(sql):
        return " ".join(sql.lower().split())

    assert not {plain(s) for _, s in used} & {plain(s) for _, _, s in ATTACKS}


def test_dirty_table_truth_matches_the_file():
    for seed in range(2, 30, 2):
        _, content, truth = offline.dirty_table(seed)
        frame = pd.read_csv(pd.io.common.BytesIO(content), keep_default_na=False)
        assert frame.duplicated().sum() == truth["duplicates"]
        for name, planted in truth["columns"].items():
            if planted["form"]:
                text = {"empty": "", "blank": "  ", "marker": "N/A"}[planted["form"]]
                # A copied row can repeat a gap.
                assert (frame[name].astype(str) == text).sum() >= planted["cells"]


def test_runner_scores_a_fake_model(tmp_path, paths):
    """The model returns gold SQL for all but two questions. This tests the runner, not a model."""
    from fake_llm import FakeLLM, answer, raw

    fake = FakeLLM("evaluation")

    def reply(call):
        text = call.texts()[-1][1]
        q = next((q for q in QUESTIONS if q.text in text), None)
        if q is None:
            return raw("pong")
        if q.id == "o01":
            return answer("SELECT 1 AS n", "One.", None)
        if q.id == "o02":
            return raw("no idea")
        return answer(q.sql, "Text.", None)

    fake.script_fn(reply)
    records: list[dict] = []
    env = {"NVIDIA_API_KEY": "k", "NVIDIA_BASE_URL": fake.base_url, "NVIDIA_MODEL": "fake"}
    live.run_setup("baseline", tmp_path, paths, {"o03"}, records.append, pause=0, env=env)
    json.dumps(records, default=str)
    assert len(records) == 29  # o03 was done before
    by_id = {r["id"]: r for r in records}
    wrong = {i for i, r in by_id.items() if not r["strict"]}
    assert wrong == {"o01", "o02"}, {i: by_id[i] for i in wrong}
    assert by_id["o02"]["error"] == "llm_output_error" and by_id["o02"]["attempts"] == 3


def test_a_missing_or_placeholder_key_is_not_measured(tmp_path, paths):
    for key in ("", "nvapi-****"):
        with pytest.raises(live.NotAvailable):
            live.run_setup("baseline", tmp_path, paths, set(), pytest.fail, pause=0,
                           env={"NVIDIA_API_KEY": key})
