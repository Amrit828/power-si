"""Local, per-login overrides for model credentials."""
from threading import Lock
from time import monotonic

_entries: dict[str, tuple[float, dict[str, str]]] = {}
_lock = Lock()
_lifetime = 8 * 3600


def overrides(token: str, changes: dict[str, str] | None = None) -> dict[str, str]:
    if not token:
        return {}
    with _lock:
        now = monotonic()
        for expired in [key for key, (expiry, _) in _entries.items() if expiry <= now]:
            del _entries[expired]
        keys = dict(_entries.get(token, (0, {}))[1])
        if changes is not None:
            for provider, value in changes.items():
                if value:
                    keys[provider] = value
                else:
                    keys.pop(provider, None)
            if keys:
                _entries[token] = (now + _lifetime, keys)
            else:
                _entries.pop(token, None)
        return keys
