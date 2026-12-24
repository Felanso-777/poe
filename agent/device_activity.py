"""Optional Windows input presence totals. Never record individual inputs."""

import ctypes
import threading


class _LastInput(ctypes.Structure):
    _fields_ = [("size", ctypes.c_uint32), ("tick", ctypes.c_uint32)]


def _recent_input() -> bool:
    info = _LastInput()
    info.size = ctypes.sizeof(info)
    if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(info)):
        raise ctypes.WinError()
    # Both Windows counters wrap after 2**32 milliseconds.
    elapsed = (ctypes.windll.kernel32.GetTickCount() - info.tick) & 0xFFFFFFFF
    return elapsed < 10_000


class DeviceActivity:
    """Sample the preceding ten seconds only after a full interval of consent."""

    def __init__(self):
        self._done = threading.Event()
        self._thread = threading.Thread(target=self._sample, daemon=True)
        self._active = self._total = 0

    def start(self):
        self._thread.start()

    def _sample(self):
        while not self._done.wait(10):
            try:
                active = _recent_input()
            except (OSError, AttributeError):
                continue  # Missing data must not count as inactivity.
            self._active += int(active)
            self._total += 1

    def stop(self) -> tuple[int, int]:
        self._done.set()
        self._thread.join()
        return self._active, self._total
