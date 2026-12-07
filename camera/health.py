"""
Health tracking and reconnect timing shared by the camera classes.

A camera is "ok" while frames keep arriving. If the device raises an error, or no frame
arrives for FRAME_TIMEOUT seconds (STARTUP_TIMEOUT right after opening), it becomes
"reconnecting": its last frames are dropped so they are never served as current, and it is
closed and reopened with exponential backoff (1, 2, 4 ... up to BACKOFF_MAX seconds), forever,
until it works again or the camera is stopped.
"""

import time

FRAME_TIMEOUT = 5.0      # s without a frame before a running camera is considered dead
STARTUP_TIMEOUT = 15.0   # s allowed for the first frame after (re)opening (an OAK boots slowly)
BACKOFF_START = 1.0
BACKOFF_MAX = 30.0

STATUS_STARTING = "starting"
STATUS_OK = "ok"
STATUS_RECONNECTING = "reconnecting"
STATUS_ERROR = "error"          # permanent: retrying won't help (e.g. undecodable format)
STATUS_STOPPED = "stopped"


class HealthMixin:
    """Expects the class to have self.lock (the frame lock) and to call the _health_* hooks."""

    def _health_init(self):
        self.status = STATUS_STARTING
        self.last_error = None
        self.last_error_time = None
        self.reconnect_count = 0          # successful reopens after a failure
        self.consecutive_failures = 0
        self.last_frame_wall = None       # time.time() of the newest frame (any stream)
        self._last_progress = time.monotonic()   # newest frame, or when the device was opened

    def _health_opened(self):
        """Call (holding self.lock) after the device was (re)opened."""
        if self.consecutive_failures:
            self.reconnect_count += 1
        self._last_progress = time.monotonic()

    def _health_frame(self):
        """Call (holding self.lock) when a frame arrives."""
        if self.status != STATUS_OK and self.consecutive_failures:
            print(f"[{self._label()}] camera recovered after {self.consecutive_failures} failed attempt(s)")
        self.status = STATUS_OK
        self.consecutive_failures = 0
        self._last_progress = time.monotonic()
        self.last_frame_wall = time.time()

    def _health_timed_out(self):
        """True if the device produced nothing for too long (call holding self.lock)."""
        limit = FRAME_TIMEOUT if self.status == STATUS_OK else STARTUP_TIMEOUT
        return time.monotonic() - self._last_progress > limit

    def _health_failure(self, error):
        """Call (holding self.lock) when the device failed. Returns the backoff delay in s."""
        self.status = STATUS_RECONNECTING
        self.last_error = str(error)
        self.last_error_time = time.time()
        self.consecutive_failures += 1
        delay = min(BACKOFF_MAX, BACKOFF_START * 2 ** (self.consecutive_failures - 1))
        print(f"[{self._label()}] camera failure #{self.consecutive_failures}: {error} "
              f"- reconnecting in {delay:g} s")
        return delay

    def _health_fatal(self, error):
        """Call (holding self.lock) for a failure that reconnecting can't fix."""
        self.status = STATUS_ERROR
        self.last_error = str(error)
        self.last_error_time = time.time()
        print(f"[{self._label()}] camera error, not retrying: {error}")

    def health(self):
        with self.lock:
            age = None if self.last_frame_wall is None else round(time.time() - self.last_frame_wall, 2)
            return {
                "status": self.status,
                "last_frame_age_s": age,
                "last_error": self.last_error,
                "last_error_time": self.last_error_time,
                "reconnect_count": self.reconnect_count,
                "consecutive_failures": self.consecutive_failures,
            }

    def is_healthy(self):
        with self.lock:
            return self.status == STATUS_OK

    def _label(self):
        return str(getattr(self, "device_id", None) or getattr(self, "device", "camera"))
