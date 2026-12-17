"""
The server end to end, through its HTTP API: first with no camera, then with the fake webcam
from fake_camera.py. Tests run in file order and share one server (see conftest.py).
"""
import io
import json
import time
import zipfile

import numpy as np
import pytest

import fake_camera

CAMERA = {"type": "v4l2", "device_id": fake_camera.FAKE_DEVICE, "codec": "MJPG",
          "resolution": "640x480", "fps": 30}


def wait_for(check, timeout=10.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        result = check()
        if result:
            return result
        time.sleep(0.1)
    raise AssertionError("timed out")


# ---------------------------------------------------------------------------- no camera

def test_pages_load(client):
    for page in ("/", "/settings"):
        r = client.get(page)
        assert r.status_code == 200, page
        assert b"<html" in r.data.lower()


def test_the_icon_is_served(client):
    for name in ("favicon.ico", "icon-192.png", "apple-touch-icon.png"):
        r = client.get(f"/static/{name}")
        assert r.status_code == 200 and len(r.data) > 1000, name
    assert b"/static/favicon.ico" in client.get("/").data
    assert b"/static/favicon.ico" in client.get("/settings").data


def test_server_info_shows_the_version(client):
    from campi_version import __version__
    info = client.get("/server").get_json()
    assert info["version"] == __version__


def test_no_camera_is_a_clear_json_error(client):
    for url in ("/current_config", "/streams", "/streams/default/frame", "/capture"):
        r = client.get(url)
        assert r.status_code == 503, url
        assert "error" in r.get_json(), url


def test_built_in_plugins_load(client):
    info = client.get("/plugins").get_json()
    assert info["api_version"] == 1
    by_name = {p["name"]: p for p in info["plugins"]}
    assert {"publish", "timelapse", "monitor"} <= set(by_name)
    for name, p in by_name.items():
        assert p["loaded"] and not p["error"], (name, p["error"])


def test_plugin_settings_are_validated(client):
    r = client.post("/plugins/timelapse", json={"settings": {"interval_s": 0}})
    assert r.status_code == 400
    assert "minimum" in r.get_json()["error"]
    assert client.post("/plugins/timelapse", data="x").status_code == 400
    assert client.get("/plugins/nope").status_code == 404


def test_the_monitor_ping_can_be_turned_off(client):
    # its description says "empty = off"
    r = client.post("/plugins/monitor", json={"settings": {"ping_target": ""}})
    assert r.status_code == 200, r.get_json()
    assert r.get_json()["settings"]["ping_target"] == ""


def test_built_in_pipelines_are_listed(client):
    pipelines = client.get("/pipelines").get_json()
    assert {"rgbd", "yolo coco", "all cam modules pipeline"} <= set(pipelines)


def test_bad_configurations_are_rejected(client):
    assert client.post("/configure", data="x").status_code == 400
    r = client.post("/configure", json={**CAMERA, "codec": "H264"})
    assert r.status_code == 400
    assert "MJPG" in r.get_json()["error"]


# ---------------------------------------------------------------------------- fake webcam

@pytest.fixture(scope="module")
def camera(client, app_module):
    fake_camera.install()
    r = client.post("/configure", json=CAMERA)
    assert r.status_code == 200, r.get_json()
    wait_for(lambda: client.get("/streams/default/frame").status_code == 200)
    return client


def test_configure_a_webcam(camera):
    cfg = camera.get("/current_config").get_json()
    assert cfg["device_id"] == fake_camera.FAKE_DEVICE
    assert (cfg["width"], cfg["height"], cfg["codec"]) == (640, 480, "MJPG")
    assert cfg["health"]["status"] == "ok"


def test_the_configuration_is_saved_for_the_next_start(camera, app_module):
    saved = json.loads(app_module.CAMERA_CONFIG_PATH.read_text())
    assert saved["device_id"] == fake_camera.FAKE_DEVICE


def test_png_frame_is_lossless(camera):
    import cv2
    r = camera.get("/streams/default/frame")
    assert r.content_type == "image/png"
    img = cv2.imdecode(np.frombuffer(r.data, np.uint8), cv2.IMREAD_UNCHANGED)
    assert img.shape == (480, 640, 3)


def test_raw_frame_has_its_shape_in_the_headers(camera):
    r = camera.get("/raw_frame")
    h = r.headers
    shape = (int(h["X-Height"]), int(h["X-Width"]), int(h["X-Channels"]))
    assert np.frombuffer(r.data, h["X-Dtype"]).reshape(shape).shape == (480, 640, 3)


def test_capture_npz_and_zip(camera):
    z = np.load(io.BytesIO(camera.get("/capture").data), allow_pickle=False)
    meta = json.loads(str(z["metadata"]))
    assert z["image"].shape == (480, 640, 3)
    assert {"capture_time", "camera", "streams", "calibration"} <= set(meta)

    with zipfile.ZipFile(io.BytesIO(camera.get("/capture?format=zip").data)) as zf:
        assert {"image.png", "metadata.json"} <= set(zf.namelist())

    assert camera.get("/capture?format=bmp").status_code == 400


def test_unknown_stream_lists_the_available_ones(camera):
    r = camera.get("/streams/nope/frame")
    assert r.status_code == 404
    assert "image" in r.get_json()["available_streams"]


def test_a_rejected_change_keeps_the_running_camera(camera):
    assert camera.post("/configure", json={**CAMERA, "codec": "H264"}).status_code == 400
    assert camera.get("/current_config").get_json()["health"]["status"] == "ok"
    assert camera.get("/streams/default/frame").status_code == 200


def test_timelapse_saves_captures(camera, data_dir):
    r = camera.post("/plugins/timelapse", json={"settings": {"interval_s": 1}, "enabled": True})
    assert r.status_code == 200, r.get_json()
    try:
        sets = wait_for(lambda: camera.get("/plugins/timelapse/sets").get_json()["sets"])
        files = sets[0]["files"]
        assert any(f.endswith(".png") for f in files) and any(f.endswith(".json") for f in files)
        assert (data_dir / "timelapse" / files[0]).exists()
        r = camera.get(f"/plugins/timelapse/files/{files[0]}")
        assert r.status_code == 200
    finally:
        camera.post("/plugins/timelapse", json={"enabled": False})


def test_the_monitor_stops_promptly_during_a_sample(client, app_module, monkeypatch):
    # stopping while a sample was being taken used to wait for the 15 s join timeout
    import threading
    monitor = app_module.plugins.records["monitor"].instance
    sampling, real = threading.Event(), monitor._sample

    def slow_sample():
        sampling.set()
        time.sleep(1.0)
        return real()

    monkeypatch.setattr(monitor, "_sample", slow_sample)
    assert client.post("/plugins/monitor/stop").status_code == 200
    assert client.post("/plugins/monitor/start").status_code == 200     # samples at once
    assert sampling.wait(5)
    t = time.monotonic()
    assert client.post("/plugins/monitor/stop").status_code == 200
    assert time.monotonic() - t < 5
    client.post("/plugins/monitor/start")
