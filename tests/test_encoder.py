"""
The publish plugin's "encoder" setting and the hardware encoder detection (plugins/publish/hwenc.py).
No Raspberry Pi needed: the codec driver's sysfs entry is faked, and the test encode is replaced.
"""
import pytest


@pytest.fixture
def hwenc():
    from plugins.publish import hwenc
    hwenc.forget()
    yield hwenc
    hwenc.forget()


@pytest.fixture
def publisher(app_module):
    return app_module.plugins.records["publish"].instance


def fake_chip(tmp_path):
    for name, text in (("video0", "USB Camera"), ("video11", "bcm2835-codec-encode")):
        (tmp_path / name).mkdir()
        (tmp_path / name / "name").write_text(text + "\n")
    return tmp_path


def test_no_chip_no_hardware(hwenc, tmp_path):
    r = hwenc.probe(sysfs=tmp_path / "missing")
    assert not r["available"] and "no hardware" in r["reason"]


def test_the_chip_is_found_by_its_name(hwenc, tmp_path):
    assert hwenc.find_device(fake_chip(tmp_path)) == "/dev/video11"


def test_a_working_chip_is_available(hwenc, tmp_path, monkeypatch):
    monkeypatch.setattr(hwenc, "has_codec", lambda *a: True)
    monkeypatch.setattr(hwenc, "test_encode", lambda *a, **k: (True, "ok"))
    r = hwenc.probe(sysfs=fake_chip(tmp_path))
    assert r == {"available": True, "device": "/dev/video11", "extra": [], "reason": ""}


def test_headers_sent_once_are_repeated_with_dump_extra(hwenc, tmp_path, monkeypatch):
    monkeypatch.setattr(hwenc, "has_codec", lambda *a: True)
    monkeypatch.setattr(hwenc, "test_encode",
                        lambda ffmpeg, codec, extra=(), **k: (True, "ok") if extra else (False, "headers once only"))
    r = hwenc.probe(sysfs=fake_chip(tmp_path))
    assert r["available"] and r["extra"] == hwenc.REPEAT_HEADERS


def test_keyframes_and_headers_are_counted(hwenc):
    stream = b"\x00\x00\x01\x67sps\x00\x00\x01\x68pps\x00\x00\x01\x65idr\x00\x00\x01\x41p\x00\x00\x01\x67\x00\x00\x01\x65"
    assert hwenc.nal_counts(stream) == (2, 2)


def test_the_setting_is_validated(client):
    assert client.post("/plugins/publish", json={"settings": {"encoder": "gpu"}}).status_code == 400
    assert client.post("/plugins/publish", json={"settings": {"encoder": "software"}}).status_code == 200


def _no_hardware(hwenc, monkeypatch):
    monkeypatch.setattr(hwenc, "probe", lambda *a, **k: {"available": False, "device": None, "extra": [],
                                                         "reason": "this Pi has no hardware H.264 encoder"})


def _hardware(hwenc, monkeypatch):
    monkeypatch.setattr(hwenc, "probe", lambda *a, **k: {"available": True, "device": "/dev/video11",
                                                         "extra": [], "reason": ""})


def test_hardware_without_one_is_an_error(client, publisher, hwenc, monkeypatch):
    _no_hardware(hwenc, monkeypatch)
    client.post("/plugins/publish", json={"settings": {"encoder": "hardware", "size": "1280x720", "fps": 30}})
    with pytest.raises(ValueError, match="no hardware"):
        publisher._video_encoder(publisher.ctx.settings, 1280, 720, 30, 2500)


def test_auto_without_one_uses_software(client, publisher, hwenc, monkeypatch):
    _no_hardware(hwenc, monkeypatch)
    client.post("/plugins/publish", json={"settings": {"encoder": "auto"}})
    args = publisher._video_encoder(publisher.ctx.settings, 1280, 720, 30, 2500)
    assert args[args.index("-c:v") + 1] == "libx264"
    assert publisher._status["encoder"]["kind"] == "software"
    assert "no hardware" in publisher._status["encoder"]["detail"]


def test_auto_with_one_uses_it(client, publisher, hwenc, monkeypatch):
    _hardware(hwenc, monkeypatch)
    publisher._hw_failed = None
    client.post("/plugins/publish", json={"settings": {"encoder": "auto"}})
    args = publisher._video_encoder(publisher.ctx.settings, 1280, 720, 30, 2500)
    assert args[args.index("-c:v") + 1] == "h264_v4l2m2m"
    assert args[args.index("-g") + 1] == "60"                 # a keyframe every 2 s
    assert "-preset" not in args
    # too much for it: auto goes to software, hardware is an error
    assert publisher._video_encoder(publisher.ctx.settings, 1920, 1080, 60, 6000)[1] == "libx264"
    client.post("/plugins/publish", json={"settings": {"encoder": "hardware"}})
    with pytest.raises(ValueError, match="1080p at 30"):
        publisher._video_encoder(publisher.ctx.settings, 1920, 1080, 60, 6000)
    # after the hardware encoder failed (auto), software until publishing is started again
    client.post("/plugins/publish", json={"settings": {"encoder": "auto"}})
    publisher._hw_failed = "Unknown encoder"
    assert publisher._video_encoder(publisher.ctx.settings, 1280, 720, 30, 2500)[1] == "libx264"
    publisher._hw_failed = None
