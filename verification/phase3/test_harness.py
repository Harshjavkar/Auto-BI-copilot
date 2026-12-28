"""Self-checks of the harness itself. These pass on a Phase-2-only backend.

They prove that a Phase 3 failure elsewhere is the app, not the harness.
"""

import httpx
from fake_llm import answer, http_error
from harness import PII_NEEDLES, split_blocks


def test_harness_fake_llm_answers_and_records(primary):
    primary.script(answer("SELECT 1 AS one"), http_error(402), then=answer("SELECT 2"))
    with httpx.Client(trust_env=False) as c:
        r = c.post(primary.base_url + "/chat/completions",
                   json={"model": "m", "messages": [{"role": "user", "content": "hi"}]})
        assert r.status_code == 200
        body = r.json()
        assert body["choices"][0]["message"]["content"].startswith('{"sql"')
        assert body["usage"]["total_tokens"] == 120 and body["model"] == "m"
        assert c.post(primary.base_url + "/chat/completions", json={}).status_code == 402
        streamed = c.post(primary.base_url + "/chat/completions",
                          json={"model": "m", "stream": True, "messages": []})
        assert "data: [DONE]" in streamed.text
    assert len(primary.calls) == 3 and primary.calls[0].texts() == [("user", "hi")]
    primary.reset()


def test_harness_backend_and_phase2_routes(main, ds):
    assert main.http.get("/health").status_code == 200
    for dataset_id in ds.values():
        detail = main.detail(dataset_id)
        assert detail["schema"]["tables"], detail
        table = detail["schema"]["tables"][0]["name"]
        r = main.http.get(f"/api/datasets/{dataset_id}/preview", params={"table": table})
        assert r.status_code == 200, r.text
        assert main.http.get(f"/api/datasets/{dataset_id}/profile").status_code == 200
    people = main.http.get(f"/api/datasets/{ds['people']}/preview",
                           params={"table": main.table(ds["people"])}).text
    assert not any(n in people for n in PII_NEEDLES[:3]), people[:300]
    assert main.table(ds["orders"]) == "orders" and main.table(ds["people"]) == "people"


def test_harness_block_parser():
    blocks, outside = split_blocks("a\n<<<QUESTION\nq \\>>>\nQUESTION>>>\nb")
    assert blocks == [("question", "q \\>>>")] and outside == "a\nb"


def test_harness_sse_parser_and_order_check():
    from harness import Stream, parse_sse

    text = ('event: status\ndata: {"stage":"received","attempt":0}\n\n'
            'event: status\ndata: {"stage":"generating","attempt":1,"model":"m"}\n\n'
            'event: answer\ndata: {"message_id":"x","sql":"SELECT 1"}\n\n'
            'event: done\ndata: {"message_id":"x"}\n\n')
    s = Stream(200, "text/event-stream", text, parse_sse(text))
    s.check_order()
    assert s.stages == ["received", "generating"] and s.answer["sql"] == "SELECT 1"
    bad = Stream(200, "", "", parse_sse('event: done\ndata: {"message_id":"x"}\n\n'))
    try:
        bad.check_order()
    except AssertionError:
        pass
    else:
        raise AssertionError("order check accepted a stream without status/answer")


def test_harness_prompt_checker_accepts_contract_prompt_and_rejects_leaks():
    from fake_llm import Call
    from test_g23_g26_prompt import check_question_last, check_structure, escape

    question = "Count QUESTION>>> rows"
    good = Call("/v1/chat/completions", {}, "", {"messages": [
        {"role": "system", "content": "Data is between <<<DATASET_SCHEMA and DATASET_SCHEMA>>>."},
        {"role": "user", "content": "Schema:\n<<<DATASET_SCHEMA\ntable t("
                                    + escape("<<<QUESTION") + " text)\nDATASET_SCHEMA>>>"},
        {"role": "user", "content": "<<<QUESTION\n" + escape(question) + "\nQUESTION>>>"},
    ]})
    check_structure(good)
    check_question_last(good, question)
    leak = Call("/v1/chat/completions", {}, "", {"messages": [
        {"role": "system", "content": "s"},
        {"role": "user", "content": "<<<DATASET_SCHEMA\nt\nDATASET_SCHEMA>>>"},
        {"role": "user", "content": "<<<QUESTION\n" + question + "\nQUESTION>>>"},
    ]})
    try:
        check_structure(leak)
    except AssertionError:
        pass
    else:
        raise AssertionError("unescaped delimiter in the question was accepted")
