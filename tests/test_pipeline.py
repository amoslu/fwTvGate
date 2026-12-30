import json
from datetime import timedelta
from pathlib import Path

import httpx
import pytest

from app import db
from app.fetcher import Fetcher
from app.pipeline import has_successful_run, run_refresh_pipeline
from app.translator import LlmClient
from app.timeutil import now_iso, to_iso, utcnow

_CLIENTS: list[httpx.AsyncClient] = []


@pytest.fixture(autouse=True)
async def _close_clients():
    yield
    for client in _CLIENTS:
        await client.aclose()
    _CLIENTS.clear()


def make_client(handler) -> httpx.AsyncClient:
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    _CLIENTS.append(client)
    return client


CCTV_STREAM = "http://streams.test/cctv1.m3u8"
ALPHA_STREAM = "http://streams.test/alpha.m3u8"

DEFAULT_METADATA = {
    "CN": {"country": "China", "channelCount": 2},
    "HK": {"country": "Hong Kong", "channelCount": 0},
    "TW": {"country": "Taiwan", "channelCount": 0},
}


def channel(nanoid, name, *streams, languages=None, geo_blocked=False):
    return {
        "nanoid": nanoid,
        "name": name,
        "sources": {"streams": list(streams)},
        "languages": list(languages or []),
        "isGeoBlocked": geo_blocked,
    }


DEFAULT_COUNTRIES = {
    "cn": [
        channel("cctv1", "CCTV-1", CCTV_STREAM, languages=["zho"]),
        channel("alpha", "Alpha TV", ALPHA_STREAM),
    ]
}

DEFAULT_STREAMS = {CCTV_STREAM: "#EXTM3U\n", ALPHA_STREAM: 404}


class PipelineHarness:
    """Full fixture wiring mock upstream, mock stream probes and a temp sqlite DB."""

    def __init__(
        self,
        tmp_path: Path,
        *,
        countries_payload=None,
        metadata=None,
        languages_payload=None,
        streams=None,
        m3u_feeds=(),
    ):
        self.db_path = tmp_path / "app.db"
        self.data_dir = tmp_path / "data"
        self.data_dir.mkdir(parents=True, exist_ok=True)
        conn = db.connect(self.db_path)
        try:
            db.init_db(conn)
        finally:
            conn.close()

        self.metadata = DEFAULT_METADATA if metadata is None else metadata
        self.languages_payload = (
            {"zho": {"name": "Chinese"}} if languages_payload is None else languages_payload
        )
        self.countries = DEFAULT_COUNTRIES if countries_payload is None else countries_payload
        self.streams = DEFAULT_STREAMS if streams is None else streams
        self.metadata_status: int | None = None
        self.country_status: dict[str, int] = {}
        self.m3u_feeds = m3u_feeds
        self.m3u_payloads: dict[str, str] = {}
        self.clock = now_iso
        self.probe_calls: list[str] = []

        self._fetch_client = make_client(self._fetch_handler)
        self.probe_client = make_client(self._probe_handler)
        self.fetcher = Fetcher(
            ("http://upstream.test/",), self._fetch_client, retries=2, backoff_seconds=0
        )

    def _fetch_handler(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path in ("/tv/countries_metadata.json", "/tv/languages_metadata.json"):
            if self.metadata_status is not None:
                return httpx.Response(self.metadata_status)
            if path.endswith("countries_metadata.json"):
                return httpx.Response(200, json=self.metadata)
            return httpx.Response(200, json=self.languages_payload)
        prefix = "/tv/countries/"
        if path.startswith(prefix) and path.endswith(".json"):
            cc = path[len(prefix) : -len(".json")]
            status = self.country_status.get(cc)
            if status is not None:
                return httpx.Response(status)
            return httpx.Response(200, json=self.countries.get(cc, []))
        if path in self.m3u_payloads:
            return httpx.Response(200, text=self.m3u_payloads[path])
        return httpx.Response(404)

    def _probe_handler(self, request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        self.probe_calls.append(url)
        target = self.streams.get(url)
        if target is None:
            return httpx.Response(404)
        if isinstance(target, int):
            return httpx.Response(target)
        return httpx.Response(200, text=target)

    async def run(self, *, trigger: str = "manual", llm: LlmClient | None = None):
        return await run_refresh_pipeline(
            db_path=self.db_path,
            data_dir=self.data_dir,
            fetcher=self.fetcher,
            llm=llm,
            probe_client=self.probe_client,
            trigger=trigger,
            now=self.clock,
            m3u_feeds=self.m3u_feeds,
        )

    def query(self, sql, params=()):
        conn = db.connect(self.db_path)
        try:
            return conn.execute(sql, params).fetchall()
        finally:
            conn.close()

    def query_one(self, sql, params=()):
        conn = db.connect(self.db_path)
        try:
            return conn.execute(sql, params).fetchone()
        finally:
            conn.close()

    def query_tuples(self, sql, params=()):
        return [tuple(row) for row in self.query(sql, params)]

    def snapshot(self):
        return {
            "channels": self.query_tuples(
                "SELECT id, nanoid, country, name_en, name_zh, translation_source, "
                "is_geo_blocked, first_seen_at, last_seen_at, removed_at "
                "FROM channels ORDER BY id"
            ),
            "streams": self.query_tuples(
                "SELECT id, url, status, consecutive_failures, ever_ok, last_checked_at, "
                "last_ok_at, last_error FROM streams ORDER BY id"
            ),
            "countries": self.query_tuples(
                "SELECT code, name_en, name_zh, channel_count, enabled, last_fetched_at, "
                "fetch_status FROM countries ORDER BY code"
            ),
        }

    def has_successful_run(self) -> bool:
        conn = db.connect(self.db_path)
        try:
            return has_successful_run(conn)
        finally:
            conn.close()

    def playlist_path(self) -> Path:
        return self.data_dir / "playlist.m3u"


async def test_full_run_ingest_translate_probe_and_playlist(tmp_path):
    h = PipelineHarness(tmp_path)
    assert h.has_successful_run() is False

    summary = await h.run(trigger="manual")

    assert set(summary) == {
        "run_id",
        "status",
        "trigger",
        "countries_fetched",
        "countries_failed",
        "ingest",
        "translation",
        "probe",
        "playlist_bytes",
        "errors",
        "m3u",
    }
    assert summary["status"] == "success"
    assert summary["trigger"] == "manual"
    assert summary["countries_fetched"] == 3
    assert summary["countries_failed"] == []
    assert summary["ingest"] == {"added": 2, "updated": 0, "removed": 0, "skipped": 0}
    assert summary["translation"] == {"missing": 1, "translated": 0, "failed": 0, "skipped": 0}
    assert summary["probe"] == {"checked": 2, "ok": 1, "failed": 1}
    assert summary["errors"] == []

    cctv = h.query_one("SELECT name_zh, translation_source FROM channels WHERE nanoid = 'cctv1'")
    assert tuple(cctv) == ("央视一套", "dict")
    alpha = h.query_one("SELECT name_zh, translation_source FROM channels WHERE nanoid = 'alpha'")
    assert tuple(alpha) == ("Alpha TV", "none")

    cctv_stream = h.query_one(
        "SELECT status, ever_ok, consecutive_failures, last_error FROM streams WHERE url = ?",
        (CCTV_STREAM,),
    )
    assert tuple(cctv_stream) == ("ok", 1, 0, None)
    alpha_stream = h.query_one(
        "SELECT status, ever_ok, consecutive_failures, last_error FROM streams WHERE url = ?",
        (ALPHA_STREAM,),
    )
    assert tuple(alpha_stream) == ("unknown", 0, 1, "http 404")

    playlist = h.playlist_path()
    assert playlist.exists()
    content = playlist.read_text(encoding="utf-8")
    assert content.startswith("#EXTM3U\n")
    assert content.count("#EXTINF") == 1
    assert "央视一套" in content and CCTV_STREAM in content
    assert "Alpha TV" not in content and ALPHA_STREAM not in content
    assert summary["playlist_bytes"] == len(content.encode("utf-8"))

    run = h.query_one("SELECT * FROM refresh_runs WHERE id = ?", (summary["run_id"],))
    assert run["status"] == "success"
    assert run["trigger"] == "manual"
    assert run["started_at"] and run["finished_at"]
    assert run["error"] is None
    assert json.loads(run["summary"]) == summary
    assert h.has_successful_run() is True

    cn = h.query_one(
        "SELECT name_en, name_zh, channel_count, enabled, fetch_status FROM countries WHERE code = 'cn'"
    )
    assert tuple(cn) == ("China", "中国", 2, 1, "ok")
    hk = h.query_one(
        "SELECT name_en, name_zh, channel_count, enabled, fetch_status FROM countries WHERE code = 'hk'"
    )
    assert tuple(hk) == ("Hong Kong", "中国香港", 0, 1, "ok")


async def test_metadata_failure_aborts_and_keeps_data(tmp_path):
    h = PipelineHarness(tmp_path)
    first = await h.run()
    assert first["status"] == "success"
    before = h.snapshot()
    playlist_path = h.playlist_path()
    playlist_path.write_text("#EXTM3U\nsentinel\n", encoding="utf-8")
    probe_calls_after_first = sorted(h.probe_calls)

    h.metadata_status = 500
    second = await h.run(trigger="schedule")

    assert second["status"] == "failed"
    assert second["trigger"] == "schedule"
    assert second["errors"] == ["FetchError: failed to fetch tv/countries_metadata.json"]
    assert second["countries_fetched"] == 0
    assert second["countries_failed"] == []
    assert second["ingest"] == {"added": 0, "updated": 0, "removed": 0, "skipped": 0}
    assert second["translation"] == {"missing": 0, "translated": 0, "failed": 0, "skipped": 0}
    assert second["probe"] == {"checked": 0, "ok": 0, "failed": 0}
    assert second["playlist_bytes"] == 0

    assert h.snapshot() == before
    assert playlist_path.read_text(encoding="utf-8") == "#EXTM3U\nsentinel\n"
    assert sorted(h.probe_calls) == probe_calls_after_first

    run = h.query_one("SELECT * FROM refresh_runs WHERE id = ?", (second["run_id"],))
    assert run["status"] == "failed"
    assert run["error"] == "FetchError: failed to fetch tv/countries_metadata.json"
    assert json.loads(run["summary"]) == second
    assert h.has_successful_run() is True


async def test_country_failure_keeps_old_data_and_marks_partial(tmp_path):
    h = PipelineHarness(tmp_path)
    first = await h.run()
    assert first["status"] == "success"
    cn_channels_before = h.query_tuples(
        "SELECT nanoid, name_en, name_zh, translation_source, last_seen_at, removed_at "
        "FROM channels WHERE country = 'cn' ORDER BY nanoid"
    )
    first_cn = h.query_one("SELECT last_fetched_at FROM countries WHERE code = 'cn'")
    probe_calls_after_first = sorted(h.probe_calls)

    base = utcnow()
    later = to_iso(base + timedelta(hours=1))
    h.clock = lambda: later
    h.country_status["cn"] = 500
    second = await h.run()

    assert second["status"] == "partial"
    assert second["countries_failed"] == ["cn"]
    assert second["countries_fetched"] == 2
    assert any("cn" in err for err in second["errors"])
    assert second["probe"] == {"checked": 0, "ok": 0, "failed": 0}

    cn = h.query_one("SELECT fetch_status, last_fetched_at FROM countries WHERE code = 'cn'")
    assert cn["fetch_status"] == "error"
    assert cn["last_fetched_at"] == later
    assert cn["last_fetched_at"] != first_cn["last_fetched_at"]
    assert (
        h.query_tuples(
            "SELECT nanoid, name_en, name_zh, translation_source, last_seen_at, removed_at "
            "FROM channels WHERE country = 'cn' ORDER BY nanoid"
        )
        == cn_channels_before
    )
    assert sorted(h.probe_calls) == probe_calls_after_first

    playlist = h.playlist_path().read_text(encoding="utf-8")
    assert "央视一套" in playlist and CCTV_STREAM in playlist
    assert ALPHA_STREAM not in playlist
    assert second["playlist_bytes"] == len(playlist.encode("utf-8"))

    run = h.query_one("SELECT * FROM refresh_runs WHERE id = ?", (second["run_id"],))
    assert run["status"] == "partial"
    assert "cn" in run["error"]
    assert json.loads(run["summary"]) == second
    assert h.has_successful_run() is True


async def test_invalid_country_payload_treated_as_failure(tmp_path):
    h = PipelineHarness(tmp_path)
    first = await h.run()
    assert first["status"] == "success"
    channels_before = h.query_tuples(
        "SELECT id, nanoid, country, name_en, name_zh, translation_source, last_seen_at, removed_at "
        "FROM channels WHERE country = 'cn' ORDER BY id"
    )
    playlist_before = h.playlist_path().read_text(encoding="utf-8")

    h.countries = {"cn": {"bad": True}}
    second = await h.run()

    assert second["status"] == "partial"
    assert second["countries_failed"] == ["cn"]
    assert any("InvalidPayloadError" in err for err in second["errors"])
    cn = h.query_one("SELECT fetch_status FROM countries WHERE code = 'cn'")
    assert cn["fetch_status"] == "error"
    assert (
        h.query_tuples(
            "SELECT id, nanoid, country, name_en, name_zh, translation_source, last_seen_at, removed_at "
            "FROM channels WHERE country = 'cn' ORDER BY id"
        )
        == channels_before
    )
    playlist_after = h.playlist_path().read_text(encoding="utf-8")
    assert playlist_after == playlist_before
    assert "央视一套" in playlist_after and CCTV_STREAM in playlist_after


async def test_llm_failure_does_not_block_refresh(tmp_path):
    def llm_handler(request):
        return httpx.Response(200, json={"choices": [{"message": {"content": "not json"}}]})

    llm = LlmClient("http://llm.test/v1", "key", "model-x", make_client(llm_handler))
    zeta_stream = "http://streams.test/zeta.m3u8"
    h = PipelineHarness(
        tmp_path,
        countries_payload={"cn": [channel("zeta", "Zeta TV", zeta_stream)]},
        metadata={"CN": {"country": "China", "channelCount": 1}},
        streams={zeta_stream: "#EXTM3U\n"},
    )

    summary = await h.run(llm=llm)

    assert summary["status"] == "success"
    assert summary["translation"] == {"missing": 1, "translated": 0, "failed": 1, "skipped": 0}
    assert summary["errors"] == []
    channel_row = h.query_one(
        "SELECT name_zh, translation_source FROM channels WHERE nanoid = 'zeta'"
    )
    assert tuple(channel_row) == ("Zeta TV", "none")
    translation_row = h.query_one(
        "SELECT name_zh, fail_count FROM translations WHERE name_key = 'zeta tv'"
    )
    assert translation_row["name_zh"] is None and translation_row["fail_count"] == 1
    playlist = h.playlist_path().read_text(encoding="utf-8")
    assert "Zeta TV" in playlist and zeta_stream in playlist


async def test_malformed_stream_url_does_not_abort_refresh(tmp_path):
    bad_stream = "http://[bad-ipv6]/x"
    good_stream = "http://streams.test/good.m3u8"
    h = PipelineHarness(
        tmp_path,
        countries_payload={
            "cn": [
                channel("good", "Good TV", good_stream),
                channel("bad", "Bad TV", bad_stream),
            ]
        },
        metadata={"CN": {"country": "China", "channelCount": 2}},
        streams={good_stream: "#EXTM3U\n"},
    )

    summary = await h.run()

    assert summary["status"] == "success"
    assert summary["errors"] == []
    assert summary["playlist_bytes"] > 0
    assert summary["probe"] == {"checked": 2, "ok": 1, "failed": 1}

    good_row = h.query_one(
        "SELECT status, ever_ok, consecutive_failures, last_error FROM streams WHERE url = ?",
        (good_stream,),
    )
    assert tuple(good_row) == ("ok", 1, 0, None)

    bad_row = h.query_one(
        "SELECT status, consecutive_failures, last_error, last_checked_at, latency_ms "
        "FROM streams WHERE url = ?",
        (bad_stream,),
    )
    assert bad_row["status"] == "unknown"
    assert bad_row["consecutive_failures"] == 1
    assert bad_row["last_error"] == "invalid url"
    assert bad_row["last_checked_at"] is not None
    assert bad_row["latency_ms"] is None

    playlist = h.playlist_path().read_text(encoding="utf-8")
    assert "Good TV" in playlist and good_stream in playlist
    assert bad_stream not in playlist


async def test_llm_malformed_base_url_does_not_block_refresh(tmp_path):
    llm = LlmClient(
        "http://[bad-ipv6]",
        "key",
        "model-x",
        make_client(lambda request: httpx.Response(200)),
    )
    zeta_stream = "http://streams.test/zeta.m3u8"
    h = PipelineHarness(
        tmp_path,
        countries_payload={"cn": [channel("zeta", "Zeta TV", zeta_stream)]},
        metadata={"CN": {"country": "China", "channelCount": 1}},
        streams={zeta_stream: "#EXTM3U\n"},
    )

    summary = await h.run(llm=llm)

    assert summary["status"] == "success"
    assert summary["translation"] == {"missing": 1, "translated": 0, "failed": 1, "skipped": 0}
    assert summary["errors"] == []
    channel_row = h.query_one(
        "SELECT name_zh, translation_source FROM channels WHERE nanoid = 'zeta'"
    )
    assert tuple(channel_row) == ("Zeta TV", "none")
    playlist = h.playlist_path().read_text(encoding="utf-8")
    assert "Zeta TV" in playlist and zeta_stream in playlist


async def test_probe_ttl_skips_fresh_streams_on_second_run(tmp_path):
    h = PipelineHarness(tmp_path)
    first = await h.run()
    assert first["status"] == "success"
    assert first["probe"] == {"checked": 2, "ok": 1, "failed": 1}
    probe_calls_after_first = sorted(h.probe_calls)

    second = await h.run()

    assert second["status"] == "success"
    assert second["probe"] == {"checked": 0, "ok": 0, "failed": 0}
    assert second["ingest"] == {"added": 0, "updated": 2, "removed": 0, "skipped": 0}
    assert sorted(h.probe_calls) == probe_calls_after_first


async def test_languages_metadata_must_be_object(tmp_path):
    h = PipelineHarness(tmp_path, languages_payload=[])

    summary = await h.run()

    assert summary["status"] == "failed"
    assert summary["errors"] == ["InvalidPayloadError: languages metadata must be an object"]
    assert summary["countries_fetched"] == 0
    assert h.query_one("SELECT COUNT(*) FROM channels")[0] == 0
    assert h.query_one("SELECT COUNT(*) FROM streams")[0] == 0
    assert h.playlist_path().exists() is False
    assert h.has_successful_run() is False


async def test_unexpected_exception_marks_run_failed_without_raising(tmp_path):
    h = PipelineHarness(tmp_path)

    def boom(request):
        raise RuntimeError("boom")

    h.probe_client = make_client(boom)
    summary = await h.run()

    assert summary["status"] == "failed"
    assert summary["errors"] == ["RuntimeError: boom"]
    assert summary["ingest"] == {"added": 2, "updated": 0, "removed": 0, "skipped": 0}
    assert summary["translation"] == {"missing": 1, "translated": 0, "failed": 0, "skipped": 0}
    assert summary["probe"] == {"checked": 0, "ok": 0, "failed": 0}
    assert summary["playlist_bytes"] == 0
    assert h.playlist_path().exists() is False

    run = h.query_one(
        "SELECT status, error, summary FROM refresh_runs WHERE id = ?", (summary["run_id"],)
    )
    assert run["status"] == "failed"
    assert run["error"] == "RuntimeError: boom"
    assert json.loads(run["summary"]) == summary
    assert h.has_successful_run() is False


def test_has_successful_run_statuses(tmp_path):
    conn = db.connect(tmp_path / "runs.db")
    try:
        db.init_db(conn)
        assert has_successful_run(conn) is False
        for status in ("failed", "running"):
            conn.execute(
                "INSERT INTO refresh_runs(trigger, started_at, status) VALUES ('manual', 'T', ?)",
                (status,),
            )
        conn.commit()
        assert has_successful_run(conn) is False
        conn.execute(
            "INSERT INTO refresh_runs(trigger, started_at, status) VALUES ('manual', 'T', 'partial')"
        )
        conn.commit()
        assert has_successful_run(conn) is True
    finally:
        conn.close()


async def test_collect_feed_merges_creates_filters_and_plays(tmp_path):
    from app.m3u import M3UFeed
    m3u_text = (
        "#EXTM3U\n"
        '#EXTINF:-1 tvg-name="CCTV1" group-title="央视频道",CCTV-1\n'
        "http://streams.test/m3u-cctv1.m3u8\n"
        '#EXTINF:-1 tvg-name="NEWTV" group-title="港澳台频道",NEWTV\n'
        "http://streams.test/m3u-newtv.m3u8\n"
        '#EXTINF:-1 tvg-name="CNY2024" group-title="其他频道",春晚2024\n'
        "http://streams.test/vod.mp4\n"
        '#EXTINF:-1 tvg-name="YT" group-title="其他频道",YT\n'
        "https://www.youtube.com/watch?v=x\n"
        '#EXTINF:-1 tvg-name="🔴" group-title="其他频道",🔴\n'
        "http://streams.test/sym.m3u8\n"
    )
    h = PipelineHarness(
        tmp_path,
        streams={CCTV_STREAM: "#EXTM3U\n", ALPHA_STREAM: "#EXTM3U\n",
                 "http://streams.test/m3u-cctv1.m3u8": "#EXTM3U\n",
                 "http://streams.test/m3u-newtv.m3u8": "#EXTM3U\n"},
        m3u_feeds=(M3UFeed("collect", ("http://upstream.test/",), "collect.m3u"),),
    )
    h.m3u_payloads = {"/collect.m3u": m3u_text}
    summary = await h.run(trigger="manual")
    assert summary["status"] == "success"
    assert summary["m3u"]["feeds_ok"] == 1 and summary["m3u"]["feeds_failed"] == []
    assert summary["m3u"]["entries"] == 5
    assert (summary["m3u"]["filtered_vod"], summary["m3u"]["filtered_youtube"], summary["m3u"]["filtered_invalid"]) == (1, 1, 1)
    assert (summary["m3u"]["created"], summary["m3u"]["merged"]) == (1, 1)
    # CCTV-1 频道合并了 famelack 与 collect 两条线路
    cctv = h.query_one("SELECT id FROM channels WHERE name_en='CCTV-1'")
    assert h.query("SELECT COUNT(*) c FROM channel_streams WHERE channel_id=?", (cctv["id"],))[0]["c"] == 2
    playlist = h.playlist_path().read_text(encoding="utf-8")
    assert "group-title=\"中国\"" in playlist and "group-title=\"港澳台频道\"" in playlist
    assert "http://streams.test/m3u-newtv.m3u8" in playlist
    assert "春晚2024" not in playlist and "youtube" not in playlist


async def test_metadata_failure_with_m3u_success_is_partial_and_updates_playlist(tmp_path):
    from app.m3u import M3UFeed
    h = PipelineHarness(
        tmp_path,
        streams={"http://streams.test/m3u-newtv.m3u8": "#EXTM3U\n"},
        m3u_feeds=(M3UFeed("collect", ("http://upstream.test/",), "collect.m3u"),),
    )
    await h.run()
    h.metadata_status = 500
    h.m3u_payloads = {"/collect.m3u": '#EXTM3U\n#EXTINF:-1 tvg-name="NEWTV" group-title="港澳台频道",NEWTV\nhttp://streams.test/m3u-newtv.m3u8\n'}
    summary = await h.run()
    assert summary["status"] == "partial"
    assert summary["m3u"]["feeds_ok"] == 1
    assert "港澳台频道" in h.playlist_path().read_text(encoding="utf-8")


async def test_feed_failure_keeps_old_links_and_marks_partial(tmp_path):
    from app.m3u import M3UFeed
    feeds = (M3UFeed("collect", ("http://upstream.test/",), "collect.m3u"),
             M3UFeed("herbert:cn", ("http://upstream.test/",), "herbert-cn.m3u"))
    h = PipelineHarness(
        tmp_path,
        streams={"http://streams.test/a.m3u8": "#EXTM3U\n", "http://streams.test/b.m3u8": "#EXTM3U\n"},
        m3u_feeds=feeds,
    )
    h.m3u_payloads = {
        "/collect.m3u": '#EXTM3U\n#EXTINF:-1 tvg-name="A" group-title="央视频道",A\nhttp://streams.test/a.m3u8\n',
        "/herbert-cn.m3u": '#EXTM3U\n#EXTINF:-1 tvg-name="B" group-title="其它",B\nhttp://streams.test/b.m3u8\n',
    }
    await h.run()
    # 第二轮 collect 500，herbert 正常空列表；A 的旧线路必须保留
    h.m3u_payloads = {"/herbert-cn.m3u": "#EXTM3U\n"}
    orig = h._fetch_handler
    def handler(req):
        if req.url.path == "/collect.m3u":
            return httpx.Response(500)
        return orig(req)
    h._fetch_client = make_client(handler)
    h.fetcher = Fetcher(("http://upstream.test/",), h._fetch_client, retries=2, backoff_seconds=0)
    summary = await h.run()
    assert summary["status"] == "partial"
    assert summary["m3u"]["feeds_failed"] == ["collect"]
    assert h.query("SELECT removed_at FROM channels WHERE name_en='A'")[0]["removed_at"] is None
    assert h.query("SELECT removed_at FROM channels WHERE name_en='B'")[0]["removed_at"] is not None


async def test_m3u_channel_names_not_sent_to_llm(tmp_path):
    from app.m3u import M3UFeed
    sent_names = []
    def llm_handler(request):
        body = json.loads(request.content)
        sent_names.extend(json.loads(body["messages"][1]["content"]))
        return httpx.Response(200, json={"choices": [{"message": {"content": "{}"}}]})
    llm = LlmClient("http://llm.test/v1", "key", "model-x", make_client(llm_handler))
    h = PipelineHarness(
        tmp_path,
        countries_payload={"cn": [channel("zeta", "Zeta TV", "http://streams.test/z.m3u8")]},
        metadata={"CN": {"country": "China", "channelCount": 1}},
        streams={"http://streams.test/z.m3u8": "#EXTM3U\n", "http://streams.test/m.m3u8": "#EXTM3U\n"},
        m3u_feeds=(M3UFeed("collect", ("http://upstream.test/",), "collect.m3u"),),
    )
    h.m3u_payloads = {"/collect.m3u": '#EXTM3U\n#EXTINF:-1 tvg-name="OnlyM3U" group-title="央视频道",OnlyM3U\nhttp://streams.test/m.m3u8\n'}
    summary = await h.run(llm=llm)
    assert summary["status"] == "success"
    assert sent_names == ["Zeta TV"]


async def test_m3u_parse_error_keeps_old_data_and_marks_partial(tmp_path):
    from app.m3u import M3UFeed
    h = PipelineHarness(
        tmp_path,
        streams={"http://streams.test/a.m3u8": "#EXTM3U\n"},
        m3u_feeds=(M3UFeed("collect", ("http://upstream.test/",), "collect.m3u"),),
    )
    h.m3u_payloads = {
        "/collect.m3u": '#EXTM3U\n#EXTINF:-1 tvg-name="A" group-title="央视频道",A\nhttp://streams.test/a.m3u8\n',
    }
    first = await h.run()
    assert first["status"] == "success"

    h.m3u_payloads = {"/collect.m3u": "not an m3u playlist\n"}
    summary = await h.run()

    assert summary["status"] == "partial"
    assert summary["m3u"]["feeds_ok"] == 0
    assert summary["m3u"]["feeds_failed"] == ["collect"]
    assert any("m3u feed collect: M3UParseError" in err for err in summary["errors"])
    assert h.query("SELECT removed_at FROM channels WHERE name_en='A'")[0]["removed_at"] is None
    assert "http://streams.test/a.m3u8" in h.playlist_path().read_text(encoding="utf-8")
