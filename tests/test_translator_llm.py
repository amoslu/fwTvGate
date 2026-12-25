import json

import httpx
import pytest

from app.config import Config
from app.translator import (
    SYSTEM_PROMPT,
    LLMError,
    LlmClient,
    translate_missing,
)

_open_clients: list[httpx.AsyncClient] = []


@pytest.fixture(autouse=True)
async def _close_llm_clients():
    yield
    for client in _open_clients:
        await client.aclose()
    _open_clients.clear()


def make_llm(handler, batch_size=50):
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    _open_clients.append(client)
    return LlmClient("http://llm/v1", "key", "model-x", client, batch_size=batch_size)


def ok_response(names, mapping=None):
    content = json.dumps(mapping or {n: "译-" + n for n in names}, ensure_ascii=False)
    return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})


async def test_success_stores_llm_translations(conn):
    seen = []

    def handler(req):
        body = json.loads(req.content)
        assert body["model"] == "model-x"
        assert req.headers["authorization"] == "Bearer key"
        names = json.loads(body["messages"][1]["content"])
        seen.append(names)
        return ok_response(names)

    out = await translate_missing(conn, ["Show A", "show a", "CCTV-1"], make_llm(handler))
    # CCTV-1 词典命中，不送 LLM；同 key 只翻一次
    assert seen == [["Show A"]]
    assert out == {"missing": 1, "translated": 1, "failed": 0, "skipped": 0}
    row = conn.execute(
        "SELECT name_en, name_zh, source FROM translations WHERE name_key='show a'"
    ).fetchone()
    assert tuple(row) == ("Show A", "译-Show A", "llm")
    row = conn.execute(
        "SELECT name_zh, source FROM translations WHERE name_key='cctv-1'"
    ).fetchone()
    assert tuple(row) == ("央视一套", "dict")


async def test_batch_split(conn):
    calls = []

    def handler(req):
        calls.append(len(json.loads(json.loads(req.content)["messages"][1]["content"])))
        return ok_response(json.loads(json.loads(req.content)["messages"][1]["content"]))

    names = [f"Channel {i}" for i in range(51)]
    out = await translate_missing(conn, names, make_llm(handler))
    assert calls == [50, 1] and out["translated"] == 51


async def test_custom_batch_size(conn):
    calls = []

    def handler(req):
        names = json.loads(json.loads(req.content)["messages"][1]["content"])
        calls.append(len(names))
        return ok_response(names)

    out = await translate_missing(
        conn, ["One TV", "Two TV", "Three TV"], make_llm(handler, batch_size=2)
    )
    assert calls == [2, 1]
    assert out == {"missing": 3, "translated": 3, "failed": 0, "skipped": 0}


async def test_bad_payload_marks_failure_and_caps_retries(conn):
    calls = []

    def handler(req):
        calls.append(1)
        return httpx.Response(200, json={"choices": [{"message": {"content": "not json"}}]})

    llm = make_llm(handler)
    out1 = await translate_missing(conn, ["Weird TV"], llm)
    assert out1 == {"missing": 1, "translated": 0, "failed": 1, "skipped": 0}
    row = conn.execute(
        "SELECT name_zh, fail_count FROM translations WHERE name_key='weird tv'"
    ).fetchone()
    assert row["name_zh"] is None and row["fail_count"] == 1
    out2 = await translate_missing(conn, ["Weird TV"], llm)
    assert out2["failed"] == 1 and out2["skipped"] == 0
    row = conn.execute(
        "SELECT name_zh, fail_count FROM translations WHERE name_key='weird tv'"
    ).fetchone()
    assert row["name_zh"] is None and row["fail_count"] == 2
    out3 = await translate_missing(conn, ["Weird TV"], llm)  # 第三次跳过
    assert out3["skipped"] == 1 and out3["failed"] == 0 and out3["missing"] == 1
    assert len(calls) == 2


async def test_skipped_key_excluded_from_batch(conn):
    conn.execute(
        "INSERT INTO translations VALUES "
        "('weird tv','Weird TV',NULL,'llm','2026-01-01T00:00:00+00:00',2,NULL)"
    )
    seen = []

    def handler(req):
        names = json.loads(json.loads(req.content)["messages"][1]["content"])
        seen.append(names)
        return ok_response(names)

    out = await translate_missing(conn, ["Weird TV", "Other TV"], make_llm(handler))
    assert seen == [["Other TV"]]
    assert out == {"missing": 2, "translated": 1, "failed": 0, "skipped": 1}


async def test_failure_keeps_existing_non_null_name_zh(conn):
    conn.execute(
        "INSERT INTO translations VALUES "
        "('weird tv','Weird TV',' ','llm','2026-01-01T00:00:00+00:00',0,NULL)"
    )

    def handler(req):
        return httpx.Response(200, json={"choices": [{"message": {"content": "not json"}}]})

    out = await translate_missing(conn, ["Weird TV"], make_llm(handler))
    assert out["failed"] == 1
    row = conn.execute(
        "SELECT name_zh, source, fail_count, last_attempt_at "
        "FROM translations WHERE name_key='weird tv'"
    ).fetchone()
    assert row["name_zh"] == " "
    assert row["source"] == "llm"
    assert row["fail_count"] == 1
    assert row["last_attempt_at"] is not None


async def test_no_llm_just_fills_dict(conn):
    out = await translate_missing(conn, ["CCTV-1"], None)
    assert out == {"missing": 0, "translated": 0, "failed": 0, "skipped": 0}
    assert (
        conn.execute("SELECT name_zh FROM translations WHERE name_key='cctv-1'").fetchone()[0]
        == "央视一套"
    )


async def test_no_llm_reports_missing_unknown(conn):
    out = await translate_missing(conn, ["Unknown Show", "unknown show"], None)
    assert out == {"missing": 1, "translated": 0, "failed": 0, "skipped": 0}


async def test_blank_names_ignored(conn):
    seen = []

    def handler(req):
        names = json.loads(json.loads(req.content)["messages"][1]["content"])
        seen.append(names)
        return ok_response(names)

    out = await translate_missing(conn, ["", "   ", "New Show"], make_llm(handler))
    assert seen == [["New Show"]]
    assert out == {"missing": 1, "translated": 1, "failed": 0, "skipped": 0}


async def test_markdown_fence_accepted(conn):
    content = "```json\n{\"Fence TV\": \"围栏台\"}\n```"

    def handler(req):
        return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})

    out = await translate_missing(conn, ["Fence TV"], make_llm(handler))
    assert out["translated"] == 1
    row = conn.execute(
        "SELECT name_zh, source FROM translations WHERE name_key='fence tv'"
    ).fetchone()
    assert tuple(row) == ("围栏台", "llm")


async def test_plain_markdown_fence_accepted(conn):
    content = "```\n{\"Fence TV\": \"围栏台\"}\n```"

    def handler(req):
        return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})

    out = await translate_missing(conn, ["Fence TV"], make_llm(handler))
    assert out["translated"] == 1


async def test_key_mismatch_is_failure(conn):
    def handler(req):
        return ok_response(["A"], {"B": "错"})

    out = await translate_missing(conn, ["A"], make_llm(handler))
    assert out["failed"] == 1
    row = conn.execute(
        "SELECT name_zh, fail_count FROM translations WHERE name_key='a'"
    ).fetchone()
    assert row["name_zh"] is None and row["fail_count"] == 1


async def test_translate_batch_request_shape_and_strip(conn):
    def handler(req):
        assert req.method == "POST"
        assert str(req.url) == "http://llm/v1/chat/completions"
        body = json.loads(req.content)
        assert body["temperature"] == 0
        assert body["messages"] == [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": json.dumps(["Show A", "CCTV-1"], ensure_ascii=False)},
        ]
        return ok_response(["Show A", "CCTV-1"], {"Show A": " 节目 A ", "CCTV-1": "央视一套"})

    result = await make_llm(handler).translate_batch(["Show A", "CCTV-1"])
    assert result == {"Show A": "节目 A", "CCTV-1": "央视一套"}


async def test_non_2xx_raises_llm_error():
    def handler(req):
        return httpx.Response(500, json={"error": "boom"})

    with pytest.raises(LLMError):
        await make_llm(handler).translate_batch(["A"])


async def test_network_error_raises_llm_error():
    def handler(req):
        raise httpx.ConnectError("boom", request=req)

    with pytest.raises(LLMError):
        await make_llm(handler).translate_batch(["A"])


async def test_malformed_base_url_raises_llm_error_and_records_failure(conn):
    client = httpx.AsyncClient(transport=httpx.MockTransport(lambda req: httpx.Response(200)))
    _open_clients.append(client)
    llm = LlmClient("http://[bad-ipv6]", "key", "model-x", client)

    with pytest.raises(LLMError):
        await llm.translate_batch(["A"])

    out = await translate_missing(conn, ["A"], llm)
    assert out == {"missing": 1, "translated": 0, "failed": 1, "skipped": 0}
    row = conn.execute(
        "SELECT name_zh, fail_count FROM translations WHERE name_key='a'"
    ).fetchone()
    assert row["name_zh"] is None and row["fail_count"] == 1


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"choices": []},
        {"choices": [{"message": {}}]},
        {"choices": [{"message": {"content": 123}}]},
        {"choices": [{"message": {"content": "[]"}}]},
        {"choices": [{"message": {"content": "{\"A\": \"  \"}"}}]},
    ],
)
async def test_malformed_response_payloads_raise_llm_error(payload):
    def handler(req):
        return httpx.Response(200, json=payload)

    with pytest.raises(LLMError):
        await make_llm(handler).translate_batch(["A"])


async def test_from_config():
    client = httpx.AsyncClient(transport=httpx.MockTransport(lambda req: httpx.Response(200)))
    try:
        assert LlmClient.from_config(Config(admin_password="pw"), client) is None
        cfg = Config(
            admin_password="pw",
            llm_base_url="http://llm/v1/",
            llm_api_key="secret",
            llm_model="model-y",
        )
        llm = LlmClient.from_config(cfg, client)
        assert llm is not None
        assert (llm.base_url, llm.api_key, llm.model) == ("http://llm/v1/", "secret", "model-y")
        assert llm.client is client
        assert llm.timeout == 120.0
        assert llm.batch_size == 50
    finally:
        await client.aclose()
