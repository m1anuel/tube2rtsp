"""FastAPI-Backend + WebUI für tube2rtsp."""
from __future__ import annotations

import contextlib
import logging
import os
import re
import shutil
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx
import uvicorn
from fastapi import Body, FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles

from . import adapters
from .adapters import ADAPTER_INFO, ADAPTER_ORDER, HTML_TEMPLATES, AdapterError
from .config import (
    CACHE_DIR,
    CONFIG_DIR,
    DEFAULT_SETTINGS,
    QUALITY_CHOICES,
    SITE_PATH_PREFIX,
    SLUG_RE,
    ConfigStore,
    site_path,
)
from .playout import (
    MIX_STREAM,
    MediaMTX,
    WorkerError,
    WorkerManager,
    cleanup_startup_cache,
    thumb_exists,
    thumb_path,
)
from .mqtt_bridge import MqttBridge
from .scheduler import PlaylistManager
from .util import clamp_int, setup_logging, slugify

RING = setup_logging()
log = logging.getLogger("tube2rtsp.main")

# HLS läuft über den WebUI-Proxy; MediaMTX sieht dort nur 127.0.0.1 (httpx).
# Deshalb merken wir uns die echten HLS-Clients (IP/User-Agent) kurzzeitig pro Pfad.
_HLS_CLIENTS: dict[str, dict[tuple[str, str], dict[str, Any]]] = {}
_HLS_CLIENT_TTL = 15.0


def _track_hls_client(stream_path: str, request: Request) -> None:
    if not stream_path:
        return
    ip = request.client.host if request.client else ""
    if not ip:
        return
    ua = (request.headers.get("user-agent") or "").strip()
    now = time.monotonic()
    bucket = _HLS_CLIENTS.setdefault(stream_path, {})
    for key, val in list(bucket.items()):
        if now - float(val.get("last") or 0.0) > _HLS_CLIENT_TTL:
            bucket.pop(key, None)
            log.info(
                "[hls] Client getrennt (keine Anfragen seit %.0f s): %s – IP %s, User-Agent: %s",
                _HLS_CLIENT_TTL, stream_path, val.get("ip") or "?",
                (val.get("user_agent") or "-")[:160],
            )
    key = (ip, ua)
    if key not in bucket:
        log.info(
            "[hls] Client verbunden: %s – IP %s, User-Agent: %s",
            stream_path, ip, (ua or "-")[:160],
        )
    bucket[key] = {"ip": ip, "user_agent": ua, "protocol": "HLS", "last": now}


def _hls_clients(stream_path: str) -> list[dict[str, Any]]:
    bucket = _HLS_CLIENTS.get(stream_path)
    if not bucket:
        return []
    now = time.monotonic()
    out: list[dict[str, Any]] = []
    for key, val in list(bucket.items()):
        if now - float(val.get("last") or 0.0) > _HLS_CLIENT_TTL:
            bucket.pop(key, None)
            log.info(
                "[hls] Client getrennt (keine Anfragen seit %.0f s): %s – IP %s, User-Agent: %s",
                _HLS_CLIENT_TTL, stream_path, val.get("ip") or "?",
                (val.get("user_agent") or "-")[:160],
            )
            continue
        out.append({"ip": val["ip"], "user_agent": val["user_agent"], "protocol": "HLS"})
    if not bucket:
        _HLS_CLIENTS.pop(stream_path, None)
    return out

STATIC_DIR = Path(__file__).parent / "static"
APP_VERSION = "1.45.55"
WEBUI_PORT = int(os.environ.get("WEBUI_PORT", "8080"))
RTSP_PORT_ENV = int(os.environ.get("RTSP_PORT", "8554"))
HLS_UPSTREAM = os.environ.get("MEDIAMTX_HLS_URL", "http://127.0.0.1:8888").rstrip("/")
# HLS-Startabstand: "auto" richtet sich nach der tatsächlichen Segmentlänge
# (Quell-GOPs können Segmente auf ~10 s strecken) und plant ein Segment Puffer
# plus 2 s Reserve ein – sonst hungert der Player am Segmentende (Ruckeln).
# Eine feste Zahl (z. B. "-6") kann per Env erzwungen werden.
HLS_START_OFFSET = os.environ.get("HLS_START_OFFSET", "auto").strip()


# ============================================================================ Validierung
def _check_http_url(url: str, field: str, allow_empty: bool = False) -> str:
    url = (url or "").strip().rstrip("/")
    if not url:
        if allow_empty:
            return ""
        raise HTTPException(status_code=400, detail=f"{field}: URL fehlt")
    p = urlparse(url)
    if p.scheme not in ("http", "https") or not p.netloc:
        raise HTTPException(status_code=400, detail=f"{field}: ungültige URL (http:// oder https:// erwartet)")
    return url


def _check_template(template: str, base_url: str, field: str) -> str:
    template = (template or "").strip()
    if not template:
        return ""
    if "{base}" in template:
        if not base_url:
            raise HTTPException(status_code=400, detail=f"{field}: nutzt {{base}}, aber Basis-URL ist leer")
        return template
    if template.startswith(("http://", "https://")):
        return template
    if template.startswith("/") and base_url:
        return template
    raise HTTPException(
        status_code=400,
        detail=f"{field}: muss mit http(s)://, {{base}} oder / beginnen",
    )


def _norm_sorts(raw: Any, base_url: str, prefix: str) -> list[dict[str, str]]:
    if not isinstance(raw, list):
        raw = []
    sorts: list[dict[str, str]] = []
    seen: set[str] = set()
    for i, s in enumerate(raw):
        if not isinstance(s, dict):
            continue
        label = str(s.get("label") or "").strip()[:80] or f"Sortierung {i + 1}"
        key = str(s.get("key") or "").strip().lower()
        if not key:
            key = re.sub(r"[^a-z0-9]+", "-", label.lower()).strip("-") or f"sort-{i + 1}"
        key = re.sub(r"[^a-z0-9-]", "-", key)[:40].strip("-") or f"sort-{i + 1}"
        base_key = key
        n = 2
        while key in seen:
            key = f"{base_key}-{n}"
            n += 1
        seen.add(key)
        url = _check_template(str(s.get("url") or ""), base_url, f"{prefix} '{label}': Listen-URL")
        first_url = _check_template(str(s.get("first_url") or ""), base_url, f"{prefix} '{label}': Erste Seite")
        if not url and not first_url:
            raise HTTPException(status_code=400, detail=f"{prefix} '{label}': Listen-URL fehlt")
        sorts.append({"key": key, "label": label, "url": url, "first_url": first_url})
    if not sorts:
        raise HTTPException(status_code=400, detail="Mindestens eine Sortierung mit Listen-URL angeben.")
    return sorts


def _norm_config(adapter: str, raw_config: Any, base_url: str) -> dict[str, Any]:
    cfg = raw_config if isinstance(raw_config, dict) else {}
    if adapters.is_builtin_adapter(adapter):
        return {}
    if adapter == "html":
        sorts = _norm_sorts(cfg.get("sorts"), base_url, "Sortierung")
        item_selector = str(cfg.get("item_selector") or "").strip()
        if not item_selector:
            raise HTTPException(status_code=400, detail="CSS-Selektor für die Video-Elemente fehlt.")
        resolve_type = str(cfg.get("resolve_type") or "regex").strip().lower()
        if resolve_type not in ("regex", "ytdlp"):
            resolve_type = "regex"
        raw_patterns = cfg.get("patterns") if isinstance(cfg.get("patterns"), list) else []
        patterns: list[dict[str, str]] = []
        for i, p in enumerate(raw_patterns):
            if not isinstance(p, dict):
                continue
            regex = str(p.get("regex") or "").strip()
            if not regex:
                continue
            try:
                re.compile(regex, flags=re.I | re.S)
            except re.error as exc:
                raise HTTPException(status_code=400, detail=f"Regex-Muster {i + 1} ist ungültig: {exc}") from exc
            quality = str(p.get("quality") or "high").strip().lower()
            if quality not in ("high", "low"):
                quality = "high"
            patterns.append({
                "label": str(p.get("label") or "").strip()[:60] or f"Muster {i + 1}",
                "quality": quality,
                "regex": regex,
            })
        if resolve_type == "regex" and not patterns:
            raise HTTPException(
                status_code=400,
                detail="Mindestens ein Regex-Muster für die Video-URL angeben (oder Auflösung auf yt-dlp stellen).",
            )
        return {
            "sorts": sorts,
            "item_selector": item_selector,
            "link_selector": str(cfg.get("link_selector") or "a").strip(),
            "link_attr": str(cfg.get("link_attr") or "href").strip() or "href",
            "title_selector": str(cfg.get("title_selector") or "").strip(),
            "duration_selector": str(cfg.get("duration_selector") or "").strip(),
            "resolve_type": resolve_type,
            "patterns": patterns,
            "ytdlp_format": str(cfg.get("ytdlp_format") or "").strip(),
            "ytdlp_impersonate": bool(cfg.get("ytdlp_impersonate")),
        }
    if adapter == "ytdlp":
        sorts = _norm_sorts(cfg.get("sorts"), base_url, "Sortierung")
        impersonate = cfg.get("impersonate")
        if isinstance(impersonate, bool):
            impersonate = "chrome" if impersonate else ""
        impersonate = str(impersonate or "").strip().lower()
        if impersonate not in ("", "chrome"):
            impersonate = "chrome" if impersonate not in ("", "false", "0", "nein", "no") else ""
        return {
            "sorts": sorts,
            "format": str(cfg.get("format") or "").strip(),
            "impersonate": impersonate,
        }
    raise HTTPException(status_code=400, detail=f"Unbekannter Adapter-Typ: {adapter}")


def normalize_site_payload(draft: dict[str, Any], existing: dict[str, Any] | None = None) -> dict[str, Any]:
    if not isinstance(draft, dict):
        raise HTTPException(status_code=400, detail="Ungültige Anfrage")
    name = str(draft.get("name") or "").strip()[:80]
    if not name:
        raise HTTPException(status_code=400, detail="Name fehlt.")
    adapter = str(draft.get("adapter") or "").strip()
    if adapter not in adapters.available_adapters():
        raise HTTPException(status_code=400, detail="Unbekannter Adapter-Typ.")
    base_url = str(draft.get("base_url") or "").strip().rstrip("/")
    is_builtin = adapters.is_builtin_adapter(adapter)
    if is_builtin and not base_url:
        base_url = ADAPTER_INFO.get(adapter, {}).get("base_url", "")
    base_url = _check_http_url(base_url, "Basis-URL", allow_empty=(not is_builtin))
    config = _norm_config(adapter, draft.get("config"), base_url)
    slug_in = str(draft.get("slug") or "").strip().lower()
    if slug_in and not SLUG_RE.match(slug_in):
        raise HTTPException(
            status_code=400,
            detail="Slug: nur Kleinbuchstaben, Ziffern und Bindestriche (max. 31 Zeichen, beginnend mit Buchstabe/Ziffer).",
        )
    slug = slug_in or slugify(name)
    count = clamp_int(draft.get("count_before_switch", 3), 1, 999, 3)
    enabled = bool(draft.get("enabled", True))
    temp = {
        "id": (existing or {}).get("id") or "draft",
        "name": name,
        "slug": slug,
        "adapter": adapter,
        "base_url": base_url,
        "sort": str(draft.get("sort") or "").strip(),
        "count_before_switch": count,
        "enabled": enabled,
        "config": config,
    }
    sorts = adapters.adapter_sorts(temp)
    keys = [s["key"] for s in sorts]
    sort = temp["sort"]
    if not sort:
        sort = keys[0] if keys else ""
    if keys and sort not in keys:
        # z. B. nach Sortierungs-Wechsel: auf erste gültige Sortierung zurückfallen
        sort = keys[0]
    if not keys:
        raise HTTPException(status_code=400, detail="Keine Sortierung verfügbar – bitte Listen-URLs prüfen.")
    temp["sort"] = sort
    return {
        "name": name,
        "slug": slug,
        "adapter": adapter,
        "enabled": enabled,
        "base_url": base_url,
        "sort": sort,
        "count_before_switch": count,
        "config": config,
    }


def _public_settings(store: ConfigStore) -> dict[str, Any]:
    out = dict(store.settings)
    out["rtsp_port"] = RTSP_PORT_ENV
    return out


def _site_public_basic(site: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": site["id"],
        "name": site["name"],
        "slug": site["slug"],
        "adapter": site["adapter"],
        "enabled": site["enabled"],
        "base_url": site["base_url"],
        "sort": site["sort"],
        "count_before_switch": site["count_before_switch"],
        "order": site["order"],
        "config": site["config"],
        "path": site_path(site),
        "sorts": adapters.adapter_sorts(site),
    }


def _require_local(request: Request) -> None:
    host = request.client.host if request.client else ""
    if host not in ("127.0.0.1", "::1", "localhost"):
        raise HTTPException(status_code=403, detail="Nur lokal im Container erlaubt")


# ============================================================================ Status
async def build_status() -> dict[str, Any]:
    store: ConfigStore = app.state.store
    scheduler: PlaylistManager = app.state.scheduler
    manager: WorkerManager = app.state.manager
    mtx: MediaMTX = app.state.mtx
    snap = await mtx.paths_snapshot()
    sorted_sites = store.sorted_sites()
    any_readers = int((snap.get(MIX_STREAM) or {}).get("readers", 0) or 0) > 0 or any(
        int((snap.get(site_path(site)) or {}).get("readers", 0) or 0) > 0 for site in sorted_sites
    )
    rtsp_readers = await mtx.session_readers() if any_readers else {}

    def _reader_clients(path: str, readers: int) -> list[dict[str, Any]]:
        if readers <= 0:
            return []
        return list(rtsp_readers.get(path, [])) + _hls_clients(path)

    mix_on_demand = bool(store.settings.get("mix_on_demand", True))
    mix_status = manager.worker_status(MIX_STREAM)
    if mix_status is not None and mix_on_demand and not mix_status.get("running", True):
        # Beendeter On-Demand-Mix gilt sofort als bereit (idle), nicht als gestoppt/Fehler.
        mix_status = None
    if mix_status is None:
        if not store.settings.get("mix_enabled", True):
            mix_state = "disabled"
        elif mix_on_demand:
            mix_state = "idle"
        else:
            mix_state = "stopped"
        mix_status = {
            "name": MIX_STREAM, "kind": "mix", "status": mix_state,
            "current": None, "pending": [], "prefetch": None, "cycle": None, "detail": "", "last_error": "",
            "played_count": 0, "failed_count": 0, "repeat": False, "running": False,
            "switch_pending": False, "switch_mode": None, "switch_target": None,
            "manual_stopped": bool(getattr(manager, "_mix_user_stopped", False)),
        }
    mix_info = snap.get(MIX_STREAM, {})
    mix_status["readers"] = int(mix_info.get("readers", 0))
    mix_status["live"] = bool(mix_info.get("live", False))
    mix_status["reader_clients"] = _reader_clients(MIX_STREAM, mix_status["readers"])
    # „Danach“: bereits fertige/ferige Warteschlangen-Segmente + vorgeladene Videos aus dem
    # allgemeinen Vorrat in Rotationsreihenfolge, begrenzt auf die eingestellte Vorladezahl.
    upcoming: list[dict[str, Any]] = []
    for p in mix_status.get("pending", []) or []:
        upcoming.append({
            "uid": p.get("uid", ""),
            "title": p.get("title", ""), "site_id": p.get("site_id", ""),
            "site_name": p.get("site_name", ""), "duration": p.get("duration", ""),
            "state": "queued", "phase": "ready", "pct": None, "detail": "",
            "has_thumb": thumb_exists(str(p.get("uid") or "")),
        })
    # Das gerade vom Mix-Arbeiter übernommene/vorbereitete nächste Video gehört an den
    # Anfang der Liste, auch wenn es den Vorrats-Eintrag bereits verlassen hat.
    mix_worker = manager.workers.get(MIX_STREAM)
    prep_uid = getattr(mix_worker, "_preparing_uid", None) if mix_worker is not None else None
    prep_entry = manager.preloader.entries.get(prep_uid) if prep_uid else None
    if prep_entry is not None and prep_entry.state in ("preparing", "ready"):
        upcoming.append({
            "uid": prep_entry.item.uid,
            "title": prep_entry.item.title, "site_id": prep_entry.site_id,
            "site_name": prep_entry.item.site_name, "duration": prep_entry.item.duration,
            "state": prep_entry.state, "phase": manager.preloader._entry_phase(prep_entry),
            "pct": prep_entry.pct, "detail": prep_entry.detail,
            "has_thumb": thumb_exists(prep_entry.item.uid),
        })
    else:
        pf = mix_status.get("prefetch")
        if isinstance(pf, dict) and pf.get("title"):
            upcoming.append({
                "uid": prep_uid or "",
                "title": pf.get("title", ""), "site_id": "",
                "site_name": pf.get("site_name", ""), "duration": "",
                "state": "preparing", "phase": pf.get("phase") or "processing",
                "pct": pf.get("pct"), "detail": pf.get("detail", ""),
                "has_thumb": thumb_exists(prep_uid or ""),
            })
    upcoming.extend(manager.preloader.upcoming_status())
    try:
        preload_total = int(store.settings.get("preload_count", 2) or 0)
    except Exception:
        preload_total = 2
    if preload_total > 0:
        upcoming = upcoming[:preload_total]
    mix_status["upcoming"] = upcoming
    locked_sid = manager.mix_locked_site_id()
    mix_status["locked_site_id"] = locked_sid
    mix_status["locked_site_name"] = (
        (store.get_site(locked_sid) or {}).get("name", "") if locked_sid else ""
    )
    cur_mix = mix_status.get("current")
    if isinstance(cur_mix, dict):
        cur_mix["has_thumb"] = thumb_exists(str(cur_mix.get("uid") or ""))
    sites_out: list[dict[str, Any]] = []
    for site in sorted_sites:
        path = site_path(site)
        ws = manager.worker_status(path)
        if ws is None:
            ws = {
                "name": path, "kind": "site", "site_id": site["id"], "on_demand": True,
                "status": "idle" if site.get("enabled", True) else "disabled",
                "current": None, "pending": [], "prefetch": None, "cycle": None,
                "detail": "", "last_error": "", "played_count": 0, "failed_count": 0,
            }
        pinfo = snap.get(path, {})
        ws["readers"] = int(pinfo.get("readers", 0))
        ws["live"] = bool(pinfo.get("live", False))
        ws["reader_clients"] = _reader_clients(path, ws["readers"])
        item = _site_public_basic(site)
        item["runtime"] = scheduler.site_status(site)
        item["preload"] = manager.preloader.site_status(site["id"])
        item["stream"] = ws
        sites_out.append(item)
    return {
        "time": time.time(),
        "version": APP_VERSION,
        "mediamtx": {"running": mtx.is_alive()},
        "settings": _public_settings(store),
        "rtsp": {"port": RTSP_PORT_ENV, "mix_path": MIX_STREAM},
        "mix": mix_status,
        "sites": sites_out,
    }


# ============================================================================ App
@asynccontextmanager
async def lifespan(app: FastAPI):
    log.info("tube2rtsp %s startet (config=%s, rtsp=%s) …", APP_VERSION, CONFIG_DIR, RTSP_PORT_ENV)
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    cleanup_startup_cache()
    store = ConfigStore()
    store.settings["rtsp_port"] = RTSP_PORT_ENV
    scheduler = PlaylistManager(store)
    scheduler.ensure_loaded()
    mtx = MediaMTX(CONFIG_DIR / "mediamtx.yml")
    await mtx.start()
    manager = WorkerManager(store, scheduler, mtx)
    app.state.store = store
    app.state.scheduler = scheduler
    app.state.mtx = mtx
    app.state.manager = manager
    await manager.startup()
    mqtt_bridge = MqttBridge(build_status, manager.skip_to_next_video, APP_VERSION)
    app.state.mqtt = mqtt_bridge
    with contextlib.suppress(Exception):
        await mqtt_bridge.start()
    try:
        yield
    finally:
        log.info("tube2rtsp wird beendet …")
        with contextlib.suppress(Exception):
            await app.state.mqtt.stop()
        with contextlib.suppress(Exception):
            await manager.shutdown()
        with contextlib.suppress(Exception):
            await mtx.stop()
        log.info("tube2rtsp beendet.")


app = FastAPI(title="tube2rtsp", version=APP_VERSION, lifespan=lifespan)
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.get("/")
async def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html", headers={"Cache-Control": "no-store"})


@app.get("/player")
async def player() -> FileResponse:
    """Minimaler Vollbild-Player (HLS) für iOS Safari & Co. mit 'Nächstes Video'-Button."""
    return FileResponse(STATIC_DIR / "player.html", headers={"Cache-Control": "no-store"})


def _add_hls_start_tag(text: str) -> str:
    """In Medien-Playlists EXT-X-START passend zur Segmentlänge ergänzen."""
    if "#EXT-X-STREAM-INF" in text or "#EXTINF" not in text or "#EXT-X-START:" in text:
        return text
    lines = text.splitlines()
    raw = HLS_START_OFFSET.strip()
    value = raw
    if raw.lower() == "auto":
        durations: list[float] = []
        for line in lines:
            if line.startswith("#EXTINF:"):
                try:
                    durations.append(float(line.split(":", 1)[1].split(",", 1)[0]))
                except (ValueError, IndexError):
                    pass
        if durations:
            # Längstes Segment im Fenster als Puffer nehmen: bei langen GOPs wechseln
            # sich lange und kurze Segmente ab; das nächste Segment kann wieder lang
            # sein. Plus 3 s Reserve, höchstens 60 % des Playlist-Fensters.
            longest = max(max(durations), 0.1)
            total = sum(durations)
            # Nie vor den Playlist-Anfang springen: höchstens bis kurz vor Segment 1.
            target = min(longest + 3.0, max(0.5, total - 0.5))
            value = f"-{target:.1f}"
        else:
            value = "-2.0"
    else:
        try:
            float(raw)
        except ValueError:
            return text
    idx = 1
    if len(lines) > 1 and lines[1].startswith("#EXT-X-VERSION"):
        idx = 2
    lines.insert(idx, f"#EXT-X-START:TIME-OFFSET={value}")
    return "\n".join(lines) + "\n"


@app.api_route("/hls/{path:path}", methods=["GET", "HEAD"])
async def hls_proxy(path: str, request: Request) -> Response:
    """MediaMTX-HLS (nur lokal) über den WebUI-Port erreichbar machen."""
    # HLS-Zugriff auf den Mix-Kanal startet ihn im On-Demand-Modus (auch wenn MediaMTX
    # den runOnDemand-Helfer nicht für HLS-Requests auslöst).
    if path == MIX_STREAM or path.startswith(MIX_STREAM + "/"):
        manager = getattr(app.state, "manager", None)
        if (manager is not None and manager.store.settings.get("mix_on_demand", True)
                and manager.store.settings.get("mix_enabled", True)):
            try:
                await manager.ensure_on_demand(MIX_STREAM)
                # Erst antworten, wenn der Publisher live ist – sonst liefert
                # MediaMTX HLS vorübergehend 401/404 und TV-Player (z. B. MiTV)
                # zeigen kurz Fehler oder brechen den Versuch ab.
                with contextlib.suppress(Exception):
                    await manager.wait_path_live(MIX_STREAM, timeout=8.0)
            except Exception:
                pass
    stream_path = path.split("/", 1)[0]
    if stream_path:
        _track_hls_client(stream_path, request)
    url = f"{HLS_UPSTREAM}/{path}"
    if request.url.query:
        url += "?" + request.url.query
    # MediaMTX-HLS nutzt einen Cookie-Check (302 + Set-Cookie); Redirects/Cookies
    # übernimmt httpx intern, damit der Browser nur einfache /hls/...-URLs sieht.
    client = httpx.AsyncClient(timeout=httpx.Timeout(20.0, connect=3.0), follow_redirects=True)
    headers: dict[str, str] = {}
    for k in ("range", "if-none-match", "if-modified-since"):
        if k in request.headers:
            headers[k] = request.headers[k]
    try:
        upstream = await client.send(client.build_request(request.method, url, headers=headers), stream=True)
    except Exception as exc:
        await client.aclose()
        log.warning(
            "[hls] HLS-Proxy-Fehler für %s: %s", path, exc,
        )
        raise HTTPException(status_code=502, detail=f"HLS nicht erreichbar: {exc}") from exc
    if upstream.status_code >= 400:
        ip = request.client.host if request.client else "?"
        ua = (request.headers.get("user-agent") or "-").strip()[:160]
        log.info(
            "[hls] %s lieferte HTTP %s für %s – IP %s, User-Agent: %s",
            path, upstream.status_code, request.method, ip, ua,
        )
    out_headers: dict[str, str] = {}
    for k in (
        "content-type", "content-length", "cache-control", "etag", "last-modified",
        "accept-ranges", "content-range",
    ):
        if k in upstream.headers:
            out_headers[k] = upstream.headers[k]

    upstream_ct = upstream.headers.get("content-type") or ""
    is_m3u8 = "mpegurl" in upstream_ct.lower() or path.lower().endswith(".m3u8")
    if is_m3u8 and request.method == "GET" and upstream.status_code == 200:
        try:
            raw = await upstream.aread()
            text = raw.decode("utf-8", "replace")
            data = _add_hls_start_tag(text).encode("utf-8")
        finally:
            with contextlib.suppress(Exception):
                await upstream.aclose()
            with contextlib.suppress(Exception):
                await client.aclose()
        out_headers["content-length"] = str(len(data))
        out_headers.pop("etag", None)
        out_headers.pop("last-modified", None)
        out_headers["cache-control"] = "no-store, no-cache, must-revalidate"
        return Response(content=data, status_code=200, headers=out_headers, media_type=upstream_ct)

    async def body():
        try:
            async for chunk in upstream.aiter_raw():
                yield chunk
        finally:
            with contextlib.suppress(Exception):
                await upstream.aclose()
            with contextlib.suppress(Exception):
                await client.aclose()

    return StreamingResponse(
        body(), status_code=upstream.status_code, headers=out_headers,
        media_type=upstream_ct or None,
    )


@app.get("/favicon.ico")
async def favicon() -> FileResponse:
    return FileResponse(STATIC_DIR / "favicon.svg", media_type="image/svg+xml")


@app.get("/api/health")
async def health() -> dict[str, Any]:
    return {"ok": True, "version": APP_VERSION}


@app.get("/api/presets")
async def presets() -> dict[str, Any]:
    return {
        "adapters": ADAPTER_INFO,
        "html_templates": HTML_TEMPLATES,
        "qualities": [
            {"value": "best", "label": "Beste verfügbare Qualität"},
            {"value": "1080", "label": "Max. 1080p"},
            {"value": "720", "label": "Max. 720p"},
            {"value": "480", "label": "Niedrig (≤480p / SD)"},
        ],
        "adapter_order": ADAPTER_ORDER,
    }


@app.get("/api/status")
async def api_status() -> dict[str, Any]:
    return await build_status()


@app.get("/api/thumb")
async def api_thumb(uid: str = Query(...)) -> FileResponse:
    path = thumb_path(uid)
    if not uid or not path.is_file():
        raise HTTPException(status_code=404, detail="Kein Vorschaubild")
    return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=86400"})



@app.get("/api/thumb/live/{which}")
async def api_thumb_live(which: str) -> Response:
    """Aktuelles Vorschaubild (current/next) unter fester URL für Home-Assistant entity_picture."""
    if which not in ("current", "next"):
        raise HTTPException(status_code=404, detail="Unbekanntes Vorschaubild")
    status = await build_status()
    mix = status.get("mix") or {}
    uid = ""
    if which == "current":
        cur = mix.get("current") or {}
        if cur and not cur.get("system"):
            uid = str(cur.get("uid") or "")
    else:
        upcoming = mix.get("upcoming") or []
        if upcoming:
            uid = str(upcoming[0].get("uid") or "")
    headers = {"Cache-Control": "no-store, no-cache, must-revalidate, max-age=0", "Pragma": "no-cache"}
    if uid and thumb_exists(uid):
        return FileResponse(str(thumb_path(uid)), media_type="image/jpeg", headers=headers)
    icon = STATIC_DIR / "icon.png"
    if icon.is_file():
        return FileResponse(str(icon), media_type="image/png", headers=headers)
    raise HTTPException(status_code=404, detail="Kein Vorschaubild")

@app.get("/api/sites")
async def api_sites() -> dict[str, Any]:
    st = await build_status()
    return {"sites": st["sites"]}


@app.post("/api/sites")
async def api_site_create(body: dict[str, Any] = Body(...)) -> dict[str, Any]:
    store: ConfigStore = app.state.store
    manager: WorkerManager = app.state.manager
    draft = normalize_site_payload(body)
    site = store.add_site(draft)
    await manager.on_site_added(site)
    st = await build_status()
    out = next((s for s in st["sites"] if s["id"] == site["id"]), _site_public_basic(site))
    return {"ok": True, "site": out}


@app.put("/api/sites/{site_id}")
async def api_site_update(site_id: str, body: dict[str, Any] = Body(...)) -> dict[str, Any]:
    store: ConfigStore = app.state.store
    scheduler: PlaylistManager = app.state.scheduler
    manager: WorkerManager = app.state.manager
    existing = store.get_site(site_id)
    if not existing:
        raise HTTPException(status_code=404, detail="Seite nicht gefunden")
    merged = dict(existing)
    merged.update(body or {})
    if "config" not in body:
        merged["config"] = existing["config"]
    norm = normalize_site_payload(merged, existing=existing)
    old_slug = existing["slug"]
    old_sort = existing["sort"]
    old_enabled = bool(existing["enabled"])
    changed_adapter = any(norm.get(k) != existing.get(k) for k in ("adapter", "config", "base_url"))
    sort_changed = norm["sort"] != old_sort
    site = store.update_site(site_id, norm)
    if changed_adapter or sort_changed:
        await scheduler.reset_site(site_id)
    # Adapter-/Sortierungswechsel werden im Hintergrund übernommen: laufender Kanal bleibt
    # verbunden, die nächsten Videos nutzen die neuen Einstellungen. Nur ein Slug-Wechsel
    # ändert den MediaMTX-Pfad und erfordert einen Neustart des alten Pfads.
    restart_worker = old_slug != site["slug"]
    if changed_adapter or sort_changed or old_enabled != bool(site.get("enabled", True)):
        # Vorrat dieser Seite verwerfen und neu aufbauen (alte vorab geladene Videos passen nicht mehr)
        manager.preloader.reset_site(site_id)
    await manager.on_site_updated(site, old_slug=old_slug, restart_worker=restart_worker)
    if not old_enabled and site.get("enabled", True):
        await scheduler.reset_site(site_id)
    st = await build_status()
    out = next((s for s in st["sites"] if s["id"] == site["id"]), _site_public_basic(site))
    return {"ok": True, "site": out}


@app.delete("/api/sites/{site_id}")
async def api_site_delete(site_id: str) -> dict[str, Any]:
    store: ConfigStore = app.state.store
    scheduler: PlaylistManager = app.state.scheduler
    manager: WorkerManager = app.state.manager
    site = store.get_site(site_id)
    if not site:
        raise HTTPException(status_code=404, detail="Seite nicht gefunden")
    manager.preloader.reset_site(site_id)
    await manager.on_site_deleted(site)
    scheduler.remove_site(site_id)
    store.delete_site(site_id)
    manager.preloader.reset_site(site_id)
    manager.kick()
    return {"ok": True}


@app.post("/api/sites/{site_id}/move")
async def api_site_move(site_id: str, direction: str = Query(..., pattern="^(up|down)$")) -> dict[str, Any]:
    store: ConfigStore = app.state.store
    try:
        store.move_site(site_id, direction)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Seite nicht gefunden") from exc
    app.state.manager.kick()
    st = await build_status()
    return {"ok": True, "sites": st["sites"]}


@app.post("/api/sites/{site_id}/refresh")
async def api_site_refresh(site_id: str) -> dict[str, Any]:
    store: ConfigStore = app.state.store
    scheduler: PlaylistManager = app.state.scheduler
    site = store.get_site(site_id)
    if not site:
        raise HTTPException(status_code=404, detail="Seite nicht gefunden")
    await scheduler.reset_site(site_id)
    app.state.manager.preloader.reset_site(site_id)
    app.state.manager.kick()
    return {"ok": True}


@app.post("/api/history/clear")
async def api_history_clear() -> dict[str, Any]:
    """Gespielte Videos aller Seiten vergessen: Auswahl beginnt wieder oben in der Sortierung."""
    scheduler: PlaylistManager = app.state.scheduler
    manager: WorkerManager = app.state.manager
    await scheduler.reset_all(clear_history=True)
    manager.preloader.reset_all()
    manager.reset_random_start()
    manager.kick()
    return {"ok": True, "cleared": True}


@app.post("/api/sites/test")
async def api_site_test(body: dict[str, Any] = Body(...)) -> dict[str, Any]:
    """Entwurf testen: Liste der gewählten Sortierung holen und erstes Video auflösen."""
    draft = dict(body or {})
    draft.setdefault("name", "Test")
    try:
        norm = normalize_site_payload(draft)
    except HTTPException as exc:
        return {"ok": False, "error": str(exc.detail), "items": []}
    site = {**norm, "id": "test-site", "name": norm["name"] or "Test"}
    sort_key = site["sort"]
    result: dict[str, Any] = {
        "ok": False, "items": [], "total": 0, "resolved": None, "resolve_error": "", "error": "",
        "sort": sort_key,
    }
    try:
        items = await adapters.list_page(site, sort_key, 1)
    except Exception as exc:
        result["error"] = str(exc) or exc.__class__.__name__
        return result
    result["total"] = len(items)
    result["items"] = [it.to_dict() for it in items[:15]]
    if not items:
        result["error"] = ("Keine Videos gefunden – Selektoren/Listen-URL prüfen."
                           if site["adapter"] == "html" else "Keine Videos auf der Liste gefunden.")
        return result
    # Erste auflösbare Video-URL suchen (manche Quellen, z. B. Aggregatoren, verlinken
    # auf Paywall-/Partnerseiten – die werden automatisch übersprungen).
    last_error = ""
    for it in items[:10]:
        try:
            resolved = await adapters.resolve(site, it, app.state.store.settings)
            result["resolved"] = {
                "mode": resolved.mode, "url": resolved.url, "label": resolved.label,
                "format": resolved.format, "impersonate": resolved.impersonate,
            }
            result["resolved_item"] = it.to_dict()
            result["ok"] = True
            break
        except Exception as exc:
            last_error = str(exc) or exc.__class__.__name__
    if not result["ok"]:
        result["resolve_error"] = last_error
    return result


@app.get("/api/settings")
async def api_settings_get() -> dict[str, Any]:
    return {"settings": _public_settings(app.state.store)}


@app.put("/api/settings")
async def api_settings_put(body: dict[str, Any] = Body(...)) -> dict[str, Any]:
    store: ConfigStore = app.state.store
    old = dict(store.settings)
    # rtsp_port darf nicht aus dem WebUI geändert werden
    patch = {k: v for k, v in (body or {}).items() if k in DEFAULT_SETTINGS and k != "rtsp_port"}
    new = store.update_settings(patch)
    mix_mode_changed = bool(old.get("mix_on_demand", True)) != bool(new.get("mix_on_demand", True))
    if mix_mode_changed:
        await app.state.manager.apply_mix_mode()
    if old.get("site_rotation_mode") != new.get("site_rotation_mode"):
        app.state.manager.reset_random_start()
    if int(old.get("ondemand_minutes", 5)) != int(new.get("ondemand_minutes", 5)):
        # MediaMTX-Pfade aktualisieren, ohne laufende Streams zu unterbrechen (aktive Pfade später).
        await app.state.manager.apply_ondemand_configs()
    if (int(old.get("min_video_minutes", 0)) != int(new.get("min_video_minutes", 0))
            or int(old.get("max_video_minutes", 0)) != int(new.get("max_video_minutes", 0))):
        # Mindest-/Maximaldauer geändert: gefilterte Videos neu bewerten und Vorrat neu aufbauen.
        # Laufende/gerade startende Videos bleiben geschützt (siehe PreloadManager.in_use).
        app.state.scheduler.clear_filtered()
        app.state.manager.preloader.reset_all()
    if int(old.get("refresh_interval_minutes", 10)) != int(new.get("refresh_interval_minutes", 10)):
        # Neues Intervall gespeichert: Listen sofort neu laden und Timer neu starten.
        app.state.manager.force_list_refresh()
    if int(old.get("history_size", 150)) != int(new.get("history_size", 150)):
        # Verlaufsgröße geändert: ID- und Titel-Verlauf sofort auf das neue Limit kürzen.
        app.state.scheduler.trim_histories()
    if abs(float(old.get("loudness_offset_db", 0.0) or 0.0)
           - float(new.get("loudness_offset_db", 0.0) or 0.0)) > 0.001:
        # Lautstärke geändert: Vorrat mit neuem Pegel neu aufbauen.
        app.state.manager.preloader.reset_for_audio_change()
    if int(old.get("max_videos_per_site", 0)) != int(new.get("max_videos_per_site", 0)):
        # Top-N-Limit geändert: Vorräte verwerfen, damit das neue Limit sofort greift.
        await app.state.scheduler.reset_all()
        app.state.manager.preloader.reset_all()
    app.state.manager.kick()
    return {"ok": True, "settings": _public_settings(store)}


@app.post("/api/mix/next-video")
async def api_mix_next_video() -> dict[str, Any]:
    res = await app.state.manager.skip_to_next_video()
    if not res.get("ok"):
        raise HTTPException(status_code=400, detail=res.get("detail") or "Nächstes Video nicht möglich")
    return res


@app.post("/api/mix/play")
async def api_mix_play() -> dict[str, Any]:
    res = await app.state.manager.start_mix()
    if not res.get("ok"):
        raise HTTPException(status_code=409, detail=res.get("detail") or "Mix-Kanal kann nicht gestartet werden")
    return res


@app.post("/api/mix/pause")
async def api_mix_pause() -> dict[str, Any]:
    res = await app.state.manager.pause_mix()
    if not res.get("ok"):
        raise HTTPException(status_code=409, detail=res.get("detail") or "Pause nicht möglich")
    return res


@app.post("/api/mix/stop")
async def api_mix_stop() -> dict[str, Any]:
    return await app.state.manager.stop_mix()


@app.post("/api/mix/seek")
async def api_mix_seek(body: dict[str, Any] = Body(...)) -> dict[str, Any]:
    try:
        position = float(body.get("position"))
    except Exception as exc:
        raise HTTPException(status_code=400, detail="Ungültige Position") from exc
    res = await app.state.manager.seek_current(position)
    if not res.get("ok"):
        raise HTTPException(status_code=409, detail=res.get("detail") or "Spulen nicht möglich")
    return res


@app.post("/api/mix/lock-site")
async def api_mix_lock_site(body: dict[str, Any] = Body(...)) -> dict[str, Any]:
    raw_site = body.get("site_id")
    site_id = str(raw_site) if raw_site else None
    res = await app.state.manager.lock_mix_site(site_id)
    if not res.get("ok"):
        raise HTTPException(status_code=409, detail=res.get("detail") or "Seiten-Lock nicht möglich")
    return res


@app.post("/api/mix/play-video")
async def api_mix_play_video(body: dict[str, Any] = Body(...)) -> dict[str, Any]:
    res = await app.state.manager.play_upcoming(str(body.get("uid") or ""))
    if not res.get("ok"):
        raise HTTPException(status_code=409, detail=res.get("detail") or "Video kann nicht abgespielt werden")
    return res


@app.post("/api/mix/skip-video")
async def api_mix_skip_video(body: dict[str, Any] = Body(...)) -> dict[str, Any]:
    res = await app.state.manager.skip_upcoming(str(body.get("uid") or ""))
    if not res.get("ok"):
        raise HTTPException(status_code=409, detail=res.get("detail") or "Video kann nicht entfernt werden")
    return res


@app.post("/api/mix/site")
async def api_mix_site(body: dict[str, Any] = Body(...)) -> dict[str, Any]:
    site_id = str(body.get("site_id") or "")
    res = await app.state.manager.switch_to_site(site_id)
    if not res.get("ok"):
        raise HTTPException(status_code=409, detail=res.get("detail") or "Seitenwechsel nicht möglich")
    return res


@app.post("/api/mix/repeat")
async def api_mix_repeat(body: dict[str, Any] = Body(...)) -> dict[str, Any]:
    res = await app.state.manager.set_mix_repeat(bool(body.get("enabled", False)))
    if not res.get("ok"):
        raise HTTPException(status_code=409, detail=res.get("detail") or "Wiederholen nicht möglich")
    return res


@app.post("/api/streams/{name}/skip")
async def api_stream_skip(name: str) -> dict[str, Any]:
    if name == MIX_STREAM:
        res = await app.state.manager.skip_to_next_video()
        if not res.get("ok"):
            raise HTTPException(status_code=400, detail=res.get("detail") or "Nächstes Video nicht möglich")
        return res
    if not name.startswith(SITE_PATH_PREFIX):
        raise HTTPException(status_code=400, detail="Ungültiger Stream-Name")
    ok = await app.state.manager.skip_site_video(name)
    if not ok:
        raise HTTPException(status_code=409, detail="Stream läuft nicht.")
    return {"ok": True}


@app.post("/api/streams/{name}/stop")
async def api_stream_stop(name: str) -> dict[str, Any]:
    if name == MIX_STREAM or not name.startswith(SITE_PATH_PREFIX):
        raise HTTPException(status_code=400, detail="Ungültiger Stream-Name")
    stopped = await app.state.manager.stop_on_demand(name)
    return {"ok": True, "stopped": stopped}


@app.get("/api/logs")
async def api_logs(limit: int = Query(250, ge=1, le=1200), level: str = Query("INFO")) -> dict[str, Any]:
    min_level = logging.getLevelName(level.upper())
    if not isinstance(min_level, int):
        min_level = logging.INFO
    entries = RING.tail(limit=limit, min_level=min_level)
    return {"logs": entries}


# ---------------------------------------------------------------------------- interne Endpunkte (nur localhost)
@app.post("/api/internal/ondemand/start")
async def internal_ondemand_start(request: Request, body: dict[str, Any] = Body(...)) -> dict[str, Any]:
    _require_local(request)
    path = str(body.get("path") or "")
    manager: WorkerManager = app.state.manager
    try:
        await manager.ensure_on_demand(path)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Seite nicht gefunden") from exc
    except WorkerError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    live = await manager.wait_path_live(path, timeout=22.0)
    if not live:
        st = manager.worker_status(path) or {}
        err = st.get("last_error") or st.get("detail") or "Stream nicht rechtzeitig bereit"
        log.warning("On-Demand-Start für %s fehlgeschlagen: %s", path, err)
        raise HTTPException(status_code=504, detail=f"Stream nicht bereit: {err}")
    return {"ok": True, "path": path}


@app.post("/api/internal/ondemand/stop")
async def internal_ondemand_stop(request: Request, body: dict[str, Any] = Body(...)) -> dict[str, Any]:
    _require_local(request)
    path = str(body.get("path") or "")
    stopped = await app.state.manager.stop_on_demand(path)
    return {"ok": True, "stopped": stopped}


@app.get("/api/internal/ondemand/check")
async def internal_ondemand_check(request: Request, path: str = Query(...)) -> dict[str, Any]:
    _require_local(request)
    return {"running": app.state.manager.worker_running(path)}


if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=WEBUI_PORT, log_level="info", access_log=False)
