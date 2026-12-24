"""One process-local admission limit for uncredentialed Yahoo research reads.

Count logical SDK operations including failed attempts. The SDK may make several
HTTP requests per operation. This is a local load cap, never a paid-tier allowance.
"""

import re
import time
import threading
from collections import deque

MINUTE_LIMIT = 120
DAY_LIMIT = 4000
_lock = threading.Lock()
_reads = deque()
_symbol = re.compile(r"[A-Za-z0-9^][A-Za-z0-9.^=-]{0,31}")


def reserve(symbols, *, weight=1):
    """Validate the entire batch before charging or starting any provider call."""
    if (
        not isinstance(symbols, list)
        or not 1 <= len(symbols) <= 20
        or any(not isinstance(symbol, str) or not _symbol.fullmatch(symbol) for symbol in symbols)
    ):
        return "YAHOO_INVALID_SYMBOL_BATCH"
    return charge(len(symbols) * weight)


def charge(count):
    with _lock:
        now = time.monotonic()
        while _reads and _reads[0] <= now - 86400:
            _reads.popleft()
        recent = sum(timestamp > now - 60 for timestamp in _reads)
        if count <= 0 or len(_reads) + count > DAY_LIMIT or recent + count > MINUTE_LIMIT:
            return "YAHOO_LOCAL_BUDGET_EXHAUSTED"
        _reads.extend([now] * count)
    return None
