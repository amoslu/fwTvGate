from app.models import channel_status


def s(disabled=False, status="unknown", ever_ok=0):
    return {"disabled": disabled, "status": status, "ever_ok": ever_ok}


def test_channel_status():
    assert channel_status(True, [s(status="ok", ever_ok=1)]) == "disabled"
    assert channel_status(False, [s(status="ok", ever_ok=1)]) == "ok"
    assert channel_status(False, [s(disabled=True, status="ok", ever_ok=1)]) == "unknown"
    assert channel_status(False, [s(status="failed")]) == "failed"
    assert channel_status(False, [s()]) == "unknown"
    assert channel_status(False, []) == "unknown"
