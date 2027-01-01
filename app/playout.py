"""Playout: MediaMTX-Steuerung, Stream-Worker (Download, Remux, RTSP-Publisher)."""
from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import logging
import os
import random
import re
import shutil
import socket
import socketserver
import sys
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlparse, urlsplit

import httpx

from . import adapters
from .adapters import ResolvedStream, VideoItem
from .config import CACHE_DIR, ConfigStore, SITE_PATH_PREFIX, site_path
from .scheduler import PlaylistManager
from .util import atomic_write_json, fmt_duration, human_bytes, read_json

log = logging.getLogger("tube2rtsp.playout")

FFMPEG = os.environ.get("FFMPEG_BIN", "ffmpeg")
FFPROBE = os.environ.get("FFPROBE_BIN", "ffprobe")
MEDIAMTX_BIN = os.environ.get("MEDIAMTX_BIN", "mediamtx")
MEDIAMTX_API = os.environ.get("MEDIAMTX_API", "http://127.0.0.1:9997").rstrip("/")
RTSP_PORT = int(os.environ.get("RTSP_PORT", "8554"))
RTSP_LOCAL_BASE = f"rtsp://127.0.0.1:{RTSP_PORT}"
ONDEMAND_CMD = os.environ.get("ONDEMAND_CMD", "python3 /app/scripts/ondemand.py")

MIX_STREAM = "tube2rtsp"
PRELOAD_DIR = CACHE_DIR / "preload"
PRELOAD_MANIFEST = CACHE_DIR / "preload.json"
# Vorschaubilder werden aus mehreren Zeitpunkten gewählt statt immer bei 1 s
# (dort sind viele Videos noch schwarz/Intro). Ordner heißt schlicht "thumbs";
# ein früherer Ordner "thumbs_v2" wird beim Start automatisch dorthin migriert.
THUMB_DIR = CACHE_DIR / "thumbs"
THUMB_OLD_DIR = CACHE_DIR / "thumbs_v2"
PRELOAD_MAX_TOTAL_BYTES = 8 * 1024 * 1024 * 1024
SLATE_DURATION = 1.8
GAP = 0.25

# Teil-Downloads verdrängter Hintergrund-Downloads bleiben zum Fortsetzen liegen.
PARTIAL_MARKER = ".partial"
PARTIAL_TTL_SECONDS = 24 * 3600
PARTIAL_MAX_TOTAL_BYTES = 2 * 1024 * 1024 * 1024


def thumb_path(uid: str) -> Path:
    """Dateipfad des Mini-Vorschaubilds für eine Video-UID."""
    digest = hashlib.sha1(str(uid or "").encode("utf-8")).hexdigest()[:32]
    return THUMB_DIR / f"{digest}.jpg"


def thumb_exists(uid: str) -> bool:
    return bool(uid) and thumb_path(uid).is_file()


def delete_thumb(uid: str) -> None:
    """Vorschaubild eines gespielten/verlassenen Videos entfernen."""
    if not uid:
        return
    with contextlib.suppress(OSError):
        thumb_path(uid).unlink()


def migrate_thumb_cache() -> None:
    """Alten Ordner thumbs_v2 auf den neuen Namen thumbs umziehen (Bilder erhalten)."""
    old = THUMB_OLD_DIR
    if not old.is_dir():
        return
    if THUMB_DIR.exists():
        # Im alten thumbs-Ordner lagen nur die dunklen 1-s-Bilder – die sind überholt.
        shutil.rmtree(THUMB_DIR, ignore_errors=True)
    try:
        old.rename(THUMB_DIR)
    except OSError:
        THUMB_DIR.mkdir(parents=True, exist_ok=True)
        for p in old.glob("*.jpg"):
            with contextlib.suppress(OSError):
                os.replace(p, THUMB_DIR / p.name)
        shutil.rmtree(old, ignore_errors=True)


THUMB_KEEP_DAYS = 30
THUMB_MAX_FILES = 2000
THUMB_TMP_MAX_AGE = 3600


def cleanup_thumb_cache() -> None:
    """Alte Vorschau-Caches bereinigen: Altordner, Temp-Reste, zu alte/zu viele Bilder."""
    if THUMB_OLD_DIR.exists():
        shutil.rmtree(THUMB_OLD_DIR, ignore_errors=True)
    if not THUMB_DIR.is_dir():
        return
    now = time.time()
    keep: list[tuple[float, Path]] = []
    for p in THUMB_DIR.glob("*.jpg"):
        try:
            mtime = p.stat().st_mtime
            if p.name.endswith(".tmp.jpg"):
                # Reste eines abgebrochenen ffmpeg-Laufs
                if now - mtime > THUMB_TMP_MAX_AGE:
                    p.unlink()
                continue
            if now - mtime > THUMB_KEEP_DAYS * 86400:
                p.unlink()
                continue
            keep.append((mtime, p))
        except OSError:
            continue
    if len(keep) > THUMB_MAX_FILES:
        keep.sort(key=lambda item: item[0])
        for _mtime, p in keep[: len(keep) - THUMB_MAX_FILES]:
            with contextlib.suppress(OSError):
                p.unlink()


def cleanup_orphan_thumbs(active_uids: set[str]) -> int:
    """Vorschaubilder entfernen, die zu keinem aktiven/aktuellen Video mehr gehören."""
    if not THUMB_DIR.is_dir():
        return 0
    active_names = {thumb_path(uid).name for uid in active_uids if uid}
    now = time.time()
    removed = 0
    for p in THUMB_DIR.glob("*.jpg"):
        if p.name.endswith(".tmp.jpg") or p.name in active_names:
            continue
        try:
            if now - p.stat().st_mtime < 300:
                continue  # junge Dateien schonen (falls gerade erzeugt)
            p.unlink()
            removed += 1
        except OSError:
            continue
    return removed


def cleanup_startup_cache() -> None:
    """Beim Start den gesamten Laufzeit-Cache außer den Vorschaubildern löschen.

    Migriert zunächst thumbs_v2 → thumbs und entfernt danach streams/, preload/,
    slate/ sowie unbekannte Reste unter cache/. thumbs bleibt (wird von
    cleanup_thumb_cache separat bereinigt).
    """
    migrate_thumb_cache()
    if CACHE_DIR.is_dir():
        for entry in list(CACHE_DIR.iterdir()):
            # Vorschaubilder, fertiger Vorrat, Manifest und Startbild überleben den Start.
            if entry.name in (THUMB_DIR.name, PRELOAD_DIR.name, PRELOAD_MANIFEST.name, "slate"):
                continue
            try:
                if entry.is_dir():
                    shutil.rmtree(entry, ignore_errors=True)
                else:
                    entry.unlink()
            except OSError:
                pass
    cleanup_thumb_cache()


def _thumbnail_frame_score(raw: bytes) -> float:
    """Bewertet ein kleines RGB24-Bild: helle, kontrastreiche Motive statt Schwarz/Intro."""
    n = len(raw) // 3
    if n <= 0:
        return -1.0
    luma: list[float] = []
    sat = 0.0
    dark = 0
    for i in range(0, n * 3, 3):
        r, g, b = raw[i], raw[i + 1], raw[i + 2]
        y = 0.299 * r + 0.587 * g + 0.114 * b
        luma.append(y)
        if y < 18.0:
            dark += 1
        sat += max(r, g, b) - min(r, g, b)
    mean = sum(luma) / n
    var = sum((y - mean) ** 2 for y in luma) / n
    std = var ** 0.5
    sat /= n
    dark_frac = dark / n
    mid = min(mean, 255.0 - mean)
    score = std + 0.25 * sat + 0.15 * mid
    if mean < 12.0 or dark_frac > 0.85:
        score *= 0.1
    return score


async def _run_capture(cmd: list[str], timeout: float) -> tuple[int, bytes]:
    proc = await asyncio.create_subprocess_exec(
        *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), timeout=timeout)
        return proc.returncode or 0, out
    except asyncio.TimeoutError:
        with contextlib.suppress(ProcessLookupError):
            proc.kill()
        with contextlib.suppress(BaseException):
            await proc.wait()
        return -1, b""
    except asyncio.CancelledError:
        with contextlib.suppress(ProcessLookupError):
            proc.kill()
        with contextlib.suppress(BaseException):
            await proc.wait()
        raise


async def generate_thumbnail(media_path: Path, uid: str, duration: float = 0.0) -> bool:
    """Erzeugt ein kleines JPEG-Vorschaubild aus der heruntergeladenen Videodatei.

    Probiert mehrere Zeitpunkte über die Videolänge und nimmt das motivreichste Bild,
    damit schwarze Fades/Intros am Anfang nicht als Vorschau landen.
    """
    if not uid or not media_path.is_file():
        return False
    try:
        THUMB_DIR.mkdir(parents=True, exist_ok=True)
    except Exception:
        return False
    dest = thumb_path(uid)
    if duration <= 0:
        try:
            probe = await _ffprobe_json_path(media_path)
            streams = probe.get("streams") or []
            v = next((s for s in streams if s.get("codec_type") == "video"), {})
            duration = float((probe.get("format") or {}).get("duration") or v.get("duration") or 0.0)
        except Exception:
            duration = 0.0
    if duration > 0:
        last = max(0.0, duration - 0.5)
        seeks: list[float] = []
        for frac in (0.08, 0.20, 0.35, 0.50, 0.65, 0.80):
            t = duration * frac
            if duration >= 20.0:
                t = max(2.0, t)
            t = round(min(t, last), 2)
            if t not in seeks:
                seeks.append(t)
    else:
        seeks = [5.0, 15.0, 30.0, 60.0, 120.0]
    # Kleine Rohbilder zum Bewerten; 32x18 RGB reicht für Helligkeit/Kontrast/Farbe.
    scored: list[tuple[float, float]] = []
    for t in seeks:
        cmd = [FFMPEG, "-hide_banner", "-loglevel", "error", "-nostdin"]
        if t > 0:
            cmd += ["-ss", f"{t:.2f}"]
        cmd += [
            "-i", str(media_path), "-frames:v", "1",
            "-vf", "scale=32:18", "-pix_fmt", "rgb24", "-f", "rawvideo", "-",
        ]
        try:
            rc, raw = await _run_capture(cmd, timeout=20.0)
        except asyncio.CancelledError:
            raise
        except Exception:
            continue
        if rc == 0 and len(raw) >= 32 * 18 * 3:
            scored.append((_thumbnail_frame_score(raw[: 32 * 18 * 3]), t))
    scored.sort(key=lambda pair: pair[0], reverse=True)
    # Beste Kandidaten zuerst als JPEG schreiben; 0 s als letzter Notnagel.
    ordered = [t for _, t in scored]
    if 0.0 not in ordered:
        ordered.append(0.0)
    for t in ordered:
        tmp = dest.with_name(f"{dest.stem}.{time.time_ns()}.tmp.jpg")
        cmd = [FFMPEG, "-hide_banner", "-loglevel", "error", "-nostdin", "-y"]
        if t > 0:
            cmd += ["-ss", f"{t:.2f}"]
        cmd += [
            "-i", str(media_path), "-frames:v", "1",
            "-vf", "scale=160:-2", "-q:v", "6", str(tmp),
        ]
        try:
            proc = await asyncio.create_subprocess_exec(
                *cmd, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
            )
            try:
                await asyncio.wait_for(proc.wait(), timeout=30.0)
            except asyncio.TimeoutError:
                with contextlib.suppress(ProcessLookupError):
                    proc.kill()
                with contextlib.suppress(BaseException):
                    await proc.wait()
            if proc.returncode == 0 and tmp.is_file() and tmp.stat().st_size > 200:
                os.replace(tmp, dest)
                return True
        except asyncio.CancelledError:
            with contextlib.suppress(FileNotFoundError):
                tmp.unlink()
            raise
        except Exception:
            pass
        finally:
            with contextlib.suppress(FileNotFoundError):
                tmp.unlink()
    return False
CHUNK = 262144
# Lautheitsanpassung: jedes Video wird auf eine einheitliche Lautstärke gebracht,
# damit leise Videos nicht im Stream untergehen. Gemessen wird mit EBU R128 (ebur128),
# angewendet als statischer Gain + Limiter (kein Pumpen, keine A/V-Verschiebung).
LOUDNESS_TARGET_LUFS = -14.0   # YouTube-/Streaming-Niveau
LOUDNESS_MAX_BOOST_DB = 30.0
LOUDNESS_MAX_CUT_DB = -24.0
LOUDNESS_LIMITER = 0.794   # ca. -2 dBFS Sample-Peak; hält AAC-True-Peak unter ~-1.0 dBTP


class GlobalRateLimiter:
    """Globales Download-Limit (Mbit/s) für alle HTTP-Downloads + yt-dlp-Prozesse.

    Alle begrenzten Downloads (direkte HTTP-Downloads und yt-dlp über den lokalen
    Drossel-Proxy) buchen ihre Bytes gegen denselben Token-Bucket. So teilen sich
    alle Verbindungen und auch mehrere gleichzeitige yt-dlp-Prozesse exakt das
    globale Limit.

    Ausnahme „Nächstes Video“: Der Download, der gerade als Nächstes abgespielt
    werden soll, läuft ohne Limit (Callable pro Download, damit eine laufende
    Vorbereitung dynamisch zum Ziel werden kann); alles danach wird gedrosselt.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._tokens = 0.0
        self._last = time.monotonic()
        self._provider: Any = None

    def configure(self, provider: Any) -> None:
        self._provider = provider

    def limit_bps(self) -> int:
        try:
            mbit = int(self._provider() if self._provider is not None else 0) or 0
        except Exception:
            mbit = 0
        # Mbit/s (dezimal, wie beim Internetanschluss üblich) → Bytes/s
        return max(0, mbit) * 1_000_000 // 8

    def http_rate_bps(self) -> int:
        return self.limit_bps()

    def consume(self, n_bytes: int) -> None:
        """Bytes gegen das globale Limit buchen (blockiert bei Bedarf)."""
        rate = self.http_rate_bps()
        if rate <= 0 or n_bytes <= 0:
            return
        with self._lock:
            now = time.monotonic()
            elapsed = max(0.0, now - self._last)
            self._last = now
            capacity = max(262144, min(rate, 2 * 1024 * 1024))
            self._tokens = min(float(capacity), self._tokens + elapsed * rate)
            self._tokens -= n_bytes
            wait = (-self._tokens / rate) if self._tokens < 0 else 0.0
        if wait > 0:
            time.sleep(min(wait, 5.0))



DOWNLOAD_LIMITER = GlobalRateLimiter()


def _is_unlimited(value: Any) -> bool:
    """unlimited kann bool oder Callable sein (dynamische Priorität fürs nächste Video)."""
    try:
        return bool(value() if callable(value) else value)
    except Exception:
        return False


class _ThrottleProxyHandler(socketserver.BaseRequestHandler):
    """Minimaler lokaler HTTP/CONNECT-Proxy, der Antwort-Bytes durch den Token-Bucket leitet."""

    def handle(self) -> None:
        client = self.request
        client.settimeout(300)
        try:
            buf = b""
            while b"\r\n\r\n" not in buf:
                chunk = client.recv(8192)
                if not chunk:
                    return
                buf += chunk
                if len(buf) > 65536:
                    return
            head, rest = buf.split(b"\r\n\r\n", 1)
            lines = head.split(b"\r\n")
            try:
                method, target, version = lines[0].decode("latin-1").split(" ", 2)
            except Exception:
                return
            if method.upper() == "CONNECT":
                host, _, port = target.rpartition(":")
                if not host or not port.isdigit():
                    return
                remote = socket.create_connection((host.strip("[]"), int(port)), timeout=20)
                remote.settimeout(300)
                client.sendall(b"HTTP/1.1 200 Connection established\r\n\r\n")
                if rest:
                    remote.sendall(rest)
                self._relay(client, remote)
                return
            # Einfacher HTTP-Proxy (kein CONNECT): absolute URI in Ursprungsform umschreiben
            if not target.lower().startswith("http://"):
                client.sendall(b"HTTP/1.1 400 Bad Request\r\nContent-Length: 0\r\n\r\n")
                return
            u = urlsplit(target)
            host = u.hostname or ""
            port = u.port or 80
            path = u.path or "/"
            if u.query:
                path += "?" + u.query
            remote = socket.create_connection((host, port), timeout=20)
            remote.settimeout(300)
            out_lines = [f"{method} {path} {version}".encode("latin-1")]
            for ln in lines[1:]:
                low = ln.lower()
                if low.startswith(b"proxy-connection:") or low.startswith(b"proxy-authorization:"):
                    continue
                out_lines.append(ln)
            remote.sendall(b"\r\n".join(out_lines) + b"\r\n\r\n" + rest)
            self._relay(client, remote)
        except Exception:
            pass
        finally:
            with contextlib.suppress(Exception):
                client.close()

    @staticmethod
    def _relay(client: socket.socket, remote: socket.socket) -> None:
        done = threading.Event()

        def forward(src: socket.socket, dst: socket.socket, throttle: bool) -> None:
            try:
                while not done.is_set():
                    data = src.recv(65536)
                    if not data:
                        break
                    if throttle:
                        DOWNLOAD_LIMITER.consume(len(data))
                    dst.sendall(data)
            except Exception:
                pass
            finally:
                done.set()
                with contextlib.suppress(Exception):
                    dst.shutdown(socket.SHUT_WR)
                with contextlib.suppress(Exception):
                    src.close()
                with contextlib.suppress(Exception):
                    dst.close()

        # Client → Server (Anfragen/Upload) ungedrosselt, Server → Client (Antwort/Body)
        # durch den globalen Token-Bucket.
        up = threading.Thread(target=forward, args=(client, remote, False), daemon=True)
        up.start()
        forward(remote, client, True)
        up.join(timeout=2.0)
        with contextlib.suppress(Exception):
            remote.close()
        with contextlib.suppress(Exception):
            client.close()


class _ThrottleProxyServer(socketserver.ThreadingMixIn, socketserver.TCPServer):
    daemon_threads = True
    allow_reuse_address = True
    request_queue_size = 128


_THROTTLE_PROXY_LOCK = threading.Lock()
_THROTTLE_PROXY_PORT = 0


def throttle_proxy_port() -> int:
    """Lokalen Drossel-Proxy starten (einmalig) und seinen Port zurückgeben."""
    global _THROTTLE_PROXY_PORT
    with _THROTTLE_PROXY_LOCK:
        if _THROTTLE_PROXY_PORT <= 0:
            srv = _ThrottleProxyServer(("127.0.0.1", 0), _ThrottleProxyHandler)
            _THROTTLE_PROXY_PORT = int(srv.server_address[1])
            threading.Thread(
                target=srv.serve_forever, kwargs={"poll_interval": 0.2},
                daemon=True, name="dl-throttle-proxy",
            ).start()
            log.info("[download] Drossel-Proxy läuft auf 127.0.0.1:%d", _THROTTLE_PROXY_PORT)
        return _THROTTLE_PROXY_PORT


SLATE_TITLES = {"title": "Warte auf nächstes Video …", "system": True}

FFMPEG_WARN_WORDS = ("error", "failed", "invalid", "unable", "cannot", "refused", "broken", "timestamp", "non-monotonous")


async def measure_loudness(path: str | Path) -> tuple[float | None, float | None]:
    """Integrierte Lautheit (LUFS) und True Peak (dBTP) per EBU R128 messen."""
    cmd = [
        FFMPEG, "-hide_banner", "-nostdin", "-i", str(path), "-vn", "-sn", "-dn",
        "-af", "ebur128=peak=true:framelog=-8", "-f", "null", "-",
    ]
    proc = await asyncio.create_subprocess_exec(
        *cmd, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE,
    )
    try:
        try:
            _, err = await asyncio.wait_for(proc.communicate(), timeout=300.0)
        except asyncio.TimeoutError:
            with contextlib.suppress(ProcessLookupError):
                proc.kill()
            with contextlib.suppress(BaseException):
                await proc.wait()
            return None, None
    except asyncio.CancelledError:
        if proc.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                proc.kill()
            with contextlib.suppress(BaseException):
                await proc.wait()
        raise
    text = err.decode("utf-8", "replace")

    def _last(pat: str) -> float | None:
        found = re.findall(pat, text)
        if not found:
            return None
        raw = found[-1]
        if "inf" in raw.lower() or raw.lower() == "nan":
            return None
        try:
            return float(raw)
        except ValueError:
            return None

    integrated = _last(r"Integrated loudness:\s*\n\s*I:\s+(-?[\d.]+|-?inf|nan)\s+LUFS")
    peak = _last(r"True peak:\s*\n\s*Peak:\s+(-?[\d.]+|-?inf|nan)\s+dBFS")
    return integrated, peak


async def loudness_gain_db(
    name: str, media_path: Path, label: str = "", offset_db: float = 0.0,
) -> float:
    """Gain berechnen, um die Lautheit auf LOUDNESS_TARGET_LUFS + Offset zu bringen."""
    integrated, peak = await measure_loudness(media_path)
    suffix = f" ({label})" if label else ""
    if integrated is None:
        log.debug("[%s] Lautheitsmessung ohne Ergebnis%s – Audio unverändert", name, suffix)
        return 0.0
    if integrated <= -69.0 and (peak is None or peak <= -60.0):
        # Praktisch stumm – nicht noch Rauschen hochziehen.
        return 0.0
    offset = max(-20.0, min(20.0, float(offset_db or 0.0)))
    gain = (LOUDNESS_TARGET_LUFS + offset) - integrated
    max_boost = LOUDNESS_MAX_BOOST_DB + max(0.0, offset)
    gain = max(LOUDNESS_MAX_CUT_DB, min(max_boost, gain))
    gain = round(gain, 2)
    log.info(
        "[%s] Lautheit%s: %.1f LUFS, Peak %s → Gain %+.1f dB",
        name, suffix, integrated,
        f"{peak:.1f} dBTP" if peak is not None else "?",
        gain,
    )
    return gain


def get_loudness_offset_db(settings: dict[str, Any]) -> float:
    """Lautstärke-Offset in dB relativ zu YouTube-Niveau (0 = YouTube, + lauter, - leiser)."""
    try:
        v = float(settings.get("loudness_offset_db", 0.0) or 0.0)
    except Exception:
        return 0.0
    return round(max(-20.0, min(20.0, v)) * 2.0) / 2.0


def get_audio_sync_seconds(settings: dict[str, Any]) -> float:
    """Tonversatz in Sekunden (-10.0 bis +10.0; positiv = Ton später)."""
    try:
        v = float(settings.get("audio_sync_seconds", 0.0) or 0.0)
    except Exception:
        return 0.0
    return round(max(-10.0, min(10.0, v)), 1)


def audio_norm_filters(
    gain_db: float, sync_seconds: float = 0.0, duration: float = 0.0,
) -> list[str]:
    filters = [f"volume={gain_db:.2f}dB"]
    if gain_db > 0.0:
        filters.append(f"alimiter=limit={LOUDNESS_LIMITER:.3f}:level=disabled:latency=true")
    sync = float(sync_seconds or 0.0)
    if duration and duration > 0:
        max_shift = max(0.0, duration - 0.1)
        sync = max(-max_shift, min(max_shift, sync))
    if sync > 0.005:
        # Ton später: Audio-Zeitstempel nach vorn schieben und am Videoende abschneiden.
        filters.append(f"asetpts=PTS+{sync:.3f}/TB")
        if duration and duration > 0:
            filters.append(f"atrim=end={duration:.3f}")
    elif sync < -0.005:
        # Ton früher: Anfang des Audios abschneiden und Zeitstempel neu bei 0 beginnen.
        filters.append(f"atrim=start={abs(sync):.3f}")
        filters.append("asetpts=PTS-STARTPTS")
    return filters


@dataclass
class Segment:
    uid: str
    info: dict[str, Any]
    ts_path: str
    duration: float
    next_offset: float


class PublisherStopped(Exception):
    """Publisher ist nicht mehr verbunden (z. B. On-Demand-Seitenkanal ohne Zuschauer beendet)."""


class WorkerError(Exception):
    pass


class SegmentSwitchAborted(Exception):
    """Aktuelles Segment wird wegen eines Seitenwechsels vorzeitig beendet (Publisher bleibt an)."""


class SegmentSeekAborted(Exception):
    """Aktuelles Segment wird für einen Sprung innerhalb des Videos unterbrochen."""


class SegmentPauseAborted(Exception):
    """Aktuelles Segment wird für eine Pause unterbrochen."""


class VideoTooShort(Exception):
    """Video ist kürzer als die eingestellte Mindestdauer und wird übersprungen."""


class VideoTooLong(Exception):
    """Video ist länger als die eingestellte Maximaldauer und wird übersprungen."""


def _download_aborted(obj: Any) -> bool:
    """Download-Abbruch prüfen (Worker-Stopp oder laufender Seitenwechsel)."""
    if obj.stop_event.is_set():
        return True
    ev = getattr(obj, "_prepare_cancel", None)
    return bool(ev is not None and ev.is_set())


def _resume_meta_path(out_path: Path) -> Path:
    return out_path.parent / (out_path.name + ".resume.json")


def _is_partial_preload_dir(path: Path) -> bool:
    try:
        return path.is_dir() and (path / PARTIAL_MARKER).is_file()
    except OSError:
        return False


# ---------------------------------------------------------------------------- Schnelles TS-Retiming
# MPEG-TS speichert Zeitstempel (PTS/DTS/PCR) direkt in den 188-Byte-Paketen.
# Statt die komplette Datei durch ffmpeg neu zu muxen, lassen sich diese
# Zeitstempel beim Umschalten/Vorbereiten in einem reinen Durchlauf verschieben.
# Das ist deutlich schneller als ein vollständiger Copy-Remux und hält die
# Bitströme unverändert.
_TS_MASK33 = (1 << 33) - 1


def _is_mpegts_file(path: Path) -> bool:
    try:
        st = path.stat()
        if st.st_size < 376 or st.st_size % 188 != 0:
            return False
        with open(path, "rb") as fh:
            head = fh.read(376)
        return len(head) >= 376 and head[0] == 0x47 and head[188] == 0x47
    except OSError:
        return False


def _pts_decode(buf: Any, off: int) -> int:
    return (
        ((buf[off] & 0x0E) << 29)
        | (buf[off + 1] << 22)
        | ((buf[off + 2] & 0xFE) << 14)
        | (buf[off + 3] << 7)
        | ((buf[off + 4] & 0xFE) >> 1)
    )


def _pts_encode(buf: Any, off: int, value: int) -> None:
    prefix = buf[off] & 0xF0
    value &= _TS_MASK33
    buf[off] = prefix | ((value >> 29) & 0x0E) | 0x01
    buf[off + 1] = (value >> 22) & 0xFF
    buf[off + 2] = ((value >> 14) & 0xFE) | 0x01
    buf[off + 3] = (value >> 7) & 0xFF
    buf[off + 4] = ((value << 1) & 0xFE) | 0x01


def _ts_pes_pts_offsets(buf: Any, pkt_off: int) -> list[tuple[int, int]]:
    """(Offset, Wert) aller PTS/DTS-Felder am PES-Beginn eines TS-Pakets."""
    if not (buf[pkt_off + 1] & 0x40):  # kein Payload-Start
        return []
    afc = (buf[pkt_off + 3] >> 4) & 0x03
    pay = pkt_off + 4
    if afc & 0x02:
        afl = buf[pay]
        pay += 1 + afl
    if not (afc & 0x01) or pay + 9 > pkt_off + 188:
        return []
    if buf[pay] != 0 or buf[pay + 1] != 0 or buf[pay + 2] != 1:
        return []
    sid = buf[pay + 3]
    if not ((0xC0 <= sid <= 0xEF) or sid in (0xBD, 0xFD, 0xFC, 0xBF)):
        return []
    flags = buf[pay + 7]
    out: list[tuple[int, int]] = []
    if flags & 0x80:
        if pay + 14 <= pkt_off + 188:
            out.append((pay + 9, _pts_decode(buf, pay + 9)))
        if (flags & 0xC0) == 0xC0 and pay + 19 <= pkt_off + 188:
            out.append((pay + 14, _pts_decode(buf, pay + 14)))
    return out


def _ts_first_timestamp(data: bytes) -> int | None:
    """Erster (kleinster) PTS im TS – passend zu ffmpeg `-output_ts_offset`."""
    first: int | None = None
    for pkt in range(0, len(data) - 187, 188):
        if data[pkt] != 0x47:
            continue
        fields = _ts_pes_pts_offsets(data, pkt)
        if not fields:
            continue
        val = fields[0][1]  # erster Eintrag ist immer der PTS
        if first is None or val < first:
            first = val
    return first


def _retime_ts_file_sync(src: Path, out: Path, new_offset: float) -> None:
    """MPEG-TS-Datei per Zeitstempel-Verschiebung auf `new_offset` umsetzen."""
    out.parent.mkdir(parents=True, exist_ok=True)
    with open(src, "rb") as fh:
        probe_buf = fh.read(188 * 4096)
        first_ts = _ts_first_timestamp(probe_buf)
        # Falls der erste Block noch keinen PES-Kopf enthielt (sehr große PSI/Nullpakete),
        # weiterlesen, bis ein Zeitstempel gefunden ist.
        while first_ts is None:
            more = fh.read(188 * 4096)
            if not more:
                break
            probe_buf += more
            first_ts = _ts_first_timestamp(probe_buf)
            if len(probe_buf) > 188 * 1024 * 64:
                break
        if first_ts is None:
            raise RuntimeError("kein PTS/DTS im TS gefunden")
        first_sec = first_ts / 90000.0
        delta = int(round((float(new_offset) - first_sec) * 90000.0))
        fh.seek(0)
        with open(out, "wb") as dst:
            while True:
                chunk = fh.read(188 * 4096)
                if not chunk:
                    break
                if len(chunk) % 188:
                    raise RuntimeError("TS-Länge nicht durch 188 teilbar")
                buf = bytearray(chunk)
                for pkt in range(0, len(buf), 188):
                    if buf[pkt] != 0x47:
                        raise RuntimeError("TS-Sync verloren")
                    afc = (buf[pkt + 3] >> 4) & 0x03
                    if afc & 0x02:
                        pay = pkt + 4
                        afl = buf[pay]
                        if afl > 0 and pay + 1 < pkt + 188 and (buf[pay + 1] & 0x10):
                            pcr = pay + 2
                            if pcr + 6 <= pkt + 188:
                                base = (
                                    (buf[pcr] << 25) | (buf[pcr + 1] << 17)
                                    | (buf[pcr + 2] << 9) | (buf[pcr + 3] << 1)
                                    | (buf[pcr + 4] >> 7)
                                )
                                ext = ((buf[pcr + 4] & 0x01) << 8) | buf[pcr + 5]
                                base = (base + delta) & _TS_MASK33
                                buf[pcr] = (base >> 25) & 0xFF
                                buf[pcr + 1] = (base >> 17) & 0xFF
                                buf[pcr + 2] = (base >> 9) & 0xFF
                                buf[pcr + 3] = (base >> 1) & 0xFF
                                buf[pcr + 4] = ((base & 1) << 7) | 0x7E | ((ext >> 8) & 1)
                                buf[pcr + 5] = ext & 0xFF
                    if buf[pkt + 1] & 0x40:
                        for off, val in _ts_pes_pts_offsets(buf, pkt):
                            _pts_encode(buf, off, val + delta)
                dst.write(buf)
    if out.stat().st_size < 1024:
        with contextlib.suppress(FileNotFoundError):
            out.unlink()
        raise RuntimeError("TS-Retiming ergab leere Datei")


# ============================================================================ MediaMTX
class MediaMTX:
    LOG_MAX_BYTES = 8 * 1024 * 1024

    def __init__(self, config_path: Path) -> None:
        self.config_path = config_path
        self.log_path = self.config_path.parent / "mediamtx.log"
        self.proc: asyncio.subprocess.Process | None = None
        self.stdout_task: asyncio.Task | None = None
        self.stderr_task: asyncio.Task | None = None
        self.client = httpx.AsyncClient(base_url=MEDIAMTX_API, timeout=httpx.Timeout(8.0, connect=3.0))
        self._stopping = False

    def write_config(self) -> None:
        hls_block = """# Klassisches MPEG-TS-HLS (keine Low-Latency-Parts, kein separates Audio-FMP4):
# maximal kompatibel mit iOS Safari über HTTP/1.1-Proxy. 1-s-Zielsegmente (real
# durch Keyframes ~1,5-2 s begrenzt) mit 5 Segmenten im Fenster: kleiner als die
# alten 5x2 s, aber genug Puffer, damit Player bei GOP-Schwankungen nicht aussteigen.
hlsVariant: mpegts
hlsSegmentCount: 5
hlsSegmentDuration: 1s
hlsSegmentMaxSize: 50MB"""
        log_file = json.dumps(str(self.log_path))
        cfg = f"""# Automatisch erzeugt von tube2rtsp
logLevel: info
logDestinations: [stdout, file]
logFile: {log_file}
# Lange Timeouts: zwischen Startbild und erstem Video (oder bei langsamen Downloads)
# darf der Publisher auch mal > 20 s keine Pakete senden, ohne getrennt zu werden.
readTimeout: 1800s
writeTimeout: 1800s
api: yes
apiAddress: 127.0.0.1:9997
rtsp: yes
rtspTransports: [tcp, udp]
rtspAddress: :{RTSP_PORT}
rtmp: no
hls: yes
hlsAddress: 127.0.0.1:8888
hlsAllowOrigin: '*'
{hls_block}
webrtc: no
srt: no
moq: no
metrics: no
pprof: no
playback: no

authInternalUsers:
  - user: any
    pass:
    ips: []
    permissions:
      - action: publish
      - action: read
  - user: any
    pass:
    ips: ["127.0.0.1", "::1"]
    permissions:
      - action: api

paths:
  {MIX_STREAM}:
    source: publisher
"""
        self.config_path.parent.mkdir(parents=True, exist_ok=True)
        self.config_path.write_text(cfg, encoding="utf-8")

    async def start(self) -> None:
        self._stopping = False
        # Protokolldatei beim Start rotieren, damit sie nicht unbegrenzt wächst.
        try:
            if self.log_path.exists() and self.log_path.stat().st_size > self.LOG_MAX_BYTES:
                old_log = self.log_path.with_name(self.log_path.name + ".1")
                with contextlib.suppress(FileNotFoundError):
                    old_log.unlink()
                self.log_path.replace(old_log)
        except OSError:
            pass
        self.write_config()
        self.proc = await asyncio.create_subprocess_exec(
            MEDIAMTX_BIN,
            str(self.config_path),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        self.stdout_task = asyncio.create_task(
            self._pump_stream(self.proc.stdout), name="mediamtx-stdout",
        )
        self.stderr_task = asyncio.create_task(
            self._pump_stream(self.proc.stderr), name="mediamtx-stderr",
        )
        deadline = time.monotonic() + 15.0
        while time.monotonic() < deadline:
            if self.proc.returncode is not None:
                raise RuntimeError(f"MediaMTX wurde sofort beendet (Code {self.proc.returncode})")
            try:
                r = await self.client.get("/v3/config/global/get")
                if r.status_code == 200:
                    log.info("MediaMTX läuft (API erreichbar auf %s)", MEDIAMTX_API)
                    return
            except Exception:
                pass
            await asyncio.sleep(0.2)
        raise RuntimeError("MediaMTX-API nicht erreichbar")

    async def _pump_stream(self, stream: asyncio.StreamReader | None) -> None:
        if stream is None:
            return
        try:
            while True:
                raw = await stream.readline()
                if not raw:
                    break
                line = raw.decode("utf-8", "replace").strip()
                if not line:
                    continue
                upper = line
                if " ERR " in upper or " FTL " in upper:
                    log.error("[mediamtx] %s", line[:1000])
                elif " WRN " in upper:
                    log.warning("[mediamtx] %s", line[:1000])
                elif " DBG " in upper:
                    log.debug("[mediamtx] %s", line[:1000])
                else:
                    # Info-Zeilen (u. a. RTSP-/HLS-Sessions, Client-Verbindungen)
                    # sichtbar in WebUI-/Docker-Logs protokollieren.
                    log.info("[mediamtx] %s", line[:1000])
        except asyncio.CancelledError:
            raise
        except Exception:
            pass

    def is_alive(self) -> bool:
        return self.proc is not None and self.proc.returncode is None

    async def stop(self) -> None:
        self._stopping = True
        proc = self.proc
        if proc is not None and proc.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                proc.terminate()
            try:
                await asyncio.wait_for(proc.wait(), timeout=6.0)
            except asyncio.TimeoutError:
                with contextlib.suppress(ProcessLookupError):
                    proc.kill()
                with contextlib.suppress(Exception):
                    await proc.wait()
        for attr in ("stdout_task", "stderr_task"):
            task = getattr(self, attr)
            if task is not None:
                task.cancel()
                with contextlib.suppress(Exception):
                    await task
                setattr(self, attr, None)
        with contextlib.suppress(Exception):
            await self.client.aclose()

    # ------------------------------------------------------------------ API-Helfer
    async def add_or_patch_path(self, name: str, cfg: dict[str, Any]) -> bool:
        try:
            r = await self.client.post(f"/v3/config/paths/add/{name}", json=cfg)
            if r.status_code == 200:
                return True
            if r.status_code in (400, 409):
                r = await self.client.patch(f"/v3/config/paths/patch/{name}", json=cfg)
                if r.status_code == 200:
                    return True
            log.warning("MediaMTX-Pfad %s konnte nicht angelegt werden: HTTP %s %s", name, r.status_code, r.text[:200])
            return False
        except Exception as exc:
            log.warning("MediaMTX-API-Fehler beim Anlegen von %s: %s", name, exc)
            return False

    async def delete_path(self, name: str) -> None:
        try:
            r = await self.client.delete(f"/v3/config/paths/delete/{name}")
            if r.status_code not in (200, 404):
                log.debug("MediaMTX-Pfad %s löschen: HTTP %s", name, r.status_code)
        except Exception as exc:
            log.debug("MediaMTX-API-Fehler beim Löschen von %s: %s", name, exc)

    async def config_path_names(self) -> list[str]:
        try:
            r = await self.client.get("/v3/config/paths/list")
            if r.status_code != 200:
                return []
            data = r.json()
            items = data.get("items") if isinstance(data, dict) else data
            return [str(i.get("name")) for i in (items or []) if isinstance(i, dict) and i.get("name")]
        except Exception:
            return []

    async def path_info(self, name: str) -> dict[str, Any] | None:
        try:
            r = await self.client.get(f"/v3/paths/get/{name}")
            if r.status_code != 200:
                return None
            data = r.json()
            return data if isinstance(data, dict) else None
        except Exception:
            return None

    async def session_readers(self) -> dict[str, list[dict[str, Any]]]:
        """Aktive RTSP-Lese-Sessions je Pfad inkl. remoteAddr und User-Agent."""
        out: dict[str, list[dict[str, Any]]] = {}
        try:
            r = await self.client.get("/v3/rtspsessions/list", params={"itemsPerPage": 200})
            if r.status_code != 200:
                return out
            data = r.json()
            items = data.get("items") if isinstance(data, dict) else data
            for it in items or []:
                if not isinstance(it, dict) or str(it.get("state") or "") != "read":
                    continue
                path = str(it.get("path") or "").strip()
                addr = str(it.get("remoteAddr") or "").strip()
                if not path or not addr:
                    continue
                ip, sep, port = addr.rpartition(":")
                if not sep:
                    ip, port = addr, ""
                ip = ip.strip("[]")
                out.setdefault(path, []).append({
                    "ip": ip,
                    "addr": addr,
                    "port": int(port) if port.isdigit() else None,
                    "user_agent": str(it.get("userAgent") or "").strip(),
                    "protocol": "RTSP",
                })
        except Exception:
            pass
        return out

    async def paths_snapshot(self) -> dict[str, dict[str, Any]]:
        out: dict[str, dict[str, Any]] = {}
        try:
            r = await self.client.get("/v3/paths/list", params={"itemsPerPage": 100})
            if r.status_code != 200:
                return out
            data = r.json()
            items = data.get("items") if isinstance(data, dict) else data
            for it in items or []:
                if not isinstance(it, dict) or not it.get("name"):
                    continue
                name = str(it["name"])
                source = it.get("source")
                live = bool(it.get("ready")) or source is not None or bool(it.get("readyTime"))
                readers = it.get("readerCount")
                if readers is None:
                    readers = len(it.get("readers") or [])
                out[name] = {"live": live, "readers": int(readers or 0), "source": source}
        except Exception:
            pass
        return out


def path_is_live(info: dict[str, Any] | None) -> bool:
    if not info:
        return False
    source = info.get("source")
    return bool(info.get("ready")) or source is not None or bool(info.get("readyTime"))


# ============================================================================ Worker
class StreamWorker:
    def __init__(
        self,
        manager: "WorkerManager",
        name: str,
        kind: str,
        site_id: str | None = None,
        on_demand: bool = False,
        start_site_id: str | None = None,
        start_on_site: int = 0,
    ) -> None:
        self.manager = manager
        self.store: ConfigStore = manager.store
        self.start_site_id = start_site_id
        self.start_on_site = max(0, int(start_on_site or 0))
        self.scheduler: PlaylistManager = manager.scheduler
        self.name = name
        self.kind = kind                  # "mix" | "site"
        self.site_id = site_id
        self.on_demand = on_demand
        self.stop_event = asyncio.Event()
        self.task: asyncio.Task | None = None
        self.producer_task: asyncio.Task | None = None
        self.filler_task: asyncio.Task | None = None
        self._writing_seg: "Segment | None" = None
        self._video_src: "Segment | None" = None   # vollständige Quelle des laufenden Videos (für Spulen)
        self._seek_req: float | None = None
        self._seek_target: float = 0.0
        self._seek_base: float = 0.0
        self._paused = False
        self._pause_req = False
        self._pause_position = 0.0
        self._pause_info: dict[str, Any] | None = None
        self._remuxing = False
        self.proc: asyncio.subprocess.Process | None = None
        self.proc_stderr_task: asyncio.Task | None = None
        self.cache_dir = CACHE_DIR / "streams" / name
        self.queue: "asyncio.Queue[Segment]" = asyncio.Queue(maxsize=2)
        self.pending_infos: deque[dict[str, Any]] = deque()
        self.seq = 0
        self.next_offset = 0.0
        self.held: set[str] = set()
        self._preparing_uid: str | None = None   # gerade vom Producer gepicktes/vorbereitetes Video
        self._preparing_site_id: str | None = None
        self.failed_attempts = 0
        self.mix_site_id: str | None = None
        self.mix_videos_on_site = 0
        # Sanfter Seitenwechsel: Publisher/RTSP-Verbindung bleibt bestehen, der
        # Producer verwirft die alte Seite und springt zur angeforderten Seite.
        self.skip_event = asyncio.Event()
        self._switch_ack = asyncio.Event()
        self._switching = False
        self._switch_pending = False              # Wechsel angefordert, Ziel wird noch vorbereitet
        self._switch_req_event = asyncio.Event()  # weckt Producer bei ausstehendem Seitenwechsel
        self._switch_mode: str | None = None      # "site" | "video" | "jump"
        self._switch_target: str | None = None
        self._jump_uid: str | None = None
        self._jump_site_id: str | None = None
        self._jump_site_count: int | None = None
        self._epoch = 0
        self._pick_seq = 0
        self._pick_snapshots: dict[str, tuple[int, str | None, int]] = {}
        self._drop_snaps: list[tuple[int, str | None, int]] = []
        self._last_end_offset = 0.0
        # Aktuelles Video wiederholen (Loop): nur für den Mix-Kanal.
        self.repeat_enabled = False
        self._repeat_synced = False
        self._repeat_template: Segment | None = None
        self._repeat_ctl = asyncio.Event()
        self._prepare_cancel = threading.Event()
        self._cleanup_done = False
        self._ffmpeg_lines: deque[str] = deque(maxlen=12)
        self._slate_sent_for_wait = 0.0
        self.state: dict[str, Any] = {
            "name": name,
            "kind": kind,
            "site_id": site_id,
            "on_demand": on_demand,
            "status": "starting",
            "detail": "Startet …",
            "current": None,
            "prefetch": None,
            "cycle": None,
            "pending": [],
            "started_at": time.time(),
            "last_error": "",
            "played_count": 0,
            "failed_count": 0,
            "bytes_sent": 0,
            "position": None,
            "repeat": False,
        }
        self._started_at = time.monotonic()
        self._sent_any = False                 # Publisher hat bereits Daten bekommen (Slate/Video)
        self._startup_grace_until = 0.0        # kurze Frist, damit fertiger Vorrat ohne Slate startet

    # ------------------------------------------------------------------ Steuerung
    def start(self) -> None:
        self.state["started_at"] = time.time()
        self.task = asyncio.create_task(self._run_guarded(), name=f"worker-{self.name}")

    def is_running(self) -> bool:
        return self.task is not None and not self.task.done()

    async def stop(self) -> None:
        self.stop_event.set()
        proc = self.proc
        if proc is not None and proc.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                proc.kill()
        task = self.task
        if task is not None and not task.done():
            try:
                await asyncio.wait_for(asyncio.shield(task), timeout=8.0)
            except (asyncio.TimeoutError, asyncio.CancelledError):
                task.cancel()
                with contextlib.suppress(BaseException):
                    await asyncio.gather(task, return_exceptions=True)
            except Exception:
                pass
        self._cleanup()

    def _has_queued_real(self) -> bool:
        return any(
            not info.get("system") and not info.get("repeat_copy")
            for info in self.pending_infos
        )

    def _drain_queue_for_switch(self) -> None:
        """Wartende Segmente verwerfen (aktuelles Video bleibt unberührt)."""
        while True:
            try:
                qseg = self.queue.get_nowait()
            except asyncio.QueueEmpty:
                break
            if qseg.info.get("system"):
                with contextlib.suppress(FileNotFoundError):
                    os.remove(qseg.ts_path)
            else:
                self._drop_segment(qseg)
        self.pending_infos.clear()

    def _queued_segments(self) -> list[Segment]:
        return list(self.queue._queue)

    def skip_queued_real(self, uid: str) -> dict[str, Any] | None:
        """Ein fertiges, wartendes Segment entfernen (für „Überspringen & als gespielt merken")."""
        if self.kind != "mix":
            return None
        segs = self._queued_segments()
        target = next(
            (s for s in segs if s.uid == uid and not s.info.get("system") and not s.info.get("repeat_copy")),
            None,
        )
        if target is None:
            return None
        remaining = [s for s in segs if s.uid != uid]
        while True:
            try:
                self.queue.get_nowait()
            except asyncio.QueueEmpty:
                break
        for s in remaining:
            self.queue.put_nowait(s)
        self.pending_infos.clear()
        for s in remaining:
            self.pending_infos.append(dict(s.info))
        self._discard_segment(target)
        return dict(target.info)

    def _drain_queue_for_jump(self) -> None:
        """Wartende Vorschau-Segmente vor dem Playlist-Ziel verwerfen (ohne Rotations-Rücknahme)."""
        while True:
            try:
                qseg = self.queue.get_nowait()
            except asyncio.QueueEmpty:
                break
            if qseg.info.get("system"):
                with contextlib.suppress(FileNotFoundError):
                    os.remove(qseg.ts_path)
            else:
                self._drop_segment(qseg, remember_snap=False)
        self.pending_infos.clear()

    def request_play_queued(self, uid: str) -> bool:
        """Playlist-Auswahl: ein bereits fertiges, wartendes Segment sofort als Nächstes spielen."""
        if self.kind != "mix" or self._switching:
            return False
        segs = self._queued_segments()
        idx = next((i for i, seg in enumerate(segs) if seg.uid == uid), None)
        if idx is None:
            return False
        if self.repeat_enabled or self._repeat_synced or self._repeat_template is not None:
            self._clear_repeat_state()
        remaining: list[Segment] = []
        for i, seg in enumerate(segs):
            real = not seg.info.get("system") and not seg.info.get("repeat_copy")
            if i < idx:
                if real:
                    self._drop_segment(seg, remember_snap=False)
                else:
                    with contextlib.suppress(FileNotFoundError):
                        os.remove(seg.ts_path)
            elif i == idx or real:
                remaining.append(seg)
            else:
                with contextlib.suppress(FileNotFoundError):
                    os.remove(seg.ts_path)
        while True:
            try:
                self.queue.get_nowait()
            except asyncio.QueueEmpty:
                break
        for seg in remaining:
            self.queue.put_nowait(seg)
        self.pending_infos.clear()
        for seg in remaining:
            self.pending_infos.append(dict(seg.info))
        self._switch_mode = "jump"
        self._jump_uid = uid
        self._jump_site_id = None
        self._jump_site_count = None
        self._switch_target = None
        self._epoch += 1
        self._switch_ack.clear()
        self._drop_snaps = []
        self._switch_pending = False
        self._switching = True
        self.skip_event.set()
        log.info("[%s] Playlist-Auswahl angefordert", self.name)
        return True

    def request_play_preloaded(self, uid: str) -> bool:
        """Playlist-Auswahl: ein vorgeladenes Video als Nächstes vorbereiten und sanft umschalten."""
        if self.kind != "mix" or self._switching:
            return False
        if self.repeat_enabled or self._repeat_synced or self._repeat_template is not None:
            self._clear_repeat_state()
        self._switch_mode = "jump"
        self._jump_uid = uid
        self._switch_target = None
        self._epoch += 1
        self._switch_ack.clear()
        self._drop_snaps = []
        self._drain_queue_for_jump()
        self._switch_pending = True
        self._switch_req_event.set()
        log.info(
            "[%s] Playlist-Auswahl angefordert – aktuelles Video läuft weiter, bis das Ziel bereit ist",
            self.name,
        )
        return True

    def apply_site_lock(self, site_id: str | None) -> None:
        """Nur noch Videos dieser Seite spielen (bzw. Lock aufheben)."""
        if self.kind != "mix":
            return
        if site_id:
            self.mix_site_id = site_id
            self.mix_videos_on_site = 0
        # Wartende Segmente anderer Seiten verwerfen; gleiche Seite behalten.
        kept: list[Segment] = []
        while True:
            try:
                qseg = self.queue.get_nowait()
            except asyncio.QueueEmpty:
                break
            real = not qseg.info.get("system") and not qseg.info.get("repeat_copy")
            if site_id and real and str(qseg.info.get("site_id") or "") == site_id:
                kept.append(qseg)
            elif real and not site_id:
                kept.append(qseg)
            elif real:
                self._drop_segment(qseg, remember_snap=False)
            else:
                with contextlib.suppress(FileNotFoundError):
                    os.remove(qseg.ts_path)
        for seg in kept:
            self.queue.put_nowait(seg)
        self.pending_infos.clear()
        for seg in kept:
            self.pending_infos.append(dict(seg.info))
        if site_id and self._preparing_uid:
            ent = self.manager.preloader.entries.get(self._preparing_uid)
            prep_site = ent.site_id if ent is not None else self._preparing_site_id
            if prep_site and prep_site != site_id:
                self._switch_req_event.set()
        self._set_prefetch(None)

    def request_next_site(self, site_id: str) -> None:
        """Mix-Stream auf die nächste Seite umschalten.

        Läuft das aktuelle Video noch, wird es weiter gespielt, bis das erste Video der
        Zielseite fertig vorbereitet ist; erst dann erfolgt der Umbruch.
        """
        if self.kind != "mix":
            return
        if self.repeat_enabled or self._repeat_synced or self._repeat_template is not None:
            self._clear_repeat_state()
        self._switch_mode = "site"
        self._switch_target = site_id
        self._epoch += 1
        if not self._switching:
            self._switch_ack.clear()
            self._drop_snaps = []
        self.mix_site_id = site_id
        self.mix_videos_on_site = 0
        try:
            sites_all = self.store.enabled_sites()
            by_id = {s["id"]: s for s in sites_all}
            site_obj = by_id.get(site_id)
            if site_obj is not None:
                self._update_cycle(
                    by_id, [s["id"] for s in sites_all], site_obj,
                    self.store.videos_before_site_switch(),
                )
        except Exception:
            pass
        site = self.store.get_site(site_id) or {}
        if self._switching:
            self.skip_event.set()
            log.info("[%s] Seitenwechsel angefordert: %s", self.name, site.get("name", site_id))
            return
        # Alte Vorschau-Segmente verwerfen, damit Platz für das Zielvideo ist;
        # das aktuell gespielte Segment bleibt unangetastet.
        self._drain_queue_for_switch()
        self._drop_snaps.clear()
        self._switch_pending = True
        self._switch_req_event.set()
        # Vorrat sofort auf die neue Seite umplanen (deren Videos vorladen).
        if self.manager is not None:
            self.manager.preloader.kick()
        log.info(
            "[%s] Seitenwechsel angefordert: %s – aktuelles Video läuft weiter, bis das Ziel bereit ist",
            self.name, site.get("name", site_id),
        )

    def request_next_video(self) -> None:
        """Aktuelles Mix-Video überspringen und mit dem nächsten der Rotation weitermachen (Stream bleibt an).

        Ist das nächste Video schon fertig, wird sofort umgeschaltet; sonst läuft das
        aktuelle Video weiter, bis der Producer das nächste Video fertiggestellt hat.
        """
        if self.kind != "mix":
            return
        if self.repeat_enabled or self._repeat_synced or self._repeat_template is not None:
            self._clear_repeat_state()
        self._switch_mode = "video"
        self._switch_target = None
        self._epoch += 1
        if not self._switching:
            self._switch_ack.clear()
            self._drop_snaps = []
        if self._switching or self._has_queued_real():
            self._switch_pending = False
            if not self._switching:
                self._switching = True
            self.skip_event.set()
            log.info("[%s] Nächstes Video angefordert", self.name)
        else:
            self._switch_pending = True
            log.info(
                "[%s] Nächstes Video angefordert – aktuelles Video läuft weiter, bis das nächste bereit ist",
                self.name,
            )

    def request_seek(self, position: float) -> tuple[bool, str, float]:
        """Innerhalb des aktuellen Videos spulen (Publisher/Stream bleibt verbunden)."""
        if self.kind != "mix":
            return False, "Spulen nur im Mix-Kanal möglich.", 0.0
        if self._switching or self._switch_pending or self._seek_req is not None:
            return False, "Gerade läuft ein Wechsel.", 0.0
        if self.repeat_enabled or self._repeat_synced or self._repeat_template is not None:
            return False, "Wiederholen ist aktiv.", 0.0
        seg = self._writing_seg
        src = self._video_src or seg
        if not self._paused and (seg is None or src is None or seg.info.get("system") or src.info.get("system")):
            return False, "Kein Video aktiv.", 0.0
        if self._paused and src is None:
            return False, "Kein Video aktiv.", 0.0
        try:
            dur = float(src.info.get("duration") or src.duration or 0.0)
            target = max(0.0, min(max(0.1, dur - 0.3), float(position)))
        except Exception:
            return False, "Ungültige Position.", 0.0
        if dur <= 1.0:
            return False, "Video zu kurz.", 0.0
        if self._paused:
            self._pause_position = target
            if self._pause_info is not None:
                self._pause_info["position"] = round(target, 2)
                self.state["current"] = dict(self._pause_info)
            self.state["position"] = round(target, 2)
            return True, "", target
        self._seek_req = target
        log.info("[%s] Spulen angefordert: %s", self.name, fmt_duration(target))
        return True, "", target

    def request_pause(self) -> tuple[bool, str]:
        if self.kind != "mix":
            return False, "Pause nur im Mix-Kanal möglich."
        if self._paused:
            return True, ""
        if self._switching or self._switch_pending or self._seek_req is not None or self._pause_req:
            return False, "Gerade läuft ein Wechsel."
        if self.repeat_enabled or self._repeat_synced or self._repeat_template is not None:
            return False, "Wiederholen ist aktiv."
        seg = self._writing_seg
        src = self._video_src or seg
        if seg is None or src is None or seg.info.get("system") or src.info.get("system"):
            return False, "Kein Video aktiv."
        self._pause_req = True
        log.info("[%s] Pause angefordert", self.name)
        return True, ""

    def request_resume(self) -> tuple[bool, str]:
        if not self._paused:
            return True, ""
        if self._switching or self._switch_pending:
            return False, "Gerade läuft ein Wechsel."
        if self._video_src is None:
            return False, "Kein Video zum Fortsetzen."
        self._paused = False
        self._pause_req = False
        self._seek_target = float(self._pause_position)
        self._seek_base = float(self.next_offset)
        self._last_end_offset = float(self.next_offset)
        self._switch_mode = "seek"
        self._switch_target = None
        self._jump_uid = None
        self._switch_pending = False
        self._switching = True
        self._switch_ack.clear()
        if self._pause_info is not None:
            pinfo = dict(self._pause_info)
            pinfo["started_at"] = time.time()
            pinfo["play_from"] = round(self._pause_position, 2)
            self._pause_info = pinfo
            self.state["current"] = pinfo
            self.state["position"] = round(self._pause_position, 2)
        self.state["status"] = "starting"
        self.state["detail"] = "Setze Wiedergabe fort …"
        self.skip_event.set()
        log.info("[%s] Wiedergabe fortsetzen bei %s", self.name, fmt_duration(self._pause_position))
        return True, ""

    def can_repeat(self) -> bool:
        if self.kind != "mix":
            return False
        if self.repeat_enabled:
            return True
        seg = self._writing_seg
        return bool(seg is not None and not seg.info.get("system"))

    def _purge_played_media(self, uid: str) -> None:
        """Vorschaubild und Vorrats-Cache eines gespielten Videos entfernen."""
        if not uid:
            return
        delete_thumb(uid)
        preloader = getattr(self.manager, "preloader", None)
        if preloader is not None:
            with contextlib.suppress(Exception):
                preloader.purge_uid(uid)

    def _clear_repeat_state(self) -> None:
        """Wiederholungsmodus beenden/aufräumen (Vorlage und Wiederholungssegmente entfernen)."""
        self.repeat_enabled = False
        self.state["repeat"] = False
        self._repeat_synced = False
        self._repeat_ctl.clear()
        tmpl = self._repeat_template
        self._repeat_template = None
        if tmpl is not None:
            uid = str(tmpl.info.get("uid") or tmpl.uid or "")
            if uid and not tmpl.info.get("system"):
                self._purge_played_media(uid)
            with contextlib.suppress(FileNotFoundError):
                os.remove(tmpl.ts_path)

    def set_repeat(self, enabled: bool) -> bool:
        """Aktuelles Mix-Video wiederholen ein-/ausschalten (Loop bis ausgeschaltet wird)."""
        if self.kind != "mix":
            return False
        if enabled:
            if self.repeat_enabled:
                return True
            seg = self._writing_seg
            if seg is None or seg.info.get("system"):
                return False
            self.repeat_enabled = True
            self.state["repeat"] = True
            self._repeat_ctl.set()
            log.info("[%s] Wiederholen aktiviert: %s", self.name, (seg.info.get("title") or "")[:70])
            return True
        if not self.repeat_enabled and not self._repeat_synced and self._repeat_template is None:
            return True
        self.repeat_enabled = False
        self.state["repeat"] = False
        self._repeat_ctl.set()
        log.info("[%s] Wiederholen deaktiviert", self.name)
        return True

    # ------------------------------------------------------------------ Lebenszyklus
    async def _run_guarded(self) -> None:
        try:
            await self._run()
            self.state["status"] = "stopped"
        except asyncio.CancelledError:
            self.state["status"] = "stopped"
            raise
        except PublisherStopped as exc:
            self.state["status"] = "stopped"
            self.state["detail"] = str(exc)
            if not self.stop_event.is_set():
                log.info("[%s] %s", self.name, exc)
        except Exception as exc:
            msg = str(exc) or exc.__class__.__name__
            self.state["status"] = "error"
            self.state["last_error"] = msg
            self.state["detail"] = msg
            if not self.stop_event.is_set():
                log.error("[%s] Worker-Fehler: %s", self.name, msg)
        finally:
            self._cleanup()

    def _cleanup(self) -> None:
        if self._cleanup_done:
            return
        self._cleanup_done = True
        self.stop_event.set()
        proc = self.proc
        if proc is not None and proc.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                proc.kill()
        if self.proc_stderr_task is not None and not self.proc_stderr_task.done():
            self.proc_stderr_task.cancel()
        if self.producer_task is not None and not self.producer_task.done() and self.producer_task is not asyncio.current_task():
            self.producer_task.cancel()
        if self.filler_task is not None and not self.filler_task.done() and self.filler_task is not asyncio.current_task():
            self.filler_task.cancel()
        cur = self._writing_seg
        if cur is not None and not cur.info.get("system"):
            uid = str(cur.uid or cur.info.get("uid") or "")
            if uid:
                self._purge_played_media(uid)
        tmpl = getattr(self, "_repeat_template", None)
        if tmpl is not None and tmpl is not cur:
            uid = str(tmpl.info.get("uid") or "")
            if uid:
                self._purge_played_media(uid)
        self._writing_seg = None
        self._video_src = None
        self._seek_req = None
        self._seek_target = 0.0
        self._seek_base = 0.0
        self._paused = False
        self._pause_req = False
        self._pause_info = None
        while not self.queue.empty():
            with contextlib.suppress(Exception):
                seg = self.queue.get_nowait()
                with contextlib.suppress(FileNotFoundError):
                    os.remove(seg.ts_path)
        self.pending_infos.clear()
        self._switch_pending = False
        self._switch_req_event.clear()
        self.scheduler.release_many(self.held)
        self.held.clear()
        self._pick_snapshots.clear()
        self._drop_snaps.clear()
        self.state["current"] = None
        self.state["pending"] = []
        self.state["prefetch"] = None
        self.state["position"] = None
        shutil.rmtree(self.cache_dir, ignore_errors=True)
        if self.state["status"] not in ("error", "stopped"):
            self.state["status"] = "stopped"

    async def _pump_stderr(self, proc: asyncio.subprocess.Process) -> None:
        assert proc.stderr is not None
        try:
            while True:
                raw = await proc.stderr.readline()
                if not raw:
                    break
                line = raw.decode("utf-8", "replace").strip()
                if not line:
                    continue
                self._ffmpeg_lines.append(line)
                low = line.lower()
                if any(w in low for w in FFMPEG_WARN_WORDS):
                    log.warning("[%s/ffmpeg] %s", self.name, line[:400])
                else:
                    log.debug("[%s/ffmpeg] %s", self.name, line[:400])
        except asyncio.CancelledError:
            raise
        except Exception:
            pass

    # ------------------------------------------------------------------ Hauptablauf
    async def _run(self) -> None:
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        shutil.rmtree(self.cache_dir, ignore_errors=True)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.state["status"] = "starting"
        self.state["detail"] = "Starte Publisher …"
        url = f"{RTSP_LOCAL_BASE}/{self.name}"
        # Video 1:1 durchreichen; Ton als AAC neu kodieren, weil der RTSP-Muxer
        # AAC nicht direkt aus MPEG-TS kopieren kann (Stream 0:1 sonst Fehler).
        # Kleine Probe-Grenzen: ffmpeg soll die RTSP-Ausgabe schon nach den ersten
        # Startbild-Paketen öffnen, statt bis zum ersten echten Video zu warten.
        cmd = [
            FFMPEG, "-hide_banner", "-loglevel", "warning", "-nostdin",
            "-re", "-probesize", "65536", "-analyzeduration", "100000",
            "-f", "mpegts", "-i", "pipe:0",
            "-map", "0:v:0", "-map", "0:a:0?",
            "-c:v", "copy", "-af", "aresample=async=1",
            "-c:a", "aac", "-b:a", "160k", "-ar", "48000", "-ac", "2",
            "-f", "rtsp", "-rtsp_transport", "tcp", url,
        ]
        log.info("[%s] Starte Publisher → %s", self.name, url)
        self.proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.PIPE,
        )
        self.proc_stderr_task = asyncio.create_task(self._pump_stderr(self.proc), name=f"ffmpeg-stderr-{self.name}")

        # Kein Startbild mehr vorweg: Ist ein Vorratsvideo fertig, wird es direkt
        # als erstes gesendet (siehe _prepare_preloaded_ts). Sonst übernimmt der
        # Filler-Task das Startbild nach einer kurzen Startfrist.
        self.next_offset = 0.0
        self._last_end_offset = 0.0
        self._sent_any = False
        preloader = getattr(self.manager, "preloader", None)
        has_ready = bool(preloader is not None and preloader.has_ready_any())
        self._startup_grace_until = time.monotonic() + (1.5 if has_ready else 0.25)
        self.state["status"] = "playing"
        self.state["detail"] = ""
        self._started_at = time.monotonic()
        log.info("[%s] Publisher läuft (nächster PTS-Offset %.2fs)", self.name, self.next_offset)

        self.filler_task = asyncio.create_task(self._filler_loop(), name=f"filler-{self.name}")
        self.producer_task = asyncio.create_task(self._producer_loop(), name=f"producer-{self.name}")
        try:
            await self._consumer_loop()
        finally:
            for task in (self.producer_task, self.filler_task):
                if task is not None and not task.done():
                    task.cancel()
                    with contextlib.suppress(BaseException):
                        await asyncio.gather(task, return_exceptions=True)

    async def _consumer_loop(self) -> None:
        while not self.stop_event.is_set():
            proc = self.proc
            if proc is None or proc.returncode is not None:
                raise PublisherStopped(
                    "Publisher wurde getrennt (keine Zuschauer mehr oder Stream beendet)"
                )
            if self._switching:
                # Kein Segment aktiv: Producer kann den Umbruch durchführen. Die Warteschlange
                # bleibt dabei unangetastet, damit er das nächste Video ggf. weiterverwenden kann.
                self._switch_ack.set()
                await asyncio.sleep(0.05)
                continue
            if self._paused:
                await self._send_pause_slates()
                continue
            try:
                seg = await asyncio.wait_for(self.queue.get(), timeout=0.5)
            except asyncio.TimeoutError:
                pt = self.producer_task
                if pt is not None and pt.done():
                    exc: BaseException | None = None
                    with contextlib.suppress(BaseException):
                        exc = pt.exception()
                    raise WorkerError(f"Producer beendet: {exc or 'ohne Fehler'}")
                continue
            if self.skip_event.is_set():
                # Sicherheitsnetz: veraltetes Segment verwerfen, falls der Wechsel gerade beginnt.
                self._discard_segment(seg)
                continue
            if seg.info.get("repeat_copy") and not self.repeat_enabled:
                self._discard_segment(seg)
                continue
            if self.repeat_enabled and not seg.info.get("system") and not seg.info.get("repeat_copy"):
                # Rotation ist pausiert (Wiederholen): alte Vorschau-Segmente verwerfen.
                self._drop_segment(seg)
                continue
            if self.pending_infos and not seg.info.get("system"):
                self.pending_infos.popleft()
            if seg.uid:
                self._pick_snapshots.pop(seg.uid, None)
            info = dict(seg.info)
            info["started_at"] = time.time()
            self.state["current"] = info
            self.state["position"] = 0.0
            self.state["status"] = "playing"
            if not info.get("system"):
                self.state["played_count"] += 1
            if seg.uid and not info.get("system") and not info.get("repeat_copy"):
                if self._video_src is None or self._video_src.uid != seg.uid:
                    self._video_src = seg
            self._writing_seg = seg
            self._sent_any = True
            aborted = False
            seeked = False
            paused_abort = False
            try:
                ok = await self._send_file(seg.ts_path, allow_switch_abort=True)
            except SegmentSwitchAborted:
                aborted = True
                ok = False
            except SegmentSeekAborted:
                seeked = True
                ok = False
            except SegmentPauseAborted:
                paused_abort = True
                ok = False
            finally:
                self._writing_seg = None
            if paused_abort:
                elapsed = max(0.0, time.time() - float(info.get("started_at") or time.time()))
                play_from = max(0.0, float(info.get("play_from") or 0.0))
                dur = float(info.get("duration") or 0.0)
                pos = min(dur, play_from + elapsed) if dur > 0 else play_from + elapsed
                base = seg.info.get("offset")
                if base is None:
                    base = max(0.0, seg.next_offset - seg.duration)
                new_offset = float(base) + elapsed + GAP
                self.next_offset = new_offset
                self._last_end_offset = new_offset
                self._pause_position = pos
                self._pause_req = False
                self._paused = True
                src = self._video_src
                if src is not None and Path(seg.ts_path) != Path(src.ts_path):
                    with contextlib.suppress(FileNotFoundError):
                        os.remove(seg.ts_path)
                pinfo = dict(info)
                pinfo["position"] = round(pos, 2)
                self._pause_info = pinfo
                self.state["current"] = pinfo
                self.state["position"] = round(pos, 2)
                self.state["status"] = "paused"
                self.state["detail"] = "Pausiert"
                self._set_prefetch(None)
                log.info("[%s] Pausiert bei %s", self.name, fmt_duration(pos))
                continue
            if seeked:
                # Aktuelles Video an der gewünschten Stelle fortsetzen (gleiche Quelle).
                target = float(self._seek_req if self._seek_req is not None else 0.0)
                self._seek_req = None
                elapsed = max(0.0, time.time() - float(info.get("started_at") or time.time()))
                base = seg.info.get("offset")
                if base is None:
                    base = max(0.0, seg.next_offset - seg.duration)
                new_offset = float(base) + elapsed + GAP
                self.next_offset = new_offset
                self._last_end_offset = new_offset
                self._seek_target = target
                self._seek_base = new_offset
                src = self._video_src
                if src is not None and Path(seg.ts_path) != Path(src.ts_path):
                    with contextlib.suppress(FileNotFoundError):
                        os.remove(seg.ts_path)
                self.state["current"] = None
                self.state["position"] = None
                self._switch_mode = "seek"
                self._switch_target = None
                self._jump_uid = None
                self._switch_pending = False
                self._switching = True
                self._switch_ack.clear()
                self.skip_event.set()
                continue
            if aborted:
                # Aktuelles Video mittendrin beenden und die Zeitachse dort fortsetzen,
                # wo der Publisher aufgehört hat – die RTSP-Verbindung bleibt bestehen.
                elapsed = max(0.0, time.time() - float(info.get("started_at") or time.time()))
                base = seg.info.get("offset")
                if base is None:
                    base = max(0.0, seg.next_offset - seg.duration)
                new_offset = float(base) + elapsed + GAP
                self.next_offset = new_offset
                self._last_end_offset = new_offset
                with contextlib.suppress(FileNotFoundError):
                    os.remove(seg.ts_path)
                src = self._video_src
                if src is not None and Path(src.ts_path) != Path(seg.ts_path):
                    with contextlib.suppress(FileNotFoundError):
                        os.remove(src.ts_path)
                self._video_src = None
                self._seek_req = None
                if seg.uid:
                    self.held.discard(seg.uid)
                    self.scheduler.release(seg.uid)
                if seg.uid and not seg.info.get("system") and not seg.info.get("repeat_copy"):
                    self._purge_played_media(seg.uid)
                self.state["current"] = None
                self.state["position"] = None
                self._switch_ack.set()
                continue
            self._last_end_offset = seg.next_offset
            self.state["current"] = None
            self.state["position"] = None
            if seg.uid:
                self.held.discard(seg.uid)
                self.scheduler.release(seg.uid)
            if (seg.uid and not seg.info.get("system") and not seg.info.get("repeat_copy")
                    and not self.repeat_enabled):
                self._purge_played_media(seg.uid)
            if self.repeat_enabled and not seg.info.get("system") and not seg.info.get("repeat_copy"):
                # Originalvideo als Vorlage für die Wiederholungen behalten.
                self._adopt_repeat_template(seg)
            else:
                with contextlib.suppress(FileNotFoundError):
                    os.remove(seg.ts_path)
            src = self._video_src
            if src is not None:
                if Path(src.ts_path) != Path(seg.ts_path):
                    with contextlib.suppress(FileNotFoundError):
                        os.remove(src.ts_path)
                self._video_src = None
            self._seek_req = None
            if not ok:
                if self.stop_event.is_set():
                    break
                raise PublisherStopped("Publisher hat das nächste Segment nicht angenommen")

    def _adopt_repeat_template(self, seg: Segment) -> None:
        src = Path(seg.ts_path)
        dst = self.cache_dir / "seg" / "repeat-template.ts"
        try:
            dst.parent.mkdir(parents=True, exist_ok=True)
            old = self._repeat_template
            if old is not None and Path(old.ts_path) != dst:
                with contextlib.suppress(FileNotFoundError):
                    os.remove(old.ts_path)
            os.replace(src, dst)
        except Exception as exc:
            log.warning("[%s] Wiederholen: Vorlage konnte nicht behalten werden (%s)", self.name, exc)
            return
        self._repeat_template = Segment(
            uid="", info=dict(seg.info), ts_path=str(dst),
            duration=seg.duration, next_offset=seg.next_offset,
        )
        self._repeat_ctl.set()

    async def _send_file(
        self, path: str | Path, allow_switch_abort: bool = False, pace_duration: float = 0.0,
    ) -> bool:
        proc = self.proc
        if proc is None or proc.stdin is None:
            return False
        try:
            with open(path, "rb") as fh:
                total_size = 0
                if pace_duration > 0:
                    with contextlib.suppress(OSError):
                        total_size = os.path.getsize(path)
                started = time.monotonic()
                sent = 0
                # Immer Vielfache von 188 Byte (MPEG-TS-Paketgröße), damit ein
                # Abbruch beim Umschalten nie mitten in einem TS-Paket endet
                # (sonst AAC-Decode-Fehler/DTS-Sprünge im Publisher).
                read_size = (188 * 44) if pace_duration > 0 and total_size > 0 else (188 * 348)
                while True:
                    if self.stop_event.is_set():
                        return False
                    if allow_switch_abort and self.skip_event.is_set():
                        raise SegmentSwitchAborted()
                    if self._seek_req is not None:
                        raise SegmentSeekAborted()
                    if self._pause_req:
                        raise SegmentPauseAborted()
                    chunk = fh.read(read_size)
                    if not chunk:
                        break
                    proc.stdin.write(chunk)
                    await proc.stdin.drain()
                    sent += len(chunk)
                    if pace_duration > 0 and total_size > 0:
                        # Pause-Slates nahe Echtzeit senden, damit beim Fortsetzen nicht
                        # mehrere Sekunden Slate-Daten im Pipe-Puffer hängen.
                        target = pace_duration * (sent / total_size) * 1.02
                        while True:
                            if self.stop_event.is_set():
                                return False
                            if allow_switch_abort and self.skip_event.is_set():
                                raise SegmentSwitchAborted()
                            remain = target - (time.monotonic() - started)
                            if remain <= 0:
                                break
                            await asyncio.sleep(min(remain, 0.1))
            return not self.stop_event.is_set()
        except SegmentSwitchAborted:
            raise
        except (BrokenPipeError, ConnectionResetError, RuntimeError, OSError) as exc:
            if not self.stop_event.is_set():
                log.debug("[%s] Schreiben zum Publisher abgebrochen: %s", self.name, exc)
            return False

    async def _send_pause_slates(self) -> None:
        """Während der Pause Startbild-Segmente senden, damit Publisher/RTSP verbunden bleiben."""
        _, slate_dur = self.manager.slate_timing()
        step = max(float(slate_dur), 0.5)
        while not self.stop_event.is_set() and self._paused:
            proc = self.proc
            if proc is None or proc.returncode is not None:
                raise PublisherStopped("Publisher wurde getrennt (keine Zuschauer mehr oder Stream beendet)")
            offset = self.next_offset
            self.next_offset = offset + step
            self._last_end_offset = self.next_offset
            try:
                seg = await self.manager.make_slate_segment(self.cache_dir, offset, gap=0.0)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                log.debug("[%s] Pause-Slate fehlgeschlagen: %s", self.name, exc)
                await self._sleep(0.2)
                continue
            self._writing_seg = seg
            try:
                await self._send_file(seg.ts_path, allow_switch_abort=True, pace_duration=float(seg.duration))
            except SegmentSwitchAborted:
                with contextlib.suppress(FileNotFoundError):
                    os.remove(seg.ts_path)
                return
            finally:
                self._writing_seg = None
            with contextlib.suppress(FileNotFoundError):
                os.remove(seg.ts_path)

    async def _sleep(self, seconds: float) -> None:
        with contextlib.suppress(asyncio.TimeoutError):
            await asyncio.wait_for(self.stop_event.wait(), timeout=seconds)

    # ------------------------------------------------------------------ Producer
    def _restore_snapshots(self, snaps: list[tuple[int, str | None, int]]) -> None:
        for _, site_id, count in sorted(snaps, key=lambda x: x[0], reverse=True):
            self.mix_site_id = site_id
            self.mix_videos_on_site = count

    async def _build_seek_clip(self, src: Segment, target: float, new_offset: float) -> Segment | None:
        """Teil des laufenden Videos ab `target` Sekunden als neues Segment bauen (Bild/Ton Copy)."""
        src_path = Path(src.ts_path)
        if not src_path.is_file():
            return None
        out_dir = self.cache_dir / "seg"
        out_dir.mkdir(parents=True, exist_ok=True)
        out = out_dir / f"seek-{time.time_ns()}.ts"
        cmd = [
            FFMPEG, "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
            "-ss", f"{max(0.0, float(target)):.3f}",
            "-i", str(src_path),
            "-map", "0:v:0", "-map", "0:a:0?", "-c", "copy",
            "-output_ts_offset", f"{new_offset:.3f}", "-muxdelay", "0", "-muxpreload", "0",
            "-f", "mpegts", str(out),
        ]
        proc = await asyncio.create_subprocess_exec(
            *cmd, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE,
        )
        try:
            try:
                _, err = await asyncio.wait_for(proc.communicate(), timeout=120.0)
            except asyncio.TimeoutError:
                with contextlib.suppress(ProcessLookupError):
                    proc.kill()
                with contextlib.suppress(FileNotFoundError):
                    out.unlink()
                raise RuntimeError("Spulen: Zeitüberschreitung")
            if proc.returncode != 0 or not out.exists() or out.stat().st_size < 1024:
                tail = err.decode("utf-8", "replace").strip().splitlines()[-3:]
                with contextlib.suppress(FileNotFoundError):
                    out.unlink()
                raise RuntimeError("Spulen fehlgeschlagen: " + (" | ".join(tail) or "unbekannt"))
        except asyncio.CancelledError:
            if proc.returncode is None:
                with contextlib.suppress(ProcessLookupError):
                    proc.kill()
                with contextlib.suppress(BaseException):
                    await proc.wait()
            with contextlib.suppress(FileNotFoundError):
                out.unlink()
            raise
        orig_dur = float(src.info.get("duration") or src.duration or 0.0)
        clip_dur = max(0.0, orig_dur - float(target))
        try:
            probe = await self._ffprobe_json(out)
            pd = float((probe.get("format") or {}).get("duration") or 0.0)
            if pd > 0.05:
                clip_dur = pd
        except Exception:
            pass
        info = dict(src.info)
        info.pop("started_at", None)
        info.pop("position", None)
        info.update({
            "duration": round(orig_dur, 2),
            "play_from": round(float(target), 2),
            "offset": round(new_offset, 2),
            "start_pts": round(new_offset, 2),
            "size": out.stat().st_size,
        })
        return Segment(
            uid=src.uid, info=info, ts_path=str(out),
            duration=float(clip_dur), next_offset=new_offset + float(clip_dur) + GAP,
        )

    async def _retime_any(self, seg: Segment, new_offset: float, **kwargs: Any) -> Segment:
        """Retime inkl. noch ausstehendem Tonversatz (schneller Pfad ohne ffprobe)."""
        sync = float(seg.info.get("audio_sync_pending") or 0.0)
        sync_dur = float(seg.info.get("audio_sync_duration") or seg.duration or 0.0)
        seg.info.pop("audio_sync_pending", None)
        seg.info.pop("audio_sync_duration", None)
        kwargs.setdefault("probe", False)
        return await self._retime_segment(
            seg, new_offset, audio_sync=sync, audio_sync_duration=sync_dur, **kwargs,
        )

    async def _retime_segment(
        self, seg: Segment, new_offset: float,
        keep_src: bool = False, info_extra: dict[str, Any] | None = None,
        new_uid: str | None = None, out_dir: Path | None = None,
        audio_sync: float = 0.0, audio_sync_duration: float = 0.0,
        probe: bool = True,
    ) -> Segment:
        """Bereits remuxtes Segment auf die neue Zeitachse setzen.

        Ohne Tonversatz per Copy-Remux; bei Tonversatz wird nur die Tonspur neu
        kodiert (Bild bleibt Copy), damit der Versatz ohne Neuladen wirkt.
        """
        src = Path(seg.ts_path)
        target_dir = out_dir or src.parent
        target_dir.mkdir(parents=True, exist_ok=True)
        out = target_dir / f"retime-{time.time_ns()}.ts"
        fast_done = False
        if abs(audio_sync) <= 0.005 and _is_mpegts_file(src):
            # Schneller Pfad: MPEG-TS-Zeitstempel direkt verschieben, statt die
            # gesamte Datei durch ffmpeg neu zu muxen (spart beim Umschalten Zeit).
            loop = asyncio.get_running_loop()
            fut = loop.run_in_executor(None, _retime_ts_file_sync, src, out, float(new_offset))
            try:
                await asyncio.shield(fut)
                fast_done = True
            except asyncio.CancelledError:
                def _cleanup_later(_f: Any) -> None:
                    with contextlib.suppress(Exception):
                        out.unlink()
                fut.add_done_callback(_cleanup_later)
                raise
            except Exception as exc:
                log.debug("[%s] Schnelles TS-Retiming fehlgeschlagen (%s) – ffmpeg-Fallback", self.name, exc)
                with contextlib.suppress(FileNotFoundError):
                    out.unlink()
        if not fast_done:
            cmd = [
                FFMPEG, "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
                "-i", str(src),
                "-map", "0:v:0", "-map", "0:a:0?",
            ]
            if abs(audio_sync) > 0.005:
                cmd += [
                    "-c:v", "copy",
                    "-c:a", "aac", "-aac_coder", "fast", "-b:a", "192k", "-ar", "48000", "-ac", "2",
                    "-af", ",".join(audio_norm_filters(0.0, audio_sync, audio_sync_duration)),
                ]
            else:
                cmd += ["-c", "copy"]
            cmd += [
                "-output_ts_offset", f"{new_offset:.3f}", "-muxdelay", "0", "-muxpreload", "0",
                "-f", "mpegts", str(out),
            ]
            proc = await asyncio.create_subprocess_exec(
                *cmd, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE,
            )
            try:
                try:
                    _, err = await asyncio.wait_for(proc.communicate(), timeout=300.0)
                except asyncio.TimeoutError:
                    with contextlib.suppress(ProcessLookupError):
                        proc.kill()
                    with contextlib.suppress(FileNotFoundError):
                        out.unlink()
                    raise RuntimeError("Umsetzen auf neue Zeitachse: Zeitüberschreitung")
                if proc.returncode != 0 or not out.exists() or out.stat().st_size < 1024:
                    tail = err.decode("utf-8", "replace").strip().splitlines()[-3:]
                    with contextlib.suppress(FileNotFoundError):
                        out.unlink()
                    raise RuntimeError("Umsetzen auf neue Zeitachse fehlgeschlagen: " + (" | ".join(tail) or "unbekannt"))
            except asyncio.CancelledError:
                if proc.returncode is None:
                    with contextlib.suppress(ProcessLookupError):
                        proc.kill()
                    with contextlib.suppress(BaseException):
                        await proc.wait()
                with contextlib.suppress(FileNotFoundError):
                    out.unlink()
                raise
        dur = seg.duration
        if probe:
            try:
                pdata = await self._ffprobe_json(out)
                dur = float((pdata.get("format") or {}).get("duration") or dur)
            except Exception:
                pass
        info = dict(seg.info)
        if info_extra:
            info.update(info_extra)
        info["offset"] = round(new_offset, 2)
        info["start_pts"] = round(new_offset, 2)
        info["size"] = out.stat().st_size
        info["duration"] = round(dur, 2)
        if not keep_src:
            with contextlib.suppress(FileNotFoundError):
                src.unlink()
        return Segment(
            uid=seg.uid if new_uid is None else new_uid,
            info=info, ts_path=str(out), duration=dur,
            next_offset=new_offset + dur + GAP,
        )

    async def _apply_switch(self) -> None:
        """Sanften Wechsel abschließen (Publisher bleibt verbunden)."""
        try:
            await asyncio.wait_for(self._switch_ack.wait(), timeout=8.0)
        except asyncio.TimeoutError:
            log.warning("[%s] Wechsel: Consumer hat nicht rechtzeitig bestätigt", self.name)
        if self.repeat_enabled or self._repeat_synced or self._repeat_template is not None:
            self._clear_repeat_state()
        mode = self._switch_mode or "site"
        target = self._switch_target
        queued: list[Segment] = []
        while True:
            try:
                queued.append(self.queue.get_nowait())
            except asyncio.QueueEmpty:
                break
        base = self._last_end_offset
        if mode == "seek":
            src = self._video_src
            seek_target = float(self._seek_target or 0.0)
            running = base
            new_segs: list[Segment] = []
            if src is not None:
                try:
                    clip = await self._build_seek_clip(src, seek_target, running)
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    log.warning("[%s] Spulen fehlgeschlagen (%s)", self.name, exc)
                    clip = None
                if clip is not None:
                    new_segs.append(clip)
                    running = clip.next_offset
            for pos, qseg in enumerate(queued):
                real = not qseg.info.get("system") and not qseg.info.get("repeat_copy")
                if not real:
                    with contextlib.suppress(FileNotFoundError):
                        os.remove(qseg.ts_path)
                    continue
                try:
                    retimed = await self._retime_any(qseg, running)
                except asyncio.CancelledError:
                    self._drop_segment(qseg, remember_snap=False)
                    for rest in queued[pos + 1:]:
                        if not rest.info.get("system"):
                            self._drop_segment(rest, remember_snap=False)
                    for done in new_segs:
                        self._drop_segment(done, remember_snap=False)
                    raise
                except Exception as exc:
                    log.warning("[%s] Spulen: Folgevideo konnte nicht umgesetzt werden (%s)", self.name, exc)
                    self._drop_segment(qseg, remember_snap=False)
                    continue
                new_segs.append(retimed)
                running = retimed.next_offset
            self._restore_snapshots(self._drop_snaps)
            self._drop_snaps = []
            self.pending_infos.clear()
            old_max = self.queue._maxsize
            self.queue._maxsize = max(old_max, len(new_segs))
            for sseg in new_segs:
                self.queue.put_nowait(sseg)
                self.pending_infos.append(dict(sseg.info))
            self.queue._maxsize = old_max
            self.next_offset = new_segs[-1].next_offset if new_segs else base
            self._switch_mode = None
            self._switch_target = None
            self._jump_uid = None
            self._switch_pending = False
            self.skip_event.clear()
            self._switch_ack.clear()
            self._switching = False
            self._switch_req_event.clear()
            self._seek_target = 0.0
            self._seek_base = 0.0
            if self.manager is not None:
                self.manager.preloader.kick()
            log.info(
                "[%s] Gespult: %s%s",
                self.name, fmt_duration(seek_target),
                "" if new_segs else " (Segment konnte nicht erzeugt werden)",
            )
            return
        if mode in ("jump", "video"):
            # Nächstes Video / Playlist-Auswahl: Zielsegment als Nächstes übernehmen;
            # weitere wartende Segmente danach bleiben erhalten und bekommen eine
            # fortlaufende neue Zeitachse (nichts wird dazwischen neu eingeschoben).
            target_uid = self._jump_uid if mode == "jump" else None
            keep: Segment | None = None
            after: list[Segment] = []
            found = False
            for qseg in queued:
                real = not qseg.info.get("system") and not qseg.info.get("repeat_copy")
                if not found:
                    if real and (mode == "video" or qseg.uid == target_uid):
                        keep = qseg
                        found = True
                    elif real:
                        self._drop_segment(qseg, remember_snap=False)
                    else:
                        with contextlib.suppress(FileNotFoundError):
                            os.remove(qseg.ts_path)
                else:
                    if real:
                        after.append(qseg)
                    else:
                        with contextlib.suppress(FileNotFoundError):
                            os.remove(qseg.ts_path)
            new_segs: list[Segment] = []
            running = base
            keep_ok = False
            if keep is not None:
                try:
                    retimed = await self._retime_any(keep, running)
                except asyncio.CancelledError:
                    self._drop_segment(keep, remember_snap=False)
                    for rest in after:
                        self._drop_segment(rest, remember_snap=False)
                    raise
                except Exception as exc:
                    log.warning(
                        "[%s] Playlist-Auswahl: Umsetzen fehlgeschlagen (%s) – Ziel wird verworfen",
                        self.name, exc,
                    )
                    self._drop_segment(keep, remember_snap=False)
                else:
                    self._pick_snapshots.pop(keep.uid, None)
                    new_segs.append(retimed)
                    running = retimed.next_offset
                    keep_ok = True
            if keep_ok:
                for pos, qseg in enumerate(after):
                    try:
                        retimed = await self._retime_any(qseg, running)
                    except asyncio.CancelledError:
                        self._drop_segment(qseg, remember_snap=False)
                        for rest in after[pos + 1:]:
                            self._drop_segment(rest, remember_snap=False)
                        for done in new_segs:
                            self._drop_segment(done, remember_snap=False)
                        raise
                    except Exception as exc:
                        log.warning(
                            "[%s] Playlist-Auswahl: Folgevideo konnte nicht umgesetzt werden (%s)",
                            self.name, exc,
                        )
                        self._drop_segment(qseg, remember_snap=False)
                    else:
                        new_segs.append(retimed)
                        running = retimed.next_offset
            else:
                for qseg in after:
                    self._drop_segment(qseg, remember_snap=False)
            self._restore_snapshots(self._drop_snaps)
            self._drop_snaps = []
            self.pending_infos.clear()
            for sseg in new_segs:
                self.queue.put_nowait(sseg)
                self.pending_infos.append(dict(sseg.info))
            self.next_offset = new_segs[-1].next_offset if new_segs else base
            self._switch_mode = None
            self._switch_target = None
            self._jump_uid = None
            self._jump_site_id = None
            self._jump_site_count = None
            self._switch_pending = False
            self.skip_event.clear()
            self._switch_ack.clear()
            self._switching = False
            self._switch_req_event.clear()
            if self.manager is not None:
                self.manager.preloader.kick()
            title = str(new_segs[0].info.get("title") or "") if new_segs else ""
            if mode == "jump":
                log.info(
                    "[%s] Playlist-Auswahl ohne Stream-Neustart%s",
                    self.name, f": {title[:70]}" if title else "",
                )
            else:
                log.info("[%s] Nächstes Video ohne Stream-Neustart", self.name)
            return
        keep: Segment | None = None
        # Für Video- und Seitenwechsel gilt: das älteste wartende echte Video ist das
        # fertig vorbereitete Ziel und wird direkt auf die neue Zeitachse gesetzt.
        for idx, qseg in enumerate(queued):
            if not qseg.info.get("system") and not qseg.info.get("repeat_copy"):
                keep = queued.pop(idx)
                break
        for qseg in queued:
            self._drop_segment(qseg)
        self.pending_infos.clear()
        new_seg: Segment | None = None
        if keep is not None:
            try:
                new_seg = await self._retime_any(keep, base)
            except asyncio.CancelledError:
                self._drop_segment(keep)
                raise
            except Exception as exc:
                log.warning(
                    "[%s] Wechsel: Umsetzen fehlgeschlagen (%s) – wird neu vorbereitet",
                    self.name, exc,
                )
                self._drop_segment(keep)
                new_seg = None
            else:
                self._pick_snapshots.pop(keep.uid, None)
        if mode == "video":
            # Verworfene Vorschau-Videos wieder in die Rotation aufnehmen.
            self._restore_snapshots(self._drop_snaps)
            self._drop_snaps = []
        else:
            self._drop_snaps = []
            if target and new_seg is None:
                # Kein fertiges Zielvideo mehr vorhanden: Seite neu auswählen lassen.
                self.mix_site_id = target
                self.mix_videos_on_site = 0
        if new_seg is not None:
            self.next_offset = new_seg.next_offset
            self.queue.put_nowait(new_seg)
            self.pending_infos.append(dict(new_seg.info))
        else:
            self.next_offset = base
        self._switch_mode = None
        self._switch_target = None
        self._switch_pending = False
        self.skip_event.clear()
        self._switch_ack.clear()
        self._switching = False
        self._switch_req_event.clear()
        if mode == "video":
            log.info("[%s] Nächstes Video ohne Stream-Neustart", self.name)
            return
        if self.manager is not None:
            self.manager.preloader.kick()
        name = (self.store.get_site(target) or {}).get("name", target) if target else ""
        log.info("[%s] Seitenwechsel ohne Stream-Neustart: %s", self.name, name)

    async def _enter_repeat(self) -> None:
        """Wiederholungsmodus starten: Rotation pausieren, wartende Vorschau-Videos zurückgeben."""
        while True:
            try:
                seg = self.queue.get_nowait()
            except asyncio.QueueEmpty:
                break
            self._drop_segment(seg)
        self._restore_snapshots(self._drop_snaps)
        self._drop_snaps = []
        self.pending_infos.clear()
        self._repeat_synced = True
        self._repeat_ctl.clear()
        self._set_prefetch(None)
        self.state["detail"] = ""
        log.info("[%s] Wiederholen aktiv – Rotation pausiert", self.name)

    def _leave_repeat(self) -> None:
        """Wiederholungsmodus beenden: Vorlage/Wiederholungssegmente entfernen, Rotation fortsetzen."""
        self._clear_repeat_state()
        while True:
            try:
                seg = self.queue.get_nowait()
            except asyncio.QueueEmpty:
                break
            self._discard_segment(seg)
        self.pending_infos.clear()
        cur = self._writing_seg
        self.next_offset = cur.next_offset if cur is not None else self._last_end_offset
        self._set_prefetch(None)
        log.info("[%s] Wiederholen aus – Rotation läuft weiter", self.name)

    async def _repeat_step(self) -> None:
        """Nächstes Wiederholungssegment (gleiches Video, neue Zeitachse) vorbereiten."""
        if self.skip_event.is_set():
            return
        # Immer nur ein Wiederholungssegment vorausplanen (spart Plattenplatz bei großen Videos).
        if not self.queue.empty():
            await self._sleep(0.15)
            return
        template = self._repeat_template
        if template is None:
            self._repeat_ctl.clear()
            if self.repeat_enabled and self._repeat_template is None and not self.skip_event.is_set():
                with contextlib.suppress(asyncio.TimeoutError):
                    await asyncio.wait_for(self._repeat_ctl.wait(), timeout=0.2)
            return
        if not Path(template.ts_path).exists():
            self._repeat_template = None
            return
        self._remuxing = True
        try:
            offset = self.next_offset
            try:
                rep = await self._retime_segment(
                    template, offset, keep_src=True,
                    info_extra={"repeat_copy": True}, new_uid="",
                )
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                log.warning("[%s] Wiederholen: Segment konnte nicht erzeugt werden (%s)", self.name, exc)
                await asyncio.sleep(0.5)
                return
            if (not self.repeat_enabled or self._repeat_template is not template
                    or self.skip_event.is_set()):
                with contextlib.suppress(FileNotFoundError):
                    os.remove(rep.ts_path)
                return
            self.next_offset = rep.next_offset
            self.queue.put_nowait(rep)
            self.pending_infos.append(dict(rep.info))
            while len(self.pending_infos) > 6:
                self.pending_infos.popleft()
        finally:
            self._remuxing = False

    async def _producer_loop(self) -> None:
        while not self.stop_event.is_set():
            self._preparing_uid = None
            self._preparing_site_id = None
            if self.skip_event.is_set():
                await self._apply_switch()
                continue
            if self._paused:
                await self._sleep(0.2)
                continue
            if self.repeat_enabled:
                if not self._repeat_synced:
                    await self._enter_repeat()
                await self._repeat_step()
                continue
            if self._repeat_synced or self._repeat_template is not None:
                self._leave_repeat()
                continue
            # Warten, falls die Warteschlange voll ist. Beim Mix zählt die eingestellte
            # Vorladezahl: bei preload_count=1 wird nur 1 Folgevideo vorbereitet (ab 2 wie bisher 2).
            target_queue = self.queue.maxsize
            if self.kind == "mix":
                try:
                    pc = int(self.store.settings.get("preload_count", 2) or 0)
                except Exception:
                    pc = 2
                target_queue = max(1, min(int(self.queue.maxsize or 2), pc))
            if not self._switch_pending and (self.queue.full() or self.queue.qsize() >= target_queue):
                await self._sleep(0.15)
                continue
            prev_site, prev_count = self.mix_site_id, self.mix_videos_on_site
            try:
                item = await self._pick_next()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                log.warning("[%s] Auswahl fehlgeschlagen: %s", self.name, exc)
                item = None
            if (item is not None and self.kind == "mix" and self._switch_pending
                    and self._switch_mode == "jump" and self._jump_uid
                    and item.uid != self._jump_uid):
                # Während eines Playlist-Sprungs darf nur das Ziel gepickt werden.
                if not self.manager.preloader.give_back(item):
                    self.scheduler.unpick(item.uid)
                if self._jump_site_id:
                    self.mix_site_id = self._jump_site_id
                    self.mix_videos_on_site = int(self._jump_site_count or 0)
                else:
                    self.mix_site_id, self.mix_videos_on_site = prev_site, prev_count
                continue
            if item is not None:
                self._preparing_uid = item.uid
                self._preparing_site_id = item.site_id
            if item is not None and self.kind == "mix":
                self._pick_seq += 1
                self._pick_snapshots[item.uid] = (self._pick_seq, prev_site, prev_count)
            if self.skip_event.is_set():
                self._preparing_uid = None
                # Auswahl fiel mit dem Wechsel zusammen: Video wieder freigeben.
                if item is not None:
                    if not self.manager.preloader.give_back(item):
                        self.scheduler.unpick(item.uid)
                    snap = self._pick_snapshots.pop(item.uid, None)
                    if snap is not None:
                        self._drop_snaps.append(snap)
                continue
            if (item is not None and self.kind == "mix" and self._switch_pending
                    and self._switch_mode == "site" and item.site_id != self._switch_target):
                # Auswahl der alten Seite während ausstehendem Seitenwechsel: verwerfen
                if not self.manager.preloader.give_back(item):
                    self.scheduler.unpick(item.uid)
                self._pick_snapshots.pop(item.uid, None)
                self._preparing_uid = None
                self.mix_site_id = self._switch_target
                self.mix_videos_on_site = 0
                continue
            if item is None:
                self.state["detail"] = "Warte auf Videos …"
                self._set_prefetch(None)
                with contextlib.suppress(asyncio.TimeoutError):
                    await asyncio.wait_for(self.skip_event.wait(), timeout=2.0)
                continue
            self.state["detail"] = ""
            self.held.add(item.uid)
            site = self.store.get_site(item.site_id) or {
                "id": item.site_id, "name": item.site_name, "adapter": "", "base_url": "", "config": {},
            }
            log.info("[%s] Nächstes Video: %s – %s", self.name, item.site_name, item.title[:100])
            self._prepare_cancel.clear()
            prepare_task = asyncio.create_task(self._prepare(item, site))
            skip_task = asyncio.create_task(self.skip_event.wait())
            repeat_task = asyncio.create_task(self._repeat_ctl.wait())
            req_task = asyncio.create_task(self._switch_req_event.wait())
            req_only = False
            try:
                while True:
                    done, _ = await asyncio.wait(
                        {prepare_task, skip_task, repeat_task, req_task},
                        return_when=asyncio.FIRST_COMPLETED,
                    )
                    if skip_task in done or repeat_task in done or prepare_task in done:
                        break
                    # Ausstehender Seitenwechsel: laufende Vorbereitung der alten Seite abbrechen
                    self._switch_req_event.clear()
                    if (self._switch_pending and self._switch_mode == "site"
                            and item.site_id != self._switch_target):
                        req_only = True
                        break
                    if (self._switch_pending and self._switch_mode == "jump"
                            and self._jump_uid and item.uid != self._jump_uid):
                        req_only = True
                        break
                    locked_site = self.manager.mix_locked_site_id() if self.kind == "mix" else None
                    if locked_site and item.site_id != locked_site:
                        req_only = True
                        break
                    req_task = asyncio.create_task(self._switch_req_event.wait())
            except asyncio.CancelledError:
                self._prepare_cancel.set()
                for task in (prepare_task, skip_task, repeat_task, req_task):
                    if not task.done():
                        task.cancel()
                with contextlib.suppress(BaseException):
                    await asyncio.gather(prepare_task, skip_task, repeat_task, req_task, return_exceptions=True)
                raise
            if req_only:
                for task in (skip_task, repeat_task, req_task):
                    if not task.done():
                        task.cancel()
                with contextlib.suppress(BaseException):
                    await asyncio.gather(skip_task, repeat_task, req_task, return_exceptions=True)
                self._prepare_cancel.set()
                if not prepare_task.done():
                    prepare_task.cancel()
                with contextlib.suppress(BaseException):
                    await prepare_task
                if prepare_task.done():
                    if prepare_task.cancelled():
                        entry = self.manager.preloader.entries.get(item.uid)
                        kept = entry is not None and not entry.claimed and entry.state in ("waiting", "preparing", "ready")
                        if self._switch_mode == "jump" and item.uid != self._jump_uid:
                            # Altes Vorbereitungsvideo vor dem Playlist-Ziel weiter unten einreihen.
                            ent = self.manager.preloader.entries.get(item.uid)
                            if ent is not None and not ent.claimed:
                                self.manager.preloader.defer_uid(item.uid)
                            else:
                                self.scheduler.release(item.uid)
                        elif kept:
                            self.manager.preloader.give_back(item)
                        else:
                            self.scheduler.unpick(item.uid)
                    else:
                        exc: BaseException | None = None
                        with contextlib.suppress(BaseException):
                            exc = prepare_task.exception()
                        if exc is None:
                            self._drop_segment(prepare_task.result())
                        else:
                            self.scheduler.unpick(item.uid)
                self.held.discard(item.uid)
                self._pick_snapshots.pop(item.uid, None)
                self._drop_snaps.clear()
                self._set_prefetch(None)
                continue
            if skip_task in done or repeat_task in done:
                for task in (skip_task, repeat_task, req_task):
                    if not task.done():
                        task.cancel()
                with contextlib.suppress(BaseException):
                    await asyncio.gather(skip_task, repeat_task, req_task, return_exceptions=True)
                # Wechsel/Wiederholen: laufende Vorbereitung abbrechen, noch nicht gesendetes Video zurückgeben.
                self._prepare_cancel.set()
                if not prepare_task.done():
                    prepare_task.cancel()
                with contextlib.suppress(BaseException):
                    await prepare_task
                if prepare_task.done():
                    if prepare_task.cancelled():
                        entry = self.manager.preloader.entries.get(item.uid)
                        kept = entry is not None and not entry.claimed and entry.state in ("waiting", "preparing", "ready")
                        if kept:
                            self.manager.preloader.give_back(item)
                        else:
                            self.scheduler.unpick(item.uid)
                        snap = self._pick_snapshots.pop(item.uid, None)
                        if snap is not None:
                            self._drop_snaps.append(snap)
                    else:
                        exc: BaseException | None = None
                        with contextlib.suppress(BaseException):
                            exc = prepare_task.exception()
                        if exc is None:
                            self._drop_segment(prepare_task.result())
                        else:
                            self.scheduler.unpick(item.uid)
                            snap = self._pick_snapshots.pop(item.uid, None)
                            if snap is not None:
                                self._drop_snaps.append(snap)
                self.held.discard(item.uid)
                self._set_prefetch(None)
                continue
            for task in (skip_task, repeat_task, req_task):
                if not task.done():
                    task.cancel()
            with contextlib.suppress(BaseException):
                await asyncio.gather(skip_task, repeat_task, req_task, return_exceptions=True)
            try:
                seg = prepare_task.result()
            except asyncio.CancelledError:
                raise
            except PublisherStopped:
                raise
            except Exception as exc:
                msg = str(exc) or exc.__class__.__name__
                if isinstance(exc, (VideoTooShort, VideoTooLong)):
                    kind = "lang" if isinstance(exc, VideoTooLong) else "kurz"
                    log.info("[%s] Video zu %s übersprungen (%s – %s): %s",
                             self.name, kind, item.site_name, item.title[:70], msg)
                    self.scheduler.mark_filtered(item, msg)
                    self.held.discard(item.uid)
                    self._pick_snapshots.pop(item.uid, None)
                    self._set_prefetch(None)
                    continue
                log.warning(
                    "[%s] Video übersprungen (%s – %s): %s",
                    self.name, item.site_name, item.title[:70], msg,
                )
                self.scheduler.mark_failed(item, msg)
                self.held.discard(item.uid)
                self._pick_snapshots.pop(item.uid, None)
                self.state["failed_count"] += 1
                self.state["last_error"] = msg
                self._set_prefetch(None)
                continue
            self._set_prefetch(None)
            if self.skip_event.is_set():
                self._drop_segment(seg)
                continue
            if self._switch_pending and self.kind == "mix":
                matches = False
                if self._switch_mode == "jump":
                    matches = bool(self._jump_uid and seg.uid == self._jump_uid)
                elif self._switch_mode == "video":
                    matches = not seg.info.get("system") and not seg.info.get("repeat_copy")
                elif self._switch_mode == "site":
                    if seg.info.get("site_id") == self._switch_target:
                        matches = True
                    else:
                        # Vorbereitung der alten Seite während ausstehendem Seitenwechsel
                        self._drop_segment(seg)
                        self._drop_snaps.clear()
                        continue
                if matches:
                    # Ziel ist fertig: jetzt erst das laufende Video unterbrechen und umschalten.
                    self._drain_queue_for_switch()
                    self._switch_pending = False
                    self._switch_ack.clear()
                    self._switching = True
                    self.queue.put_nowait(seg)
                    self.pending_infos.append(dict(seg.info))
                    self.skip_event.set()
                    continue
            # Segment in die Warteschlange geben (mit Stop-/Wechsel-/Wiederholen-Prüfung)
            queued = False
            stale_pending = False
            while not self.stop_event.is_set():
                if self.skip_event.is_set() or self.repeat_enabled:
                    break
                if (self._switch_pending and self.kind == "mix" and self._switch_mode == "site"
                        and seg.info.get("site_id") != self._switch_target):
                    stale_pending = True
                    break
                try:
                    self.queue.put_nowait(seg)
                    queued = True
                    break
                except asyncio.QueueFull:
                    await self._sleep(0.15)
            if not queued:
                self._drop_segment(seg)
                if stale_pending and not self.stop_event.is_set():
                    self._drop_snaps.clear()
                    continue
                if (self.skip_event.is_set() or self.repeat_enabled) and not self.stop_event.is_set():
                    continue
                return
            self.pending_infos.append(dict(seg.info))
            while len(self.pending_infos) > 6:
                self.pending_infos.popleft()

    def _discard_segment(self, seg: Segment) -> None:
        with contextlib.suppress(FileNotFoundError):
            os.remove(seg.ts_path)
        if seg.uid:
            self.held.discard(seg.uid)
            self.scheduler.release(seg.uid)

    def _drop_segment(self, seg: Segment, remember_snap: bool = True) -> None:
        """Nicht gesendetes Segment verwerfen und das Video wieder in die Rotation aufnehmen."""
        self._discard_segment(seg)
        if seg.uid and not seg.info.get("system"):
            self.scheduler.unpick(seg.uid)
            snap = self._pick_snapshots.pop(seg.uid, None)
            if snap is not None and remember_snap:
                self._drop_snaps.append(snap)

    async def _filler_loop(self) -> None:
        """Hält den RTSP-Stream am Leben: zeigt das Startbild in Schleife, solange
        gerade kein echtes Video geschrieben wird und keins in der Warteschlange liegt
        (z. B. während eines langsamen Downloads)."""
        # Startbild-Segmente lückenlos aneinanderreihen (kein PTS-Gap), sonst summiert
        # sich der Audio-Ausgleich des Publishers über viele Slates zu einem Versatz auf.
        _, slate_dur = self.manager.slate_timing()
        step = max(float(slate_dur), 0.5)
        while not self.stop_event.is_set():
            await self._sleep(0.2)
            if self.stop_event.is_set():
                break
            if not self._sent_any and time.monotonic() < self._startup_grace_until:
                continue
            if self._remuxing or self._switching or self._paused:
                continue
            if not self.queue.empty():
                continue
            cur = self._writing_seg
            if cur is not None and not cur.info.get("system"):
                continue
            # Zeitscheibe synchron reservieren, damit der Producer nicht in die
            # gleiche PTS-Region rutscht, während das Slate-Segment erzeugt wird.
            epoch = self._epoch
            offset = self.next_offset
            self.next_offset = offset + step
            try:
                seg = await self.manager.make_slate_segment(self.cache_dir, offset, gap=0.0)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                log.debug("[%s] Slate-Füller fehlgeschlagen: %s", self.name, exc)
                continue
            cur2 = self._writing_seg
            discard = (
                self.stop_event.is_set()
                or self._switching
                or self._epoch != epoch
                or not self.queue.empty()
                or (cur2 is not None and not cur2.info.get("system"))
            )
            if discard:
                with contextlib.suppress(FileNotFoundError):
                    os.remove(seg.ts_path)
                continue
            try:
                self.queue.put_nowait(seg)
            except asyncio.QueueFull:
                with contextlib.suppress(FileNotFoundError):
                    os.remove(seg.ts_path)

    def _set_prefetch(self, data: dict[str, Any] | None) -> None:
        self.state["prefetch"] = data

    # ------------------------------------------------------------------ Auswahl (Mix / Einzelseite)
    async def _pick_next(self) -> VideoItem | None:
        if self.kind == "site":
            if not self.site_id:
                return None
            site = self.store.get_site(self.site_id)
            if not site or not site.get("enabled", True):
                return None
            return await self.manager.pick_for_site(site)
        return await self._pick_mix()

    async def _pick_mix(self) -> VideoItem | None:
        sites = self.store.enabled_sites()
        if not sites:
            self.state["cycle"] = None
            return None
        by_id = {s["id"]: s for s in sites}
        order = [s["id"] for s in sites]
        locked = self.manager.mix_locked_site_id() if self.kind == "mix" else None
        if locked and locked in by_id:
            self.mix_site_id = locked
            site = by_id[locked]
            limit = self.store.videos_before_site_switch()
            self._update_cycle(by_id, order, site, limit)
            item = await self.manager.pick_for_site(site)
            if item is not None:
                self.mix_videos_on_site = min(limit, self.mix_videos_on_site + 1)
                self._update_cycle(by_id, order, site, limit)
                return item
            return None
        if self.mix_site_id not in by_id:
            if self.start_site_id in by_id:
                self.mix_site_id = self.start_site_id
                self.mix_videos_on_site = max(0, int(self.start_on_site or 0))
            else:
                self.mix_site_id = self.manager.rotation_start_site(order)
                self.mix_videos_on_site = 0
            self.start_site_id = None
            self.start_on_site = 0
        attempts = 0
        while attempts <= len(order) and not self.stop_event.is_set():
            site = by_id.get(self.mix_site_id or "")
            if site is None:
                self.mix_site_id = self.manager.rotation_start_site(order)
                self.mix_videos_on_site = 0
                site = by_id[self.mix_site_id]
            limit = self.store.videos_before_site_switch()
            self._update_cycle(by_id, order, site, limit)
            if self.mix_videos_on_site < limit:
                # Ist das nächste Vorratsvideo noch nicht fertig, aber eine spätere
                # Seite der Rotation hat schon eins: das nächstgelegene fertige
                # vorziehen, statt auf das unfertige zu warten.
                preloader = self.manager.preloader if self.manager is not None else None
                if (self.kind == "mix" and preloader is not None and not locked
                        and not preloader.has_ready(site["id"])):
                    scan_id = site["id"]
                    for _ in range(max(0, len(order) - 1)):
                        scan_id = self.manager.next_rotation_site(order, scan_id)
                        if scan_id == site["id"]:
                            break
                        cand = by_id.get(scan_id)
                        if cand is not None and preloader.has_ready(scan_id):
                            log.info(
                                "[%s] %s noch nicht fertig – ziehe fertiges Video von %s vor",
                                self.name, site.get("name", site["id"]), cand.get("name", scan_id),
                            )
                            self.mix_site_id = scan_id
                            self.mix_videos_on_site = 0
                            site = cand
                            self._update_cycle(by_id, order, site, limit)
                            break
                item = await self.manager.pick_for_site(site)
                if item is not None:
                    self.mix_videos_on_site += 1
                    self._update_cycle(by_id, order, site, limit)
                    return item
                log.debug("[%s] Keine Videos von %s verfügbar – nächste Seite", self.name, site.get("name"))
            self.mix_site_id = self.manager.next_rotation_site(order, self.mix_site_id)
            self.mix_videos_on_site = 0
            attempts += 1
        return None

    def _update_cycle(self, by_id: dict[str, dict[str, Any]], order: list[str], site: dict[str, Any], limit: int) -> None:
        next_site_id = site["id"]
        next_site_name = site.get("name", "")
        locked = self.manager.mix_locked_site_id() if self.manager is not None else None
        if not locked and self.manager is not None and len(order) > 1:
            nid = self.manager.next_rotation_site(order, site["id"])
            if nid in by_id:
                next_site_id = nid
                next_site_name = by_id[nid].get("name", nid)
        self.state["cycle"] = {
            "order": order,
            "sites": [{"id": i, "name": by_id[i].get("name", i)} for i in order],
            "current_site_id": site["id"],
            "current_site_name": site.get("name", ""),
            "next_site_id": next_site_id,
            "next_site_name": next_site_name,
            "videos_on_site": self.mix_videos_on_site,
            "limit": limit,
        }

    # ------------------------------------------------------------------ Vorbereiten (resolve, download, remux)
    async def _prepare(self, item: VideoItem, site: dict[str, Any]) -> Segment:
        settings = self.store.settings
        preloader = self.manager.preloader
        dl_dir: Path | None = None
        gave_back = False
        try:
            def _on_preload_wait(entry: PreloadEntry) -> None:
                # Solange ein bereits zugewiesenes Vorrat-Video noch lädt, Fortschritt anzeigen,
                # statt die Oberfläche nur „Warte auf nächstes Video …“ sehen zu lassen.
                self._set_prefetch({
                    "stage": "preload", "title": item.title, "site_name": item.site_name,
                    "pct": entry.pct,
                    "detail": entry.detail or "Warte auf vorab geladenes Video …",
                })

            try:
                entry = await preloader.acquire(item, _on_preload_wait)
            except asyncio.CancelledError:
                gave_back = preloader.give_back(item)
                raise
            try:
                if entry is not None:
                    # Vorab getestetes und geladenes Video aus dem Preload-Vorrat
                    resolved: ResolvedStream = entry.resolved or ResolvedStream(
                        mode="http", url=item.url, label="Vorrat",
                    )
                    log.info("[%s] Verwende vorab geladenes Video: %s", self.name, item.title[:70])
                    self._set_prefetch({
                        "stage": "remux", "title": item.title, "site_name": item.site_name,
                        "pct": None, "detail": "Vorab geladen – bereite Wiedergabe vor …",
                    })
                    if entry.norm_ts and Path(entry.norm_ts).exists():
                        return await self._prepare_preloaded_ts(item, entry)
                    media_path = Path(entry.media_path)
                else:
                    self._set_prefetch({
                        "stage": "resolve", "title": item.title, "site_name": item.site_name,
                        "pct": None, "detail": "Löse Video-URL auf …",
                    })
                    resolved = await adapters.resolve(site, item, settings)
                    log.debug("[%s] Aufgelöst: %s (%s, %s)", self.name, item.title[:70], resolved.mode, resolved.label)
                    self.seq += 1
                    dl_dir = self.cache_dir / "dl" / f"{self.seq:05d}"
                    dl_dir.mkdir(parents=True, exist_ok=True)
                    # Nächstes Video (kein fertiges Folgevideo in der Warteschlange) →
                    # ohne Limit; Vorausschau für übernächstes Video → gedrosselt.
                    unlimited = lambda: not self._has_queued_real()
                    if _is_unlimited(unlimited):
                        log.info(
                            "[%s] Nächstes Video lädt ohne Limit: %s",
                            self.name, item.title[:70],
                        )
                    if resolved.mode == "http":
                        media_path = await self._download_http(
                            item, resolved, dl_dir, unlimited=unlimited,
                        )
                    elif resolved.mode == "hls":
                        media_path = await self._download_hls(
                            item, resolved, dl_dir, unlimited=unlimited,
                        )
                    else:
                        media_path = await self._download_ytdlp(
                            item, resolved, dl_dir, unlimited=unlimited,
                        )
                    self._set_prefetch({
                        "stage": "remux", "title": item.title, "site_name": item.site_name,
                        "pct": None, "detail": "Bereite Wiedergabe vor …",
                    })
                if not thumb_exists(item.uid):
                    await generate_thumbnail(media_path, item.uid)
                return await self._remux_segment(item, media_path, resolved)
            finally:
                if entry is not None:
                    preloader.release(item)
        except asyncio.CancelledError:
            # Bei Seitenwechsel/Stopp freigeben, außer das Video liegt wieder im Vorrat.
            if not gave_back:
                self.scheduler.release(item.uid)
            raise
        finally:
            if dl_dir is not None:
                shutil.rmtree(dl_dir, ignore_errors=True)

    async def _prepare_preloaded_ts(self, item: VideoItem, entry: PreloadEntry) -> Segment:
        """Bereits normalisiertes Vorrats-TS per Copy-Remux auf die aktuelle Zeitachse setzen."""
        src = Path(entry.norm_ts)
        probe = await self._ffprobe_json(src)
        streams = probe.get("streams") or []
        vstreams = [
            s for s in streams
            if s.get("codec_type") == "video" and not ((s.get("disposition") or {}).get("attached_pic"))
        ]
        if not vstreams:
            raise RuntimeError("Vorbereitetes Vorrats-Segment ohne Videospur")
        vstream = vstreams[0]
        astreams = [s for s in streams if s.get("codec_type") == "audio"]
        fmt = probe.get("format") or {}
        try:
            dur = float(fmt.get("duration") or vstream.get("duration") or 0.0)
            src_start = float(fmt.get("start_time") or 0.0)
        except Exception:
            dur = 0.0
            src_start = 0.0
        resolved = entry.resolved or ResolvedStream(mode="http", url=item.url, label="Vorrat")
        sync_seconds = get_audio_sync_seconds(self.store.settings) if astreams else 0.0
        # Tonversatz ist beim Vorladen bereits in norm.ts eingebacken. Nur wenn die
        # Einstellung seitdem geändert wurde, muss die Differenz beim Start neu
        # kodiert werden; sonst reicht ein schneller Copy-Remux (kein 30-s-Warten).
        baked_sync = float(getattr(entry, "audio_sync_seconds", 0.0) or 0.0)
        pending_sync = sync_seconds - baked_sync
        if abs(pending_sync) <= 0.005:
            pending_sync = 0.0
        try:
            sync_duration = float(vstream.get("duration") or dur or 0.0)
        except Exception:
            sync_duration = float(dur or 0.0)
        out_dir = self.cache_dir / "seg"
        out_dir.mkdir(parents=True, exist_ok=True)
        self._remuxing = True
        try:
            offset = self.next_offset
            info: dict[str, Any] = {
                "uid": item.uid,
                "title": item.title, "site_id": item.site_id, "site_name": item.site_name,
                "url": item.url, "duration": round(float(dur), 2),
                "width": vstream.get("width"), "height": vstream.get("height"),
                "vcodec": str(vstream.get("codec_name") or "").lower(),
                "acodec": str(astreams[0].get("codec_name") or "").lower() if astreams else "",
                "audio_copied": False, "loudness_gain_db": entry.loudness_gain_db,
                "audio_sync_seconds": sync_seconds,
                "reencoded": False, "label": resolved.label,
                "size": src.stat().st_size, "offset": round(offset, 2),
                "start_pts": round(offset, 2), "system": False,
            }
            pseudo = Segment(
                uid=item.uid, info=info, ts_path=str(src),
                duration=float(dur), next_offset=offset + float(dur) + GAP,
            )
            direct_start = (
                abs(pending_sync) <= 0.005
                and not self._sent_any
                and self._writing_seg is None
                and self.queue.empty()
                and not self._switch_pending
                and not self.skip_event.is_set()
            )
            if direct_start:
                # Streamstart mit fertigem Vorrat: norm.ts ist bereits ein
                # vollständiges MPEG-TS. Per Hardlink übernehmen und direkt senden –
                # kein vollständiger Copy-Remux vor dem ersten Paket.
                raw_path = out_dir / f"raw-{time.time_ns()}.ts"
                try:
                    os.link(src, raw_path)
                except OSError:
                    shutil.copyfile(src, raw_path)
                start = max(0.0, float(src_start or 0.0))
                info["offset"] = round(start, 2)
                info["start_pts"] = round(start, 2)
                info["size"] = raw_path.stat().st_size
                info["fast_start"] = True
                seg = Segment(
                    uid=item.uid, info=info, ts_path=str(raw_path),
                    duration=float(dur), next_offset=start + float(dur) + GAP,
                )
                log.info(
                    "[%s] Schnellstart: Vorratsvideo direkt ohne Copy-Remux: %s",
                    self.name, item.title[:70],
                )
            elif self._switch_pending and self.kind == "mix":
                # Ziel für einen anstehenden Wechsel: noch nicht neu takten; das passiert
                # direkt beim Umschalten (_apply_switch) – spart einen kompletten Remux.
                raw_path = out_dir / f"raw-{time.time_ns()}.ts"
                try:
                    os.link(src, raw_path)
                except OSError:
                    shutil.copyfile(src, raw_path)
                info["native_start_time"] = src_start
                info["audio_sync_pending"] = pending_sync
                info["audio_sync_duration"] = sync_duration
                info["size"] = raw_path.stat().st_size
                seg = Segment(
                    uid=item.uid, info=info, ts_path=str(raw_path),
                    duration=float(dur), next_offset=offset + float(dur) + GAP,
                )
            else:
                seg = await self._retime_segment(
                    pseudo, offset, keep_src=True, out_dir=out_dir,
                    audio_sync=pending_sync, audio_sync_duration=sync_duration, probe=False,
                )
            self.next_offset = seg.next_offset
        finally:
            self._remuxing = False
        log.info(
            "[%s] Bereit: %s – %s (%s, %sx%s, %s)",
            self.name, item.site_name, item.title[:70], fmt_duration(seg.duration),
            info.get("width") or "?", info.get("height") or "?", info.get("vcodec") or "?",
        )
        return seg

    def _progress(self, item: VideoItem, detail: str, done: int | None = None, total: int | None = None) -> None:
        pct = None
        if done is not None and total and total > 0:
            pct = max(0, min(100, int(done * 100 / total)))
        self._set_prefetch({
            "stage": "download", "title": item.title, "site_name": item.site_name,
            "pct": pct, "detail": detail,
            "downloaded": done, "total": total or None,
        })

    async def _download_http(
        self, item: VideoItem, resolved: ResolvedStream, dl_dir: Path, unlimited: Any = False,
    ) -> Path:
        path_low = urlparse(resolved.url).path.lower()
        ext = ".mp4"
        for cand in (".mp4", ".webm", ".mkv", ".mov", ".m4v", ".ts"):
            if cand in path_low:
                ext = cand
                break
        out_path = dl_dir / f"media{ext}"
        await asyncio.to_thread(self._download_http_sync, item, resolved, out_path, unlimited)
        return out_path

    PARALLEL_MIN_BYTES = 16 * 1024 * 1024
    PARALLEL_MAX_PARTS = 16
    PARALLEL_WORKERS = 12
    PART_TARGET_BYTES = 8 * 1024 * 1024

    def _download_http_sync(
        self, item: VideoItem, resolved: ResolvedStream, out_path: Path, unlimited: Any = False,
    ) -> None:
        """Direkter Datei-Download per curl_cffi (Chrome-Fingerprint), läuft in einem Thread.

        Große Dateien werden – wenn der Server Range-Requests unterstützt – in mehreren
        Teilen parallel geladen; manche CDNs drosseln die Geschwindigkeit pro Verbindung.
        Bereits geladene Teile eines verdrängten Downloads werden per Range fortgesetzt.
        """
        import time as _time

        from curl_cffi import requests as curl_requests

        headers = dict(resolved.headers or {})
        headers.setdefault("User-Agent", adapters.USER_AGENT)
        headers.setdefault("Accept", "*/*")
        meta_path = _resume_meta_path(out_path)

        # Range-Unterstützung und Gesamtgröße ermitteln
        total = 0
        try:
            probe_session = curl_requests.Session(impersonate="chrome")
            try:
                pr = probe_session.get(
                    resolved.url, headers={**headers, "Range": "bytes=0-0"},
                    stream=True, timeout=45, allow_redirects=True,
                )
                try:
                    if pr.status_code == 206:
                        cr = pr.headers.get("content-range") or ""
                        m = re.search(r"/(\d+)\s*$", cr)
                        if m:
                            total = int(m.group(1))
                finally:
                    with contextlib.suppress(Exception):
                        pr.close()
            finally:
                with contextlib.suppress(Exception):
                    probe_session.close()
        except Exception as exc:
            log.debug("[%s] Range-Probe fehlgeschlagen: %s", self.name, exc)

        # Falls die Probe scheitert, aber ein Parallel-Teil-Download existiert:
        # dessen bekannte Gesamtgröße zum Fortsetzen nutzen.
        if not total:
            meta = read_json(meta_path, None)
            if isinstance(meta, dict) and meta.get("mode") == "parallel":
                try:
                    total = int(meta.get("total") or 0)
                except Exception:
                    total = 0

        if total >= self.PARALLEL_MIN_BYTES:
            try:
                self._download_parallel(item, resolved, headers, out_path, total, unlimited=unlimited)
                self._progress(item, f"Geladen ({human_bytes(total)})", total, total)
                return
            except PublisherStopped:
                raise
            except Exception as exc:
                if _download_aborted(self):
                    raise PublisherStopped("gestoppt")
                log.warning(
                    "[%s] Paralleler Download fehlgeschlagen (%s) – versuche Einzelverbindung",
                    self.name, exc,
                )
                with contextlib.suppress(FileNotFoundError):
                    out_path.unlink()
                for p in out_path.parent.glob(out_path.name + ".part*"):
                    with contextlib.suppress(FileNotFoundError):
                        p.unlink()
                with contextlib.suppress(FileNotFoundError):
                    meta_path.unlink()

        # Einzelverbindung mit Resume: vorhandene Teil-Datei per Range fortsetzen.
        meta = read_json(meta_path, None)
        existing = out_path.stat().st_size if out_path.is_file() else 0
        if isinstance(meta, dict) and meta.get("mode") == "single":
            try:
                meta_total = int(meta.get("total") or 0)
            except Exception:
                meta_total = 0
            if total and meta_total and meta_total != total:
                # Andere Datei/Quelle als beim Abbruch → neu beginnen.
                existing = 0
                with contextlib.suppress(FileNotFoundError):
                    out_path.unlink()
        elif existing > 0 and total and existing > total:
            existing = 0
            with contextlib.suppress(FileNotFoundError):
                out_path.unlink()
        if total and existing > total:
            existing = 0
            with contextlib.suppress(FileNotFoundError):
                out_path.unlink()
        if total and existing == total and existing >= 1024:
            with contextlib.suppress(Exception):
                meta_path.unlink()
            self._progress(item, f"Geladen ({human_bytes(existing)})", existing, total)
            return
        try:
            atomic_write_json(meta_path, {
                "version": 1, "mode": "single", "total": total, "name": out_path.name,
            })
        except Exception:
            pass
        if existing > 0:
            log.info(
                "[%s] Setze Download fort: %s%s",
                self.name, human_bytes(existing),
                f" / {human_bytes(total)}" if total else "",
            )

        last_exc: Exception | None = None
        for attempt in range(2):
            if _download_aborted(self):
                raise PublisherStopped("gestoppt")
            session = None
            resp = None
            try:
                have = out_path.stat().st_size if out_path.is_file() else 0
                if total and have > total:
                    have = 0
                    with contextlib.suppress(FileNotFoundError):
                        out_path.unlink()
                if total and have == total and have >= 1024:
                    with contextlib.suppress(FileNotFoundError):
                        meta_path.unlink()
                    self._progress(item, f"Geladen ({human_bytes(have)})", have, total)
                    return
                req_headers = dict(headers)
                if have > 0:
                    req_headers["Range"] = f"bytes={have}-"
                session = curl_requests.Session(impersonate="chrome")
                resp = session.get(
                    resolved.url, headers=req_headers, stream=True, timeout=45, allow_redirects=True,
                )
                if resp.status_code == 416 and total and have >= total:
                    with contextlib.suppress(FileNotFoundError):
                        meta_path.unlink()
                    self._progress(item, f"Geladen ({human_bytes(have)})", have, total)
                    return
                if resp.status_code >= 400:
                    raise RuntimeError(f"Download HTTP {resp.status_code}")
                ctype = (resp.headers.get("content-type") or "").lower()
                if "text/html" in ctype:
                    raise RuntimeError("Download lieferte HTML statt Video (evtl. Cloudflare/Token abgelaufen)")
                if resp.status_code == 206 and have > 0:
                    done = have
                    mode = "ab"
                    if not total:
                        cr = resp.headers.get("content-range") or ""
                        m = re.search(r"/(\d+)\s*$", cr)
                        if m:
                            total = int(m.group(1))
                else:
                    # Server ignoriert Range (200) oder es gibt noch keine Teildatei → neu schreiben.
                    have = 0
                    done = 0
                    mode = "wb"
                    total = int(resp.headers.get("content-length") or 0) or total
                last_update = 0.0
                with open(out_path, mode) as fh:
                    for chunk in resp.iter_content(CHUNK):
                        if _download_aborted(self):
                            raise PublisherStopped("gestoppt")
                        if not chunk:
                            continue
                        if not _is_unlimited(unlimited):
                            DOWNLOAD_LIMITER.consume(len(chunk))
                        fh.write(chunk)
                        done += len(chunk)
                        now = _time.monotonic()
                        if now - last_update >= 0.5:
                            last_update = now
                            text = f"Lädt herunter … {human_bytes(done)}"
                            if total:
                                text += f" / {human_bytes(total)}"
                            self._progress(item, text, done, total)
                if total and done < total:
                    raise RuntimeError(f"Download unvollständig ({done}/{total} Bytes)")
                if done < 1024:
                    raise RuntimeError("Download zu klein")
                with contextlib.suppress(FileNotFoundError):
                    meta_path.unlink()
                self._progress(item, f"Geladen ({human_bytes(done)})", done, total or done)
                return
            except PublisherStopped:
                raise
            except Exception as exc:
                last_exc = exc
                # Teil-Datei nicht löschen: der nächste Versuch setzt per Range fort.
                if attempt == 0 and not _download_aborted(self):
                    _time.sleep(1.0)
            finally:
                if resp is not None:
                    with contextlib.suppress(Exception):
                        resp.close()
                if session is not None:
                    with contextlib.suppress(Exception):
                        session.close()
        raise RuntimeError(f"Download fehlgeschlagen: {last_exc}")

    def _download_parallel(
        self, item: VideoItem, resolved: ResolvedStream, headers: dict[str, str],
        out_path: Path, total: int, unlimited: Any = False,
    ) -> None:
        """Datei in mehreren Range-Teilen parallel laden und zusammenfügen.

        Vorhandene Teil-Dateien werden erkannt und per Range ab der bereits
        geschriebenen Position fortgesetzt (Resume nach Verdrängung/Neustart).
        """
        import threading
        import time as _time
        from concurrent.futures import ThreadPoolExecutor, as_completed

        from curl_cffi import requests as curl_requests

        n_parts = max(2, min(self.PARALLEL_MAX_PARTS, (total + self.PART_TARGET_BYTES - 1) // self.PART_TARGET_BYTES))
        chunk = (total + n_parts - 1) // n_parts
        parts = [(i, i * chunk, min(total - 1, (i + 1) * chunk - 1)) for i in range(n_parts) if i * chunk < total]
        workers = min(self.PARALLEL_WORKERS, len(parts))
        meta_path = _resume_meta_path(out_path)
        meta = read_json(meta_path, None)
        layout_ok = (
            isinstance(meta, dict)
            and meta.get("mode") == "parallel"
            and int(meta.get("total") or 0) == total
            and int(meta.get("chunk") or 0) == chunk
            and int(meta.get("parts") or 0) == len(parts)
            and str(meta.get("name") or "") == out_path.name
        )
        if not layout_ok:
            for p in out_path.parent.glob(out_path.name + ".part*"):
                with contextlib.suppress(FileNotFoundError):
                    p.unlink()
            with contextlib.suppress(FileNotFoundError):
                out_path.unlink()
            try:
                atomic_write_json(meta_path, {
                    "version": 1, "mode": "parallel", "total": total,
                    "chunk": chunk, "parts": len(parts), "name": out_path.name,
                })
            except Exception:
                pass

        existing_bytes: dict[int, int] = {}
        initial_done = 0
        for idx, start, end in parts:
            part_path = out_path.parent / f"{out_path.name}.part{idx:02d}"
            want = end - start + 1
            have = part_path.stat().st_size if part_path.is_file() else 0
            if have > want:
                with contextlib.suppress(FileNotFoundError):
                    part_path.unlink()
                have = 0
            existing_bytes[idx] = have
            initial_done += have

        log.info(
            "[%s] Paralleler Download: %s in %d Teilen (%d Verbindungen)%s",
            self.name, human_bytes(total), len(parts), workers,
            f" – setze fort ({human_bytes(initial_done)} vorhanden)" if initial_done else "",
        )
        abort = threading.Event()
        done_lock = threading.Lock()
        state = {"done": initial_done, "last": 0.0}

        def _fetch_part(idx: int, start: int, end: int) -> Path:
            part_path = out_path.parent / f"{out_path.name}.part{idx:02d}"
            want = end - start + 1
            last_exc: Exception | None = None
            for attempt in range(2):
                if _download_aborted(self):
                    raise PublisherStopped("gestoppt")
                if abort.is_set():
                    raise RuntimeError("Download abgebrochen")
                have = part_path.stat().st_size if part_path.is_file() else 0
                if have > want:
                    with contextlib.suppress(FileNotFoundError):
                        part_path.unlink()
                    have = 0
                if have == want:
                    return part_path
                sess = None
                resp = None
                written = have
                try:
                    sess = curl_requests.Session(impersonate="chrome")
                    hs = dict(headers)
                    hs["Range"] = f"bytes={start + have}-{end}"
                    resp = sess.get(resolved.url, headers=hs, stream=True, timeout=45, allow_redirects=True)
                    if resp.status_code != 206:
                        raise RuntimeError(f"Teil {idx}: HTTP {resp.status_code} (206 erwartet)")
                    with open(part_path, "ab" if have else "wb") as fh:
                        for c in resp.iter_content(CHUNK):
                            if _download_aborted(self):
                                raise PublisherStopped("gestoppt")
                            if abort.is_set():
                                raise RuntimeError("Download abgebrochen")
                            if not c:
                                continue
                            if not _is_unlimited(unlimited):
                                DOWNLOAD_LIMITER.consume(len(c))
                            fh.write(c)
                            written += len(c)
                            with done_lock:
                                state["done"] += len(c)
                                now = _time.monotonic()
                                if now - state["last"] >= 0.5:
                                    state["last"] = now
                                    d = state["done"]
                                    self._progress(
                                        item, f"Lädt herunter … {human_bytes(d)} / {human_bytes(total)}", d, total,
                                    )
                    if written < want:
                        raise RuntimeError(f"Teil {idx} unvollständig ({written}/{want})")
                    return part_path
                except PublisherStopped:
                    raise
                except Exception as exc:
                    last_exc = exc
                    # Bereits geschriebene Bytes behalten; nächster Versuch setzt per Range fort.
                    if attempt == 0 and not _download_aborted(self) and not abort.is_set():
                        _time.sleep(0.8)
                finally:
                    if resp is not None:
                        with contextlib.suppress(Exception):
                            resp.close()
                    if sess is not None:
                        with contextlib.suppress(Exception):
                            sess.close()
            raise RuntimeError(f"Teil {idx} fehlgeschlagen: {last_exc}")

        results: dict[int, Path] = {}
        pending = {i: (s, e) for i, s, e in parts}
        last_errors: dict[int, Exception] = {}
        rounds = 3
        with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="dl") as ex:
            # Einzelne Teile können z. B. durch kurzzeitige SSL-/DNS-Aussetzer scheitern.
            # Statt den ganzen Download abzubrechen und langsam per Einzelverbindung neu
            # zu starten, werden nur die fehlenden Teile erneut versucht.
            for round_no in range(rounds):
                if not pending:
                    break
                if abort.is_set():
                    raise RuntimeError("Download abgebrochen")
                if round_no:
                    _time.sleep(1.0 * round_no)
                futures = {ex.submit(_fetch_part, i, s, e): i for i, (s, e) in pending.items()}
                round_errors: dict[int, Exception] = {}
                for fut in as_completed(futures):
                    idx = futures[fut]
                    try:
                        results[idx] = fut.result()
                    except PublisherStopped:
                        abort.set()
                        for f in futures:
                            f.cancel()
                        raise
                    except Exception as exc:
                        round_errors[idx] = exc
                pending = {i: pending[i] for i in round_errors}
                last_errors = round_errors
                if round_errors:
                    log.debug(
                        "[%s] Paralleler Download: %d Teil(e) fehlgeschlagen (Versuch %d/%d): %s – versuche erneut",
                        self.name, len(round_errors), round_no + 1, rounds, next(iter(round_errors.values())),
                    )
        if pending:
            idx = sorted(pending)[0]
            raise RuntimeError(f"Teil {idx} fehlgeschlagen: {last_errors.get(idx)}")

        with open(out_path, "wb") as out:
            for i, _, _ in parts:
                part_path = results[i]
                with open(part_path, "rb") as pf:
                    shutil.copyfileobj(pf, out, 1024 * 1024)
                with contextlib.suppress(FileNotFoundError):
                    part_path.unlink()
        got = out_path.stat().st_size
        if got != total:
            with contextlib.suppress(FileNotFoundError):
                out_path.unlink()
            raise RuntimeError(f"Zusammengesetzte Datei unvollständig ({got}/{total} Bytes)")
        with contextlib.suppress(FileNotFoundError):
            meta_path.unlink()

    async def _download_hls(
        self, item: VideoItem, resolved: ResolvedStream, dl_dir: Path, unlimited: Any = False,
    ) -> Path:
        """Eigenständiger HLS-Downloader (m3u8 → parallele Segmente → media.ts).

        Deutlich schneller als yt-dlp bei kleinen HLS-Fragmenten (z. B. xHamster) und
        teilt sich über den Token-Bucket dasselbe globale Limit wie alle anderen Downloads.
        """
        try:
            return await asyncio.to_thread(self._download_hls_sync, item, resolved, dl_dir, unlimited)
        except PublisherStopped:
            raise
        except Exception as exc:
            if _download_aborted(self):
                raise PublisherStopped("gestoppt")
            log.warning("[%s] HLS-Download fehlgeschlagen (%s) – Fallback yt-dlp", self.name, exc)
            for pat in ("media.ts", "hls-seg-*.ts"):
                for p in dl_dir.glob(pat):
                    with contextlib.suppress(FileNotFoundError):
                        p.unlink()
            fallback_url = resolved.referer or resolved.url
            fb = ResolvedStream(
                mode="ytdlp", url=fallback_url, headers=dict(resolved.headers or {}),
                format=resolved.format or adapters.default_ytdlp_format(
                    self.store.settings.get("video_quality", "best"),
                ),
                impersonate=True, label=resolved.label, referer=resolved.referer,
            )
            return await self._download_ytdlp(item, fb, dl_dir, unlimited=unlimited)

    def _download_hls_sync(
        self, item: VideoItem, resolved: ResolvedStream, dl_dir: Path, unlimited: Any,
    ) -> Path:
        import time as _time
        from concurrent.futures import ThreadPoolExecutor, as_completed

        from curl_cffi import requests as curl_requests

        headers = dict(resolved.headers or {})
        headers.setdefault("User-Agent", adapters.USER_AGENT)
        headers.setdefault("Accept", "*/*")

        def fetch_playlist(url: str) -> tuple[str, str]:
            sess = curl_requests.Session(impersonate="chrome")
            resp = None
            try:
                resp = sess.get(url, headers=headers, timeout=30, allow_redirects=True)
                if resp.status_code >= 400:
                    raise RuntimeError(f"Playlist HTTP {resp.status_code}")
                return resp.text, str(resp.url)
            finally:
                if resp is not None:
                    with contextlib.suppress(Exception):
                        resp.close()
                with contextlib.suppress(Exception):
                    sess.close()

        text, base_url = fetch_playlist(resolved.url)
        for _ in range(3):
            lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
            if not any(ln.startswith("#EXT-X-STREAM-INF") for ln in lines):
                break
            best_url = ""
            best_bw = -1
            for i, ln in enumerate(lines):
                if not ln.startswith("#EXT-X-STREAM-INF"):
                    continue
                m = re.search(r"BANDWIDTH=(\d+)", ln)
                bw = int(m.group(1)) if m else 0
                nxt = next((x for x in lines[i + 1:] if not x.startswith("#")), None)
                if nxt and bw > best_bw:
                    best_bw = bw
                    best_url = urljoin(base_url, nxt)
            if not best_url:
                raise RuntimeError("HLS-Master ohne Variante")
            text, base_url = fetch_playlist(best_url)

        lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
        if any(ln.startswith("#EXT-X-KEY:") and "METHOD=NONE" not in ln.upper() for ln in lines):
            raise RuntimeError("verschlüsseltes HLS")
        init_url = ""
        seg_urls: list[str] = []
        for ln in lines:
            if ln.startswith("#EXT-X-MAP:"):
                m = re.search(r'URI="([^"]+)"', ln)
                if m:
                    init_url = urljoin(base_url, m.group(1))
            elif not ln.startswith("#"):
                seg_urls.append(urljoin(base_url, ln))
        if not seg_urls:
            raise RuntimeError("HLS-Playlist ohne Segmente")

        out_path = dl_dir / "media.ts"
        total = len(seg_urls)
        abort = threading.Event()
        lock = threading.Lock()
        state = {"done": 0, "bytes": 0, "last": 0.0}
        log.debug("[%s] HLS: %d Segmente von %s", self.name, total, resolved.url[:100])
        # Resume: bereits vollständig geladene Segmente (aus einem verdrängten Lauf)
        # wiederverwenden, sofern die Playlist dieselbe Segmentzahl hat.
        hls_meta = dl_dir / "hls.resume.json"
        hmeta = read_json(hls_meta, None)
        if (not isinstance(hmeta, dict) or int(hmeta.get("total") or 0) != total
                or str(hmeta.get("name") or "") != out_path.name):
            for pat in ("hls-seg-*.ts", "hls-seg-*.ts.tmp"):
                for p in dl_dir.glob(pat):
                    with contextlib.suppress(FileNotFoundError):
                        p.unlink()
            with contextlib.suppress(FileNotFoundError):
                out_path.unlink()
            with contextlib.suppress(Exception):
                atomic_write_json(hls_meta, {
                    "version": 1, "total": total, "name": out_path.name,
                })

        # Eine curl-Session pro Worker-Thread wiederverwenden (Keep-Alive/HTTP2):
        # vermeidet DNS-Auflösung + TLS-Handshake pro Segment und ist deutlich schneller.
        thread_local = threading.local()
        thread_sessions: list[Any] = []

        def get_session() -> Any:
            sess = getattr(thread_local, "sess", None)
            if sess is None:
                sess = curl_requests.Session(impersonate="chrome")
                thread_local.sess = sess
                with lock:
                    thread_sessions.append(sess)
            return sess

        def write_stream(sess: Any, url: str, fh: Any) -> int:
            resp = sess.get(url, headers=headers, timeout=45, stream=True)
            got = 0
            try:
                if resp.status_code >= 400:
                    raise RuntimeError(f"HTTP {resp.status_code}")
                for chunk in resp.iter_content(CHUNK):
                    if abort.is_set() or _download_aborted(self):
                        raise PublisherStopped("gestoppt")
                    if not chunk:
                        continue
                    if not _is_unlimited(unlimited):
                        DOWNLOAD_LIMITER.consume(len(chunk))
                    fh.write(chunk)
                    got += len(chunk)
            finally:
                with contextlib.suppress(Exception):
                    resp.close()
            return got

        # Init-Segment (falls vorhanden, z. B. fMP4-HLS) zuerst laden
        init_bytes = 0
        if init_url:
            with open(out_path, "wb") as fh:
                init_bytes = write_stream(get_session(), init_url, fh)

        def fetch_seg(idx: int, url: str) -> tuple[int, Path]:
            part_path = dl_dir / f"hls-seg-{idx:05d}.ts"
            tmp_path = dl_dir / f"hls-seg-{idx:05d}.ts.tmp"
            if part_path.is_file() and part_path.stat().st_size >= 100:
                return idx, part_path
            last_exc: Exception | None = None
            for attempt in range(6):
                if abort.is_set() or _download_aborted(self):
                    raise PublisherStopped("gestoppt")
                sess = get_session()
                try:
                    with open(tmp_path, "wb") as fh:
                        got = write_stream(sess, url, fh)
                    if got < 100:
                        raise RuntimeError("Segment leer")
                    os.replace(tmp_path, part_path)
                    with lock:
                        state["done"] += 1
                        state["bytes"] += got
                        now = _time.monotonic()
                        if now - state["last"] >= 0.5:
                            state["last"] = now
                            d = state["done"]
                            self._progress(item, f"Lade HLS … {d}/{total} Segmente", d, total)
                    return idx, part_path
                except PublisherStopped:
                    raise
                except Exception as exc:
                    last_exc = exc
                    with contextlib.suppress(FileNotFoundError):
                        tmp_path.unlink()
                    old_sess = getattr(thread_local, "sess", None)
                    if old_sess is not None:
                        thread_local.sess = None
                        with contextlib.suppress(Exception):
                            old_sess.close()
                    if attempt == 5 or _download_aborted(self):
                        raise
                    # Kurzzeitige DNS-/Netzwerk-Aussetzer (z. B. xhcdn-Hosts) abwarten
                    _time.sleep(min(2.5, 0.5 * (attempt + 1)))
            raise RuntimeError(f"Segment {idx} fehlgeschlagen: {last_exc}")

        parts: dict[int, Path] = {}
        workers = min(12, total)
        pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="hls")
        futs: dict[Any, int] = {}
        try:
            futs = {pool.submit(fetch_seg, i, u): i for i, u in enumerate(seg_urls)}
            for fut in as_completed(futs):
                idx, part_path = fut.result()
                parts[idx] = part_path
        except BaseException:
            abort.set()
            for f in futs:
                f.cancel()
            raise
        finally:
            pool.shutdown(wait=True, cancel_futures=True)
            for sess in thread_sessions:
                with contextlib.suppress(Exception):
                    sess.close()

        with open(out_path, "ab" if init_url else "wb") as out:
            for i in range(total):
                part_path = parts.get(i)
                if part_path is None or not part_path.exists():
                    raise RuntimeError(f"Segment {i} fehlt")
                with open(part_path, "rb") as pf:
                    shutil.copyfileobj(pf, out, 1024 * 1024)
                with contextlib.suppress(FileNotFoundError):
                    part_path.unlink()
        size = out_path.stat().st_size
        if size < 1024:
            raise RuntimeError("HLS-Download zu klein")
        with contextlib.suppress(FileNotFoundError):
            hls_meta.unlink()
        self._progress(item, f"Geladen ({human_bytes(size)})", size, size)
        return out_path

    async def _download_ytdlp(
        self, item: VideoItem, resolved: ResolvedStream, dl_dir: Path, unlimited: Any = False,
    ) -> Path:
        quality = self.store.settings.get("video_quality", "best")
        fmt = resolved.format or adapters.default_ytdlp_format(quality)
        is_unlimited = _is_unlimited(unlimited)
        limit_bps = 0 if is_unlimited else DOWNLOAD_LIMITER.limit_bps()
        args = [
            "--no-playlist", "--no-progress", "--newline", "--no-warnings", "--no-mtime",
            # HLS-Fragmente (z. B. xHamster) sind klein und latenzbehaftet: mehrere
            # parallel laden; das globale Limit erzwingt der lokale Drossel-Proxy.
            "--concurrent-fragments", "16",
            "--merge-output-format", "mp4", "-f", fmt,
            "-o", "media.%(ext)s", "--paths", f"home:{dl_dir}",
        ]
        if resolved.referer:
            args += ["--referer", resolved.referer]
        if resolved.headers.get("User-Agent"):
            args += ["--user-agent", resolved.headers["User-Agent"]]
        if resolved.impersonate:
            args += ["--impersonate", "chrome"]
        args += ["--", resolved.url]
        if limit_bps > 0:
            # Alle Antwort-Bytes laufen durch den Token-Bucket (auch mehrere yt-dlp-Prozesse).
            args[2:2] = ["--proxy", f"http://127.0.0.1:{throttle_proxy_port()}"]
        self._progress(item, "Lade mit yt-dlp …")
        log.debug("[%s] yt-dlp: %s", self.name, " ".join(args))
        proc = await asyncio.create_subprocess_exec(
            adapters._ytdlp_bin(), *args,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        )
        tail: deque[str] = deque(maxlen=8)

        async def pump(stream: asyncio.StreamReader | None, is_err: bool) -> None:
            if stream is None:
                return
            try:
                while True:
                    raw = await stream.readline()
                    if not raw:
                        break
                    line = raw.decode("utf-8", "replace").strip()
                    if not line:
                        continue
                    if is_err:
                        tail.append(line)
                    else:
                        m = re.search(r"\[download\]\s+([\d.]+)%", line)
                        if m:
                            self._progress(item, f"Lade mit yt-dlp … {m.group(1)} %")
            except asyncio.CancelledError:
                raise
            except Exception:
                pass

        t1 = asyncio.create_task(pump(proc.stdout, False))
        t2 = asyncio.create_task(pump(proc.stderr, True))
        try:
            try:
                code = await asyncio.wait_for(proc.wait(), timeout=3600.0)
            except asyncio.TimeoutError:
                with contextlib.suppress(ProcessLookupError):
                    proc.kill()
                raise RuntimeError("yt-dlp Zeitüberschreitung")
            except asyncio.CancelledError:
                if proc.returncode is None:
                    with contextlib.suppress(ProcessLookupError):
                        proc.kill()
                with contextlib.suppress(BaseException):
                    await proc.wait()
                raise
        finally:
            with contextlib.suppress(BaseException):
                await asyncio.gather(t1, t2)
        if _download_aborted(self):
            raise PublisherStopped("gestoppt")
        if code != 0:
            msg = tail[-1] if tail else f"Exit-Code {code}"
            raise RuntimeError("yt-dlp: " + msg[:300])
        files = [
            p for p in dl_dir.iterdir()
            if p.is_file() and not p.name.endswith((".part", ".ytdl", ".temp"))
        ]
        if not files:
            raise RuntimeError("yt-dlp hat keine Datei erzeugt")
        return max(files, key=lambda p: p.stat().st_size)

    async def _ffprobe_json(self, path: str | Path) -> dict[str, Any]:
        proc = await asyncio.create_subprocess_exec(
            FFPROBE, "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path),
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        )
        try:
            out, err = await asyncio.wait_for(proc.communicate(), timeout=120.0)
        except asyncio.TimeoutError:
            with contextlib.suppress(ProcessLookupError):
                proc.kill()
            raise RuntimeError("ffprobe Zeitüberschreitung")
        if proc.returncode != 0:
            raise RuntimeError("ffprobe: " + err.decode("utf-8", "replace").strip()[-300:])
        try:
            return json.loads(out.decode("utf-8", "replace"))
        except Exception as exc:
            raise RuntimeError(f"ffprobe-JSON ungültig: {exc}")

    async def _measure_loudness(self, path: str | Path) -> tuple[float | None, float | None]:
        return await measure_loudness(path)

    async def _loudness_gain_db(self, media_path: Path, label: str = "") -> float:
        return await loudness_gain_db(
            self.name, media_path, label, get_loudness_offset_db(self.store.settings),
        )

    async def _remux_segment(self, item: VideoItem, media_path: Path, resolved: ResolvedStream) -> Segment:
        probe = await self._ffprobe_json(media_path)
        streams = probe.get("streams") or []
        vstreams = [
            s for s in streams
            if s.get("codec_type") == "video" and not ((s.get("disposition") or {}).get("attached_pic"))
        ]
        if not vstreams:
            raise RuntimeError("Keine Videospur gefunden")
        vstream = vstreams[0]
        astreams = [s for s in streams if s.get("codec_type") == "audio"]
        vcodec = str(vstream.get("codec_name") or "").lower()
        acodec = str(astreams[0].get("codec_name") or "").lower() if astreams else ""
        width, height = vstream.get("width"), vstream.get("height")
        try:
            src_duration = float((probe.get("format") or {}).get("duration") or vstream.get("duration") or 0.0)
        except Exception:
            src_duration = 0.0
        min_seconds = self.scheduler.min_video_seconds()
        if min_seconds > 0 and 0 < src_duration < min_seconds - 0.5:
            raise VideoTooShort(
                f"zu kurz ({int(round(src_duration))} s < Mindestdauer {int(round(min_seconds))} s)"
            )
        max_seconds = self.scheduler.max_video_seconds()
        if max_seconds > 0 and 0 < src_duration and src_duration > max_seconds + 0.5:
            raise VideoTooLong(
                f"zu lang ({int(round(src_duration))} s > Maximaldauer {int(round(max_seconds))} s)"
            )
        copy_video = vcodec in ("h264", "hevc")
        reencoded = False
        if not copy_video:
            log.info("[%s] Codec %s wird für dieses Video zu H.264 gewandelt", self.name, vcodec or "?")
            reencoded = True
        seg_dir = self.cache_dir / "seg"
        seg_dir.mkdir(parents=True, exist_ok=True)
        # Jedes Segment braucht eine eigene Datei: der Producer remuxt oft schon das
        # nächste Video, während der Consumer das aktuelle Segment noch an den
        # Publisher sendet. Gleiche Dateinamen würden die laufende Wiedergabe
        # überschreiben (Ruckler/Bild-/Tonfehler).
        self.seq += 1
        seg_path = seg_dir / f"seg-{self.seq:06d}.ts"

        # Audio: immer auf einheitliche Lautheit normalisieren und als AAC 48 kHz Stereo
        # ins Segment schreiben. Der Publisher kodiert den Ton ohnehin noch einmal.
        copy_audio = False
        loudness_gain_db = 0.0
        sync_seconds = get_audio_sync_seconds(self.store.settings) if astreams else 0.0
        try:
            sync_duration = float(vstream.get("duration") or src_duration or 0.0)
        except Exception:
            sync_duration = src_duration
        if astreams:
            loudness_gain_db = await self._loudness_gain_db(media_path, item.title[:50])

        # Zeitscheibe reservieren: solange _remuxing läuft, erzeugt der Filler-Task
        # keine neuen Slates, damit niemand die PTS-Region des echten Segments überholt.
        self._remuxing = True
        try:
            offset = self.next_offset
            cmd = [
                FFMPEG, "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
                "-i", str(media_path),
                "-map", "0:v:0", "-map", "0:a:0?", "-sn", "-dn",
            ]
            if copy_video:
                cmd += ["-c:v", "copy"]
            else:
                cmd += [
                    "-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-pix_fmt", "yuv420p",
                    "-vf", "scale=trunc(iw/2)*2:trunc(ih/2)*2", "-profile:v", "high",
                ]
            if astreams:
                cmd += [
                    "-c:a", "aac", "-aac_coder", "fast", "-b:a", "192k", "-ar", "48000", "-ac", "2",
                    "-af", ",".join(audio_norm_filters(loudness_gain_db, sync_seconds, sync_duration)),
                ]
            else:
                cmd += ["-an"]
            cmd += [
                "-output_ts_offset", f"{offset:.3f}", "-muxdelay", "0", "-muxpreload", "0",
                "-f", "mpegts", str(seg_path),
            ]
            proc = await asyncio.create_subprocess_exec(
                *cmd, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE,
            )
            try:
                try:
                    _, err = await asyncio.wait_for(proc.communicate(), timeout=900.0)
                except asyncio.TimeoutError:
                    with contextlib.suppress(ProcessLookupError):
                        proc.kill()
                    with contextlib.suppress(FileNotFoundError):
                        seg_path.unlink()
                    raise RuntimeError("ffmpeg-Remux Zeitüberschreitung")
                if proc.returncode != 0 or not seg_path.exists() or seg_path.stat().st_size < 1024:
                    tail = err.decode("utf-8", "replace").strip().splitlines()[-3:]
                    with contextlib.suppress(FileNotFoundError):
                        seg_path.unlink()
                    raise RuntimeError("ffmpeg-Remux fehlgeschlagen: " + (" | ".join(tail) or "unbekannter Fehler"))
                tsinfo = await self._ffprobe_json(seg_path)
            except asyncio.CancelledError:
                # Seitenwechsel/Stopp während des Remuxens: ffmpeg beenden, Datei aufräumen.
                if proc.returncode is None:
                    with contextlib.suppress(ProcessLookupError):
                        proc.kill()
                    with contextlib.suppress(BaseException):
                        await proc.wait()
                with contextlib.suppress(FileNotFoundError):
                    seg_path.unlink()
                raise
            fmt = tsinfo.get("format") or {}
            try:
                ts_start = float(fmt.get("start_time") or 0.0)
                ts_dur = float(fmt.get("duration") or 0.0)
            except Exception:
                ts_start, ts_dur = offset, src_duration
            if ts_dur <= 0:
                ts_dur = src_duration or 1.0
            end = max(ts_start + ts_dur, offset + 0.5) + GAP
            self.next_offset = end
            duration = ts_dur or src_duration
            info: dict[str, Any] = {
                "uid": item.uid,
                "title": item.title,
                "site_id": item.site_id,
                "site_name": item.site_name,
                "url": item.url,
                "duration": round(float(duration), 2),
                "width": width,
                "height": height,
                "vcodec": vcodec,
                "acodec": acodec,
                "audio_copied": copy_audio,
                "loudness_gain_db": loudness_gain_db,
                "audio_sync_seconds": sync_seconds,
                "reencoded": reencoded,
                "label": resolved.label,
                "size": seg_path.stat().st_size,
                "offset": round(offset, 2),
                "start_pts": round(ts_start, 2),
                "system": False,
            }
            log.info(
                "[%s] Bereit: %s – %s (%s, %sx%s, %s%s)",
                self.name, item.site_name, item.title[:70], fmt_duration(duration),
                width or "?", height or "?", vcodec or "?", " → H.264" if reencoded else "",
            )
            return Segment(uid=item.uid, info=info, ts_path=str(seg_path), duration=float(duration), next_offset=end)
        finally:
            self._remuxing = False

    # ------------------------------------------------------------------ Status
    def status(self) -> dict[str, Any]:
        st = dict(self.state)
        cur = self.state.get("current")
        if self._paused:
            pcur = dict(self._pause_info or cur or {})
            if pcur:
                pcur["position"] = round(self._pause_position, 2)
                st["current"] = pcur
            st["status"] = "paused"
            cur = None
        elif cur:
            cur = dict(cur)
            elapsed = max(0.0, time.time() - float(cur.get("started_at") or time.time()))
            play_from = max(0.0, float(cur.get("play_from") or 0.0))
            cur["position"] = round(min(play_from + elapsed, float(cur.get("duration") or 0.0)), 2)
            st["current"] = cur
        st["pending"] = [dict(x) for x in list(self.pending_infos)[:3]]
        pf = st.get("prefetch")
        if isinstance(pf, dict):
            pf = dict(pf)
            stage = str(pf.get("stage") or "")
            # Auflösen/Herunterladen → Ladekringel, erst das eigentliche Remux ist „processing“.
            pf["phase"] = "processing" if stage == "remux" else "loading"
            st["prefetch"] = pf
        st["running"] = self.is_running()
        st["switch_pending"] = bool(self._switch_pending)
        st["switch_mode"] = self._switch_mode if self._switch_pending else None
        st["switch_target"] = self._switch_target if self._switch_pending else None
        return st


# ============================================================================ Preload
async def _ffprobe_json_path(path: str | Path) -> dict[str, Any]:
    proc = await asyncio.create_subprocess_exec(
        FFPROBE, "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path),
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
    )
    try:
        out, err = await asyncio.wait_for(proc.communicate(), timeout=120.0)
    except asyncio.TimeoutError:
        with contextlib.suppress(ProcessLookupError):
            proc.kill()
        raise RuntimeError("ffprobe Zeitüberschreitung")
    if proc.returncode != 0:
        raise RuntimeError("ffprobe: " + err.decode("utf-8", "replace").strip()[-300:])
    try:
        return json.loads(out.decode("utf-8", "replace"))
    except Exception as exc:
        raise RuntimeError(f"ffprobe-JSON ungültig: {exc}") from exc


class _PreloadDownloader:
    """Reicht die Download-Methoden des StreamWorkers an einen eigenständigen Kontext weiter."""

    PARALLEL_MIN_BYTES = StreamWorker.PARALLEL_MIN_BYTES
    PARALLEL_MAX_PARTS = StreamWorker.PARALLEL_MAX_PARTS
    PARALLEL_WORKERS = StreamWorker.PARALLEL_WORKERS
    PART_TARGET_BYTES = StreamWorker.PART_TARGET_BYTES
    _download_http = StreamWorker._download_http
    _download_http_sync = StreamWorker._download_http_sync
    _download_parallel = StreamWorker._download_parallel
    _download_hls = StreamWorker._download_hls
    _download_hls_sync = StreamWorker._download_hls_sync
    _download_ytdlp = StreamWorker._download_ytdlp

    def __init__(self, name: str, stop_event: asyncio.Event, store: ConfigStore, progress_cb: Any) -> None:
        self.name = name
        self.stop_event = stop_event
        self.store = store
        self.progress_cb = progress_cb

    def _progress(self, item: VideoItem, detail: str, done: int | None = None, total: int | None = None) -> None:
        with contextlib.suppress(Exception):
            self.progress_cb(item, detail, done, total)

    async def download(
        self, item: VideoItem, resolved: ResolvedStream, dl_dir: Path, unlimited: Any = False,
    ) -> Path:
        if resolved.mode == "http":
            return await self._download_http(item, resolved, dl_dir, unlimited=unlimited)
        if resolved.mode == "hls":
            return await self._download_hls(item, resolved, dl_dir, unlimited=unlimited)
        return await self._download_ytdlp(item, resolved, dl_dir, unlimited=unlimited)


@dataclass
class PreloadEntry:
    item: VideoItem
    site_id: str
    state: str = "preparing"          # waiting | preparing | ready | failed | consumed
    detail: str = "Wartet …"
    pct: int | None = None
    media_dir: str = ""
    media_path: str = ""
    norm_ts: str = ""                 # vorbereitetes, lautheitsnormalisiertes MPEG-TS (schneller Start)
    loudness_gain_db: float = 0.0
    audio_sync_seconds: float = 0.0   # im norm.ts bereits eingebackener Tonversatz
    loudness_offset_db: float = 0.0   # im norm.ts eingebackener Lautstärke-Offset
    size: int = 0
    error: str = ""
    resolved: ResolvedStream | None = None
    unlimited: bool = False           # dynamisch: gerade das nächste Video → Download ohne Limit
    claimed: bool = False             # von einem Worker übernommen (Datei nicht abbrechen)
    in_use: bool = False              # von einem Worker ausgewählt/abgeholt (nicht abbrechen)
    processing: bool = False          # Download abgeschlossen, Prüfung/Normalisierung läuft
    preserve_files: bool = False      # Teil-Download bei Abbruch behalten (Resume)
    fast_start: bool = False           # Worker braucht das Video sofort → Normalisierung überspringen
    stop_event: asyncio.Event = field(default_factory=asyncio.Event)
    done_event: asyncio.Event = field(default_factory=asyncio.Event)
    task: asyncio.Task | None = None


class PreloadManager:
    """Hält entlang der Mix-Rotation die nächsten Videos vorab getestet und geladen bereit.

    Allgemeiner Vorrat (gesamt): Der Planer geht von der aktuellen Mix-Position aus und plant
    die nächsten N Videos in Rotationsreihenfolge – inklusive der Videos der nächsten Seite,
    sobald ein Seitenwechsel ansteht. Scheduler wählt das nächste noch nicht gespielte Video →
    Adapter löst die Video-URL auf → Download (parallel bei großen Dateien) → ffprobe-Prüfung.
    Nicht abspielbare Einträge werden vorab erkannt, als fehlgeschlagen markiert und übersprungen.
    Mix- und Seiten-Worker bekommen zuerst die vorbereiteten Einträge und müssen nur noch das
    MPEG-TS remuxen.
    """

    def __init__(self, store: ConfigStore, scheduler: PlaylistManager) -> None:
        self.store = store
        self.scheduler = scheduler
        self.queues: dict[str, deque[PreloadEntry]] = {}
        self.deferred: dict[str, deque[PreloadEntry]] = {}
        self.entries: dict[str, PreloadEntry] = {}
        self.manager: "WorkerManager | None" = None
        self._supervisor: asyncio.Task | None = None
        self._wake_event: asyncio.Event | None = None
        self._started = False
        self._exhausted_sites: set[str] = set()
        self._manifest_sig = ""

    # ------------------------------------------------------------------ Lebenszyklus
    async def start(self) -> None:
        PRELOAD_DIR.mkdir(parents=True, exist_ok=True)
        restored = 0
        try:
            restored = self._restore_manifest()
        except Exception:
            log.exception("Vorrats-Manifest konnte nicht geladen werden")
            restored = 0
        if restored <= 0:
            # Kein gültiges Manifest → leeren Vorrat starten, aber Teil-Downloads
            # (Resume) im Rahmen der Aufräumregeln behalten.
            with contextlib.suppress(OSError):
                PRELOAD_MANIFEST.unlink()
            self._cleanup_unreferenced_preload_dirs()
        else:
            self._cleanup_unreferenced_preload_dirs()
            log.info("Vorrat aus letztem Lauf wiederhergestellt: %d fertige Videos", restored)
        self._wake_event = asyncio.Event()
        self._started = True
        self._supervisor = asyncio.create_task(self._supervise(), name="preload-supervisor")

    async def stop(self) -> None:
        self._started = False
        if self._supervisor is not None:
            self._supervisor.cancel()
            with contextlib.suppress(BaseException):
                await self._supervisor
            self._supervisor = None
        # Fertige Vorratsvideos samt Manifest für den nächsten Start behalten.
        self.save_manifest(force=True)
        for entry in list(self.entries.values()):
            if entry.claimed or entry.in_use:
                continue
            if entry.state == "ready" and (entry.norm_ts or entry.media_path):
                continue
            self._abort_entry(entry, release=True)
        self.entries.clear()
        self.queues.clear()
        self.deferred.clear()

    def kick(self) -> None:
        if self._wake_event is not None:
            self._wake_event.set()

    def _wake(self, site_id: str | None = None) -> None:
        self.kick()

    # ------------------------------------------------------------------ Vorrat über Neustarts
    @staticmethod
    def _partial_dir_stats(path: Path) -> tuple[int, float]:
        """(Größe in Bytes, jüngste mtime) eines Teil-Download-Ordners."""
        total = 0
        newest = 0.0
        try:
            for f in path.rglob("*"):
                if f.is_file():
                    try:
                        st = f.stat()
                    except OSError:
                        continue
                    total += st.st_size
                    if st.st_mtime > newest:
                        newest = st.st_mtime
        except OSError:
            pass
        return total, newest

    def _prune_partial_downloads(self, keep_dirs: set[Path]) -> None:
        """Alte/zu viele Teil-Downloads verwerfen; Budget und TTL begrenzen."""
        if not PRELOAD_DIR.is_dir():
            return
        now = time.time()
        partials: list[tuple[float, int, Path]] = []
        try:
            site_dirs = [d for d in PRELOAD_DIR.iterdir() if d.is_dir()]
        except OSError:
            return
        for site_dir in site_dirs:
            try:
                subdirs = [d for d in site_dir.iterdir() if d.is_dir()]
            except OSError:
                continue
            for sub in subdirs:
                try:
                    resolved = sub.resolve()
                except OSError:
                    continue
                if resolved in keep_dirs:
                    continue
                if not _is_partial_preload_dir(sub):
                    continue
                size, mtime = self._partial_dir_stats(sub)
                if mtime <= 0 or now - mtime > PARTIAL_TTL_SECONDS:
                    shutil.rmtree(sub, ignore_errors=True)
                    continue
                partials.append((mtime, size, sub))
        total = sum(size for _, size, _ in partials)
        if total > PARTIAL_MAX_TOTAL_BYTES:
            for _mtime, size, sub in sorted(partials, key=lambda x: x[0]):
                if total <= PARTIAL_MAX_TOTAL_BYTES:
                    break
                shutil.rmtree(sub, ignore_errors=True)
                total -= size

    def _cleanup_unreferenced_preload_dirs(self) -> None:
        keep = {
            Path(e.media_dir).resolve()
            for e in self.entries.values()
            if e.state in ("ready", "waiting", "preparing") and e.media_dir
        }
        if not PRELOAD_DIR.is_dir():
            return
        for site_dir in list(PRELOAD_DIR.iterdir()):
            if not site_dir.is_dir():
                with contextlib.suppress(OSError):
                    site_dir.unlink()
                continue
            for sub in list(site_dir.iterdir()):
                try:
                    if sub.is_dir():
                        if sub.resolve() in keep or _is_partial_preload_dir(sub):
                            continue
                        shutil.rmtree(sub, ignore_errors=True)
                    elif not any(Path(k).parent == site_dir.resolve() for k in keep):
                        sub.unlink()
                except OSError:
                    continue
        self._prune_partial_downloads(keep)
        # Leere Seitenordner aufräumen
        for site_dir in list(PRELOAD_DIR.iterdir()):
            if site_dir.is_dir():
                with contextlib.suppress(OSError):
                    if not any(site_dir.iterdir()):
                        site_dir.rmdir()

    def _manifest_data(self) -> dict[str, Any]:
        ready_queues: dict[str, list[dict[str, Any]]] = {}
        preload_root = PRELOAD_DIR.resolve()
        for sid, q in self.queues.items():
            out: list[dict[str, Any]] = []
            for e in q:
                if e.claimed or e.in_use or e.state != "ready":
                    continue
                if not (e.norm_ts or e.media_path):
                    continue
                d: dict[str, Any] = {
                    "item": {**e.item.to_dict(), "sort": e.item.sort},
                    "norm_rel": "", "media_rel": "",
                    "loudness_gain_db": e.loudness_gain_db,
                    "audio_sync_seconds": e.audio_sync_seconds,
                    "loudness_offset_db": e.loudness_offset_db,
                    "size": int(e.size or 0),
                }
                ok = True
                for key, val in (("norm_rel", e.norm_ts), ("media_rel", e.media_path)):
                    if not val:
                        continue
                    try:
                        p = Path(val).resolve()
                        if not p.is_file() or preload_root not in p.parents:
                            ok = False
                            break
                        d[key] = str(p.relative_to(preload_root))
                    except Exception:
                        ok = False
                        break
                if not ok:
                    continue
                if e.resolved is not None:
                    d["resolved"] = {
                        "mode": e.resolved.mode, "url": e.resolved.url,
                        "headers": dict(e.resolved.headers or {}),
                        "format": e.resolved.format, "impersonate": bool(e.resolved.impersonate),
                        "label": e.resolved.label, "referer": e.resolved.referer,
                    }
                out.append(d)
            if out:
                ready_queues[sid] = out
        rot: dict[str, Any] = {}
        if self.manager is not None:
            rot = {
                "order_key": list(self.manager._rotation_order_key),
                "order": list(self.manager._rotation_order),
                "random_start": self.manager._mix_random_start,
                "resume_site_id": self.manager._mix_resume_site_id,
                "resume_on_site": self.manager._mix_resume_on_site,
            }
        return {"version": 1, "saved_at": round(time.time(), 3), "rotation": rot, "queues": ready_queues}

    def save_manifest(self, force: bool = False) -> None:
        if not self._started and not force:
            return
        try:
            data = self._manifest_data()
        except Exception:
            return
        sig_data = {k: v for k, v in data.items() if k != "saved_at"}
        sig = json.dumps(sig_data, sort_keys=True, ensure_ascii=False)
        if not force and sig == self._manifest_sig:
            return
        self._manifest_sig = sig
        try:
            CACHE_DIR.mkdir(parents=True, exist_ok=True)
            atomic_write_json(PRELOAD_MANIFEST, data)
        except Exception:
            log.debug("Vorrats-Manifest konnte nicht gespeichert werden", exc_info=True)

    def _restore_manifest(self) -> int:
        raw = read_json(PRELOAD_MANIFEST, None)
        if not isinstance(raw, dict) or int(raw.get("version") or 0) != 1:
            return 0
        sites = {s["id"]: s for s in self.store.enabled_sites()}
        if not sites:
            return 0
        cur_sync = get_audio_sync_seconds(self.store.settings)
        cur_loud = get_loudness_offset_db(self.store.settings)
        # Rotation/Sitzungsposition wiederherstellen, wenn die Seitenliste gleich ist.
        if self.manager is not None:
            rot = raw.get("rotation") or {}
            enabled_order = [s["id"] for s in self.store.enabled_sites()]
            rkey = rot.get("order_key")
            if (isinstance(rkey, list) and tuple(enabled_order) == tuple(str(x) for x in rkey)):
                order = [str(x) for x in (rot.get("order") or []) if str(x) in sites]
                if order and sorted(order) == sorted(enabled_order):
                    self.manager._rotation_order = order
                    self.manager._rotation_order_key = tuple(str(x) for x in rkey)
                    rs = rot.get("random_start")
                    self.manager._mix_random_start = str(rs) if rs in sites else None
                    rrs = rot.get("resume_site_id")
                    self.manager._mix_resume_site_id = str(rrs) if rrs in sites else None
                    try:
                        self.manager._mix_resume_on_site = max(0, int(rot.get("resume_on_site") or 0))
                    except Exception:
                        self.manager._mix_resume_on_site = 0
        restored = 0
        preload_root = PRELOAD_DIR.resolve()
        queues = raw.get("queues")
        if not isinstance(queues, dict):
            return 0
        for sid, items in queues.items():
            site = sites.get(sid)
            if site is None or not isinstance(items, list):
                continue
            q = self.queues.setdefault(sid, deque())
            for d in items:
                if not isinstance(d, dict):
                    continue
                try:
                    item_d = d.get("item") or {}
                    item = VideoItem(
                        site_id=str(item_d.get("site_id") or sid),
                        site_name=str(item_d.get("site_name") or site.get("name") or sid),
                        id=str(item_d["id"]), title=str(item_d.get("title") or ""),
                        url=str(item_d["url"]), duration=str(item_d.get("duration") or ""),
                        sort=str(item_d.get("sort") or ""),
                    )
                    if item.site_id != sid or item.uid in self.entries:
                        continue
                    norm_ts = ""
                    media_path = ""
                    ok = True
                    for key, dest in (("norm_rel", "norm"), ("media_rel", "media")):
                        rel = str(d.get(key) or "")
                        if not rel:
                            continue
                        p = (PRELOAD_DIR / rel).resolve()
                        if preload_root not in p.parents or not p.is_file() or p.stat().st_size < 1024:
                            ok = False
                            break
                        if dest == "norm":
                            norm_ts = str(p)
                        else:
                            media_path = str(p)
                    if not ok or (not norm_ts and not media_path):
                        continue
                    try:
                        baked_sync = float(d.get("audio_sync_seconds", 0.0) or 0.0)
                        baked_loud = float(d.get("loudness_offset_db", 0.0) or 0.0)
                    except Exception:
                        continue
                    # Nur wiederherstellen, wenn Tonversatz/Lautstärke noch zu norm.ts passen.
                    if norm_ts and (abs(baked_sync - cur_sync) > 0.005 or abs(baked_loud - cur_loud) > 0.005):
                        continue
                    resolved = None
                    rd = d.get("resolved")
                    if isinstance(rd, dict) and rd.get("mode") and rd.get("url"):
                        resolved = ResolvedStream(
                            mode=str(rd.get("mode")), url=str(rd.get("url")),
                            headers={str(k): str(v) for k, v in dict(rd.get("headers") or {}).items()},
                            format=str(rd.get("format") or ""),
                            impersonate=bool(rd.get("impersonate")),
                            label=str(rd.get("label") or ""),
                            referer=str(rd.get("referer") or ""),
                        )
                    src_path = Path(norm_ts or media_path)
                    entry = PreloadEntry(
                        item=item, site_id=sid, state="ready", detail="Bereit", pct=100,
                        media_dir=str(src_path.parent), media_path=media_path, norm_ts=norm_ts,
                        loudness_gain_db=float(d.get("loudness_gain_db", 0.0) or 0.0),
                        audio_sync_seconds=baked_sync, loudness_offset_db=baked_loud,
                        size=int(d.get("size") or 0), resolved=resolved,
                    )
                    entry.done_event.set()
                    self.entries[item.uid] = entry
                    q.append(entry)
                    with contextlib.suppress(Exception):
                        self.scheduler.register_restored(item)
                    restored += 1
                except Exception:
                    log.debug("Vorrats-Eintrag beim Wiederherstellen übersprungen", exc_info=True)
        return restored

    def _limit(self) -> int:
        s = self.store.settings
        # Auch im On-Demand-Leerlauf wird beim App-Start vorgeladen, damit der Mix
        # beim ersten Zugriff sofort mit einem fertigen Video starten kann.
        # Vorladen ist aus, sobald preload_count = 0 ist.
        try:
            return max(0, min(20, int(s.get("preload_count", 2) or 0)))
        except Exception:
            return 2

    def _pending_prepared_count(self) -> int:
        """Bereits fertig vorbereitete Folgevideos in der Mix-Warteschlange (zählen mit)."""
        worker = self.manager.workers.get(MIX_STREAM) if self.manager is not None else None
        if worker is None or worker.kind != "mix":
            return 0
        try:
            return sum(
                1 for info in list(worker.pending_infos)
                if not info.get("system") and not info.get("repeat_copy")
            )
        except Exception:
            return 0

    def _pool_limit(self) -> int:
        """Wie viele zusätzliche Videos darf der Vorrat noch halten?"""
        # Der Vorrat hält immer die eingestellte Anzahl – zusätzlich zum gerade laufenden
        # Video und unabhängig von der Mix-Warteschlange.
        return self._limit()

    # ------------------------------------------------------------------ Supervisor / Planer
    async def _supervise(self) -> None:
        while self._started:
            try:
                await self._plan()
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("Preload-Planer-Fehler")
            with contextlib.suppress(Exception):
                self.save_manifest()
            assert self._wake_event is not None
            self._wake_event.clear()
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(self._wake_event.wait(), timeout=0.5)

    def _rotation_plan(self, count: int) -> list[dict[str, Any]]:
        """Nächste `count` Video-Positionen der Mix-Rotation (Seitenfolge ab aktueller Position)."""
        sites = self.store.enabled_sites()
        if not sites or count <= 0:
            return []
        by_id = {s["id"]: s for s in sites}
        order = [s["id"] for s in sites]
        worker = self.manager.workers.get(MIX_STREAM) if self.manager is not None else None
        site_id: str | None = None
        on_site = 0
        if worker is not None and worker.kind == "mix":
            if worker.mix_site_id in by_id:
                site_id = worker.mix_site_id
                on_site = int(worker.mix_videos_on_site or 0)
            elif getattr(worker, "start_site_id", None) in by_id:
                site_id = worker.start_site_id
                on_site = int(getattr(worker, "start_on_site", 0) or 0)
        if self.manager is not None:
            locked = self.manager.mix_locked_site_id()
            if locked and locked in by_id:
                return [by_id[locked]] * count
            if site_id not in by_id:
                resume = self.manager.mix_resume_cursor()
                if resume and resume[0] in by_id:
                    site_id, on_site = resume
        if site_id not in by_id:
            site_id = (self.manager.rotation_start_site(order)
                       if self.manager is not None else order[0])
            on_site = 0
        # Dieselbe Rotationsfolge wie der Mix-Arbeiter verwenden (auch bei Zufall),
        # damit Vorrat und Anzeige exakt der tatsächlichen Reihenfolge entsprechen.
        if self.manager is not None:
            plan_order = self.manager.rotation_site_cycle(order, site_id)
        else:
            plan_order = list(order)
        if not plan_order:
            plan_order = list(order)
        plan: list[dict[str, Any]] = []
        guard = count * len(plan_order) + len(plan_order) + 2
        while len(plan) < count and guard > 0:
            guard -= 1
            site = by_id.get(site_id or "")
            if site is None:
                site_id = plan_order[0]
                on_site = 0
                continue
            limit = self.store.videos_before_site_switch()
            if on_site < limit:
                take = min(count - len(plan), limit - on_site)
                plan.extend([site] * take)
                on_site += take
            if on_site >= limit:
                idx = plan_order.index(site_id or plan_order[0]) if (site_id or plan_order[0]) in plan_order else -1
                site_id = plan_order[(idx + 1) % len(plan_order)]
                on_site = 0
        return plan

    def purge_uid(self, uid: str) -> None:
        """Alle Cache-Dateien eines gespielten Videos entfernen (Vorrat + Vorschaubild)."""
        if not uid:
            return
        with contextlib.suppress(Exception):
            self.scheduler.forget_taken(uid)
        entry = self.entries.get(uid)
        if entry is not None:
            if entry.claimed or entry.in_use:
                return
            self._abort_entry(entry, release=False)
        delete_thumb(uid)
        site_id, sep, item_id = uid.partition(":")
        if sep:
            safe = re.sub(r"[^A-Za-z0-9_-]+", "_", item_id)[:60] or "video"
            shutil.rmtree(PRELOAD_DIR / site_id / safe, ignore_errors=True)

    def cleanup_played(self) -> None:
        """Schon gespielte/verwaiste Preload-Dateien entfernen, ungespielten Vorrat behalten.

        Teil-Downloads verdrängter Hintergrund-Downloads bleiben (bis TTL/Budget) zum
        Fortsetzen liegen.
        """
        keep_dirs: set[Path] = set()
        for entry in list(self.entries.values()):
            if entry.state not in ("waiting", "preparing", "ready"):
                if not entry.claimed and not entry.in_use:
                    self._cleanup_entry(entry, remove_from_dict=True, release=False)
                continue
            if entry.media_dir:
                with contextlib.suppress(OSError):
                    keep_dirs.add(Path(entry.media_dir).resolve())
        if not PRELOAD_DIR.is_dir():
            return

        def _is_kept(path: Path) -> bool:
            try:
                rp = path.resolve()
            except OSError:
                rp = path
            return any(k == rp or rp in k.parents for k in keep_dirs)

        for child in list(PRELOAD_DIR.iterdir()):
            try:
                if child.is_dir():
                    for sub in list(child.iterdir()):
                        if _is_kept(sub):
                            continue
                        if sub.is_dir() and _is_partial_preload_dir(sub):
                            continue
                        if sub.is_dir():
                            shutil.rmtree(sub, ignore_errors=True)
                        else:
                            with contextlib.suppress(OSError):
                                sub.unlink()
                elif child.is_file() and not _is_kept(child):
                    with contextlib.suppress(OSError):
                        child.unlink()
            except OSError:
                continue
        self._prune_partial_downloads(keep_dirs)
        for child in list(PRELOAD_DIR.iterdir()):
            if child.is_dir():
                with contextlib.suppress(OSError):
                    if not any(child.iterdir()):
                        child.rmdir()

    def _total_ready_bytes(self) -> int:
        return sum(e.size for e in self.entries.values() if e.state == "ready" and not e.claimed)

    async def _plan(self) -> None:
        configured = self._limit()
        limit = max(0, configured)
        enabled_sites = self.store.enabled_sites()
        enabled_ids = {s["id"] for s in enabled_sites}
        # Gelöschte/deaktivierte Seiten aufräumen
        for sid in list(self.queues):
            if sid not in enabled_ids:
                self.reset_site(sid)
        for entry in list(self.entries.values()):
            if entry.site_id not in enabled_ids and not entry.claimed and not entry.in_use:
                self._abort_entry(entry, release=True)
        if limit <= 0:
            for sid in list(self.queues):
                self.reset_site(sid)
            for entry in list(self.entries.values()):
                if not entry.claimed and not entry.in_use:
                    self._abort_entry(entry, release=True)
            return
        plan = self._rotation_plan(limit)
        required: dict[str, int] = {}
        for site in plan:
            required[site["id"]] = required.get(site["id"], 0) + 1
        # Beim Weiterschalten übersprungene (noch nicht fertige) Einträge werden weiter
        # unten wieder eingereiht, sobald ihre Seite im Planungsfenster wieder auftaucht.
        for sid in list(self.deferred):
            dq = self.deferred.get(sid)
            if not dq:
                self.deferred.pop(sid, None)
                continue
            if sid not in required:
                continue
            q = self.queues.setdefault(sid, deque())
            active_q = sum(
                1 for e in q
                if not e.claimed and not e.in_use and e.state in ("waiting", "preparing", "ready")
            )
            free = max(0, required[sid] - active_q)
            while free > 0 and dq:
                ent = dq.popleft()
                if ent.claimed or ent.state not in ("waiting", "preparing", "ready"):
                    continue
                if ent.in_use:
                    dq.appendleft(ent)
                    break
                q.append(ent)
                free -= 1
            if not dq:
                self.deferred.pop(sid, None)
        # Nicht mehr benötigte Vorrats-Einträge (hinteres Ende der Seiten-Warteschlange) freigeben
        for sid in list(self.queues):
            q = self.queues.get(sid)
            if q is None:
                continue
            want = required.get(sid, 0)
            active = [e for e in q if e.state in ("waiting", "preparing", "ready") and not e.claimed and not e.in_use]
            overflow = len(active) - want
            if overflow > 0:
                for entry in reversed(list(active)):
                    if overflow <= 0:
                        break
                    self._abort_entry(entry, release=False)
                    self.scheduler.unpick(entry.item.uid)
                    overflow -= 1
        # Fehlende Einträge in Rotationsreihenfolge anlegen. Alle geplanten Slots
        # werden sofort als Einträge angelegt (stabile Playlist-Reihenfolge, nichts
        # wird später zwischen bereits sichtbare Einträge eingeschoben); Downloads
        # starten pro Seite höchstens einer gleichzeitig, Bearbeitung darf überlappen.
        have: dict[str, int] = {}
        for sid, q in self.queues.items():
            for entry in q:
                if entry.claimed or entry.in_use or entry.state not in ("waiting", "preparing", "ready"):
                    continue
                have[sid] = have.get(sid, 0) + 1
        needed = {sid: max(0, required.get(sid, 0) - have.get(sid, 0)) for sid in required}
        for site in plan:
            sid = site["id"]
            if needed.get(sid, 0) <= 0:
                continue
            if self._total_ready_bytes() >= PRELOAD_MAX_TOTAL_BYTES:
                break
            if sid in self._exhausted_sites:
                continue
            try:
                item = await self.scheduler.pick_for_site(site)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                log.warning("Vorladen: Auswahl für %s fehlgeschlagen: %s", site.get("name", sid), exc)
                continue
            if item is None:
                if not any(e.site_id == sid and e.state in ("waiting", "preparing", "ready") for e in self.entries.values()):
                    self._exhausted_sites.add(sid)
                continue
            self._exhausted_sites.discard(sid)
            q = self.queues.setdefault(sid, deque())
            entry = PreloadEntry(item=item, site_id=sid, state="waiting", detail="Wartet …")
            q.append(entry)
            self.entries[item.uid] = entry
            have[sid] = have.get(sid, 0) + 1
            needed[sid] -= 1
        # Hängengebliebene Preparing-Einträge ohne lebenden Task (z. B. nach Abbruch)
        # wieder als wartend markieren, damit sie den Download-Slot nicht blockieren.
        for entry in list(self.entries.values()):
            if (entry.state == "preparing" and not entry.processing and not entry.claimed
                    and (entry.task is None or entry.task.done())):
                entry.state = "waiting"
                entry.detail = "Wartet …"
                entry.task = None
        # Das nächste fällige Video (vom Worker reserviert) darf einen laufenden
        # Hintergrund-Download verdrängen, damit es nicht dahinter warten muss.
        reserved_waiting = [
            e for e in self.entries.values()
            if e.in_use and not e.claimed and e.state == "waiting"
        ]
        if reserved_waiting:
            for entry in list(self.entries.values()):
                if (entry.state == "preparing" and not entry.processing and not entry.claimed
                        and not entry.in_use and entry.task is not None and not entry.task.done()):
                    log.info(
                        "[preload] Nächstes fälliges Video wartet – verdränge Hintergrund-Download: %s",
                        entry.item.title[:60],
                    )
                    with contextlib.suppress(Exception):
                        self.scheduler.requeue_unplayed(entry.item)
                    # Teil-Download behalten: beim späteren Wiederaufnehmen wird
                    # per Range an der bereits geladenen Stelle fortgesetzt.
                    self._abort_entry(entry, release=False, keep_partial=True)
                    break
        # Downloads one-by-one in Playlist-/Rotationsreihenfolge: global läuft höchstens
        # ein aktiver Download gleichzeitig. Sobald dieser fertig geladen ist und nur
        # noch bearbeitet wird (processing), startet bereits der nächste Download –
        # Bearbeitung und nächster Download überlappen sich also.
        active_dl = any(
            e.state == "preparing" and not e.processing and not e.claimed
            and e.task is not None and not e.task.done()
            for e in self.entries.values()
        )
        if not active_dl:
            candidates: list[PreloadEntry] = []
            # 1) Von einem Worker reservierte Videos (nächste Wiedergabe) zuerst starten.
            #    take_reserved() entfernt sie aus der Warteschlange und setzt in_use;
            #    ohne diesen Schritt werden sie nie geladen und acquire() wartet ewig.
            candidates.extend(
                e for e in list(self.entries.values())
                if e.in_use and not e.claimed and e.state == "waiting"
            )
            # 2) Danach die Warteschlange in Playlist-/Rotationsreihenfolge.
            for site in plan:
                q = self.queues.get(site["id"])
                if not q:
                    continue
                candidates.extend(
                    e for e in q if not e.claimed and not e.in_use and e.state == "waiting"
                )
            # 3) Fallback: übrige wartende Einträge (z. B. deferred).
            candidates.extend(
                e for e in list(self.entries.values())
                if not e.claimed and not e.in_use and e.state == "waiting"
            )
            seen_ids: set[int] = set()
            for entry in candidates:
                if id(entry) in seen_ids:
                    continue
                seen_ids.add(id(entry))
                sid = entry.site_id
                site_obj = self.store.get_site(sid) or {
                    "id": sid, "slug": sid, "name": sid, "adapter": "", "base_url": "", "config": {},
                }
                entry.state = "preparing"
                entry.detail = "Starte …"
                entry.pct = None
                entry.task = asyncio.create_task(
                    self._prepare_entry(entry, {**site_obj}), name=f"preload-{sid}-{entry.item.id}",
                )
                if entry.in_use:
                    log.info(
                        "[preload:%s] Reserviertes Folgevideo wird geladen: %s",
                        site_obj.get("slug", sid), entry.item.title[:70],
                    )
                break
        # Genau das nächste kommende Video (nur wenn kein fertiges Folgevideo in der
        # Mix-Warteschlange liegt) lädt ohne Limit; alle weiteren Vorladungen gedrosselt.
        self._assign_priority(plan)

    def _assign_priority(self, plan: list[dict[str, Any]]) -> None:
        """Markiert das nächste Video als unbegrenzt, alle anderen als gedrosselt."""
        prev = {uid: e.unlimited for uid, e in self.entries.items()}
        for entry in list(self.entries.values()):
            if not entry.claimed:
                entry.unlimited = False
        if self._pending_prepared_count() > 0:
            return
        worker = self.manager.workers.get(MIX_STREAM) if self.manager is not None else None
        prep_uid = getattr(worker, "_preparing_uid", None) if worker is not None and worker.kind == "mix" else None
        if prep_uid:
            # Der Producer bereitet gerade das nächste Video vor (auch wenn es aus der
            # Vorrats-Warteschlange entnommen wurde): nur dieses lädt ohne Limit.
            ent = self.entries.get(prep_uid)
            if ent is not None and not ent.claimed and ent.state in ("waiting", "preparing"):
                ent.unlimited = True
                if not prev.get(ent.item.uid, False):
                    site = self.store.get_site(ent.site_id) or {}
                    log.info(
                        "[preload:%s] Nächstes Video lädt ohne Limit: %s",
                        site.get("slug", ent.site_id), ent.item.title[:70],
                    )
            return
        queues_left = {sid: deque(q) for sid, q in self.queues.items()}
        chosen: PreloadEntry | None = None
        for site in plan:
            sid = site["id"]
            q = queues_left.get(sid)
            if not q:
                continue
            while q:
                cand = q.popleft()
                if cand.claimed or cand.state not in ("waiting", "preparing", "ready"):
                    continue
                chosen = cand
                break
            if chosen is not None:
                break
        if chosen is not None:
            chosen.unlimited = True
            if not prev.get(chosen.item.uid, False):
                site = self.store.get_site(chosen.site_id) or {}
                log.info(
                    "[preload:%s] Nächstes Video lädt ohne Limit: %s",
                    site.get("slug", chosen.site_id), chosen.item.title[:70],
                )

    # ------------------------------------------------------------------ Eintrag vorbereiten
    def _progress_cb(self, entry: PreloadEntry) -> Any:
        def cb(item: VideoItem, detail: str, done: int | None = None, total: int | None = None) -> None:
            entry.detail = detail
            if done is not None and total and total > 0:
                entry.pct = max(0, min(100, int(done * 100 / total)))
            elif total is None:
                entry.pct = None
        return cb

    def _entry_dir(self, entry: PreloadEntry) -> Path:
        safe = re.sub(r"[^A-Za-z0-9_-]+", "_", entry.item.id)[:60] or "video"
        return PRELOAD_DIR / entry.site_id / safe

    async def _prepare_entry(self, entry: PreloadEntry, site: dict[str, Any]) -> None:
        slug = site.get("slug", entry.site_id)
        item = entry.item
        dl_dir = self._entry_dir(entry)
        entry.media_dir = str(dl_dir)
        downloader = _PreloadDownloader(f"preload:{slug}", entry.stop_event, self.store, self._progress_cb(entry))
        try:
            if entry.stop_event.is_set():
                raise PublisherStopped("gestoppt")
            entry.detail = "Löse Video-URL auf …"
            entry.pct = None
            resolved = await adapters.resolve(site, item, self.store.settings)
            if entry.stop_event.is_set():
                raise PublisherStopped("gestoppt")
            # Ordner nicht mehr blind löschen: evtl. vorhandene Teil-Downloads
            # eines verdrängten Laufs werden vom Downloader fortgesetzt.
            dl_dir.mkdir(parents=True, exist_ok=True)
            marker = dl_dir / PARTIAL_MARKER
            with contextlib.suppress(OSError):
                marker.touch()
            media_path = await downloader.download(item, resolved, dl_dir, unlimited=lambda: entry.unlimited)
            if entry.stop_event.is_set():
                raise PublisherStopped("gestoppt")
            with contextlib.suppress(OSError):
                marker.unlink()
            # Download abgeschlossen: Ab hier läuft nur noch Prüfung/Normalisierung.
            # Der Planer darf für dieselbe Seite sofort den nächsten Download starten.
            entry.processing = True
            self.kick()
            entry.detail = "Prüfe Video …"
            entry.pct = None
            probe = await _ffprobe_json_path(media_path)
            streams = probe.get("streams") or []
            vstreams = [
                s for s in streams
                if s.get("codec_type") == "video" and not ((s.get("disposition") or {}).get("attached_pic"))
            ]
            astreams = [s for s in streams if s.get("codec_type") == "audio"]
            if not vstreams:
                raise RuntimeError("Keine Videospur in der heruntergeladenen Datei")
            v = vstreams[0]
            vcodec = str(v.get("codec_name") or "").lower()
            try:
                actual_dur = float((probe.get("format") or {}).get("duration") or v.get("duration") or 0.0)
            except Exception:
                actual_dur = 0.0
            min_seconds = self.scheduler.min_video_seconds()
            if min_seconds > 0 and 0 < actual_dur < min_seconds - 0.5:
                raise VideoTooShort(
                    f"zu kurz ({int(round(actual_dur))} s < Mindestdauer {int(round(min_seconds))} s)"
                )
            max_seconds = self.scheduler.max_video_seconds()
            if max_seconds > 0 and 0 < actual_dur and actual_dur > max_seconds + 0.5:
                raise VideoTooLong(
                    f"zu lang ({int(round(actual_dur))} s > Maximaldauer {int(round(max_seconds))} s)"
                )
            def _fast_ready() -> bool:
                # Der Worker wartet bereits auf dieses Video: Normalisierung und
                # Vorschaubild überspringen; der Worker remuxt direkt aus der
                # heruntergeladenen Datei (spart einen kompletten Vorbereitungslauf).
                if not entry.fast_start or entry.stop_event.is_set():
                    return False
                entry.resolved = resolved
                entry.loudness_gain_db = 0.0
                entry.media_path = str(media_path)
                entry.size = media_path.stat().st_size if media_path.exists() else 0
                entry.pct = 100
                entry.detail = "Bereit (Schnellstart)"
                entry.state = "ready"
                log.info(
                    "[preload:%s] Schnellstart bereit (ohne Vor-Normalisierung): %s (%s)",
                    slug, item.title[:70], human_bytes(entry.size),
                )
                return True
            if _fast_ready():
                return
            if not entry.stop_event.is_set() and not thumb_exists(item.uid):
                await generate_thumbnail(media_path, item.uid, actual_dur)
            # Vorbereitung schon beim Vorladen: Lautheit messen + Ton normalisieren und
            # als MPEG-TS ablegen. Beim Abspielen ist dann nur noch ein schneller
            # Copy-Remux auf die aktuelle Zeitachse nötig (kein Warten auf AAC-Encode).
            norm_ts = ""
            loudness_gain = 0.0
            sync_seconds = 0.0
            loud_offset = 0.0
            if vcodec in ("h264", "hevc") and not entry.stop_event.is_set():
                try:
                    entry.detail = "Bereite Wiedergabe vor …"
                    entry.pct = None
                    loud_offset = get_loudness_offset_db(self.store.settings)
                    loudness_gain = await loudness_gain_db(
                        f"preload:{slug}", media_path, item.title[:50], loud_offset,
                    )
                    if entry.stop_event.is_set():
                        raise PublisherStopped("gestoppt")
                    if _fast_ready():
                        return
                    norm_path = dl_dir / "norm.ts"
                    sync_seconds = get_audio_sync_seconds(self.store.settings) if astreams else 0.0
                    cmd = [
                        FFMPEG, "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
                        "-i", str(media_path),
                        "-map", "0:v:0", "-map", "0:a:0?", "-sn", "-dn",
                        "-c:v", "copy",
                    ]
                    if astreams:
                        # Tonversatz direkt beim Vorladen in norm.ts einbacken: Beim
                        # Abspielen ist dann nur noch ein schneller Copy-Remux nötig.
                        # Ändert sich die Einstellung später, wird die Differenz beim
                        # Abspiel-Remux nachgezogen (siehe _prepare_preloaded_ts).
                        cmd += [
                            "-c:a", "aac", "-aac_coder", "fast", "-b:a", "192k",
                            "-ar", "48000", "-ac", "2",
                            "-af", ",".join(audio_norm_filters(loudness_gain, sync_seconds, actual_dur)),
                        ]
                    else:
                        cmd += ["-an"]
                    cmd += [
                        "-output_ts_offset", "1.000", "-muxdelay", "0", "-muxpreload", "0",
                        "-f", "mpegts", str(norm_path),
                    ]
                    proc = await asyncio.create_subprocess_exec(
                        *cmd, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE,
                    )
                    try:
                        try:
                            _, err = await asyncio.wait_for(proc.communicate(), timeout=300.0)
                        except asyncio.TimeoutError:
                            with contextlib.suppress(ProcessLookupError):
                                proc.kill()
                            raise RuntimeError("ffmpeg-Normalisierung Zeitüberschreitung")
                    except asyncio.CancelledError:
                        if proc.returncode is None:
                            with contextlib.suppress(ProcessLookupError):
                                proc.kill()
                            with contextlib.suppress(BaseException):
                                await proc.wait()
                        with contextlib.suppress(FileNotFoundError):
                            norm_path.unlink()
                        raise
                    if proc.returncode == 0 and norm_path.exists() and norm_path.stat().st_size > 1024:
                        norm_ts = str(norm_path)
                        with contextlib.suppress(FileNotFoundError):
                            media_path.unlink()
                    else:
                        tail = err.decode("utf-8", "replace").strip().splitlines()[-3:]
                        with contextlib.suppress(FileNotFoundError):
                            norm_path.unlink()
                        log.debug("[preload:%s] Vorbereitung fehlgeschlagen (%s) – Fallback beim Abspielen",
                                  slug, " | ".join(tail)[:200])
                except PublisherStopped:
                    raise
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    log.debug("[preload:%s] Vorbereitung nicht möglich: %s", slug, exc)
            entry.resolved = resolved
            entry.loudness_gain_db = loudness_gain
            if norm_ts:
                entry.norm_ts = norm_ts
                entry.audio_sync_seconds = sync_seconds
                entry.loudness_offset_db = loud_offset
                entry.media_path = ""
                entry.size = Path(norm_ts).stat().st_size
            else:
                entry.media_path = str(media_path)
                entry.size = media_path.stat().st_size
            entry.pct = 100
            entry.detail = "Bereit"
            entry.state = "ready"
            log.info(
                "[preload:%s] Vorrat bereit: %s (%s, %sx%s)",
                slug, item.title[:70], human_bytes(entry.size), v.get("width") or "?", v.get("height") or "?",
            )
        except asyncio.CancelledError:
            entry.state = "failed"
            entry.error = "abgebrochen"
            self._cleanup_entry(
                entry, remove_from_dict=True, release=not entry.preserve_files,
                keep_partial=entry.preserve_files,
            )
            raise
        except (VideoTooShort, VideoTooLong) as exc:
            msg = str(exc)
            entry.state = "failed"
            entry.error = msg
            entry.detail = msg
            self.scheduler.mark_filtered(item, msg)
            self._cleanup_entry(entry, remove_from_dict=True, release=False)
            kind = "zu lang" if isinstance(exc, VideoTooLong) else "zu kurz"
            log.info("[preload:%s] Übersprungen (%s): %s – %s", slug, kind, item.title[:60], msg)
        except Exception as exc:
            if entry.preserve_files:
                # Verdrängter Hintergrund-Download: Teil-Dateien fürs spätere
                # Fortsetzen behalten, nicht als Fehler des Videos werten.
                entry.state = "failed"
                entry.error = "abgebrochen"
                self._cleanup_entry(
                    entry, remove_from_dict=True, release=False, keep_partial=True,
                )
                log.debug(
                    "[preload:%s] Download verdrängt – Teil-Download bleibt erhalten: %s",
                    slug, item.title[:60],
                )
            else:
                msg = str(exc) or exc.__class__.__name__
                entry.state = "failed"
                entry.error = msg
                entry.detail = msg
                self.scheduler.mark_failed(item, msg)
                self._cleanup_entry(entry, remove_from_dict=True, release=False)
                if any(k in msg for k in ("verlinkt auf", "nicht abspielbar", "Paywall")):
                    log.debug("[preload:%s] Übersprungen (%s): %s", slug, item.title[:50], msg)
                else:
                    log.warning("[preload:%s] Übersprungen (%s): %s", slug, item.title[:60], msg)
        finally:
            entry.done_event.set()
            self._wake(entry.site_id)

    # ------------------------------------------------------------------ Aufräumen
    def _cleanup_entry(
        self, entry: PreloadEntry, remove_from_dict: bool = False, release: bool = False,
        keep_partial: bool = False,
    ) -> None:
        entry.unlimited = False
        entry.stop_event.set()
        if release:
            self.scheduler.release(entry.item.uid)
        q = self.queues.get(entry.site_id)
        if q is not None:
            with contextlib.suppress(ValueError):
                q.remove(entry)
        dq = self.deferred.get(entry.site_id)
        if dq is not None:
            with contextlib.suppress(ValueError):
                dq.remove(entry)
        if remove_from_dict and self.entries.get(entry.item.uid) is entry:
            self.entries.pop(entry.item.uid, None)
        if entry.media_dir and not keep_partial:
            shutil.rmtree(entry.media_dir, ignore_errors=True)
        entry.media_path = ""
        entry.size = 0

    def _abort_entry(self, entry: PreloadEntry, release: bool = True, keep_partial: bool = False) -> None:
        if entry.claimed:
            return
        entry.preserve_files = bool(keep_partial)
        entry.stop_event.set()
        if entry.task is not None and not entry.task.done() and entry.task is not asyncio.current_task():
            entry.task.cancel()
        self._cleanup_entry(entry, remove_from_dict=True, release=release, keep_partial=keep_partial)
        entry.state = "failed"
        entry.error = "zurückgesetzt"
        entry.done_event.set()

    def reset_site(self, site_id: str) -> None:
        entries = [e for e in self.entries.values() if e.site_id == site_id]
        for entry in entries:
            if entry.claimed or entry.in_use:
                continue  # Worker räumt die Datei nach dem Remux selbst auf
            self._abort_entry(entry, release=True)
        self.queues[site_id] = deque()
        self.deferred.pop(site_id, None)
        self._exhausted_sites.discard(site_id)
        self._wake(site_id)

    def reset_for_audio_change(self) -> None:
        """Vorrat nach Lautstärke-Änderung neu aufbauen; ungespielte bleiben verfügbar."""
        for entry in list(self.entries.values()):
            if entry.claimed or entry.in_use:
                continue
            with contextlib.suppress(Exception):
                self.scheduler.requeue_unplayed(entry.item)
            self._abort_entry(entry, release=False)
        self.kick()

    def reset_all(self) -> None:
        for site in self.store.sites:
            self.reset_site(site["id"])
        for entry in list(self.entries.values()):
            if not entry.claimed and not entry.in_use and entry.site_id not in {s["id"] for s in self.store.sites}:
                self._abort_entry(entry, release=True)
        for dq in list(self.deferred.values()):
            for entry in list(dq):
                if not entry.claimed and not entry.in_use:
                    self._abort_entry(entry, release=True)
        self.deferred.clear()
        self._exhausted_sites.clear()
        self.kick()

    # ------------------------------------------------------------------ Schnittstelle zu den Workern
    def has_ready(self, site_id: str) -> bool:
        """Gibt es für diese Seite ein sofort startklares Vorratsvideo?"""
        q = self.queues.get(site_id)
        return bool(q and any(
            e.state == "ready" and not e.claimed and not e.in_use for e in q
        ))

    def has_ready_any(self) -> bool:
        """Gibt es überhaupt ein sofort startklares Vorratsvideo?"""
        return any(
            e.state == "ready" and not e.claimed and not e.in_use
            and bool(e.norm_ts or e.media_path)
            for e in self.entries.values()
        )

    def take_reserved(self, site_id: str) -> VideoItem | None:
        """Nächstes reserviertes Video: fertige Einträge zuerst (sofort startklar),
        sonst den ältesten noch ladenden Eintrag."""
        q = self.queues.get(site_id)
        if not q:
            return None
        for entry in list(q):
            if entry.state not in ("waiting", "preparing", "ready"):
                with contextlib.suppress(ValueError):
                    q.remove(entry)
        if not q:
            return None
        ready = [e for e in q if e.state == "ready"]
        if ready:
            # Bevorzugt ein bereits vollständig vorbereitetes TS (norm.ts) –
            # das ist beim Streamstart sofort ohne weitere Aufbereitung nutzbar.
            chosen = next((e for e in ready if e.norm_ts and Path(e.norm_ts).exists()), ready[0])
        else:
            chosen = q[0]
            # Der Worker braucht dieses Video jetzt: Nach dem Download nicht erst
            # noch Lautheit normalisieren/umkodieren, sondern direkt bereitstellen.
            chosen.fast_start = True
        with contextlib.suppress(ValueError):
            q.remove(chosen)
        chosen.in_use = True
        self._wake(site_id)
        return chosen.item

    async def acquire(self, item: VideoItem, progress_cb: Any = None) -> PreloadEntry | None:
        entry = self.entries.get(item.uid)
        if entry is None:
            return None
        # Vom Worker ausgewählt: Reset/Planer abbrechen diesen Eintrag nicht mehr,
        # sonst würde eine Einstellungsänderung das gerade startende Video verwerfen.
        entry.in_use = True
        while not entry.done_event.is_set():
            if progress_cb is not None:
                with contextlib.suppress(Exception):
                    progress_cb(entry)
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(entry.done_event.wait(), timeout=0.5)
        if entry.state == "ready" and (entry.media_path or entry.norm_ts):
            entry.claimed = True
            return entry
        raise RuntimeError(entry.error or "Vorladen fehlgeschlagen")

    def give_back(self, item: VideoItem) -> bool:
        entry = self.entries.get(item.uid)
        if entry is None or entry.claimed or entry.state not in ("waiting", "preparing", "ready"):
            return False
        entry.in_use = False
        q = self.queues.setdefault(entry.site_id, deque())
        if entry not in q:
            q.appendleft(entry)
        self._wake(entry.site_id)
        return True

    def release(self, item: VideoItem) -> None:
        entry = self.entries.get(item.uid)
        if entry is None:
            return
        entry.stop_event.set()
        entry.in_use = False
        entry.state = "consumed"
        self.entries.pop(item.uid, None)
        self._cleanup_entry(entry, remove_from_dict=False, release=False)
        self._wake(entry.site_id)

    # ------------------------------------------------------------------ Status
    def upcoming_entries(self, limit: int | None = None) -> list[PreloadEntry]:
        """Vorgeladene/werdende Pool-Einträge in Reihenfolge der Mix-Rotation."""
        slots = self._pool_limit() if limit is None else max(0, min(20, int(limit)))
        if slots <= 0:
            return []
        plan = self._rotation_plan(slots)
        queues_left = {sid: deque(q) for sid, q in self.queues.items()}
        out: list[PreloadEntry] = []
        for site in plan:
            sid = site["id"]
            q = queues_left.get(sid)
            if not q:
                continue
            entry: PreloadEntry | None = None
            while q:
                cand = q.popleft()
                if cand.claimed or cand.state not in ("waiting", "preparing", "ready"):
                    continue
                entry = cand
                break
            if entry is not None:
                out.append(entry)
        return out

    def upcoming_status(self, limit: int | None = None) -> list[dict[str, Any]]:
        """Vorgeladene/werdende Pool-Videos in Reihenfolge der Mix-Rotation."""
        out: list[dict[str, Any]] = []
        for entry in self.upcoming_entries(limit):
            site = self.store.get_site(entry.site_id) or {}
            out.append({
                "uid": entry.item.uid,
                "title": entry.item.title,
                "site_id": entry.site_id,
                "site_name": site.get("name", entry.item.site_name),
                "duration": entry.item.duration,
                "state": entry.state,
                "phase": self._entry_phase(entry),
                "pct": entry.pct,
                "detail": entry.detail,
                "has_thumb": thumb_exists(entry.item.uid),
            })
        return out

    def discard_uid(self, uid: str) -> bool:
        """Nicht beanspruchten Vorrats-Eintrag verwerfen (z. B. beim Überspringen in der Playlist)."""
        entry = self.entries.get(uid)
        if entry is None or entry.claimed or entry.in_use:
            return False
        entry.stop_event.set()
        if entry.task is not None and not entry.task.done() and entry.task is not asyncio.current_task():
            entry.task.cancel()
        self._cleanup_entry(entry, remove_from_dict=True, release=True)
        return True

    def defer_uid(self, uid: str) -> bool:
        """Eintrag weiter unten in der Playlist wieder einreihen (nicht verwerfen).

        Der Eintrag bleibt im Vorrat (laufender Download läuft weiter) und wird aus
        der Warteschlange seiner Seite entfernt; der Planer setzt ihn wieder ein,
        sobald die Seite im weiteren Rotationsfenster erneut dran ist.
        """
        entry = self.entries.get(uid)
        if entry is None or entry.claimed:
            return False
        q = self.queues.get(entry.site_id)
        if q is not None:
            with contextlib.suppress(ValueError):
                q.remove(entry)
        entry.in_use = False
        dq = self.deferred.setdefault(entry.site_id, deque())
        if entry not in dq:
            dq.append(entry)
        self._wake(entry.site_id)
        return True

    @staticmethod
    def _entry_phase(entry: "PreloadEntry") -> str:
        """loading = wird aufgelöst/heruntergeladen, processing = wird bearbeitet, ready = fertig."""
        if entry.state == "ready":
            return "ready"
        if entry.state == "waiting":
            return "waiting"
        if entry.state == "preparing":
            if entry.processing:
                return "processing"
            return "loading"
        return "ready"

    def site_status(self, site_id: str) -> dict[str, Any]:
        limit = self._limit()
        q = self.queues.get(site_id) or deque()
        active = [e for e in q if e.state in ("waiting", "preparing", "ready")]
        ready = [e for e in active if e.state == "ready"]
        preparing = [e for e in active if e.state in ("waiting", "preparing")]
        first = preparing[0] if preparing else None
        progress = None
        if first is not None:
            progress = {"title": first.item.title, "pct": first.pct, "detail": first.detail}
        return {
            "enabled": limit > 0,
            "limit": limit,
            "queued": len(active),
            "ready": len(ready),
            "preparing": len(preparing),
            "progress": progress,
        }


# ============================================================================ Manager
class WorkerManager:
    def __init__(self, store: ConfigStore, scheduler: PlaylistManager, mtx: MediaMTX) -> None:
        self.store = store
        self.scheduler = scheduler
        self.mtx = mtx
        self.preloader = PreloadManager(store, scheduler)
        self.preloader.manager = self
        DOWNLOAD_LIMITER.configure(
            lambda: int(self.store.settings.get("download_limit_mbps", 0) or 0)
        )
        self.workers: dict[str, StreamWorker] = {}
        self._lock = asyncio.Lock()
        self._wake = asyncio.Event()
        self._supervisor: asyncio.Task | None = None
        self._next_start: dict[str, float] = {}
        self._list_refresh_task: asyncio.Task | None = None
        self._last_list_refresh = time.monotonic()
        self._slate: tuple[Path, float, float] | None = None
        self._slate_lock = asyncio.Lock()
        self._last_config_paths: set[str] = set()
        self._thumb_gc_at: float = 0.0
        self._mix_idle_task: asyncio.Task | None = None
        self._mix_idle_since: float | None = None
        self._mix_user_stopped = False
        _locked = str(store.settings.get("mix_locked_site_id") or "").strip()
        self._mix_locked_site_id: str | None = _locked or None
        self._mix_random_start: str | None = None
        self._rotation_order: list[str] = []
        self._rotation_order_key: tuple[str, ...] = ()
        # Letzte Mix-Position für den nächsten On-Demand-Start (Site + bereits
        # gespielte Videos dieser Site), damit Playlist und Vorrat nach einem
        # On-Demand-Stopp an derselben Stelle weiterlaufen.
        self._mix_resume_site_id: str | None = None
        self._mix_resume_on_site: int = 0
        self._deferred_path_cfgs: dict[str, dict[str, Any]] = {}

    # ------------------------------------------------------------------ Start/Stop
    async def startup(self) -> None:
        await self.preloader.start()
        await self.sync_paths()
        self._last_list_refresh = time.monotonic()
        self._list_refresh_task = asyncio.create_task(self._list_refresh_loop(), name="list-refresh")
        self._supervisor = asyncio.create_task(self._supervise(), name="worker-supervisor")

    async def shutdown(self) -> None:
        if self._mix_idle_task is not None and not self._mix_idle_task.done():
            self._mix_idle_task.cancel()
            with contextlib.suppress(BaseException):
                await self._mix_idle_task
            self._mix_idle_task = None
        if self._list_refresh_task is not None:
            self._list_refresh_task.cancel()
            with contextlib.suppress(BaseException):
                await self._list_refresh_task
            self._list_refresh_task = None
        if self._supervisor is not None:
            self._supervisor.cancel()
            with contextlib.suppress(BaseException):
                await self._supervisor
            self._supervisor = None
        async with self._lock:
            for worker in list(self.workers.values()):
                await worker.stop()
            self.workers.clear()
        with contextlib.suppress(Exception):
            await self.preloader.stop()

    def kick(self) -> None:
        self._wake.set()
        self.preloader.kick()

    def _clear_idle_cache(self) -> None:
        """Laufzeit-Cache (Streams) entfernen, wenn kein Worker mehr läuft.

        Das Startbild bleibt erhalten, damit der nächste Streamstart es nicht
        erst neu erzeugen muss.
        """
        if any(w.is_running() for w in self.workers.values()):
            return
        shutil.rmtree(CACHE_DIR / "streams", ignore_errors=True)

    def _rotation_sites_cycle(self, order: list[str]) -> list[str]:
        """Seitenfolge für die Rotation.

        Bei Reihenfolge = Listenreihenfolge. Bei Zufall wird einmalig eine gemischte
        Permutation aller aktiven Seiten erzeugt und für den ganzen Zyklus beibehalten.
        Arbeiter, Vorlader und UI nutzen dieselbe Folge – so bleibt die angezeigte
        Reihenfolge identisch mit der tatsächlich gespielten und der Vorrat muss beim
        Seitenwechsel nicht neu geplant/nachgeladen werden.
        """
        if not order:
            return []
        mode = str(self.store.settings.get("site_rotation_mode", "order"))
        if mode != "random" or len(order) <= 1:
            return list(order)
        key = tuple(order)
        if key != self._rotation_order_key or sorted(self._rotation_order) != sorted(order):
            shuffled = list(order)
            random.shuffle(shuffled)
            self._rotation_order = shuffled
            self._rotation_order_key = key
            names = [str((self.store.get_site(sid) or {}).get("name", sid)) for sid in shuffled]
            log.info("[mix] Zufallsrotation: Reihenfolge %s", " → ".join(names))
        return list(self._rotation_order)

    def rotation_site_cycle(self, order: list[str], current_id: str | None) -> list[str]:
        """Rotationsfolge ab current_id (eine komplette Runde, für Vorausplanung)."""
        base = self._rotation_sites_cycle(order)
        if not base:
            return []
        if current_id not in base:
            return base
        idx = base.index(current_id)
        return base[idx:] + base[:idx]

    def _persist_mix_lock(self, site_id: str | None) -> None:
        self._mix_locked_site_id = site_id or None
        want = site_id or ""
        try:
            if str(self.store.settings.get("mix_locked_site_id") or "") != want:
                self.store.update_settings({"mix_locked_site_id": want})
        except Exception:
            log.exception("Seiten-Lock konnte nicht gespeichert werden")

    def mix_locked_site_id(self) -> str | None:
        sid = self._mix_locked_site_id
        if not sid:
            return None
        site = self.store.get_site(sid)
        if not site or not site.get("enabled", True):
            self._persist_mix_lock(None)
            return None
        return sid

    def rotation_start_site(self, order: list[str]) -> str:
        """Startseite der Mix-Rotation: bei Zufall die erste Seite der gemischten Runde."""
        if not order:
            return ""
        locked = self.mix_locked_site_id()
        if locked and locked in order:
            return locked
        mode = str(self.store.settings.get("site_rotation_mode", "order"))
        if mode != "random":
            self._mix_random_start = None
            return order[0]
        base = self._rotation_sites_cycle(order)
        if self._mix_random_start not in base:
            self._mix_random_start = base[0]
            site = self.store.get_site(self._mix_random_start) or {}
            log.info("[mix] Zufallsrotation: Startseite %s", site.get("name", self._mix_random_start))
        return self._mix_random_start

    def next_rotation_site(self, order: list[str], current_id: str | None) -> str:
        """Nächste Seite der Mix-Rotation gemäß derselben Folge wie Vorlader/UI."""
        if not order:
            return ""
        if len(order) == 1:
            return order[0]
        base = self._rotation_sites_cycle(order)
        if current_id in base:
            idx = base.index(current_id)
            return base[(idx + 1) % len(base)]
        return base[0]

    def reset_random_start(self) -> None:
        self._mix_random_start = None
        self._rotation_order = []
        self._rotation_order_key = ()
        self._mix_resume_site_id = None
        self._mix_resume_on_site = 0

    def mix_resume_cursor(self) -> tuple[str, int] | None:
        sid = self._mix_resume_site_id
        if not sid:
            return None
        if sid not in {s["id"] for s in self.store.enabled_sites()}:
            return None
        return sid, max(0, int(self._mix_resume_on_site or 0))

    def _capture_mix_resume_cursor(self, worker: "StreamWorker") -> None:
        """Position des nächsten noch nicht gespielten Mix-Videos merken.

        Der Worker hat bereits bis zu `preload_count` Videos vorgepickt/queued.
        Für die Playlist-Reihenfolge zählt das erste noch nicht gespielte Video:
        dessen Aufnahme-Snapshot enthält Site und Zählerstand vor dem Pick.
        """
        if worker.kind != "mix":
            return
        sites = self.store.enabled_sites()
        by_id = {s["id"]: s for s in sites}
        order = [s["id"] for s in sites]
        # Bevorzugt an der ersten noch fertigen Vorrats-Position weitermachen:
        # so bleibt die Playlist-Reihenfolge "ready … ready, preparing, waiting …"
        # und frühere Einträge müssen nicht neu geladen werden, während spätere
        # schon fertig sind. (Der Worker hat die davorliegenden Einträge bereits
        # verbraucht bzw. in seiner Warteschlange.)
        base = self._rotation_sites_cycle(order)
        for sid in base:
            q = self.preloader.queues.get(sid) or ()
            for ent in q:
                if ent.claimed or ent.in_use or ent.state not in ("waiting", "preparing", "ready"):
                    continue
                if ent.state == "ready":
                    self._mix_resume_site_id = sid
                    self._mix_resume_on_site = 0
                    log.debug(
                        "[mix] Resume-Position (erster fertiger Vorrat): %s",
                        (by_id.get(sid) or {}).get("name", sid),
                    )
                    return
                break
        first_uid = ""
        for info in list(worker.pending_infos):
            if not info.get("system") and not info.get("repeat_copy") and info.get("uid"):
                first_uid = str(info.get("uid"))
                break
        prep_uid = getattr(worker, "_preparing_uid", None) or ""
        if not first_uid and prep_uid:
            first_uid = str(prep_uid)
        snap = worker._pick_snapshots.get(first_uid) if first_uid else None
        site_id: str | None = None
        on_site = 0
        if snap is not None:
            _seq, prev_site, prev_count = snap
            if prev_site in by_id:
                site_id = prev_site
                on_site = max(0, int(prev_count or 0))
        if site_id is None:
            if worker.mix_site_id in by_id:
                limit = self.store.videos_before_site_switch()
                on_site = max(0, int(worker.mix_videos_on_site or 0))
                if on_site < limit:
                    site_id = worker.mix_site_id
                else:
                    site_id = self.next_rotation_site(order, worker.mix_site_id)
                    on_site = 0
            else:
                site_id = self.rotation_start_site(order)
                on_site = 0
        if site_id:
            self._mix_resume_site_id = site_id
            self._mix_resume_on_site = int(on_site)
            log.debug(
                "[mix] Resume-Position gemerkt: %s (%d)",
                (by_id.get(site_id) or {}).get("name", site_id), on_site,
            )

    async def pick_for_site(self, site: dict[str, Any]) -> VideoItem | None:
        """Nächstes Video einer Seite: zuerst aus dem vorab geladenen Vorrat, sonst frisch."""
        item = self.preloader.take_reserved(site["id"])
        if item is not None:
            return item
        return await self.scheduler.pick_for_site(site)

    def rtsp_local_url(self, name: str) -> str:
        return f"{RTSP_LOCAL_BASE}/{name}"

    # ------------------------------------------------------------------ MediaMTX-Pfade
    def _live_path_cfg(self) -> dict[str, Any]:
        """Dauerhaft aktiver Publisher-Pfad (Mix-Kanal, kein On-Demand)."""
        return {
            "source": "publisher",
            "runOnDemand": "",
            "runOnDemandRestart": False,
            "runOnDemandStartTimeout": "10s",
            "runOnDemandCloseAfter": "10s",
            "overridePublisher": True,
        }

    def _ondemand_cfg(self, close_after: int | None = None) -> dict[str, Any]:
        """On-Demand-Pfad (startet bei Zugriff, stoppt nach dem gemeinsamen Nachlauf ohne Zuschauer)."""
        if close_after is None:
            minutes = max(5, min(1440, int(self.store.settings.get("ondemand_minutes", 5) or 5)))
            close_after = minutes * 60
        return {
            "source": "publisher",
            "runOnDemand": ONDEMAND_CMD,
            # Kein automatischer Neustart durch MediaMTX: Nach einem On-Demand-Stopp
            # wird die Pfadkonfiguration zurückgesetzt, damit der nächste RTSP-Zugriff
            # den Helfer frisch startet (runOnDemandRestart: True würde sonst den
            # Helfer nach jedem Stopp selbstständig neu starten).
            "runOnDemandRestart": False,
            "runOnDemandStartTimeout": "30s",
            "runOnDemandCloseAfter": f"{int(close_after)}s",
            "overridePublisher": True,
        }

    def _mix_path_cfg(self) -> dict[str, Any]:
        """Mix-Pfad: On-Demand (einstellbarer Nachlauf in 5-Minuten-Schritten) oder dauerhaft live."""
        if self.store.settings.get("mix_on_demand", True):
            return self._ondemand_cfg()
        return self._live_path_cfg()

    async def sync_paths(self) -> None:
        desired: dict[str, dict[str, Any]] = {}
        for site in self.store.enabled_sites():
            desired[site_path(site)] = self._ondemand_cfg()
        existing = set(await self.mtx.config_path_names())
        await self.mtx.add_or_patch_path(MIX_STREAM, self._mix_path_cfg())
        for name, cfg in desired.items():
            await self.mtx.add_or_patch_path(name, cfg)
        for name in existing:
            if name.startswith(SITE_PATH_PREFIX) and name not in desired:
                await self.mtx.delete_path(name)
        self._last_config_paths = set(desired)
        self._deferred_path_cfgs.clear()

    async def _active_paths(self) -> set[str]:
        """Pfade mit laufendem Publisher oder Zuschauern (Konfiguration darf nicht gepatcht werden)."""
        snap = await self.mtx.paths_snapshot()
        active: set[str] = set()
        for name, info in snap.items():
            if info.get("live") or int(info.get("readers", 0) or 0) > 0:
                active.add(name)
        for name, worker in self.workers.items():
            if worker.is_running():
                active.add(name)
        return active

    async def apply_mix_mode(self) -> None:
        """Mix-Pfad an den On-Demand-Schalter anpassen, ohne laufende Streams zu unterbrechen.

        Aktive Pfade werden erst nach dem Streamende gepatcht. Beim Wechsel auf
        On-Demand bleibt ein laufender Mix verbunden; erst der Nachlauf ohne
        Zuschauer stoppt ihn.
        """
        on_demand = bool(self.store.settings.get("mix_on_demand", True))
        async with self._lock:
            active = await self._active_paths()
            cfg = self._mix_path_cfg()
            if MIX_STREAM in active:
                self._deferred_path_cfgs[MIX_STREAM] = cfg
                log.info("[mix] Modus geändert – aktiver Stream läuft weiter (Pfadkonfiguration wird nach dem Stopp übernommen)")
            else:
                await self.mtx.add_or_patch_path(MIX_STREAM, cfg)
                self._deferred_path_cfgs.pop(MIX_STREAM, None)
            worker = self.workers.get(MIX_STREAM)
            if on_demand:
                if worker is not None and worker.is_running():
                    # Laufenden Mix nicht trennen: Überwachung übernimmt den Nachlauf.
                    worker.on_demand = True
                    if self._mix_idle_since is None:
                        self._mix_idle_since = time.monotonic()
                    if self._mix_idle_task is None or self._mix_idle_task.done():
                        self._mix_idle_task = asyncio.create_task(
                            self._mix_idle_watch(), name="mix-idle-watch",
                        )
                else:
                    self._next_start.pop(MIX_STREAM, None)
                    self.preloader.kick()
            else:
                if self._mix_idle_task is not None and not self._mix_idle_task.done():
                    self._mix_idle_task.cancel()
                    with contextlib.suppress(BaseException):
                        await self._mix_idle_task
                    self._mix_idle_task = None
                self._mix_idle_since = None
                if worker is not None and worker.is_running():
                    worker.on_demand = False
                elif self.store.settings.get("mix_enabled", True):
                    self._next_start.pop(MIX_STREAM, None)
        self.kick()

    async def apply_ondemand_configs(self) -> None:
        """On-Demand-Nachlauf ändern, ohne laufende Streams zu unterbrechen.

        Idle Pfade werden sofort gepatcht; aktive Pfade (Publisher/Reader) erst nach
        dem Stoppen, damit MediaMTX die Verbindung nicht neu aufbaut.
        """
        active = await self._active_paths()
        mix_cfg = self._mix_path_cfg()
        if MIX_STREAM in active:
            self._deferred_path_cfgs[MIX_STREAM] = mix_cfg
        else:
            await self.mtx.add_or_patch_path(MIX_STREAM, mix_cfg)
            self._deferred_path_cfgs.pop(MIX_STREAM, None)
        for site in self.store.enabled_sites():
            path = site_path(site)
            cfg = self._ondemand_cfg()
            if path in active:
                self._deferred_path_cfgs[path] = cfg
            else:
                await self.mtx.add_or_patch_path(path, cfg)
                self._deferred_path_cfgs.pop(path, None)
        log.info("On-Demand-Nachlauf aktualisiert (aktive Streams unverändert, %d zurückgestellt)", len(self._deferred_path_cfgs))

    async def _flush_deferred_cfg(self, name: str) -> None:
        cfg = self._deferred_path_cfgs.get(name)
        if cfg is None:
            return
        worker = self.workers.get(name)
        if worker is not None and worker.is_running():
            return
        info = await self.mtx.path_info(name)
        if info is not None:
            readers = info.get("readers")
            if isinstance(readers, list):
                count = len(readers)
            elif isinstance(readers, int):
                count = readers
            else:
                count = int(info.get("readerCount", 0) or 0)
            if path_is_live(info) or count > 0:
                return
        await self.mtx.add_or_patch_path(name, cfg)
        self._deferred_path_cfgs.pop(name, None)
        log.info("On-Demand-Nachlauf für Pfad %s nachträglich übernommen", name)

    async def on_site_added(self, site: dict[str, Any]) -> None:
        async with self._lock:
            if site.get("enabled", True):
                await self.mtx.add_or_patch_path(site_path(site), self._ondemand_cfg())
        self.kick()

    async def on_site_updated(self, site: dict[str, Any], old_slug: str | None, restart_worker: bool = False) -> None:
        if self._mix_locked_site_id == site.get("id") and not site.get("enabled", True):
            self._persist_mix_lock(None)
        new_path = site_path(site)
        old_path = f"{SITE_PATH_PREFIX}{old_slug}" if old_slug else new_path
        async with self._lock:
            if old_path != new_path:
                await self._stop_locked(self.workers.get(old_path))
                await self.mtx.delete_path(old_path)
            if restart_worker:
                await self._stop_locked(self.workers.get(new_path))
            if site.get("enabled", True):
                cfg = self._ondemand_cfg()
                if new_path in await self._active_paths():
                    # Laufenden Seitenkanal nicht durch einen Konfig-Patch unterbrechen.
                    self._deferred_path_cfgs[new_path] = cfg
                else:
                    await self.mtx.add_or_patch_path(new_path, cfg)
                    self._deferred_path_cfgs.pop(new_path, None)
            else:
                await self._stop_locked(self.workers.get(new_path))
                await self.mtx.delete_path(new_path)
        self.kick()

    async def on_site_deleted(self, site: dict[str, Any]) -> None:
        if self._mix_locked_site_id == site.get("id"):
            self._persist_mix_lock(None)
        path = site_path(site)
        async with self._lock:
            await self._stop_locked(self.workers.get(path))
            await self.mtx.delete_path(path)
        self.kick()

    # ------------------------------------------------------------------ Supervisor
    async def _supervise(self) -> None:
        while True:
            try:
                await self._tick()
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("Supervisor-Fehler")
            self._wake.clear()
            try:
                await asyncio.wait_for(self._wake.wait(), timeout=2.0)
            except asyncio.TimeoutError:
                pass

    async def _tick(self) -> None:
        # MediaMTX-Neustart, falls abgestürzt
        if not self.mtx.is_alive():
            log.warning("MediaMTX läuft nicht mehr – starte neu")
            async with self._lock:
                for worker in list(self.workers.values()):
                    await worker.stop()
                self.workers.clear()
            try:
                await self.mtx.start()
                await self.sync_paths()
                self._next_start.clear()
            except Exception as exc:
                log.error("MediaMTX-Neustart fehlgeschlagen: %s", exc)
                return
        async with self._lock:
            now = time.monotonic()
            mix_on_demand = bool(self.store.settings.get("mix_on_demand", True))
            # beendete Worker entfernen
            for name, worker in list(self.workers.items()):
                if worker.task is not None and worker.task.done():
                    self.workers.pop(name, None)
                    if name == MIX_STREAM:
                        # Zufallsreihenfolge NICHT zurücksetzen: Der Vorrat ist entlang
                        # dieser Reihenfolge vorgeladen; ein Neumischen beim On-Demand-
                        # Stopp würde fertige spätere Videos vor noch wartende frühere
                        # einsortieren (Playlist-Reihenfolge ≠ Ladefortschritt).
                        self._mix_idle_since = None
                        self.preloader.cleanup_played()
                        self.preloader.kick()
            mix_enabled = bool(self.store.settings.get("mix_enabled", True))
            worker = self.workers.get(MIX_STREAM)
            if not mix_enabled:
                await self._stop_locked(worker)
            elif mix_on_demand:
                # On-Demand: Mix-Worker wird nur bei Zugriff über ensure_on_demand() gestartet.
                if worker is not None and not worker.is_running():
                    self.workers.pop(MIX_STREAM, None)
                    self.preloader.cleanup_played()
                    self.preloader.kick()
            else:
                if self._mix_user_stopped:
                    pass
                elif (worker is None or not worker.is_running()) and now >= self._next_start.get(MIX_STREAM, 0.0):
                    self._start_locked(MIX_STREAM, "mix", None)
                    self._next_start[MIX_STREAM] = now + 3.0
            for dname in list(self._deferred_path_cfgs):
                await self._flush_deferred_cfg(dname)
            # Seitenkanäle laufen nur bei Bedarf (On-Demand): hier nur verwaiste Worker
            # gelöschter/deaktivierter/umbenannter Seiten aufräumen.
            enabled_sites = {s["id"]: s for s in self.store.enabled_sites()}
            for name, worker in list(self.workers.items()):
                if worker.kind != "site" or not worker.site_id:
                    continue
                site = enabled_sites.get(worker.site_id)
                if site is None or name != site_path(site):
                    await self._stop_locked(worker)
                    self._next_start.pop(name, None)
            self._clear_idle_cache()
            # Vorschaubild-Cache regelmäßig von verwaisten Bildern befreien.
            if now - self._thumb_gc_at >= 300.0:
                self._thumb_gc_at = now
                active_uids: set[str] = set(self.preloader.entries.keys())
                for w in list(self.workers.values()):
                    c = (w.state.get("current") or {}) if isinstance(w.state, dict) else {}
                    if c.get("uid") and not c.get("system"):
                        active_uids.add(str(c["uid"]))
                    for p in list(getattr(w, "pending_infos", []) or []):
                        if p.get("uid"):
                            active_uids.add(str(p["uid"]))
                    prep_uid = getattr(w, "_preparing_uid", None)
                    if prep_uid:
                        active_uids.add(str(prep_uid))
                    tmpl = getattr(w, "_repeat_template", None)
                    if tmpl is not None:
                        tu = str(tmpl.info.get("uid") or tmpl.uid or "")
                        if tu:
                            active_uids.add(tu)
                    for u in list(getattr(w, "held", set()) or set()):
                        active_uids.add(str(u))
                cleanup_thumb_cache()
                removed_thumbs = cleanup_orphan_thumbs(active_uids)
                if removed_thumbs:
                    log.info("Vorschaubild-Cache bereinigt: %d verwaiste Bilder entfernt", removed_thumbs)

    def _start_locked(
        self, name: str, kind: str, site_id: str | None, on_demand: bool = False,
        start_site_id: str | None = None,
    ) -> StreamWorker:
        start_on_site = 0
        if name == MIX_STREAM and kind == "mix" and start_site_id is None:
            resume = self.mix_resume_cursor()
            if resume is not None:
                start_site_id, start_on_site = resume
        worker = StreamWorker(
            self, name, kind, site_id, on_demand=on_demand,
            start_site_id=start_site_id, start_on_site=start_on_site,
        )
        self.workers[name] = worker
        worker.start()
        if name == MIX_STREAM:
            self._mix_idle_since = time.monotonic()
            if (self.store.settings.get("mix_on_demand", True)
                    and (self._mix_idle_task is None or self._mix_idle_task.done())):
                self._mix_idle_task = asyncio.create_task(
                    self._mix_idle_watch(), name="mix-idle-watch",
                )
        return worker

    async def _mix_idle_watch(self) -> None:
        """Stoppt den Mix im On-Demand-Modus nach dem konfigurierten Nachlauf ohne Zuschauer.

        Nötig, weil HLS-Zugriffe (Player) den MediaMTX-runOnDemand-Helfer nicht immer starten;
        RTSP-Zugriffe werden zusätzlich vom MediaMTX-Helfer überwacht.
        """
        try:
            while True:
                await asyncio.sleep(2.0)
                if not self.store.settings.get("mix_enabled", True):
                    return
                if not self.store.settings.get("mix_on_demand", True):
                    return
                worker = self.workers.get(MIX_STREAM)
                if worker is None or not worker.is_running():
                    return
                info = await self.mtx.path_info(MIX_STREAM)
                readers = (info or {}).get("readers")
                if isinstance(readers, list):
                    count = len(readers)
                elif isinstance(readers, int):
                    count = readers
                else:
                    count = int((info or {}).get("readerCount", 0) or 0)
                now = time.monotonic()
                if count > 0:
                    if self._mix_idle_since is not None:
                        log.info("[mix] On-Demand: Zuschauer verbunden – Nachlauf zurückgesetzt")
                    self._mix_idle_since = None
                    continue
                if self._mix_idle_since is None:
                    self._mix_idle_since = now
                minutes = max(5, min(1440, int(self.store.settings.get("ondemand_minutes", 5) or 5)))
                grace = minutes * 60.0
                if now - self._mix_idle_since >= grace:
                    log.info(
                        "[mix] On-Demand: %d Minuten ohne Zuschauer – stoppe Mix-Kanal",
                        minutes,
                    )
                    await self.stop_on_demand(MIX_STREAM)
                    return
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("Mix-On-Demand-Überwachung fehlgeschlagen")

    async def _stop_locked(self, worker: StreamWorker | None) -> None:
        if worker is None:
            return
        if (worker.name == MIX_STREAM and self._mix_idle_task is not None
                and not self._mix_idle_task.done()
                and self._mix_idle_task is not asyncio.current_task()):
            self._mix_idle_task.cancel()
            with contextlib.suppress(BaseException):
                await self._mix_idle_task
            self._mix_idle_task = None
        self.workers.pop(worker.name, None)
        if worker.name == MIX_STREAM:
            # Reihenfolge beibehalten und Resume-Position merken, damit der bestehende
            # Vorrat in derselben Playlist-Reihenfolge weiter vorgeladen und beim
            # nächsten Start ohne Umordnung genutzt wird.
            self._capture_mix_resume_cursor(worker)
            self._mix_idle_since = None
        await worker.stop()
        if worker.name in self._deferred_path_cfgs:
            await self._flush_deferred_cfg(worker.name)

    # ------------------------------------------------------------------ Öffentliche Steuerung
    async def ensure_on_demand(self, path: str) -> StreamWorker:
        """On-Demand-Kanal starten (Mix oder Seitenkanal, via MediaMTX-runOnDemand-Helfer)."""
        if path == MIX_STREAM:
            if not self.store.settings.get("mix_enabled", True):
                raise WorkerError("Mix-Kanal ist deaktiviert")
            self._mix_user_stopped = False
            async with self._lock:
                worker = self.workers.get(MIX_STREAM)
                if worker is not None and worker.is_running():
                    return worker
                worker = self._start_locked(MIX_STREAM, "mix", None, on_demand=True)
            self.preloader.kick()
            return worker
        site = self.store.get_site_by_path(path)
        if not site:
            raise KeyError("Seite nicht gefunden")
        if not site.get("enabled", True):
            raise WorkerError("Seite ist deaktiviert")
        async with self._lock:
            worker = self.workers.get(path)
            if worker is not None and worker.is_running():
                return worker
            worker = self._start_locked(path, "site", site["id"], on_demand=True)
            self.preloader.kick()
            return worker

    async def wait_path_live(self, path: str, timeout: float = 22.0) -> bool:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            info = await self.mtx.path_info(path)
            if path_is_live(info):
                return True
            worker = self.workers.get(path)
            if worker is not None and worker.task is not None and worker.task.done():
                return False
            await asyncio.sleep(0.25)
        return False

    async def _reset_ondemand_path(self, path: str) -> None:
        """Pfadkonfiguration zurücksetzen, damit MediaMTX den On-Demand-Helfer beim
        nächsten RTSP-Zugriff wieder startet (verhindert den closeAfter-Block)."""
        try:
            if path == MIX_STREAM:
                if not self.store.settings.get("mix_on_demand", True):
                    return
                cfg = self._mix_path_cfg()
            else:
                site = self.store.get_site_by_path(path)
                if not site or not site.get("enabled", True):
                    return
                cfg = self._ondemand_cfg()
            # Delete + Add statt Patch: Nur ein neuer Pfad setzt MediaMTX' internen
            # runOnDemand-Schließzustand (available=false) zuverlässig zurück.
            await self.mtx.delete_path(path)
            await self.mtx.add_or_patch_path(path, cfg)
        except Exception as exc:
            log.debug("On-Demand-Pfad %s zurücksetzen fehlgeschlagen: %s", path, exc)

    async def stop_on_demand(self, path: str) -> bool:
        if path == MIX_STREAM:
            if not self.store.settings.get("mix_on_demand", True):
                return False
        elif not path.startswith(SITE_PATH_PREFIX):
            return False
        async with self._lock:
            worker = self.workers.get(path)
            stopped = worker is not None
            if worker is not None:
                await self._stop_locked(worker)
            # Nach dem Stopp Pfad frisch konfigurieren: hebt MediaMTX' runOnDemand-Schließzustand
            # auf, sodass ein neuer RTSP-Zugriff den Helfer sofort wieder startet.
            await self._reset_ondemand_path(path)
            # Streamende im On-Demand-Betrieb: nur schon Gespieltes/Verwaistes
            # entfernen; die vorgeladenen ungespielten Videos bleiben erhalten.
            if stopped:
                self.preloader.cleanup_played()
                self.preloader.kick()
                self._clear_idle_cache()
        if stopped and path == MIX_STREAM:
            self._next_start.pop(MIX_STREAM, None)
        return stopped

    async def restart_stream(self, name: str) -> bool:
        """Aktuellen Stream neu starten (Mix oder Seitenkanal)."""
        async with self._lock:
            worker = self.workers.get(name)
            if worker is not None:
                await self._stop_locked(worker)
            if name == MIX_STREAM:
                if not self.store.settings.get("mix_enabled", True):
                    return False
                mix_on_demand = bool(self.store.settings.get("mix_on_demand", True))
                if mix_on_demand and worker is None:
                    # Im On-Demand-Modus startet der Mix nur bei einem Zugriff.
                    return False
                self._next_start.pop(MIX_STREAM, None)
                self._start_locked(MIX_STREAM, "mix", None, on_demand=mix_on_demand)
                if mix_on_demand:
                    self.preloader.kick()
                return True
            site = self.store.get_site_by_path(name)
            if site and site.get("enabled", True):
                self._next_start.pop(name, None)
                self._start_locked(name, "site", site["id"], on_demand=True)
                return True
            return False

    async def skip_to_next_site(self) -> dict[str, Any]:
        """Mix-Kanal auf die nächste aktivierte Seite umschalten – ohne den Publisher/Stream zu trennen."""
        async with self._lock:
            sites = self.store.enabled_sites()
            if len(sites) <= 1:
                return {"ok": False, "detail": "Mindestens zwei aktivierte Seiten nötig."}
            order = [s["id"] for s in sites]
            worker = self.workers.get(MIX_STREAM)
            current_id = None
            if worker is not None:
                current_id = worker.mix_site_id or (worker.state.get("cycle") or {}).get("current_site_id")
            if current_id not in order:
                current_id = order[0]
            next_id = self.next_rotation_site(order, current_id)
            next_site = self.store.get_site(next_id) or {}
            mix_on_demand = bool(self.store.settings.get("mix_on_demand", True))
            if mix_on_demand and (worker is None or not worker.is_running()):
                return {"ok": False, "detail": "Mix-Kanal läuft gerade nicht (On-Demand)."}
            if worker is not None and worker.is_running():
                # Sanft umschalten: RTSP-Publisher bleibt verbunden, Zuschauer (z. B. VLC) müssen
                # nicht neu verbinden.
                worker.request_next_site(next_id)
                return {
                    "ok": True, "next_site_id": next_id,
                    "next_site_name": next_site.get("name", next_id), "seamless": True,
                }
            # Mix läuft gerade nicht (z. B. Neustart): neu starten.
            await self._stop_locked(worker)
            self._next_start.pop(MIX_STREAM, None)
            if self.store.settings.get("mix_enabled", True):
                self._start_locked(MIX_STREAM, "mix", None, on_demand=mix_on_demand, start_site_id=next_id)
            return {"ok": True, "next_site_id": next_id, "next_site_name": next_site.get("name", next_id)}

    async def skip_to_next_video(self) -> dict[str, Any]:
        """Im Mix-Kanal das aktuelle Video überspringen (Stream bleibt verbunden).

        Ist das nächste Video noch nicht fertig, wird es weiter unten wieder eingereiht
        und stattdessen das nächste bereits fertig bearbeitete Video aus der Playlist
        genommen.
        """
        async with self._lock:
            worker = self.workers.get(MIX_STREAM)
            if worker is None or not worker.is_running():
                return {"ok": False, "detail": "Mix-Kanal läuft gerade nicht."}
            queued_real = [
                seg for seg in worker._queued_segments()
                if not seg.info.get("system") and not seg.info.get("repeat_copy")
            ]
            if queued_real:
                worker.request_next_video()
                return {"ok": True, "seamless": True}
            preload = self.preloader
            prep_uid = worker._preparing_uid
            prep_entry = preload.entries.get(prep_uid) if prep_uid else None
            entries = preload.upcoming_entries()
            seq: list[tuple[str, str, Any]] = []
            if prep_uid:
                seq.append(("preparing", prep_uid, prep_entry))
            for ent in entries:
                seq.append(("preload", ent.item.uid, ent))
            ready_idx: int | None = None
            for i, (kind, _uid, obj) in enumerate(seq):
                if kind == "preparing":
                    if obj is not None and obj.state == "ready":
                        ready_idx = i
                        break
                elif obj is not None and obj.state == "ready":
                    ready_idx = i
                    break
            if ready_idx is None or ready_idx == 0:
                # Kein fertiges Video weiter unten oder das nächste ist bereits fertig:
                # normale Weiterschaltung (ggf. warten, bis das nächste bereit ist).
                worker.request_next_video()
                return {"ok": True, "seamless": True}
            skipped = [uid for _k, uid, _o in seq[:ready_idx]]
            target_uid = seq[ready_idx][1]
            res = self._play_upcoming_locked(target_uid)
            if not res.get("ok"):
                return res
            res["skipped"] = skipped
            res["skipped_count"] = len(skipped)
            return res

    async def lock_mix_site(self, site_id: str | None) -> dict[str, Any]:
        """Mix-Kanal ab jetzt nur von dieser Seite streamen (None = Lock aufheben)."""
        async with self._lock:
            if site_id:
                site = self.store.get_site(site_id)
                if not site or not site.get("enabled", True):
                    return {"ok": False, "detail": "Seite nicht gefunden oder deaktiviert."}
                self._persist_mix_lock(site_id)
                worker = self.workers.get(MIX_STREAM)
                if worker is not None and worker.is_running():
                    cur = worker.state.get("current") or {}
                    cur_site = str(cur.get("site_id") or "") if cur and not cur.get("system") else ""
                    if not cur_site:
                        cur_site = str(worker.mix_site_id or "")
                    if cur_site != site_id and not getattr(worker, "_paused", False):
                        # Gewählte Seite ist eine andere: sanft dorthin wechseln und dort bleiben.
                        worker.apply_site_lock(site_id)
                        worker.request_next_site(site_id)
                    else:
                        worker.apply_site_lock(site_id)
                self.preloader.kick()
                log.info("[mix] Stream ab jetzt nur von Seite %s", site.get("name", site_id))
                return {
                    "ok": True, "locked_site_id": site_id,
                    "locked_site_name": site.get("name", site_id),
                }
            self._persist_mix_lock(None)
            worker = self.workers.get(MIX_STREAM)
            if worker is not None and worker.is_running():
                worker.apply_site_lock(None)
            self.preloader.kick()
            log.info("[mix] Seiten-Lock aufgehoben – Rotation wieder aktiv")
            return {"ok": True, "locked_site_id": None, "locked_site_name": ""}

    async def start_mix(self) -> dict[str, Any]:
        """Play: Mix starten bzw. aus der Pause fortsetzen."""
        if not self.store.settings.get("mix_enabled", True):
            return {"ok": False, "detail": "Mix-Kanal ist deaktiviert."}
        worker = self.workers.get(MIX_STREAM)
        if worker is not None and worker.is_running():
            if getattr(worker, "_paused", False):
                ok, detail = worker.request_resume()
                if not ok:
                    return {"ok": False, "detail": detail}
                return {"ok": True, "resumed": True}
            return {"ok": True, "already_playing": True}
        self._mix_user_stopped = False
        try:
            await self.ensure_on_demand(MIX_STREAM)
        except (KeyError, WorkerError) as exc:
            return {"ok": False, "detail": str(exc)}
        self.kick()
        return {"ok": True}

    async def pause_mix(self) -> dict[str, Any]:
        async with self._lock:
            worker = self.workers.get(MIX_STREAM)
            if worker is None or not worker.is_running():
                return {"ok": False, "detail": "Mix-Kanal läuft gerade nicht."}
            ok, detail = worker.request_pause()
            if not ok:
                return {"ok": False, "detail": detail}
            return {"ok": True, "paused": True}

    async def stop_mix(self) -> dict[str, Any]:
        """Stop: Mix-Kanal anhalten (bleibt bis Play/neuen Zugriff gestoppt)."""
        async with self._lock:
            self._mix_user_stopped = True
            worker = self.workers.get(MIX_STREAM)
            if worker is not None:
                await self._stop_locked(worker)
            if self.store.settings.get("mix_on_demand", True):
                await self._reset_ondemand_path(MIX_STREAM)
            self._next_start.pop(MIX_STREAM, None)
            self.preloader.cleanup_played()
            self._clear_idle_cache()
            self.preloader.kick()
        return {"ok": True, "stopped": True}

    async def seek_current(self, position: float) -> dict[str, Any]:
        async with self._lock:
            worker = self.workers.get(MIX_STREAM)
            if worker is None or not worker.is_running():
                return {"ok": False, "detail": "Mix-Kanal läuft gerade nicht."}
            ok, detail, target = worker.request_seek(position)
            if not ok:
                return {"ok": False, "detail": detail}
            return {"ok": True, "position": target}

    async def play_upcoming(self, uid: str) -> dict[str, Any]:
        """Ein fertig bearbeitetes Video aus der Playlist als Nächstes abspielen."""
        async with self._lock:
            return self._play_upcoming_locked(str(uid or ""))

    def _play_upcoming_locked(self, uid: str) -> dict[str, Any]:
        """Playlist-Ziel setzen: davor liegende Einträge werden übersprungen bzw.
        noch nicht fertige Einträge weiter unten wieder eingereiht."""
        if True:
            worker = self.workers.get(MIX_STREAM)
            if worker is None or not worker.is_running():
                return {"ok": False, "detail": "Mix-Kanal läuft gerade nicht."}
            if not uid:
                return {"ok": False, "detail": "Kein Video ausgewählt."}
            preload = self.preloader
            pending_segs = [
                seg for seg in worker._queued_segments()
                if not seg.info.get("system") and not seg.info.get("repeat_copy")
            ]
            prep_uid = worker._preparing_uid
            prep_entry = preload.entries.get(prep_uid) if prep_uid else None
            entries = preload.upcoming_entries()
            seq: list[tuple[str, str, Any, str]] = []
            for seg in pending_segs:
                seq.append(("queued", seg.uid, seg, str(seg.info.get("site_id") or "")))
            if prep_uid:
                sid = prep_entry.site_id if prep_entry is not None else str(
                    (worker.state.get("prefetch") or {}).get("site_id") or ""
                )
                seq.append(("preparing", prep_uid, prep_entry, sid))
            for ent in entries:
                seq.append(("preload", ent.item.uid, ent, ent.site_id))
            idx = next((i for i, item in enumerate(seq) if item[1] == uid), None)
            if idx is None:
                return {"ok": False, "detail": "Video ist nicht mehr in der Playlist."}
            kind, _, target, _ = seq[idx]
            if kind == "queued":
                seg = target
                if seg is None or not worker.request_play_queued(uid):
                    return {"ok": False, "detail": "Wechsel gerade nicht möglich."}
                return {
                    "ok": True, "uid": uid, "title": seg.info.get("title", ""),
                    "site_name": seg.info.get("site_name", ""), "immediate": True,
                }
            if target is None or target.state != "ready":
                return {"ok": False, "detail": "Video ist noch nicht fertig bearbeitet."}
            target_site = target.site_id
            site_obj = self.store.get_site(target_site)
            if site_obj is None or not site_obj.get("enabled", True):
                return {"ok": False, "detail": "Seite nicht verfügbar."}
            limit = self.store.videos_before_site_switch()
            # Einträge vor dem Ziel: noch nicht fertige Videos weiter unten einreihen,
            # fertige Einträge (manuelle Auswahl eines späteren Videos) überspringen.
            deferred_same = 0
            for kind2, u2, obj2, sid2 in seq[:idx]:
                if kind2 == "preparing":
                    # Das alte Vorbereitungsvideo wird beim Sprung weiter unten eingereiht.
                    if sid2 == target_site and u2 != uid:
                        deferred_same += 1
                    continue
                if kind2 == "preload" and obj2 is not None:
                    if obj2.state != "ready":
                        if sid2 == target_site:
                            deferred_same += 1
                        preload.defer_uid(u2)
                    else:
                        preload.discard_uid(u2)
            # Rotationsposition für das Ziel und die Folge-Einträge bestimmen.
            k_same = 0
            seen_other = False
            for _kind2, _u2, _obj2, sid2 in seq[idx:]:
                if sid2 == target_site:
                    k_same += 1
                else:
                    seen_other = True
                    break
            remaining_same = k_same + deferred_same
            count_before = max(0, limit - remaining_same) if seen_other else 0
            count_before = min(count_before, limit - 1)
            if kind == "preparing":
                # Ziel wird bereits vorbereitet: Rotationszustand beibehalten;
                # wartende Segmente davor wurden beim Sprung verworfen.
                worker._jump_site_id = None
                worker._jump_site_count = None
            else:
                # Einträge derselben Seite vor dem Ziel aus der Warteschlange entfernen,
                # damit das Ziel als nächstes gepickt wird.
                q = preload.queues.get(target_site)
                if q is not None:
                    for ent in list(q):
                        if ent is target:
                            break
                        if not ent.in_use and not ent.claimed:
                            preload.defer_uid(ent.item.uid)
                worker._jump_site_id = target_site
                worker._jump_site_count = count_before
                worker.mix_site_id = target_site
                worker.mix_videos_on_site = count_before
            if not worker.request_play_preloaded(uid):
                return {"ok": False, "detail": "Wechsel gerade nicht möglich."}
            self.kick()
            site_name = str(site_obj.get("name") or target.item.site_name)
            log.info("[mix] Playlist-Auswahl: %s – %s", site_name, target.item.title[:70])
            return {
                "ok": True, "uid": uid, "title": target.item.title,
                "site_name": site_name, "immediate": False,
            }

    async def skip_upcoming(self, uid: str) -> dict[str, Any]:
        """Video aus der Playlist entfernen und als gespielt merken (kommt so schnell nicht wieder)."""
        async with self._lock:
            uid = str(uid or "")
            preload = self.preloader
            entry = preload.entries.get(uid)
            worker = self.workers.get(MIX_STREAM)
            title = ""
            site_name = ""

            if entry is not None:
                title = entry.item.title
                site_name = entry.item.site_name
                # Nur noch nicht vom Worker beanspruchte Einträge lassen sich aus dem Vorrat werfen.
                if not entry.claimed and not entry.in_use:
                    preload.discard_uid(uid)
            elif worker is not None and worker.kind == "mix" and worker.is_running():
                info = worker.skip_queued_real(uid)
                if info is None:
                    return {"ok": False, "detail": "Video nicht mehr in der Playlist."}
                title = str(info.get("title") or "")
                site_name = str(info.get("site_name") or "")
            else:
                return {"ok": False, "detail": "Video nicht mehr in der Playlist."}

            self.scheduler.mark_played_uid(uid)
            self.kick()
            log.info("[mix] Playlist übersprungen: %s", title[:70])
            return {"ok": True, "uid": uid, "title": title, "site_name": site_name}

    async def switch_to_site(self, site_id: str) -> dict[str, Any]:
        """Mix-Kanal sanft auf eine bestimmte aktivierte Seite umschalten (Stream bleibt verbunden)."""
        async with self._lock:
            site = self.store.get_site(site_id)
            if not site or not site.get("enabled", True):
                return {"ok": False, "detail": "Seite nicht gefunden oder deaktiviert."}
            worker = self.workers.get(MIX_STREAM)
            if worker is None or not worker.is_running():
                return {"ok": False, "detail": "Mix-Kanal läuft gerade nicht."}
            current_id = worker.mix_site_id or (worker.state.get("cycle") or {}).get("current_site_id")
            if current_id == site_id:
                return {"ok": True, "unchanged": True, "site_id": site_id, "site_name": site.get("name", site_id)}
            worker.request_next_site(site_id)
            return {
                "ok": True, "seamless": True, "site_id": site_id,
                "site_name": site.get("name", site_id),
            }

    async def set_mix_repeat(self, enabled: bool) -> dict[str, Any]:
        """Aktuelles Mix-Video wiederholen (Loop) ein-/ausschalten."""
        async with self._lock:
            worker = self.workers.get(MIX_STREAM)
            if worker is None or not worker.is_running():
                return {"ok": False, "detail": "Mix-Kanal läuft gerade nicht."}
            if enabled and not worker.can_repeat():
                return {"ok": False, "detail": "Kein laufendes Video zum Wiederholen."}
            worker.set_repeat(bool(enabled))
            return {"ok": True, "enabled": bool(worker.repeat_enabled)}

    async def skip_site_video(self, path: str) -> bool:
        """Aktuelles Video eines Seitenkanals überspringen (Neustart dieses Streams)."""
        if not path.startswith(SITE_PATH_PREFIX):
            return False
        site = self.store.get_site_by_path(path)
        if not site or not site.get("enabled", True):
            return False
        async with self._lock:
            worker = self.workers.get(path)
            if worker is None or not worker.is_running():
                return False
            await self._stop_locked(worker)
            self._next_start.pop(path, None)
            self._start_locked(path, "site", site["id"], on_demand=True)
            return True

    def worker_running(self, name: str) -> bool:
        worker = self.workers.get(name)
        return bool(worker and worker.is_running())

    async def refresh_playlists(self) -> None:
        self._last_list_refresh = time.monotonic()
        await self.scheduler.reset_all()
        self.preloader.reset_all()
        self.kick()

    def force_list_refresh(self) -> None:
        """Beim nächsten Durchlauf der Refresh-Schleife sofort alle Listen neu laden."""
        self._last_list_refresh = 0.0

    async def _list_refresh_loop(self) -> None:
        while True:
            await asyncio.sleep(2.0)
            try:
                minutes = int(self.store.settings.get("refresh_interval_minutes", 10) or 10)
            except Exception:
                minutes = 10
            if minutes <= 0:
                minutes = 10
            interval = minutes * 60.0
            if time.monotonic() - self._last_list_refresh < interval:
                continue
            self._last_list_refresh = time.monotonic()
            try:
                n = await self.scheduler.refresh_all_lists()
                log.info("Automatischer Listen-Refresh: %d Seite(n) neu geladen", n)
                self.preloader.kick()
                self.kick()
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("Automatischer Listen-Refresh fehlgeschlagen")

    # ------------------------------------------------------------------ Slate
    async def ensure_slate(self) -> tuple[Path, float, float]:
        """Erzeugt (einmalig) das Startbild und liefert (Pfad, Start-PTS, Dauer)."""
        async with self._slate_lock:
            if self._slate is not None and self._slate[0].exists():
                return self._slate
            base_dir = CACHE_DIR / "slate"
            base_dir.mkdir(parents=True, exist_ok=True)
            path = base_dir / "slate.ts"
            # Bereits vorhandenes Startbild (z. B. aus dem letzten Lauf) verwenden.
            if path.is_file() and path.stat().st_size > 1024:
                try:
                    proc = await asyncio.create_subprocess_exec(
                        FFPROBE, "-v", "error", "-print_format", "json", "-show_format", str(path),
                        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
                    )
                    out, _ = await proc.communicate()
                    if proc.returncode == 0:
                        fmt = (json.loads(out.decode("utf-8", "replace")) or {}).get("format") or {}
                        start = float(fmt.get("start_time") or 0.0)
                        dur = float(fmt.get("duration") or SLATE_DURATION)
                        self._slate = (path, start, dur)
                        log.info("Startbild aus Cache geladen: Start-PTS %.2fs, Dauer %.2fs", start, dur)
                        return self._slate
                except Exception:
                    pass
            bold = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
            regular = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
            vf: str | None = None
            if os.path.exists(bold) and os.path.exists(regular):
                vf = (
                    f"drawtext=fontfile={bold}:text='tube2rtsp':fontcolor=white:fontsize=72:"
                    f"x=(w-text_w)/2:y=(h-text_h)/2-36,"
                    f"drawtext=fontfile={regular}:text='Stream startet...':fontcolor=0x9aa4b2:fontsize=30:"
                    f"x=(w-text_w)/2:y=(h-text_h)/2+52"
                )
            last_err = ""
            variants = [vf, None] if vf else [None]
            for use_vf in variants:
                cmd = [
                    FFMPEG, "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
                    "-f", "lavfi", "-i", f"color=c=0x0e1117:s=1280x720:r=25:d={SLATE_DURATION}",
                    "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo",
                    "-t", str(SLATE_DURATION),
                ]
                if use_vf:
                    cmd += ["-vf", use_vf]
                cmd += [
                    "-c:v", "libx264", "-preset", "ultrafast", "-tune", "stillimage",
                    "-pix_fmt", "yuv420p", "-g", "25", "-c:a", "aac", "-b:a", "96k",
                    "-ar", "48000", "-ac", "2", "-muxdelay", "0", "-muxpreload", "0",
                    "-f", "mpegts", str(path),
                ]
                proc = await asyncio.create_subprocess_exec(
                    *cmd, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE,
                )
                _, err = await proc.communicate()
                if proc.returncode == 0 and path.exists() and path.stat().st_size > 1024:
                    break
                last_err = err.decode("utf-8", "replace").strip()[-300:]
            else:
                raise RuntimeError(f"Startbild konnte nicht erzeugt werden: {last_err}")
            proc = await asyncio.create_subprocess_exec(
                FFPROBE, "-v", "error", "-print_format", "json", "-show_format", str(path),
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
            )
            out, err = await proc.communicate()
            if proc.returncode != 0:
                raise RuntimeError("ffprobe Startbild: " + err.decode("utf-8", "replace")[-200:])
            fmt = (json.loads(out.decode("utf-8", "replace")) or {}).get("format") or {}
            start = float(fmt.get("start_time") or 0.0)
            dur = float(fmt.get("duration") or SLATE_DURATION)
            self._slate = (path, start, dur)
            log.info("Startbild erzeugt: Start-PTS %.2fs, Dauer %.2fs", start, dur)
            return self._slate

    def slate_timing(self) -> tuple[float, float]:
        """(Start-PTS, Dauer) des Basis-Startbilds – nur nach ensure_slate() gültig."""
        if self._slate is None:
            return 0.0, SLATE_DURATION
        return self._slate[1], self._slate[2]

    async def make_slate_segment(self, cache_dir: Path, offset: float, gap: float = 0.0) -> Segment:
        base, _, _ = await self.ensure_slate()
        seg_dir = cache_dir / "seg"
        seg_dir.mkdir(parents=True, exist_ok=True)
        out = seg_dir / f"slate-{int(time.time() * 1000)}.ts"
        cmd = [
            FFMPEG, "-hide_banner", "-loglevel", "error", "-nostdin", "-y", "-i", str(base),
            "-c", "copy", "-output_ts_offset", f"{offset:.3f}", "-muxdelay", "0", "-muxpreload", "0",
            "-f", "mpegts", str(out),
        ]
        proc = await asyncio.create_subprocess_exec(*cmd, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE)
        _, err = await proc.communicate()
        if proc.returncode != 0:
            raise RuntimeError("Slate-Remux fehlgeschlagen: " + err.decode("utf-8", "replace")[-200:])
        proc = await asyncio.create_subprocess_exec(
            FFPROBE, "-v", "error", "-print_format", "json", "-show_format", str(out),
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        )
        probe_out, _ = await proc.communicate()
        fmt = (json.loads(probe_out.decode("utf-8", "replace")) or {}).get("format") or {}
        start = float(fmt.get("start_time") or offset)
        dur = float(fmt.get("duration") or SLATE_DURATION)
        info = {
            **SLATE_TITLES, "site_id": "", "site_name": "System", "url": "", "duration": round(dur, 2),
            "width": 1280, "height": 720, "vcodec": "h264", "acodec": "aac", "reencoded": False,
            "label": "Startbild", "size": out.stat().st_size if out.exists() else 0, "system": True,
        }
        return Segment(uid="", info=info, ts_path=str(out), duration=dur, next_offset=max(start + dur, offset + 0.5) + gap)

    # ------------------------------------------------------------------ Status
    def worker_status(self, name: str) -> dict[str, Any] | None:
        worker = self.workers.get(name)
        if worker is None:
            return None
        if worker.task is not None and worker.task.done():
            # fertig, aber noch nicht vom Supervisor entfernt
            st = worker.status()
            st["status"] = "stopped"
            return st
        return worker.status()
