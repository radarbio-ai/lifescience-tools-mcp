"""Per-tool-call time limit.

The limit is checked before each Europe PMC request: once it is reached no
new request starts, and each skipped count is "unavailable" with the reason
"not attempted: time limit of N s reached" (never 0, never cached). Cached
counts are always returned, because they need no request. A request already
running is not interrupted: with the HTTP client's 30 s timeout and 3
retries, one request can overrun the limit by up to about two minutes.
"""

from __future__ import annotations

import time
from collections.abc import Callable


class Budget:
    def __init__(
        self, seconds: float, *, clock: Callable[[], float] = time.monotonic,
        on_call: Callable[[int], None] | None = None,
        check_cancelled: Callable[[], None] | None = None,
    ) -> None:
        self.seconds = seconds
        self._clock = clock
        self.deadline = clock() + seconds
        self.on_call = on_call                  # progress: called with the call number
        self.check_cancelled = check_cancelled  # raises if the client cancelled
        self.calls_made = 0
        self.calls_skipped = 0

    @property
    def reason(self) -> str:
        return f"not attempted: time limit of {self.seconds:g} s reached"

    def expired(self) -> bool:
        return self._clock() >= self.deadline

    def before_call(self, _what: str = "") -> str | None:
        """None = go ahead (and count the call); otherwise why it is skipped."""
        if self.check_cancelled is not None:
            self.check_cancelled()
        if self.expired():
            self.calls_skipped += 1
            return self.reason
        self.calls_made += 1
        if self.on_call is not None:
            self.on_call(self.calls_made)
        return None

    @property
    def complete(self) -> bool:
        return self.calls_skipped == 0
