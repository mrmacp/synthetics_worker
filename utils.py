"""Shared utilities for worker processes."""

from __future__ import annotations

import threading
import time
import re


class RateLimiter:
    """Simple token-bucket style limiter for request pacing."""

    def __init__(self, max_requests: int, per_seconds: float = 60.0):
        if max_requests <= 0 or per_seconds <= 0:
            raise ValueError("max_requests and per_seconds must be positive")
        self._interval = per_seconds / max_requests
        self._lock = threading.Lock()
        self._next_time = 0.0

    def acquire(self) -> None:
        """Block until the next request slot becomes available."""
        with self._lock:
            now = time.time()
            wait_until = max(self._next_time, now)
            self._next_time = wait_until + self._interval
            sleep_for = max(0.0, wait_until - now)
        if sleep_for:
            time.sleep(sleep_for)


class TokenLimiter:
    """Token bucket limiter for throttling tokens-per-minute budgets."""

    def __init__(self, tokens_per_minute: int):
        if tokens_per_minute <= 0:
            raise ValueError("tokens_per_minute must be positive")
        self.capacity = float(tokens_per_minute)
        self.tokens = float(tokens_per_minute)
        self.refill_rate = float(tokens_per_minute) / 60.0
        self._lock = threading.Lock()
        self._last_time = time.time()

    def acquire(self, amount: float) -> None:
        """Block until enough tokens are available."""
        required = max(0.0, float(amount))
        while True:
            with self._lock:
                now = time.time()
                elapsed = now - self._last_time
                self._last_time = now
                self.tokens = min(self.capacity, self.tokens + elapsed * self.refill_rate)
                if self.tokens >= required:
                    self.tokens -= required
                    return
                deficit = required - self.tokens
                wait_for = deficit / self.refill_rate if self.refill_rate else 0.0
            time.sleep(wait_for)


def clean_json_string(json_str):
    # Remove + signs before numbers
    return re.sub(r'\+(\d)', r'\1', json_str)
