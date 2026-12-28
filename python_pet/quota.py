import base64
import hashlib
import math
import time

from .app_server import AppServer
from .codex import read_json, write_json


def account_key(account):
    email = (account.get("email") or "").strip().lower()
    if account.get("type") != "chatgpt" or not email:
        return None
    fields = (email, account.get("planType") or "", account.get("accountId") or "")
    return base64.b64encode(hashlib.sha256("|".join(fields).encode()).digest()).decode()


def quota_windows(response):
    named = response.get("rateLimitsByLimitId") or {}
    buckets = [dict(named[key], bucketId=key) for key in sorted(named, key=lambda key: (key != "codex", key))]
    if not buckets and response.get("rateLimits"):
        buckets.append(response["rateLimits"])
    for bucket in buckets:
        label = (bucket.get("limitName") or bucket.get("limitId")) if len(buckets) > 1 else None
        for period in ("primary", "secondary"):
            entry = bucket.get(period) or {}
            used = entry.get("usedPercent")
            if isinstance(used, (int, float)) and math.isfinite(used):
                yield {"bucket": label, "bucketId": bucket.get("bucketId", "codex"), "period": period, "remaining": round(max(0, min(100, 100 - used)), 1),
                       "minutes": entry.get("windowDurationMins"), "resetAt": entry.get("resetsAt")}


def read_quota(project, cache):
    key = None
    stage = "connect"
    try:
        with AppServer(project) as server:
            server.initialize("windows_desktop_pet_quota")
            stage = "account"
            account = server.request(2, "account/read", {"refreshToken": False}, timeout=8).get("account") or {}
            key = account_key(account)
            saved = read_json(cache)
            if saved and (not key or saved.get("key") != key):
                cache.unlink(missing_ok=True)
            if account.get("type") != "chatgpt":
                return {"status": "login"}
            stage = "limits"
            windows = list(quota_windows(server.request(3, "account/rateLimits/read", timeout=12)))
            if not windows:
                cache.unlink(missing_ok=True)
                return {"status": "empty"}
            result = {"status": "live", "windows": windows, "updatedAt": int(time.time()), "key": key}
            if key:
                try:
                    cache.parent.mkdir(parents=True, exist_ok=True)
                    write_json(cache, {**result, "key": key})
                except OSError:
                    pass
            return result
    except (OSError, RuntimeError, ValueError):
        saved = read_json(cache) if key else {}
        if saved.get("key") == key and saved.get("windows") and saved.get("updatedAt"):
            return {**saved, "status": "stale"}
        return {"status": "unavailable", "stage": stage}


def level(row):
    left = row["remaining"]
    if left <= 0:
        return 3
    if left < 10:
        return 2
    if row.get("minutes") == 10080:
        return 1 if left < 25 else int(left < 50) * .5
    return int(left < 30)


def crossings(result, state):
    """Only a live change can warn. Remember the deepest crossing per cycle."""
    alerts = []
    if result.get("status") != "live":
        return alerts
    now = result["updatedAt"]
    for row in result["windows"]:
        minutes = row.get("minutes")
        if minutes not in (300, 10080) or row.get("bucketId", "codex") != "codex":
            continue
        key = f"{result.get('key')}:{minutes}"
        reset = row.get("resetAt")
        if reset and reset <= now:
            continue
        old = state.get(key)
        current = level(row)
        if old and ((old["reset"] and now >= old["reset"]) or
                    (not old["reset"] and row["remaining"] > old["left"])):
            old = {"level": 0, "reset": None, "left": 100}
        if old and current > old["level"]:
            alerts.append(row)
        state[key] = dict(level=max(current, old["level"] if old else 0),
                          reset=reset or (old and old["reset"]), left=row["remaining"])
    return alerts
