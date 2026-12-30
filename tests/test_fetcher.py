import httpx
import pytest

from app.fetcher import FetchError, Fetcher

_CLIENTS: list[httpx.AsyncClient] = []


@pytest.fixture(autouse=True)
async def _close_clients():
    yield
    for client in _CLIENTS:
        await client.aclose()
    _CLIENTS.clear()


async def fetcher_for(handler, bases=("http://primary/", "http://fallback/")):
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    _CLIENTS.append(client)
    return Fetcher(bases, client, backoff_seconds=0)


async def test_success_first_try():
    calls = []

    def handler(req):
        calls.append(str(req.url))
        return httpx.Response(200, json={"ok": 1})

    f = await fetcher_for(handler)
    assert await f.fetch_json("tv/x.json") == {"ok": 1}
    assert calls == ["http://primary/tv/x.json"]


async def test_primary_retries_twice_then_fallback():
    calls = []

    def handler(req):
        calls.append(str(req.url))
        if "primary" in str(req.url):
            return httpx.Response(500)
        return httpx.Response(200, json=[1])

    f = await fetcher_for(handler, bases=("http://primary/",))
    # 单基址：3 次后失败
    with pytest.raises(FetchError):
        await f.fetch_json("tv/c.json")
    assert len(calls) == 3


async def test_primary_exhausted_then_fallback_succeeds():
    calls = []

    def handler(req):
        calls.append(str(req.url))
        if "primary" in str(req.url):
            return httpx.Response(500)
        return httpx.Response(200, json=[1])

    f = await fetcher_for(handler)
    assert await f.fetch_json("tv/c.json") == [1]
    assert calls == [
        "http://primary/tv/c.json",
        "http://primary/tv/c.json",
        "http://primary/tv/c.json",
        "http://fallback/tv/c.json",
    ]


async def test_invalid_json_uses_fallback():
    calls = []

    def handler(req):
        calls.append(str(req.url))
        if "primary" in str(req.url):
            return httpx.Response(200, text="not json")
        return httpx.Response(200, json={"a": 1})

    f = await fetcher_for(handler)
    assert await f.fetch_json("tv/m.json") == {"a": 1}
    assert calls == [
        "http://primary/tv/m.json",
        "http://primary/tv/m.json",
        "http://primary/tv/m.json",
        "http://fallback/tv/m.json",
    ]


async def test_network_error_raises_fetch_error():
    def handler(req):
        raise httpx.ConnectError("boom")

    f = await fetcher_for(handler)
    with pytest.raises(FetchError):
        await f.fetch_country("CN")


async def test_metadata_and_country_helpers_paths():
    calls = []

    def handler(req):
        calls.append(str(req.url))
        if req.url.path.endswith("countries_metadata.json"):
            return httpx.Response(200, json={"CN": {"country": "China"}})
        if req.url.path.endswith("languages_metadata.json"):
            return httpx.Response(200, json={"zho": {"name": "Chinese"}})
        if req.url.path.endswith("countries/cn.json"):
            return httpx.Response(200, json=[{"name": "CCTV"}])
        return httpx.Response(404)

    f = await fetcher_for(handler, bases=("http://primary",))
    assert await f.fetch_countries_metadata() == {"CN": {"country": "China"}}
    assert await f.fetch_languages_metadata() == {"zho": {"name": "Chinese"}}
    assert await f.fetch_country("CN") == [{"name": "CCTV"}]
    assert calls == [
        "http://primary/tv/countries_metadata.json",
        "http://primary/tv/languages_metadata.json",
        "http://primary/tv/countries/cn.json",
    ]


async def test_fetch_text_retries_and_falls_back():
    calls = []

    def handler(req):
        calls.append(str(req.url))
        if "primary" in str(req.url):
            return httpx.Response(500)
        return httpx.Response(200, text="#EXTM3U\n")

    f = await fetcher_for(handler)
    text = await f.fetch_text_from(("http://primary/", "http://fallback/"), "list.m3u")
    assert text == "#EXTM3U\n"
    assert len([c for c in calls if "primary" in c]) == 3
    assert calls[-1] == "http://fallback/list.m3u"


async def test_fetch_text_invalid_utf8_tries_fallback():
    def handler(req):
        if "primary" in str(req.url):
            return httpx.Response(200, content=b"\xff\xfe\xfa")
        return httpx.Response(200, text="ok")

    f = await fetcher_for(handler)
    assert await f.fetch_text_from(("http://primary/", "http://fallback/"), "x.m3u") == "ok"


async def test_fetch_text_all_fail_raises_and_fetch_text_uses_instance_bases():
    def handler(req):
        if str(req.url) == "http://primary/inst.m3u":
            return httpx.Response(200, text="inst")
        return httpx.Response(404)

    f = await fetcher_for(handler)
    assert await f.fetch_text("inst.m3u") == "inst"
    f2 = await fetcher_for(handler, bases=("http://primary/",))
    with pytest.raises(FetchError):
        await f2.fetch_text("missing.m3u")
