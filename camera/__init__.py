import os

# depthai v3 has its own automatic reconnect, on by default. It runs in a depthai thread and
# races with our reconnect (camera/health.py): when the OAK is unplugged, both close the same
# device at once and depthai segfaults (DeviceBase::closeImpl -> DeviceGate::getState),
# killing the whole server. Reconnecting is ours, so turn depthai's off. Must be set before
# depthai is imported; setdefault lets you override it from the environment.
os.environ.setdefault("DEPTHAI_RECONNECT_TIMEOUT", "0")
