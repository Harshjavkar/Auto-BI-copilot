"""Black-box checks of guardrails G1-G16 against a real backend process.

Talks only HTTP to a uvicorn started here on a free port with a throwaway data
folder, and imports nothing from the app. G17 is checked in frontend/e2e.
See docs/GUARDRAILS.md. Run with: scripts/gate.ps1
"""

import hashlib
import os
import socket
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest

BACKEND = Path(__file__).resolve().parents[1] / "backend"
UNKNOWN_ID = "00000000-0000-4000-8000-000000000000"


class Server:
    def __init__(self, folder: Path, **env: str):
        self.data, self.log = folder / "data", folder / "server.log"
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        self._out = self.log.open("wb")
        self.process = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "app.main:app", "--port", str(port)],
            cwd=BACKEND,
            # A key in backend/.env must never be used by automated checks (G36).
            env={**os.environ, "DATA_DIR": str(self.data), "NVIDIA_API_KEY": "",
                 "NVIDIA_BASE_URL": "http://127.0.0.1:9/v1", "LLM_FALLBACKS": "[]", **env},
            stdout=self._out,
            stderr=subprocess.STDOUT,
        )
        self.http = httpx.Client(base_url=f"http://127.0.0.1:{port}", timeout=60)
        for _ in range(150):
            try:
                self.http.get("/health")
                return
            except httpx.TransportError:
                time.sleep(0.2)
        self.stop()
        raise RuntimeError(self.log.read_text(errors="replace"))

    def stop(self):
        self.http.close()
        self.process.terminate()
        self.process.wait(10)
        self._out.close()

    def post(self, name: str, content: bytes) -> httpx.Response:
        return self.http.post("/api/datasets", files={"file": (name, content)})

    def upload(self, name: str, content: bytes) -> str:
        r = self.post(name, content)
        assert r.status_code == 201, r.text
        return r.json()["id"]

    def table(self, dataset_id: str, index: int = 0) -> dict:
        return self.http.get(f"/api/datasets/{dataset_id}").json()["schema"]["tables"][index]

    def preview(self, dataset_id: str, table: str, **params) -> httpx.Response:
        return self.http.get(
            f"/api/datasets/{dataset_id}/preview", params={"table": table, **params}
        )

    def folders(self) -> set[str]:
        root = self.data / "datasets"
        return {p.name for p in root.iterdir()} if root.exists() else set()


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    s = Server(tmp_path_factory.mktemp("main"))
    yield s
    s.stop()


@pytest.fixture(scope="module")
def small(tmp_path_factory):
    """A server with tiny limits."""
    s = Server(
        tmp_path_factory.mktemp("small"),
        MAX_UPLOAD_MB="1",
        MAX_ROWS="100",
        MAX_COLUMNS="5",
        PROFILE_TIMEOUT_SECONDS="0",
    )
    yield s
    s.stop()


def sqlite_file(folder: Path, script: str) -> bytes:
    path = folder / "made.db"
    con = sqlite3.connect(path)
    con.executescript(script)
    con.close()
    return path.read_bytes()


def assert_error(r: httpx.Response, status: int, code: str | None = None):
    assert r.status_code == status, r.text
    assert set(r.json()) == {"error"} and set(r.json()["error"]) == {"code", "message"}, r.text
    if code:
        assert r.json()["error"]["code"] == code


@pytest.mark.parametrize("name", ["a.txt", "a.exe", "a.csv.exe", "a", "a.parquet", ""])
def test_g1_extension_allowlist(server, name):
    r = server.post(name, b"a\n1\n")
    assert_error(r, 422 if name == "" else 415)


@pytest.mark.parametrize(
    "name,content",
    [
        ("a.db", b"not sqlite at all"),
        ("a.sqlite3", b"a,b\n1,2\n"),
        ("a.csv", b"MZ\x90\x00\x00"),
        ("a.csv", b"SQLite format 3\x00"),
        ("a.csv", b""),
        ("a.csv", b"  \n \n"),
    ],
)
def test_g2_content_must_match_type(server, name, content):
    assert_error(server.post(name, content), 422, "invalid_content")


def test_g3_size_limit(small):
    assert_error(small.post("a.csv", b"a,b\n" + b"1,2\n" * 300_000), 413, "file_too_large")


def test_g4_row_and_column_limits(small):
    assert small.post("ok.csv", b"a\n" + b"1\n" * 100).status_code == 201
    assert_error(small.post("a.csv", b"a\n" + b"1\n" * 101), 422, "validation_error")
    assert_error(small.post("a.csv", b"a,b,c,d,e,f\n1,2,3,4,5,6\n"), 422, "validation_error")


@pytest.mark.parametrize(
    "name", ["../../evil.csv", "..\\..\\evil.csv", "C:\\x\\evil.csv", "CON.csv"]
)
def test_g5_filename_never_reaches_the_disk(server, name):
    r = server.post(name, b"a\n1\n")
    assert r.status_code == 201, r.text
    display = r.json()["display_name"]
    assert not any(x in display for x in ("..", "/", "\\", ":")) and display != "CON.csv"
    folder = server.data / "datasets" / r.json()["id"]
    assert [p.name for p in folder.iterdir()] == ["source.csv"]
    assert not list(server.data.parent.rglob("evil*"))


@pytest.mark.parametrize(
    "method,suffix",
    [
        ("GET", ""),
        ("DELETE", ""),
        ("GET", "/profile"),
        ("POST", "/profile/refresh"),
        ("GET", "/preview?table=t"),
    ],
)
def test_g6_dataset_ids(server, method, suffix):
    for bad in ("not-a-uuid", "..%5C..%5Capp", "%2e%2e", "1' OR '1'='1"):
        r = server.http.request(method, f"/api/datasets/{bad}{suffix}")
        assert r.status_code in (404, 405, 422), (bad, r.status_code)
    assert_error(server.http.request(method, f"/api/datasets/not-a-uuid{suffix}"), 422)
    assert_error(server.http.request(method, f"/api/datasets/{UNKNOWN_ID}{suffix}"), 404)
    assert (server.data / "app.db").exists()


def test_g7_broken_or_empty_sqlite(server, tmp_path):
    assert_error(server.post("a.db", b"SQLite format 3\x00" + b"junk" * 200), 422)
    empty = sqlite_file(tmp_path, "create table t(x); drop table t;")
    assert_error(server.post("a.db", empty), 422, "invalid_content")


def test_g8_column_names_are_unique_and_safe(server):
    dataset_id = server.upload("a.csv", b"a,,a,1x,b c!\n1,2,3,4,5\n6,7,8,9,10\n")
    table = server.table(dataset_id)
    names = [c["name"] for c in table["columns"]]
    assert len(set(names)) == 5 and all(n.replace("_", "").isalnum() for n in names), names
    body = server.preview(dataset_id, table["name"]).json()
    assert body["columns"] == names and body["rows"][0] == ["1", "2", "3", "4", "5"]


def test_g9_failed_uploads_leave_nothing(server, small):
    for s, name, content in [
        (server, "a.exe", b"x"),
        (server, "a.db", b"junk"),
        (server, "a.db", b"SQLite format 3\x00" + b"junk" * 200),
        (server, "a.csv", b""),
        (server, "a.csv", b"\x00\x01"),
        (small, "a.csv", b"a\n" + b"1\n" * 101),
        (small, "a.csv", b"a,b\n" + b"1,2\n" * 300_000),
    ]:
        folders, listed = s.folders(), s.http.get("/api/datasets").json()
        assert s.post(name, content).status_code >= 400
        assert s.folders() == folders, (name, content[:20])
        assert s.http.get("/api/datasets").json() == listed


def test_g10_errors_reveal_no_internals(server):
    responses = [
        server.post("a.exe", b"x"),
        server.post("a.db", b"SQLite format 3\x00junk"),
        server.http.post("/api/datasets"),
        server.http.get("/api/datasets/zz"),
        server.http.get("/api/none"),
        server.http.put("/api/datasets"),
        server.http.get(f"/api/datasets/{UNKNOWN_ID}/preview"),
    ]
    for r in responses:
        assert_error(r, r.status_code)
        assert r.status_code < 500, r.text
        for secret in ("Traceback", str(server.data), "site-packages", 'File "', "sqlite3."):
            assert secret not in r.text


def test_g11_pii_never_appears(server):
    secrets = ["zq7@example.com", "+91 98765 43210", "4111 1111 1111 1111", "9123456780"]
    row = ",".join(secrets)
    lines = ["email,phone,card,mobile,note"] + [f"{row},ask zq7@example.com"] * 2
    lines += ["b@example.com,(022) 2345-6789,5500 0000 0000 0004,9123456781,hi"]
    dataset_id = server.upload("people.csv", "\n".join(lines).encode())
    base = f"/api/datasets/{dataset_id}"
    texts = {"preview first": server.preview(dataset_id, "people").text}
    texts["profile"] = server.http.get(f"{base}/profile").text
    texts["refresh"] = server.http.post(f"{base}/profile/refresh").text
    texts["detail"] = server.http.get(base).text
    texts["preview after"] = server.preview(dataset_id, "people").text
    texts["cache"] = (server.data / "datasets" / dataset_id / "profile.json").read_text("utf-8")
    texts["server log"] = server.log.read_text(errors="replace")
    assert "[pii:email]" in texts["preview first"]
    for where, text in texts.items():
        for secret in secrets:
            assert secret not in text, (where, secret)


def test_g12_preview_is_bounded(server):
    dataset_id = server.upload(
        "n.csv", b"n,t\n" + b"".join(b"%d,%s\n" % (i, b"x" * 300) for i in range(500))
    )
    body = server.preview(dataset_id, "n", limit=99999).json()
    assert body["limit"] == 200 and len(body["rows"]) == 200
    assert max(len(row[1]) for row in body["rows"]) <= 50
    assert server.preview(dataset_id, "n", offset=10**9).json()["offset"] == 10_000
    for bad in ({"limit": -1}, {"offset": -1}, {"limit": "x"}):
        assert_error(server.preview(dataset_id, "n", **bad), 422, "validation_error")


def test_g13_hostile_names_are_never_executed(server, tmp_path):
    content = sqlite_file(
        tmp_path,
        "create table keep(x); insert into keep values(1),(2);"
        'create table "a""; drop table keep; --"("y""; drop table keep; --");'
        'insert into "a""; drop table keep; --" values(5),(6);',
    )
    dataset_id = server.upload("h.db", content)
    tables = server.http.get(f"/api/datasets/{dataset_id}").json()["schema"]["tables"]
    assert server.http.get(f"/api/datasets/{dataset_id}/profile").status_code == 200
    for t in tables:
        assert len(server.preview(dataset_id, t["name"]).json()["rows"]) == 2
    for bad in ('keep"; drop table keep; --', "keep; select 1", "sqlite_master", "KEEP2"):
        assert_error(server.preview(dataset_id, bad), 422, "validation_error")
    assert len(tables) == 2


def test_g14_source_file_never_changes(server, tmp_path):
    files = {
        "a.csv": b"a,b\n1,2\n1,2\n",
        "a.db": sqlite_file(tmp_path, "create table a(x); insert into a values(1);"),
    }
    for name, content in files.items():
        dataset_id = server.upload(name, content)
        server.http.get(f"/api/datasets/{dataset_id}/profile")
        server.http.post(f"/api/datasets/{dataset_id}/profile/refresh")
        assert server.preview(dataset_id, "a").status_code == 200
        source = server.data / "datasets" / dataset_id / f"source{Path(name).suffix}"
        assert hashlib.sha256(source.read_bytes()).digest() == hashlib.sha256(content).digest()


def test_g15_profiling_is_time_bounded_and_fails_closed(small):
    dataset_id = small.upload("a.csv", b"a,b\n1,secret\n2,other\n")
    profile = small.http.get(f"/api/datasets/{dataset_id}/profile").json()
    assert any("timeout" in w for w in profile["warnings"]), profile
    assert small.preview(dataset_id, "a").json()["rows"][0] == ["[pii:unchecked]"] * 2


def test_g16_cors(server):
    for origin, allowed in [
        ("http://localhost:3000", True),
        ("https://localhost:3000", False),
        ("http://localhost:3001", False),
        ("http://evil.example", False),
        ("null", False),
    ]:
        for r in (
            server.http.get("/api/datasets", headers={"Origin": origin}),
            server.http.options(
                "/api/datasets/x",
                headers={"Origin": origin, "Access-Control-Request-Method": "DELETE"},
            ),
        ):
            got = r.headers.get("access-control-allow-origin")
            assert got == (origin if allowed else None), (origin, got)


def test_profile_timing_on_200k_rows(server):
    rows = b"".join(b"%d,%d,c%d\n" % (i, i % 97, i % 5) for i in range(200_000))
    dataset_id = server.upload("big.csv", b"id,qty,cat\n" + rows)
    timings = {}
    for label, method, path in [
        ("first profile", "GET", "profile"),
        ("cached profile", "GET", "profile"),
        ("preview", "GET", "preview?table=big"),
    ]:
        start = time.perf_counter()
        assert server.http.request(method, f"/api/datasets/{dataset_id}/{path}").status_code == 200
        timings[label] = round(time.perf_counter() - start, 2)
    print("\n200k rows, seconds:", timings)
    assert timings["first profile"] < 30 and timings["cached profile"] < 1
