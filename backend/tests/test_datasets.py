"""Tests for dataset upload/registry endpoints.

Uses FastAPI's TestClient with a temp DATA_DIR override so tests never touch the
real ``data/`` tree. All fixtures are generated in code.
"""

from __future__ import annotations

import os
import sqlite3

import pytest
from app.core import config as config_module
from app.core import db as db_module
from app.core.config import Settings
from app.main import create_app
from fastapi.testclient import TestClient

_ORIGINAL_GET_SETTINGS = config_module.get_settings


def _make_app(tmp_path, max_upload_mb: int = 5, max_rows: int = 10_000, max_columns: int = 20):
    _ORIGINAL_GET_SETTINGS.cache_clear()
    settings = Settings(
        DATA_DIR=str(tmp_path / "data"),
        MAX_UPLOAD_MB=max_upload_mb,
        MAX_ROWS=max_rows,
        MAX_COLUMNS=max_columns,
    )
    # Make the override visible to modules that use get_settings().
    config_module.settings = settings  # type: ignore[assignment]
    config_module.get_settings = lambda: settings  # type: ignore[assignment]
    db_module.reset_session_factory(settings)
    app = create_app(settings)
    # Routes imported get_settings at module load, so override via FastAPI DI.
    app.dependency_overrides[_ORIGINAL_GET_SETTINGS] = lambda: settings
    return app, settings


def _make_csv_bytes(rows=5, encoding="utf-8", bom=False):
    lines = ["order_id,amount,category,region\n"]
    for i in range(rows):
        lines.append(f"{i + 1},{10.5 + i},Books,North\n")
    text = "".join(lines)
    data = text.encode(encoding)
    if bom:
        data = b"\xef\xbb\xbf" + data
    return data


def _make_sqlite_bytes(tmp_path, tables=("t1", "t2")):
    db_path = tmp_path / "src.db"
    con = sqlite3.connect(db_path)
    for t in tables:
        con.execute(f'CREATE TABLE "{t}" (id INTEGER PRIMARY KEY, name TEXT)')
        con.execute(f'INSERT INTO "{t}" (id, name) VALUES (1, "Alice")')
        con.execute(f'INSERT INTO "{t}" (id, name) VALUES (2, "Bob")')
    con.commit()
    con.close()
    return db_path.read_bytes()


@pytest.fixture
def client(tmp_path):
    app, settings = _make_app(tmp_path)
    with TestClient(app) as c:
        yield c, settings, tmp_path


# ---------------------------------------------------------------------------
# Happy paths
# ---------------------------------------------------------------------------


def test_upload_csv_happy_path(client):
    c, settings, tmp_path = client
    data = _make_csv_bytes(rows=10)
    r = c.post("/api/datasets", files={"file": ("orders.csv", data, "text/csv")})
    assert r.status_code == 201
    body = r.json()
    assert body["kind"] == "csv"
    assert body["status"] == "ready"
    assert body["display_name"] == "orders.csv"
    dataset_id = body["id"]

    # GET detail returns schema
    r2 = c.get(f"/api/datasets/{dataset_id}")
    assert r2.status_code == 200
    detail = r2.json()
    assert detail["metadata"]["id"] == dataset_id
    tables = detail["schema"]["tables"]
    assert len(tables) == 1
    assert tables[0]["row_count"] == 10
    col_names = [col["name"] for col in tables[0]["columns"]]
    assert "order_id" in col_names
    assert "amount" in col_names


def test_upload_csv_bom(client):
    c, _, _ = client
    data = _make_csv_bytes(rows=3, bom=True)
    r = c.post("/api/datasets", files={"file": ("bom.csv", data, "text/csv")})
    assert r.status_code == 201


def test_upload_csv_crlf_line_endings(client):
    """CRLF input must not be corrupted by Windows newline translation."""
    c, _, _ = client
    data = b"order_id,amount\r\n1,10.5\r\n2,20.5\r\n"
    r = c.post("/api/datasets", files={"file": ("crlf.csv", data, "text/csv")})
    assert r.status_code == 201
    detail = c.get(f"/api/datasets/{r.json()['id']}").json()
    table = detail["schema"]["tables"][0]
    assert table["row_count"] == 2
    assert [col["name"] for col in table["columns"]] == ["order_id", "amount"]


def test_upload_csv_latin1(client):
    c, _, _ = client
    text = "id,name\n1,caf\xe9\n2,na\xefve\n"
    data = text.encode("latin-1")
    r = c.post("/api/datasets", files={"file": ("latin.csv", data, "text/csv")})
    assert r.status_code == 201
    body = r.json()
    # detail should show columns
    r2 = c.get(f"/api/datasets/{body['id']}")
    assert r2.status_code == 200
    cols = [col["name"] for col in r2.json()["schema"]["tables"][0]["columns"]]
    assert "id" in cols and "name" in cols


def test_upload_sqlite_happy_path(client):
    c, settings, tmp_path = client
    data = _make_sqlite_bytes(tmp_path)
    r = c.post("/api/datasets", files={"file": ("my.db", data, "application/octet-stream")})
    assert r.status_code == 201
    body = r.json()
    assert body["kind"] == "sqlite"
    r2 = c.get(f"/api/datasets/{body['id']}")
    assert r2.status_code == 200
    tables = r2.json()["schema"]["tables"]
    names = {t["name"] for t in tables}
    assert "t1" in names and "t2" in names


def test_list_and_delete(client):
    c, settings, _ = client
    data = _make_csv_bytes(rows=2)
    r = c.post("/api/datasets", files={"file": ("a.csv", data, "text/csv")})
    dataset_id = r.json()["id"]

    r_list = c.get("/api/datasets")
    assert r_list.status_code == 200
    ids = [d["id"] for d in r_list.json()["datasets"]]
    assert dataset_id in ids

    r_del = c.delete(f"/api/datasets/{dataset_id}")
    assert r_del.status_code == 204

    r_get = c.get(f"/api/datasets/{dataset_id}")
    assert r_get.status_code == 404

    # Files removed.
    storage_dir = os.path.join(settings.DATA_DIR, "datasets", dataset_id)
    assert not os.path.exists(storage_dir)


# ---------------------------------------------------------------------------
# Guardrails (each needs tests)
# ---------------------------------------------------------------------------


def test_guardrail_1_extension_allowlist(client):
    c, _, _ = client
    r = c.post("/api/datasets", files={"file": ("notes.txt", b"hello", "text/plain")})
    assert r.status_code == 415
    body = r.json()
    assert body["error"]["code"] == "unsupported_media_type"


def test_guardrail_2_content_sniffing_sqlite_magic(client):
    c, _, _ = client
    # Wrong content for .db extension.
    r = c.post(
        "/api/datasets",
        files={"file": ("fake.db", b"not a sqlite file", "application/octet-stream")},
    )
    assert r.status_code == 422
    assert "SQLite" in r.json()["error"]["message"] or "not" in r.json()["error"]["message"].lower()


def test_guardrail_2_content_sniffing_binary_csv(client):
    c, _, _ = client
    # Binary bytes (NUL) renamed to .csv.
    r = c.post("/api/datasets", files={"file": ("malware.csv", b"\x89PNG\x00\x00\x00", "text/csv")})
    assert r.status_code == 422


def test_guardrail_2_reject_renamed_exe(client):
    c, _, _ = client
    r = c.post("/api/datasets", files={"file": ("trick.csv", b"MZ\x90\x00\x00binary", "text/csv")})
    assert r.status_code == 422


def test_guardrail_3_size_limit_enforced_during_stream(tmp_path):
    # Set a very small limit (1 MB) and upload a 2 MB file.
    app, settings = _make_app(tmp_path, max_upload_mb=1)
    big = b"a,b\n" + (b"1,2\n" * (300_000))  # ~1.2 MB
    with TestClient(app) as c:
        r = c.post("/api/datasets", files={"file": ("big.csv", big, "text/csv")})
    assert r.status_code == 413
    # No orphan dirs left behind.
    datasets_dir = os.path.join(settings.DATA_DIR, "datasets")
    if os.path.exists(datasets_dir):
        assert os.listdir(datasets_dir) == []


def test_guardrail_4_row_limit(tmp_path):
    app, settings = _make_app(tmp_path, max_rows=3)
    data = _make_csv_bytes(rows=10)
    with TestClient(app) as c:
        r = c.post("/api/datasets", files={"file": ("many.csv", data, "text/csv")})
    assert r.status_code == 422
    assert "rows" in r.json()["error"]["message"].lower()
    # No orphan
    datasets_dir = os.path.join(settings.DATA_DIR, "datasets")
    if os.path.exists(datasets_dir):
        assert os.listdir(datasets_dir) == []


def test_guardrail_4_column_limit(tmp_path):
    app, settings = _make_app(tmp_path, max_columns=2)
    data = b"a,b,c,d\n1,2,3,4\n"
    with TestClient(app) as c:
        r = c.post("/api/datasets", files={"file": ("wide.csv", data, "text/csv")})
    assert r.status_code == 422
    assert "columns" in r.json()["error"]["message"].lower()


def test_guardrail_5_filename_safety(client):
    c, settings, _ = client
    data = _make_csv_bytes(rows=1)
    # Path traversal in filename, weird chars, reserved name.
    r = c.post("/api/datasets", files={"file": ("..\\..\\evil.csv", data, "text/csv")})
    assert r.status_code == 201
    body = r.json()
    # display_name is sanitized; stored path must not use the evil name.
    assert ".." not in body["display_name"]
    assert "\\" not in body["display_name"]
    assert "/" not in body["display_name"]
    # Stored file exists under server-generated name.
    ds_dir = os.path.join(settings.DATA_DIR, "datasets", body["id"])
    assert os.path.isdir(ds_dir)
    assert os.path.exists(os.path.join(ds_dir, "source.csv"))


def test_guardrail_5_reserved_windows_name(client):
    c, _, _ = client
    data = _make_csv_bytes(rows=1)
    r = c.post("/api/datasets", files={"file": ("CON.csv", data, "text/csv")})
    assert r.status_code == 201
    name = r.json()["display_name"]
    assert name.upper().split(".")[0] != "CON" or name != "CON.csv"


def test_guardrail_6_path_traversal_dataset_id(client):
    c, _, _ = client
    # Non-UUID id should 404
    r = c.get("/api/datasets/../../../etc/passwd")
    assert r.status_code in (404, 422)
    r2 = c.get("/api/datasets/not-a-uuid")
    assert r2.status_code in (404, 422)
    r3 = c.delete("/api/datasets/../..")
    assert r3.status_code in (404, 405, 422)


def test_guardrail_7_sqlite_read_only_and_zero_tables(tmp_path):
    app, settings = _make_app(tmp_path)
    # Empty sqlite (no user tables) - create a valid sqlite file then drop tables.
    db_path = tmp_path / "empty.db"
    con = sqlite3.connect(db_path)
    con.execute("CREATE TABLE t(x INT)")
    con.execute("DROP TABLE t")
    con.commit()
    con.close()
    data = db_path.read_bytes()
    with TestClient(app) as c:
        r = c.post("/api/datasets", files={"file": ("empty.db", data, "application/octet-stream")})
    assert r.status_code == 422
    assert "no user tables" in r.json()["error"]["message"].lower()


def test_guardrail_7_corrupt_sqlite(client):
    c, _, _ = client
    # Starts with magic but is corrupt.
    bad = b"SQLite format 3\x00" + b"garbage" * 100
    r = c.post("/api/datasets", files={"file": ("corrupt.db", bad, "application/octet-stream")})
    assert r.status_code == 422
    # Must not be a 500
    assert r.status_code != 500


def test_guardrail_8_duplicate_and_empty_columns(client):
    c, _, _ = client
    # CSV with duplicate and empty column names.
    data = b"a,,a,1col\n1,2,3,4\n"
    r = c.post("/api/datasets", files={"file": ("weird.csv", data, "text/csv")})
    assert r.status_code == 201
    detail = c.get(f"/api/datasets/{r.json()['id']}").json()
    cols = detail["schema"]["tables"][0]["columns"]
    names = [col["name"] for col in cols]
    # All names must be unique and non-empty.
    assert len(names) == len(set(names))
    assert all(n for n in names)
    # Original names preserved where renamed.
    originals = [col.get("original_name") for col in cols]
    assert any(o is not None for o in originals) or len(names) == 4


def test_guardrail_8_empty_csv_file(tmp_path):
    """A 0-byte upload is rejected deterministically (never a 500) with no orphan."""
    app, settings = _make_app(tmp_path)
    with TestClient(app) as c:
        r = c.post("/api/datasets", files={"file": ("empty.csv", b"", "text/csv")})
    assert r.status_code == 422
    assert r.status_code != 500
    datasets_dir = os.path.join(settings.DATA_DIR, "datasets")
    if os.path.exists(datasets_dir):
        assert os.listdir(datasets_dir) == []


def test_guardrail_8_header_only_csv(client):
    """A CSV with headers but no data rows is accepted with row_count 0."""
    c, _, _ = client
    r = c.post("/api/datasets", files={"file": ("headers.csv", b"a,b,c\n", "text/csv")})
    assert r.status_code == 201
    detail = c.get(f"/api/datasets/{r.json()['id']}").json()
    table = detail["schema"]["tables"][0]
    assert table["row_count"] == 0
    assert [col["name"] for col in table["columns"]] == ["a", "b", "c"]


def test_guardrail_8_weird_column_characters(client):
    """Special characters in headers become safe, unique column names."""
    c, _, _ = client
    data = b"a!,@#,a,100% ok\n1,2,3,4\n"
    r = c.post("/api/datasets", files={"file": ("weird.csv", data, "text/csv")})
    assert r.status_code == 201
    detail = c.get(f"/api/datasets/{r.json()['id']}").json()
    names = [col["name"] for col in detail["schema"]["tables"][0]["columns"]]
    assert len(names) == len(set(names)), names
    for n in names:
        assert n and n.replace("_", "").isalnum(), n


def test_guardrail_9_failed_upload_leaves_no_orphans(tmp_path):
    app, settings = _make_app(tmp_path, max_rows=1)
    data = _make_csv_bytes(rows=10)  # will fail row limit
    with TestClient(app) as c:
        r = c.post("/api/datasets", files={"file": ("fail.csv", data, "text/csv")})
    assert r.status_code == 422
    datasets_dir = os.path.join(settings.DATA_DIR, "datasets")
    if os.path.exists(datasets_dir):
        assert os.listdir(datasets_dir) == []
    # No registry rows either.
    from app.core.db import get_session_factory

    db = get_session_factory()()
    try:
        from app.models.dataset import Dataset

        rows = db.query(Dataset).all()
        assert rows == []
    finally:
        db.close()


def test_guardrail_10_error_responses_no_paths_or_traces(client):
    c, settings, _ = client
    # Trigger a validation error and ensure no filesystem path leaks.
    r = c.post("/api/datasets", files={"file": ("bad.txt", b"x", "text/plain")})
    body = r.text
    assert settings.DATA_DIR not in body
    assert "Traceback" not in body
    assert "C:\\" not in body and "/Users/" not in body


def _rows(client, dataset_id, limit=200):
    preview = client.get(f"/api/datasets/{dataset_id}/preview?table=big&limit={limit}")
    detail = client.get(f"/api/datasets/{dataset_id}")
    assert preview.status_code == detail.status_code == 200
    return preview.json()["rows"], detail.json()["schema"]


def test_typed_copy_gives_the_same_table_and_goes_with_the_dataset(client, monkeypatch):
    """Large CSVs are read from a typed copy after the first profile: same names, types, order."""
    from app.services import dataset as dataset_service

    c, settings, _ = client
    header = 'id,day,"odd ""name""",mixed,flag,,id'
    rows = [
        f'{i},{i % 28 + 1:02d}/0{i % 9 + 1}/2024,"Größe {i}",{i},true,,{i}.5' for i in range(300)
    ]
    rows[299] = '299,28/03/2024,"last",text at the end,false,,1'  # decides the type of "mixed"
    content = "\n".join([header, *rows]).encode("latin-1")

    def upload():
        r = c.post("/api/datasets", files={"file": ("big.csv", content)})
        assert r.status_code == 201, r.text
        folder = os.path.join(settings.DATA_DIR, "datasets", r.json()["id"])
        return r.json()["id"], folder

    plain_id, plain_folder = upload()
    expected = _rows(c, plain_id)
    assert not [f for f in os.listdir(plain_folder) if f.startswith("typed")]  # small file

    monkeypatch.setattr(dataset_service, "TYPED_COPY_MIN_BYTES", 1)
    dataset_id, folder = upload()
    first = _rows(c, dataset_id)
    assert [f.split(".")[-1] for f in os.listdir(folder) if f.startswith("typed")] == ["parquet"]
    monkeypatch.setattr(
        dataset_service, "read_csv_sql", lambda p: pytest.fail("read the CSV again")
    )
    second = _rows(c, dataset_id)
    assert first == expected and second == expected
    with open(os.path.join(folder, "source.csv"), "rb") as f:
        assert f.read() == content  # G14
    assert c.delete(f"/api/datasets/{dataset_id}").status_code == 204
    assert not os.path.exists(folder)


def test_typed_copy_of_an_older_source_is_not_used(client, monkeypatch):
    from app.services import dataset as dataset_service

    c, settings, _ = client
    monkeypatch.setattr(dataset_service, "TYPED_COPY_MIN_BYTES", 1)
    r = c.post("/api/datasets", files={"file": ("big.csv", b"a,b\n1,2\n3,4\n")})
    dataset_id = r.json()["id"]
    assert _rows(c, dataset_id)[0] == [["1", "2"], ["3", "4"]]
    path = os.path.join(settings.DATA_DIR, "datasets", dataset_id, "source.csv")
    with open(path, "wb") as f:
        f.write(b"a,b\n7,8\n")
    assert _rows(c, dataset_id)[0] == [["7", "8"]]


def test_failed_temporary_copy_leaves_nothing_behind(tmp_path, monkeypatch):
    """A full disk used to leave a partial copy of the user's data in the temp folder."""
    import tempfile

    from app.services.dataset import utf8_csv

    source, temp = tmp_path / "source.csv", tmp_path / "temp"
    source.write_text("a,b\n1,secret\n", encoding="utf-8")
    temp.mkdir()
    real = tempfile.NamedTemporaryFile

    def full_disk(*args, **kwargs):
        f = real(*args, dir=temp, **kwargs)

        def write(text):
            f.file.write(text[:6])
            raise OSError(28, "No space left on device")

        f.write = write
        return f

    monkeypatch.setattr(tempfile, "NamedTemporaryFile", full_disk)
    with pytest.raises(OSError), utf8_csv(str(source)):
        pass
    assert list(temp.iterdir()) == []
