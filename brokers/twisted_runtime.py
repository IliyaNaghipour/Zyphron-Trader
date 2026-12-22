"""Singleton Twisted reactor thread shared across all cTrader Open API user sessions."""
from __future__ import annotations

import threading
from typing import Any


class SharedTwistedRuntime:
    """Runs Twisted's process-wide reactor once on a daemon thread for low-RAM multi-session hosting."""

    _lock = threading.Lock()
    _thread: threading.Thread | None = None
    _reactor: Any = None

    @classmethod
    def get_reactor(cls) -> Any:
        with cls._lock:
            from twisted.internet import reactor  # type: ignore[import-untyped]

            cls._reactor = reactor
            if cls._thread is None or not cls._thread.is_alive():
                def _run_reactor() -> None:
                    if not getattr(reactor, "running", False):
                        reactor.run(installSignalHandlers=False)

                cls._thread = threading.Thread(
                    target=_run_reactor,
                    name="ctrader-shared-twisted",
                    daemon=True,
                )
                cls._thread.start()
            return cls._reactor
