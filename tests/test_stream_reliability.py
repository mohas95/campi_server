"""
The 24/7-stream safeguards in the publish plugin (watchdog, daily reconnect) and the monitor's
memory columns. These run without ffmpeg; the stall tests that need ffmpeg are run by hand.
"""
import csv
import time

import pytest


@pytest.fixture
def publisher(app_module):
    return app_module.plugins.records["publish"].instance


def test_reliability_settings_are_validated(client):
    ok = client.post("/plugins/publish", json={"settings": {"watchdog": True, "watchdog_memory_mb": 800,
                                                            "daily_restart": "03:00"}})
    assert ok.status_code == 200, ok.get_json()
    assert client.post("/plugins/publish", json={"settings": {"daily_restart": "25:00"}}).status_code == 400
    assert client.post("/plugins/publish", json={"settings": {"daily_restart": "3am"}}).status_code == 400
    assert client.post("/plugins/publish", json={"settings": {"watchdog_memory_mb": 10}}).status_code == 400
    client.post("/plugins/publish", json={"settings": {"daily_restart": "off"}})


def test_status_has_the_watchdog_fields(client):
    status = client.get("/plugins/publish").get_json()["status"]
    assert {"lag_s", "ffmpeg_mem_mb", "watchdog"} <= set(status)
    assert status["watchdog"]["restarts"] == 0


def test_daily_reconnect_fires_once_at_its_hour(client, publisher, monkeypatch):
    import plugins.publish.publisher as P
    client.post("/plugins/publish", json={"settings": {"daily_restart": "03:00"}})
    clock = {"t": time.struct_time((2026, 12, 28, 3, 1, 0, 0, 362, 0))}
    monkeypatch.setattr(P.time, "localtime", lambda *a: clock["t"])
    publisher._last_daily = None
    assert not publisher._daily_restart_due(ran_for=10)          # just started: never
    assert publisher._daily_restart_due(ran_for=3600) == "03:00"
    assert not publisher._daily_restart_due(ran_for=3600)        # not twice the same day
    clock["t"] = time.struct_time((2026, 12, 28, 4, 1, 0, 0, 362, 0))
    publisher._last_daily = None
    assert not publisher._daily_restart_due(ran_for=3600)        # another hour
    client.post("/plugins/publish", json={"settings": {"daily_restart": "off"}})
    clock["t"] = time.struct_time((2026, 12, 29, 3, 1, 0, 0, 363, 0))
    assert not publisher._daily_restart_due(ran_for=3600)        # off


def test_several_reconnect_times(client, publisher, monkeypatch):
    import plugins.publish.publisher as P
    assert client.post("/plugins/publish", json={"settings": {"daily_restart": "16:30, 4:00"}}).status_code == 200
    assert publisher.restart_times() == [(4, 0), (16, 30)]
    clock = {"t": None}
    monkeypatch.setattr(P.time, "localtime", lambda *a: clock["t"])
    publisher._last_daily = None
    fired = []
    for day in (28, 29):
        for hh in range(24):
            for mm in range(60):
                clock["t"] = time.struct_time((2026, 12, day, hh, mm, 0, 0, 362, 0))
                due = publisher._daily_restart_due(ran_for=3600)
                if due:
                    fired.append((day, due, hh, mm))
    assert fired == [(28, "04:00", 4, 0), (28, "16:30", 16, 30), (29, "04:00", 4, 0), (29, "16:30", 16, 30)]
    for bad in ("25:00", "3am", "04:00,", "04:60", "04:00; 16:00"):
        r = client.post("/plugins/publish", json={"settings": {"daily_restart": bad}})
        assert r.status_code == 400 and "like 04:00" in r.get_json()["error"], bad
    client.post("/plugins/publish", json={"settings": {"daily_restart": "off"}})
    assert publisher.restart_times() == []


def test_a_watchdog_restart_is_recorded(publisher):
    before = publisher._status["watchdog"]["restarts"]
    publisher._watchdog_restart("a test")
    w = publisher._status["watchdog"]
    assert w["restarts"] == before + 1 and w["last_reason"] == "a test" and w["last_time"]
    assert publisher._reload.is_set()
    publisher._reload.clear()
    publisher._by_watchdog = False


def test_monitor_records_helper_memory(app_module):
    from plugins.monitor import sampler
    from plugins.monitor.monitor import FIELDS
    assert {"ffmpeg_rss_mb", "mediamtx_rss_mb"} <= set(FIELDS)
    mem = sampler.helper_memory()
    assert set(mem) == {"ffmpeg_mb", "mediamtx_mb"}


def test_an_old_monitor_log_gets_the_new_columns(app_module, tmp_path):
    from plugins.monitor.monitor import FIELDS
    monitor = app_module.plugins.records["monitor"].instance
    old = [f for f in FIELDS if f not in ("ffmpeg_rss_mb", "mediamtx_rss_mb")]
    path = tmp_path / "2026-12-26.csv"
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(old)
        w.writerow(["1" if i == 0 else "" for i in range(len(old))])
    monitor._upgrade_log(path)
    with open(path, newline="") as f:
        rows = list(csv.reader(f))
    assert rows[0] == FIELDS and len(rows) == 2 and rows[1][0] == "1"


def test_ffmpeg_is_stopped_with_ctrl_c(publisher):
    """No -shortest (it made the hardware encoder lose microphone sound): closing the video
    doesn't end ffmpeg, so it's stopped with SIGINT, which still closes the stream properly."""
    import signal

    class FakeProc:
        pid, done, calls = 1, False, []

        def poll(self):
            return 0 if self.done else None

        class stdin:  # noqa: N801
            @staticmethod
            def close():
                FakeProc.calls.append("close")

        def send_signal(self, sig):
            self.calls.append(sig)
            self.done = True

        def wait(self, timeout=None):
            self.calls.append("wait")
            return 0

        def kill(self):
            self.calls.append("kill")

    proc = FakeProc()
    publisher._proc = proc
    publisher._kill_ffmpeg()
    assert proc.calls == ["close", signal.SIGINT, "wait"]


def test_ffmpeg_cant_outlive_campi(app_module, monkeypatch):
    """ffmpeg is started under setpriv --pdeathsig, so the kernel stops it if campi dies."""
    import shutil

    import plugins.publish.publisher as P
    monkeypatch.setattr(P, "_GUARD", None)
    if shutil.which("setpriv"):
        assert P.parent_death_guard() == ["setpriv", "--pdeathsig", "TERM", "--"]
    monkeypatch.setattr(P, "_GUARD", None)
    monkeypatch.setattr(P.shutil, "which", lambda name: None)
    assert P.parent_death_guard() == []                 # no setpriv: ffmpeg starts as before
    monkeypatch.setattr(P, "_GUARD", None)
