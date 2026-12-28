#!/usr/bin/env python3
"""Wird von MediaMTX als runOnDemand-Befehl gestartet, wenn ein Zuschauer einen
Seiten-Stream (site-*) öffnet. Startet den Worker über die lokale API und bleibt
am Leben, bis MediaMTX das Kommando beendet (keine Zuschauer mehr) oder der
Worker nicht mehr läuft.
"""
from __future__ import annotations

import json
import os
import signal
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

API = os.environ.get("APP_INTERNAL_URL", "http://127.0.0.1:8080").rstrip("/")
_STOP = False


def _handler(signum, frame):  # noqa: ARG001
    global _STOP
    _STOP = True


def _post(path: str, payload: dict, timeout: float) -> tuple[int, str]:
    req = urllib.request.Request(
        API + path,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8", "replace")


def _get(path: str, timeout: float = 3.0) -> tuple[int, str]:
    with urllib.request.urlopen(API + path, timeout=timeout) as resp:
        return resp.status, resp.read().decode("utf-8", "replace")


def main() -> int:
    path = os.environ.get("MTX_PATH", "")
    if path != "tube2rtsp" and not path.startswith("site-"):
        print(f"ondemand: unerwarteter Pfad {path!r}", file=sys.stderr)
        return 1
    signal.signal(signal.SIGINT, _handler)
    signal.signal(signal.SIGTERM, _handler)
    try:
        status, body = _post("/api/internal/ondemand/start", {"path": path}, timeout=40.0)
    except Exception as exc:  # API nicht erreichbar
        print(f"ondemand: Start-API nicht erreichbar: {exc}", file=sys.stderr)
        return 1
    if status != 200:
        print(f"ondemand: Start für {path} fehlgeschlagen (HTTP {status}): {body[:300]}", file=sys.stderr)
        return 1

    misses = 0
    while not _STOP:
        time.sleep(0.6)
        if _STOP:
            break
        try:
            status, body = _get("/api/internal/ondemand/check?path=" + urllib.parse.quote(path), timeout=2.5)
            data = json.loads(body) if status == 200 else {}
            if data.get("running"):
                misses = 0
            else:
                misses += 1
                if misses >= 2:
                    break
        except Exception:
            misses += 1
            if misses >= 8:
                break

    try:
        _post("/api/internal/ondemand/stop", {"path": path}, timeout=8.0)
    except Exception:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
