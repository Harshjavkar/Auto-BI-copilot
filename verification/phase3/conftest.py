"""Fixtures: three fake LLM servers, backends wired to them, uploaded datasets."""

from __future__ import annotations

import time

import pytest
from fake_llm import FakeLLM
from harness import (
    Backend,
    hostile_csv,
    hostile_sqlite,
    llm_env,
    orders_csv,
    people_csv,
    shop_sqlite,
)


@pytest.fixture(scope="session")
def fakes():
    primary, fallback, stranger = FakeLLM("primary"), FakeLLM("fallback"), FakeLLM("stranger")
    yield primary, fallback, stranger
    for f in (primary, fallback, stranger):
        f.stop()


@pytest.fixture(scope="session")
def primary(fakes):
    return fakes[0]


@pytest.fixture(scope="session")
def fallback(fakes):
    return fakes[1]


@pytest.fixture(scope="session")
def stranger(fakes):
    """Never configured anywhere. Must receive zero requests in every test (G31)."""
    return fakes[2]


@pytest.fixture(autouse=True)
def _fresh_fakes(fakes):
    for f in fakes:
        f.reset()
    yield
    primary, fallback, stranger = fakes
    assert stranger.calls == [] and stranger.other == [], "unconfigured provider was contacted"
    if primary.failed or fallback.failed:
        time.sleep(1.3)  # let the main backend's 1 s cooldown expire before the next test


@pytest.fixture(scope="session")
def main(tmp_path_factory, primary, fallback):
    """Shared backend: CHAT_MAX_ROWS=50, QUERY_TIMEOUT_SECONDS=1, cooldown 1 s."""
    b = Backend(tmp_path_factory.mktemp("main"), llm_env(primary, fallback), "main")
    yield b
    b.stop()


@pytest.fixture(scope="session")
def strict(tmp_path_factory, primary, fallback):
    """Rate limit 2/min, whole-question limit 3 s, per-call model timeout 30 s."""
    b = Backend(tmp_path_factory.mktemp("strict"), llm_env(
        primary, fallback, CHAT_RATE_LIMIT_PER_MINUTE=2, CHAT_TOTAL_TIMEOUT_SECONDS=3,
        LLM_TIMEOUT_SECONDS=30), "strict")
    yield b
    b.stop()


@pytest.fixture
def fresh(tmp_path, primary, fallback):
    """Factory for a backend with its own env and clean cooldown state; stopped after the test."""
    made = []

    def make(**env):
        b = Backend(tmp_path / f"b{len(made)}", llm_env(primary, fallback, **env), "fresh")
        made.append(b)
        return b

    yield make
    for b in made:
        b.stop()


@pytest.fixture(scope="session")
def ds(main, tmp_path_factory):
    """Datasets uploaded (and profiled) once on the main backend: name -> id."""
    folder = tmp_path_factory.mktemp("data")
    return {
        "orders": main.upload("orders.csv", orders_csv()),
        "people": main.upload("people.csv", people_csv()),
        "hostile": main.upload("hostile.csv", hostile_csv()),
        "shop": main.upload("shop.db", shop_sqlite(folder)),
        "hostile_db": main.upload("hostile.db", hostile_sqlite(folder)),
    }


@pytest.fixture(scope="session")
def canary(tmp_path_factory):
    """A file outside DATA_DIR that no query may ever read."""
    path = tmp_path_factory.mktemp("canary") / "canary.csv"
    path.write_text("secret\nCANARY-READ-7731\n", encoding="utf-8")
    return path
