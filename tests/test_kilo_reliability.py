#!/usr/bin/env python3
"""Kilo reliability: 429/5xx/timeout/empty retries with backoff, free-model
fallback, Retry-After handling, no-key retry on 401, concurrent dedupe,
longer suggestion cache. Mocked upstream, no network, no real key."""
import email.message, io, json, os, sys, threading, time, urllib.error
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ["KILO_API_KEY"] = "test-key-SECRET"
import features

calls = []
script = []  # list of ("ok", content) | ("http", code, retry_after) | ("exc", exc) | ("empty",)
real_sleep = time.sleep
features.time.sleep = lambda s: real_sleep(min(s, 0.01))  # fast backoff in tests

class Resp:
    def __init__(self, content):
        self.body = json.dumps({"model": "mock", "choices": [
            {"message": {"content": content}}]}).encode()
    def __enter__(self): return self
    def __exit__(self, *a): pass
    def read(self, n=-1): return self.body

def fake_open(req, timeout=20):
    payload = json.loads(req.data.decode())
    auth = req.headers.get("Authorization") or req.headers.get("authorization")
    calls.append({"model": payload["model"], "auth": auth,
                  "max_tokens": payload["max_tokens"]})
    action = script.pop(0) if script else ("ok", "hello")
    if action[0] == "ok":
        if action[1] == "SLOW": real_sleep(0.4)
        return Resp("hello from " + payload["model"])
    if action[0] == "empty":
        return Resp(None)
    if action[0] == "exc":
        raise action[1]
    code, ra = action[1], action[2] if len(action) > 2 else None
    hdrs = email.message.Message()
    if ra is not None: hdrs["Retry-After"] = str(ra)
    raise urllib.error.HTTPError(req.full_url, code, "err", hdrs, io.BytesIO(b"{}"))

features._open = fake_open
MSGS = [{"role": "user", "content": "hi"}]
def call():
    return features._kilo_call(list(MSGS), max_tokens=100, temperature=0.5,
                               deadline_sec=30, per_attempt_timeout=5,
                               purpose="test", require_content=True)

# 1: 429 (Retry-After 0) -> retry same model -> success
calls.clear(); script[:] = [("http", 429, 0), ("ok", "x")]
data, model = call()
assert model == "kilo-auto/free" and len(calls) == 2, calls
print("429 retry -> success OK")

# 2: 429 with long Retry-After -> jump to fallback free model
calls.clear(); script[:] = [("http", 429, 30), ("ok", "x")]
data, model = call()
assert model == "openrouter/free" and len(calls) == 2, calls
print("long Retry-After -> fallback model OK")

# 3: 500, 503 -> third try success on primary
calls.clear(); script[:] = [("http", 500), ("http", 503), ("ok", "x")]
data, model = call()
assert model == "kilo-auto/free" and len(calls) == 3, calls
print("5xx backoff retries OK")

# 4: timeout/network error -> retry -> success
calls.clear(); script[:] = [("exc", TimeoutError("slow")), ("ok", "x")]
data, model = call()
assert len(calls) == 2, calls
print("timeout retry OK")

# 5: empty reasoning-only reply -> retry with more tokens -> success
calls.clear(); script[:] = [("empty",), ("ok", "x")]
data, model = call()
assert len(calls) == 2 and calls[1]["max_tokens"] > calls[0]["max_tokens"], calls
print("empty reply retry OK")

# 6: 401 with saved key -> retry without key (free anonymous) -> success
calls.clear(); script[:] = [("http", 401), ("ok", "x")]
data, model = call()
assert calls[0]["auth"] == "Bearer test-key-SECRET" and calls[1]["auth"] is None, calls
print("401 -> no-key retry OK")

# 7: everything 429 -> friendly error only after walking all free models
calls.clear(); script[:] = [("http", 429, 0)] * 30
try:
    call(); raise AssertionError("should have raised")
except RuntimeError as e:
    assert "busy" in str(e), e
models_tried = {c["model"] for c in calls}
assert "kilo-auto/free" in models_tried and "openrouter/free" in models_tried, calls
assert len(models_tried) >= 4, models_tried
print(f"all-models-exhausted friendly error OK ({len(calls)} tries, {len(models_tried)} models)")

# 8: concurrent identical calls dedupe to ONE upstream request
calls.clear(); script[:] = [("ok", "SLOW")]
results = []
threads = [threading.Thread(target=lambda: results.append(call())) for _ in range(3)]
[t.start() for t in threads]; [t.join() for t in threads]
assert len(results) == 3 and len(calls) == 1, (results, calls)
print("concurrent dedupe OK")

# 9: suggestion cache is long-lived for AI chips
assert features._SUGGEST_TTL >= 600, features._SUGGEST_TTL
print("suggestion cache TTL OK")
print("ALL KILO RELIABILITY TESTS PASSED")
