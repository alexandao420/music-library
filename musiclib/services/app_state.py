"""Typed application state and lightweight pub/sub event bus for UI controllers."""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from .. import log

logger = log.get_logger(__name__)


@dataclass
class AppState:
    """Shared observable UI state to decouple window controllers from raw Tk attributes."""

    theme_name: str = "dark"
    font_size: int = 10
    busy: bool = False
    sort_column: str = "artist"
    sort_desc: bool = False
    search_query: str = ""
    active_playlist: str = "(all)"
    active_owner: str = "(all)"
    extras: dict[str, Any] = field(default_factory=dict)


class EventBus:
    """Simple synchronous event bus so controllers communicate via explicit events."""

    def __init__(self) -> None:
        self._listeners: dict[str, list[Callable[..., Any]]] = defaultdict(list)

    def subscribe(self, event: str, callback: Callable[..., Any]) -> Callable[[], None]:
        """Register callback for `event`; returns an unsubscribe function."""
        listeners = self._listeners[event]
        if callback not in listeners:
            listeners.append(callback)

        def _unsub() -> None:
            self.unsubscribe(event, callback)

        return _unsub

    def unsubscribe(self, event: str, callback: Callable[..., Any]) -> None:
        listeners = self._listeners.get(event)
        if listeners and callback in listeners:
            listeners.remove(callback)

    def emit(self, event: str, *args: Any, **kwargs: Any) -> int:
        """Notify all listeners for `event`; returns the number of listeners invoked."""
        listeners = list(self._listeners.get(event, ()))
        called = 0
        for cb in listeners:
            try:
                cb(*args, **kwargs)
                called += 1
            except Exception:
                logger.warning("Event listener failed for %r", event, exc_info=True)
        return called
