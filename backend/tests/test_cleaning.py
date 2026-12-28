"""Simple cleaning (G45, G46, docs/contract/cleaning.md)."""

from __future__ import annotations

import hashlib
import os
import sqlite3

import pytest
from app.services.cleaning import _as_number

from tests.chat_harness import Harness, assert_error

MESSY = (
    "id,shop,price,code,mail\n"
    '1, Oak ,"$1,200.50",007,a@corp.test\n'
    "2,oak,$15,010,b@corp.test\n"
    "3,Oak,$7,011,c@corp.test\n"
    '4,"Elm, Ltd",,012,\n'
    "3,OAK,$7,011,c@corp.test\n"
    "3,Oak,$7,011,c@corp.test\n"
)
ALL = ["trim", "case", "numbers", "duplicates"]


def post(h: Harness, dataset_id: str, fixes: list[str], preview=False):
    path = f"/api/datasets/{dataset_id}/cleaning" + ("/preview" if preview else "")
    return h.c.post(path, json={"fixes": fixes})


def source(h: Harness, dataset_id: str) -> bytes:
    path = os.path.join(h.settings.DATA_DIR, "datasets", dataset_id, "source.csv")
    with open(path, "rb") as f:
        return f.read()


def cleaned(h: Harness, content: str, fixes: list[str]) -> list[str]:
    r = post(h, h.upload(content, "m.csv"), fixes)
    assert r.status_code == 201, r.text
    return source(h, r.json()["id"]).decode().splitlines()


def test_all_fixes_together(h):
    dataset_id = h.upload(MESSY, "m.csv")
    preview = post(h, dataset_id, ALL, preview=True).json()
    counts = {
        f["fix"]: (f["count"], {c["name"]: c["count"] for c in f["columns"]})
        for f in preview["fixes"]
    }
    assert counts == {
        "trim": (1, {"shop": 1}),
        "case": (2, {"shop": 2}),
        "numbers": (5, {"price": 5}),
        "duplicates": (2, {}),
    }
    assert (preview["rows"], preview["rows_after"]) == (6, 4)
    r = post(h, dataset_id, ALL).json()
    assert r["display_name"] == "m (cleaned).csv" and r["id"] != dataset_id
    assert source(h, r["id"]).decode().splitlines() == [
        "id,shop,price,code,mail",
        "1,Oak,1200.50,007,a@corp.test",
        "2,Oak,15,010,b@corp.test",
        "3,Oak,7,011,c@corp.test",
        '4,"Elm, Ltd",,012,',
    ]
    detail = h.c.get(f"/api/datasets/{r['id']}").json()
    types = {c["name"]: c["data_type"] for c in detail["schema"]["tables"][0]["columns"]}
    assert types["price"] == "DOUBLE"


def test_each_fix_alone_changes_only_what_it_says(h):
    rows = MESSY.splitlines()
    assert cleaned(h, MESSY, ["trim"]) == [r.replace(" Oak ", "Oak") for r in rows]
    assert cleaned(h, MESSY, ["duplicates"]) == rows[:-1]
    assert (
        cleaned(h, MESSY, ["case"])[2].startswith("2,Oak,")
        and " Oak " in cleaned(h, MESSY, ["case"])[1]
    )
    assert cleaned(h, MESSY, ["numbers"])[1] == "1, Oak ,1200.50,007,a@corp.test"


def test_unchosen_fixes_are_counted_on_top_of_the_chosen_ones(h):
    dataset_id = h.upload(MESSY, "m.csv")

    def duplicates(fixes):
        fixes = post(h, dataset_id, fixes, preview=True).json()["fixes"]
        return next(f["count"] for f in fixes if f["fix"] == "duplicates")

    assert duplicates([]) == 1 and duplicates(["case"]) == 2


@pytest.mark.parametrize(
    ("text", "number"),
    [
        ("1,234", "1234"), ("12,34,567.5", "1234567.5"), ("-$5", "-5"), ("$-5.10", "-5.10"),
        (" 7 ", "7"), ("+3", "3"), ("0", "0"), ("0.5", "0.5"), ("₹ 1,00,000", "100000"),
        ("1,5", None), ("1,23", None), ("1.234,5", None), ("0042", None), ("12%", None),
        ("N/A", None), ("1e5", None), ("5-3", None), ("", None), ("--5", None), ("-$-5", None),
    ],
)  # fmt: skip
def test_what_counts_as_a_number(text, number):
    found = _as_number(text)
    assert (found[0] if found else None) == number


@pytest.mark.parametrize("cells", [["$5", "€6"], ["1,200", "n/a"], ["1,200", "0042"], ["5", "6"]])
def test_doubtful_columns_are_not_converted(h, cells):
    content = "a,b\n" + "".join(f'{i},"{c}"\n' for i, c in enumerate(cells))
    assert_error(post(h, h.upload(content, "m.csv"), ["numbers"]), 422, "nothing_to_clean")


def test_other_delimiters_encodings_and_quotes(h):
    content = 'näme;b\r\n Größe ;"x;""y"""\r\nz;1\r\n'.encode("latin-1")
    r = h.c.post("/api/datasets", files={"file": ("semi.csv", content)})
    new = post(h, r.json()["id"], ["trim"])
    assert new.status_code == 201, new.text
    assert source(h, new.json()["id"]).decode().splitlines() == ["näme,b", 'Größe,"x;""y"""', "z,1"]


def test_errors(h, tmp_path):
    path = tmp_path / "s.db"
    con = sqlite3.connect(path)
    con.execute("create table t (a text)")
    con.commit()
    con.close()
    r = h.c.post("/api/datasets", files={"file": ("s.db", path.read_bytes())})
    assert_error(post(h, r.json()["id"], ["trim"]), 422, "cannot_clean")
    dataset_id = h.upload(MESSY, "m.csv")
    assert_error(post(h, dataset_id, []), 422, "validation_error")
    assert_error(post(h, dataset_id, ["drop"]), 422, "validation_error")
    assert_error(post(h, "x", ["trim"]), 422, "validation_error")
    assert_error(post(h, "00000000-0000-4000-8000-000000000000", ["trim"]), 404, "not_found")


def test_g45_the_source_never_changes(h):
    dataset_id = h.upload(MESSY, "m.csv")
    before = hashlib.sha256(source(h, dataset_id)).hexdigest()
    listed = len(h.c.get("/api/datasets").json()["datasets"])
    post(h, dataset_id, ALL, preview=True)
    assert len(h.c.get("/api/datasets").json()["datasets"]) == listed
    new_id = post(h, dataset_id, ALL).json()["id"]
    assert len(h.c.get("/api/datasets").json()["datasets"]) == listed + 1
    assert h.c.delete(f"/api/datasets/{new_id}").status_code == 204
    assert hashlib.sha256(source(h, dataset_id)).hexdigest() == before


def test_g46_responses_hold_no_cell_values(h):
    dataset_id = h.upload(MESSY, "m.csv")
    replies = [post(h, dataset_id, ALL, preview=True), post(h, dataset_id, ALL)]
    assert [r.status_code for r in replies] == [200, 201]
    text = "".join(r.text for r in replies)
    for value in ("Oak", "Elm", "1200", "corp.test"):
        assert value not in text
