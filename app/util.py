"""Kleine Helfer: Logging-Ringpuffer, atomare JSON-Dateien, Slugs."""
from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
import unicodedata
from collections import deque
from pathlib import Path
from typing import Any


class RingLogHandler(logging.Handler):
    """Behält die letzten Logzeilen im Speicher, damit die WebUI sie anzeigen kann."""

    def __init__(self, maxlen: int = 1200) -> None:
        super().__init__()
        self.entries: deque[dict[str, Any]] = deque(maxlen=maxlen)
        self._lock = threading.Lock()

    def emit(self, record: logging.LogRecord) -> None:
        try:
            msg = self.format(record)
        except Exception:  # pragma: no cover - nie das Logging crashen lassen
            msg = record.getMessage()
        entry = {
            "ts": record.created,
            "time": time.strftime("%H:%M:%S", time.localtime(record.created)),
            "level": record.levelname,
            "msg": msg,
        }
        with self._lock:
            self.entries.append(entry)

    def tail(self, limit: int = 300, min_level: int = logging.DEBUG) -> list[dict[str, Any]]:
        with self._lock:
            items = [e for e in self.entries if logging.getLevelName(e["level"]) >= min_level]
        return items[-limit:]


def setup_logging(level: int = logging.INFO) -> RingLogHandler:
    root = logging.getLogger()
    root.setLevel(level)
    fmt = logging.Formatter("%(asctime)s %(levelname)-7s %(name)s: %(message)s", "%H:%M:%S")
    handler = logging.StreamHandler()
    handler.setFormatter(fmt)
    root.handlers = [handler]
    ring = RingLogHandler()
    # Die WebUI zeigt Zeit und Level selbst an – im Ring nur Logger + Nachricht.
    ring.setFormatter(logging.Formatter("%(name)s: %(message)s"))
    root.addHandler(ring)
    for noisy in ("httpx", "httpcore", "uvicorn.access", "multipart", "python_multipart"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    return ring


def atomic_write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=2)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)


def read_json(path: Path, default: Any = None) -> Any:
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except FileNotFoundError:
        return default
    except Exception:
        return default


def slugify(value: str, fallback: str = "seite") -> str:
    value = unicodedata.normalize("NFKD", value or "")
    value = value.encode("ascii", "ignore").decode("ascii").lower()
    value = re.sub(r"[^a-z0-9]+", "-", value).strip("-")
    value = re.sub(r"-{2,}", "-", value)
    return value[:28].strip("-") or fallback


def fmt_duration(seconds: float | None) -> str:
    if seconds is None:
        return ""
    try:
        seconds = int(round(float(seconds)))
    except Exception:
        return ""
    if seconds < 0:
        seconds = 0
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    if h:
        return f"{h}:{m:02d}:{s:02d}"
    return f"{m}:{s:02d}"


def human_bytes(num: float | None) -> str:
    if num is None:
        return ""
    num = float(num)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(num) < 1024 or unit == "TB":
            return f"{num:.1f} {unit}" if unit != "B" else f"{int(num)} B"
        num /= 1024
    return f"{num:.1f} TB"


def clamp_int(value: Any, lo: int, hi: int, default: int) -> int:
    try:
        v = int(value)
    except Exception:
        return default
    return max(lo, min(hi, v))


def which_or_die(name: str) -> str:
    import shutil

    path = shutil.which(name)
    if not path:
        raise RuntimeError(f"Benötigtes Programm nicht gefunden: {name}")
    return path
