"""In-memory, per-instance chaos state and fault logic (data-model.md, research.md R10).

A single process-global ``state`` object holds the injected error rate, latency,
and CPU-burn deadline. Validation bounds are enforced here (belt-and-suspenders
alongside FastAPI query validation). The CPU burn runs in a daemon thread that
exits at its deadline or when signalled by ``reset``.
"""

from __future__ import annotations

import random
import threading
import time
from datetime import datetime, timedelta, timezone

# Validation bounds (data-model.md).
RATE_MIN, RATE_MAX = 0.0, 1.0
LATENCY_MIN_MS, LATENCY_MAX_MS = 0, 30_000
CPU_MIN_S, CPU_MAX_S = 0, 300

# Module-level RNG so tests can seed it deterministically.
rng = random.Random()


class ChaosState:
    """Mutable per-instance fault state."""

    def __init__(self) -> None:
        self.error_rate: float = 0.0
        self.latency_ms: int = 0
        self.cpu_burn_until: datetime | None = None
        self._cpu_stop = threading.Event()
        self._cpu_thread: threading.Thread | None = None

    # --- mutation (validated) ---

    def set_error_rate(self, rate: float) -> None:
        if not (RATE_MIN <= rate <= RATE_MAX):
            raise ValueError(f"rate must be in [{RATE_MIN}, {RATE_MAX}]")
        self.error_rate = float(rate)

    def set_latency(self, ms: int) -> None:
        if not (LATENCY_MIN_MS <= ms <= LATENCY_MAX_MS):
            raise ValueError(f"ms must be in [{LATENCY_MIN_MS}, {LATENCY_MAX_MS}]")
        self.latency_ms = int(ms)

    def start_cpu_burn(self, seconds: int) -> datetime:
        if not (CPU_MIN_S <= seconds <= CPU_MAX_S):
            raise ValueError(f"seconds must be in [{CPU_MIN_S}, {CPU_MAX_S}]")
        # Replace any in-flight burn with the new deadline.
        self._stop_cpu_thread()
        deadline = _now() + timedelta(seconds=seconds)
        self.cpu_burn_until = deadline
        self._cpu_stop = threading.Event()
        thread = threading.Thread(
            target=self._burn, args=(deadline, self._cpu_stop), daemon=True
        )
        self._cpu_thread = thread
        thread.start()
        return deadline

    def reset(self) -> None:
        self.error_rate = 0.0
        self.latency_ms = 0
        self._stop_cpu_thread()
        self.cpu_burn_until = None

    # --- queries ---

    def is_burning(self) -> bool:
        return self.cpu_burn_until is not None and _now() < self.cpu_burn_until

    def should_error(self) -> bool:
        """True for approximately ``error_rate`` fraction of calls."""
        return rng.random() < self.error_rate

    def snapshot(self) -> dict:
        return {
            "error_rate": self.error_rate,
            "latency_ms": self.latency_ms,
            "cpu_burning": self.is_burning(),
        }

    # --- internals ---

    def _burn(self, deadline: datetime, stop: threading.Event) -> None:
        # Busy-loop to actually consume CPU (moves the saturation signal),
        # checking the stop event frequently so reset takes effect promptly.
        while not stop.is_set() and _now() < deadline:
            for _ in range(50_000):
                pass

    def _stop_cpu_thread(self) -> None:
        if self._cpu_thread is not None and self._cpu_thread.is_alive():
            self._cpu_stop.set()
            self._cpu_thread.join(timeout=1.0)
        self._cpu_thread = None


def _now() -> datetime:
    return datetime.now(timezone.utc)


# Process-global singleton used by the FastAPI app.
state = ChaosState()
