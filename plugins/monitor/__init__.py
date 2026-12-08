"""
Monitor plugin: records the health of the camera, the network, the Pi and campi every minute, so
that problems that build up over time (a slow network after a day, a camera losing frames, heat,
a growing process) can be seen and traced. See docs/PLUGINS.md "The monitor plugin".

What it records (each sample, also written to <data folder>/monitor/<day>.csv):
    camera   delivered frame rate of the selected stream, status, reconnects
    network  Wi-Fi signal, link speed, retried / failed packets, power saving, traffic sent and
             received, loss and round trip of large pings to the router
    Pi       temperature, throttling (power / heat), CPU clock, load, free memory and disk
    campi    threads, memory, open files, open connections

Endpoints (besides the generic /plugins/monitor ones):
    GET  /plugins/monitor/history?hours=24     samples for charts (up to 48 h)
    GET  /plugins/monitor/logs                 the daily CSV logs
    GET  /plugins/monitor/logs/<day>.csv       download one
    POST /plugins/monitor/restart-wifi         turn the Wi-Fi radio off and on (needs sudo)
"""

from campi_plugin import Binary, PluginDefinition

from .monitor import SPEC, Monitor

PLUGIN = PluginDefinition(
    name="monitor",
    title="Monitor",
    description="Records the camera's frame rate, the network, the Pi's health and campi's resources every "
                "minute, with charts and daily logs, to find what slows things down over time.",
    version="1.0",
    create=Monitor,
    settings=SPEC,
    requirements=[
        Binary("iw", description="Wi-Fi details", required=False, hint="sudo apt install iw"),
        Binary("ping", description="network test", required=False, hint="sudo apt install iputils-ping"),
    ],
    panel="panel.js",
    docs="docs/PLUGINS.md",
    default_enabled=True,           # light (one sample a minute) and most useful when always on
)
