# the limits around one chat request
# a rate limit per customer and a token budget for the history and a guard so one conversation runs one request at a time
# all of it lives in this process only and resets when the api restarts
# a real deployment would put the rate limit in the edge layer or in a shared store

import threading
import time
from collections import defaultdict, deque


# lets one customer make only so many requests in a sliding window
class RateLimiter:
    def __init__(self, per_minute: int, window_seconds: int = 60) -> None:
        self._max = per_minute
        self._window = window_seconds
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    # true when the request may go on and false when the customer is over the limit
    def allow(self, customer: str) -> bool:
        now = time.monotonic()
        with self._lock:
            hits = self._hits[customer]
            while hits and now - hits[0] > self._window:
                hits.popleft()
            if len(hits) >= self._max:
                return False
            hits.append(now)
            return True


# a cautious guess of the tokens in a text because the exact count is only known to the model api
# about three characters per token over counts a little so the real size stays under the budget
def estimate_tokens(text: str) -> int:
    return (len(text) + 2) // 3 + 4


# keeps the newest messages that fit the budget and always keeps the last one
# the model api needs the chat to start with the customer so any leading answer is dropped
def trim_history(messages: list[tuple[str, str]], budget: int) -> list[tuple[str, str]]:
    kept: list[tuple[str, str]] = []
    used = 0
    for role, text in reversed(messages):
        cost = estimate_tokens(text)
        if kept and used + cost > budget:
            break
        kept.append((role, text))
        used += cost
    kept.reverse()
    while len(kept) > 1 and kept[0][0] != "user":
        kept.pop(0)
    return kept


# one request at a time for each conversation
# a lock older than ttl is treated as stale so a closed browser can never block a conversation for good
class ConversationGuard:
    def __init__(self, ttl_seconds: int) -> None:
        self._ttl = ttl_seconds
        self._running: dict[str, float] = {}
        self._lock = threading.Lock()

    def acquire(self, conversation_id: str) -> bool:
        now = time.monotonic()
        with self._lock:
            started = self._running.get(conversation_id)
            if started is not None and now - started < self._ttl:
                return False
            self._running[conversation_id] = now
            return True

    def release(self, conversation_id: str) -> None:
        with self._lock:
            self._running.pop(conversation_id, None)
