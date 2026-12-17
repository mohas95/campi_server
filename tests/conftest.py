"""
Shared set-up. campi keeps its state in module globals (app.py), so the tests import it once,
with its configuration and data folders in a temporary directory, and run in file order:
test_server.py checks the server with no camera, then with the fake camera (fake_camera.py).
"""
import json
import os
import sys
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

_tmp = Path(tempfile.mkdtemp(prefix="campi-test-"))
os.environ["CAMPI_CONFIG_DIR"] = str(_tmp / "config")
os.environ["CAMPI_DATA_DIR"] = str(_tmp / "data")

# The monitor plugin is on from the first start, and pings the router every sample. Test machines
# often can't ping out, and shutting down would wait for the ping, so the tests turn that part off.
(_tmp / "config" / "plugins" / "monitor").mkdir(parents=True)
(_tmp / "config" / "plugins" / "monitor" / "settings.json").write_text(
    json.dumps({"enabled": True, "settings": {"ping_target": ""}}))


@pytest.fixture(scope="session")
def app_module():
    import fake_camera
    import utils
    utils.list_available_devices = lambda **_: {}      # no DepthAI scan (slow, needs USB)
    import app
    app.list_available_devices = lambda **_: {}
    yield app
    # stop the camera and the plugins' threads
    try:
        if app.selected_camera is not None:
            app.selected_camera.stop()
        app.plugins.shutdown()
    except Exception:
        pass
    _ = fake_camera


@pytest.fixture(scope="session")
def client(app_module):
    return app_module.app.test_client()


@pytest.fixture(scope="session")
def data_dir():
    return _tmp / "data"
