"""Redis pub/sub when configured, in-process otherwise. DB remains source of truth."""
import json, threading
from .config import settings

class Broker:
    def __init__(self):
        self._subs = {}   # channel -> [queue-like callables]
        self._lock = threading.Lock()
        self._redis = None
        if settings.redis_url:
            try:
                import redis as _r
                self._redis = _r.from_url(settings.redis_url, decode_responses=True)
                self._redis.ping()
            except Exception:
                self._redis = None

    @property
    def using_redis(self): return self._redis is not None

    def publish(self, channel: str, payload: dict):
        msg = json.dumps(payload, default=str)
        if self._redis:
            try: self._redis.publish(channel, msg); return
            except Exception: pass
        with self._lock:
            for cb in list(self._subs.get(channel, [])):
                try: cb(payload)
                except Exception: pass

    def subscribe(self, channel: str, cb):
        with self._lock: self._subs.setdefault(channel, []).append(cb)
        if self._redis:
            def _run():
                try:
                    ps = self._redis.pubsub(); ps.subscribe(channel)
                    for m in ps.listen():
                        if m.get("type") == "message":
                            try: cb(json.loads(m["data"]))
                            except Exception: pass
                except Exception: pass
            threading.Thread(target=_run, daemon=True).start()
        def _unsub():
            with self._lock:
                self._subs.get(channel, []).remove(cb) if cb in self._subs.get(channel, []) else None
        return _unsub

broker = Broker()
