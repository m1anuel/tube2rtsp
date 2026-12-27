"""Seiten-Adapter: Listen (Sortierung) holen und Video-URLs auflösen.

Mitgeliefert:
  * html  – konfigurierbarer CSS-/Regex-Adapter für beliebige HTML-Seiten
  * ytdlp – Listen und Auflösung über yt-dlp

Zusätzliche „eingebaute“ Adapter können als private Python-Module aus
/config/adapters/*.py geladen werden (siehe register_adapter); diese Module sind
nicht Teil des öffentlichen Repos.
"""
from __future__ import annotations

import asyncio
import contextlib
import hashlib
import html as html_mod
import importlib.util
import json
import logging
import os
import re
import shutil
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlparse

import httpx
from bs4 import BeautifulSoup
from curl_cffi import requests as curl_requests

log = logging.getLogger("tube2rtsp.adapters")

USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)
BASE_HEADERS = {
    "User-Agent": USER_AGENT,
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9,de;q=0.8",
    "Upgrade-Insecure-Requests": "1",
}
DEFAULT_TIMEOUT = httpx.Timeout(30.0, connect=15.0)


class AdapterError(Exception):
    pass


@dataclass
class VideoItem:
    site_id: str
    site_name: str
    id: str
    title: str
    url: str
    duration: str = ""
    sort: str = ""

    @property
    def uid(self) -> str:
        return f"{self.site_id}:{self.id}"

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "title": self.title,
            "url": self.url,
            "duration": self.duration,
            "site_id": self.site_id,
            "site_name": self.site_name,
        }


@dataclass
class ResolvedStream:
    mode: str                      # "http" (direkte Datei), "hls" (m3u8) oder "ytdlp"
    url: str
    headers: dict[str, str] = field(default_factory=dict)
    format: str = ""               # yt-dlp Formatausdruck (optional)
    impersonate: bool = False      # yt-dlp --impersonate chrome
    label: str = ""                # z. B. "high" / "HLS"
    referer: str = ""


def browser_headers(extra: dict[str, str] | None = None, referer: str | None = None) -> dict[str, str]:
    headers = dict(BASE_HEADERS)
    if referer:
        headers["Referer"] = referer
    for k, v in (extra or {}).items():
        if v:
            headers[str(k)] = str(v)
    return headers


def _is_http_url(url: str) -> bool:
    try:
        p = urlparse(url)
        return p.scheme in ("http", "https") and bool(p.netloc)
    except Exception:
        return False


def _looks_like_hls(url: str) -> bool:
    try:
        p = urlparse(url)
        return ".m3u8" in p.path.lower() or ".m3u8" in p.query.lower() or p.path.lower().endswith(".mpd")
    except Exception:
        return False


def _fetch_text_sync(url: str, headers: dict[str, str], timeout: float) -> tuple[str, str]:
    """Synchron mit Chrome-TLS-Fingerprint (curl_cffi) laden – umgeht Cloudflare-Bot-Schutz."""
    last_error: Exception | None = None
    for attempt in range(2):
        session = None
        resp = None
        try:
            session = curl_requests.Session(impersonate="chrome")
            resp = session.get(url, headers=headers, timeout=timeout, allow_redirects=True)
            status = int(resp.status_code)
            text = resp.text
            final = str(resp.url)
            if status >= 400:
                if status in (429, 500, 502, 503, 504) and attempt == 0:
                    time.sleep(1.0)
                    continue
                raise AdapterError(f"HTTP {status} für {url}")
            return text, final
        except AdapterError:
            raise
        except Exception as exc:  # Netzwerkfehler
            last_error = exc
            if attempt == 0:
                time.sleep(0.6)
                continue
        finally:
            if resp is not None:
                with contextlib.suppress(Exception):
                    resp.close()
            if session is not None:
                with contextlib.suppress(Exception):
                    session.close()
    raise AdapterError(f"Seite nicht erreichbar: {url} ({last_error})")


async def fetch_text(
    url: str,
    headers: dict[str, str] | None = None,
    referer: str | None = None,
    timeout: float = 30.0,
) -> tuple[str, str]:
    """HTML/Text laden; gibt (Text, finale URL) zurück. Blockiert nicht den Event-Loop."""
    hdrs = browser_headers(headers, referer=referer)
    return await asyncio.to_thread(_fetch_text_sync, url, hdrs, timeout)


def _attr(attrs: str, name: str) -> str | None:
    m = re.search(r'(?:^|\s)' + re.escape(name) + r'\s*=\s*(["\'])(.*?)\1', attrs, flags=re.I | re.S)
    if not m:
        return None
    return html_mod.unescape(m.group(2))


def _item_id_from_url(url: str) -> str:
    return hashlib.sha1(url.strip().encode("utf-8")).hexdigest()[:16]


# ----------------------------------------------------------------------------- Sortierungen / Format
def default_ytdlp_format(quality: str) -> str:
    if quality == "best":
        return "bv*+ba/b"
    limit = {"1080": 1080, "720": 720, "480": 480}.get(quality, 1080)
    return f"bv*[height<=?{limit}]+ba/b[height<=?{limit}]/b"


def _sort_key_from_label(label: str, index: int) -> str:
    base = re.sub(r"[^a-z0-9]+", "-", (label or "").lower()).strip("-")
    return base or f"sort-{index + 1}"


def _site_sorts(site: dict[str, Any]) -> list[dict[str, str]]:
    cfg = site.get("config") or {}
    raw = cfg.get("sorts") if isinstance(cfg.get("sorts"), list) else []
    sorts: list[dict[str, str]] = []
    for i, s in enumerate(raw):
        if not isinstance(s, dict):
            continue
        label = str(s.get("label") or "").strip() or f"Sortierung {i + 1}"
        key = str(s.get("key") or "").strip() or _sort_key_from_label(label, i)
        sorts.append({"key": key, "label": label})
    return sorts


def _get_sort_config(site: dict[str, Any], sort_key: str) -> dict[str, Any]:
    cfg = site.get("config") or {}
    raw = cfg.get("sorts") if isinstance(cfg.get("sorts"), list) else []
    chosen = None
    for i, s in enumerate(raw):
        if not isinstance(s, dict):
            continue
        key = str(s.get("key") or "").strip() or _sort_key_from_label(str(s.get("label") or ""), i)
        if key == sort_key:
            chosen = s
            break
    if chosen is None and raw:
        chosen = raw[0] if isinstance(raw[0], dict) else None
    return chosen or {}


def _list_url(site: dict[str, Any], sort_cfg: dict[str, Any], page: int) -> str | None:
    base = (site.get("base_url") or "").rstrip("/")
    template = str(sort_cfg.get("url") or "").strip()
    first = str(sort_cfg.get("first_url") or "").strip()
    url = first if (page <= 1 and first) else template
    if not url:
        return None
    if "{page}" in url:
        url = url.replace("{page}", str(page))
    elif page > 1:
        return None
    url = url.replace("{base}", base)
    url = urljoin(base + "/" if base else "", url)
    if not _is_http_url(url):
        raise AdapterError(f"Ungültige Listen-URL: {url or '(leer)'}")
    return url


def _collect_strings(node: Any) -> list[str]:
    """Alle Strings aus verschachtelten Listen/Dicts einsammeln (Astro-Island-Props etc.)."""
    out: list[str] = []
    if isinstance(node, str):
        out.append(node)
    elif isinstance(node, dict):
        for v in node.values():
            out.extend(_collect_strings(v))
    elif isinstance(node, list):
        for v in node:
            out.extend(_collect_strings(v))
    return out


def _fetch_redirect_sync(url: str, headers: dict[str, str], timeout: float = 20.0, max_hops: int = 4) -> str:
    """Redirects manuell verfolgen und die Ziel-URL zurückgeben (für /out/-Links)."""
    current = url
    session = curl_requests.Session(impersonate="chrome")
    try:
        for _ in range(max_hops):
            resp = None
            try:
                resp = session.get(current, headers=headers, timeout=timeout, allow_redirects=False)
                status = int(resp.status_code)
                loc = resp.headers.get("location") or resp.headers.get("Location")
                if status in (301, 302, 303, 307, 308) and loc:
                    nxt = urljoin(current, loc.strip())
                    # Sobald es auf einen anderen Host geht, nicht weiter folgen –
                    # das Ziel wird ohnehin von yt-dlp geladen (und ggf. vorher gefiltert).
                    if (urlparse(nxt).hostname or "").lower() != (urlparse(current).hostname or "").lower():
                        return nxt
                    current = nxt
                    continue
                if status >= 400:
                    raise AdapterError(f"HTTP {status} für {url}")
                return current
            finally:
                if resp is not None:
                    with contextlib.suppress(Exception):
                        resp.close()
        return current
    finally:
        with contextlib.suppress(Exception):
            session.close()


async def fetch_redirect(url: str, referer: str | None = None, timeout: float = 20.0) -> str:
    headers = browser_headers(referer=referer)
    return await asyncio.to_thread(_fetch_redirect_sync, url, headers, timeout)


# ----------------------------------------------------------------------------- HTML (generisch)
class HtmlAdapter:
    label = "Eigene HTML-Seite"

    def sorts_for(self, site: dict[str, Any]) -> list[dict[str, str]]:
        return _site_sorts(site)

    async def list_page(self, site: dict[str, Any], sort_key: str, page: int) -> list[VideoItem]:
        cfg = site.get("config") or {}
        sorts = cfg.get("sorts") if isinstance(cfg.get("sorts"), list) else []
        if not sorts:
            raise AdapterError("Keine Sortierungen/Listen-URLs konfiguriert.")
        sort_cfg = _get_sort_config(site, sort_key)
        url = _list_url(site, sort_cfg, page)
        if url is None:
            return []
        base = (site.get("base_url") or "").rstrip("/")
        text, final = await fetch_text(url, referer=(base + "/") if base else None)
        if "Just a moment" in text[:4000] and "challenges.cloudflare.com" in text:
            raise AdapterError("Cloudflare blockiert die Listen-Seite (Challenge).")
        soup = BeautifulSoup(text, "lxml")
        item_selector = str(cfg.get("item_selector") or "").strip()
        if not item_selector:
            raise AdapterError("Kein CSS-Selektor für die Video-Elemente konfiguriert.")
        try:
            nodes = soup.select(item_selector)
        except Exception as exc:
            raise AdapterError(f"Ungültiger CSS-Selektor '{item_selector}': {exc}") from exc
        link_selector = str(cfg.get("link_selector") or "").strip()
        link_attr = str(cfg.get("link_attr") or "href").strip() or "href"
        title_selector = str(cfg.get("title_selector") or "").strip()
        duration_selector = str(cfg.get("duration_selector") or "").strip()
        seen: set[str] = set()
        items: list[VideoItem] = []
        for node in nodes:
            link_el = None
            if link_selector:
                try:
                    link_el = node.select_one(link_selector)
                except Exception as exc:
                    raise AdapterError(f"Ungültiger Link-Selektor '{link_selector}': {exc}") from exc
            else:
                link_el = node if node.name == "a" else node.find("a")
            if link_el is None:
                continue
            href = (link_el.get(link_attr) or "").strip()
            if not href or href.startswith(("#", "javascript:", "mailto:")):
                continue
            item_url = urljoin(final, href)
            if not _is_http_url(item_url) or item_url in seen:
                continue
            title = ""
            if title_selector:
                try:
                    tel = node.select_one(title_selector)
                except Exception as exc:
                    raise AdapterError(f"Ungültiger Titel-Selektor '{title_selector}': {exc}") from exc
                if tel is not None:
                    title = tel.get_text(" ", strip=True)
            if not title:
                title = (
                    (link_el.get("title") or link_el.get("aria-label") or "").strip()
                    or link_el.get_text(" ", strip=True)
                )
            if not title:
                img = node.find("img", alt=True) if hasattr(node, "find") else None
                title = (img.get("alt") or "").strip() if img else ""
            duration = ""
            if duration_selector:
                try:
                    del_ = node.select_one(duration_selector)
                except Exception:
                    del_ = None
                if del_ is not None:
                    duration = del_.get_text(" ", strip=True)
            pid = (node.get("data-post-id") or "").strip() if hasattr(node, "get") else ""
            vid = pid or _item_id_from_url(item_url)
            seen.add(item_url)
            items.append(
                VideoItem(
                    site_id=site["id"],
                    site_name=site["name"],
                    id=f"h-{vid}",
                    title=title or vid,
                    url=item_url,
                    duration=duration,
                    sort=sort_key,
                )
            )
        if not items and page == 1:
            log.warning(
                "%s: Selektor '%s' fand 0 Videos mit Link auf %s", site["name"], item_selector, url
            )
        return items

    async def resolve(self, site: dict[str, Any], item: VideoItem, settings: dict[str, Any]) -> ResolvedStream:
        cfg = site.get("config") or {}
        base = (site.get("base_url") or "").rstrip("/")
        referer = (base + "/") if base else item.url
        headers = browser_headers(referer=referer)
        quality = settings.get("video_quality", "best")
        resolve_type = str(cfg.get("resolve_type") or "regex").strip().lower()
        if resolve_type == "ytdlp":
            return ResolvedStream(
                mode="ytdlp",
                url=item.url,
                headers=headers,
                format=str(cfg.get("ytdlp_format") or "").strip() or default_ytdlp_format(quality),
                impersonate=bool(cfg.get("ytdlp_impersonate")),
                label="yt-dlp",
                referer=referer,
            )
        patterns = cfg.get("patterns") if isinstance(cfg.get("patterns"), list) else []
        patterns = [p for p in patterns if isinstance(p, dict) and str(p.get("regex") or "").strip()]
        if not patterns:
            raise AdapterError("Keine Regex-Muster für die Video-URL konfiguriert.")
        text, final = await fetch_text(item.url, referer=referer)
        prefer_low = quality == "480"

        def pscore(p: dict[str, Any]) -> int:
            q = str(p.get("quality") or "high").strip().lower()
            if q == "low":
                return 0 if prefer_low else 2
            return 2 if prefer_low else 0

        ordered = sorted(patterns, key=pscore)
        for pattern in ordered:
            regex = str(pattern.get("regex") or "")
            try:
                rx = re.compile(regex, flags=re.I | re.S)
            except re.error as exc:
                raise AdapterError(f"Ungültige Regex '{regex[:40]}…': {exc}") from exc
            for m in rx.finditer(text):
                candidate = m.group(1) if rx.groups >= 1 and m.lastindex else m.group(0)
                candidate = html_mod.unescape((candidate or "").strip()).strip("\"'<> \t\r\n")
                if not candidate or candidate.startswith(("data:", "javascript:")):
                    continue
                url = urljoin(final, candidate)
                if not _is_http_url(url):
                    continue
                label = str(pattern.get("label") or pattern.get("quality") or "Video")
                hdrs = {"Referer": final, "User-Agent": USER_AGENT, "Accept": "*/*"}
                if _looks_like_hls(url):
                    return ResolvedStream(
                        mode="ytdlp", url=url, headers=hdrs, format="best", label="HLS", referer=referer
                    )
                return ResolvedStream(mode="http", url=url, headers=hdrs, label=label, referer=referer)
        raise AdapterError("Kein Video-Muster hat auf der Seite angeschlagen.")


# ----------------------------------------------------------------------------- yt-dlp (generisch)
def _ytdlp_bin() -> str:
    return shutil.which("yt-dlp") or "yt-dlp"


async def _run_ytdlp(args: list[str], timeout: float = 150.0) -> tuple[int, str, str]:
    proc = await asyncio.create_subprocess_exec(
        _ytdlp_bin(),
        *args,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        out, err = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except asyncio.TimeoutError:
        try:
            proc.kill()
        except ProcessLookupError:
            pass
        raise AdapterError(f"yt-dlp Zeitüberschreitung nach {int(timeout)}s")
    return proc.returncode or 0, out.decode("utf-8", "replace"), err.decode("utf-8", "replace")


class YtDlpAdapter:
    label = "yt-dlp (generisch)"

    def sorts_for(self, site: dict[str, Any]) -> list[dict[str, str]]:
        return _site_sorts(site)

    async def list_page(self, site: dict[str, Any], sort_key: str, page: int) -> list[VideoItem]:
        cfg = site.get("config") or {}
        sorts = cfg.get("sorts") if isinstance(cfg.get("sorts"), list) else []
        if not sorts:
            raise AdapterError("Keine Sortierungen/Listen-URLs konfiguriert.")
        url = _list_url(site, _get_sort_config(site, sort_key), page)
        if url is None:
            return []
        args = [
            "--flat-playlist",
            "--dump-single-json",
            "--no-warnings",
            "--no-progress",
            "--skip-download",
            "--playlist-end",
            "120",
        ]
        if cfg.get("impersonate"):
            args += ["--impersonate", str(cfg.get("impersonate"))]
        args += ["--", url]
        code, out, err = await _run_ytdlp(args)
        if code != 0:
            raise AdapterError("yt-dlp: " + (err.strip().splitlines() or ["Fehler"])[-1][:300])
        try:
            data = json.loads(out)
        except Exception as exc:
            raise AdapterError(f"yt-dlp lieferte kein gültiges JSON: {exc}") from exc
        entries = data.get("entries")
        if entries is None:
            entries = [data] if data.get("webpage_url") or data.get("url") else []
        base = (site.get("base_url") or "").rstrip("/")
        seen: set[str] = set()
        items: list[VideoItem] = []
        for e in entries:
            if not isinstance(e, dict):
                continue
            u = (e.get("webpage_url") or e.get("url") or "").strip()
            if u and not _is_http_url(u):
                ie = str(e.get("ie_key") or "").lower()
                if "youtube" in ie:
                    u = f"https://www.youtube.com/watch?v={u}"
                elif u.startswith("/") and base:
                    u = urljoin(base + "/", u)
                else:
                    u = ""
            if not u or u in seen:
                continue
            vid = str(e.get("id") or "").strip() or _item_id_from_url(u)
            title = str(e.get("title") or "").strip() or vid
            dur = e.get("duration")
            duration = ""
            if isinstance(dur, (int, float)) and dur > 0:
                m, s = divmod(int(dur), 60)
                h, m = divmod(m, 60)
                duration = f"{h}:{m:02d}:{s:02d}" if h else f"{m} min"
            seen.add(u)
            items.append(
                VideoItem(
                    site_id=site["id"],
                    site_name=site["name"],
                    id=f"y-{vid}",
                    title=title,
                    url=u,
                    duration=duration,
                    sort=sort_key,
                )
            )
        return items

    async def resolve(self, site: dict[str, Any], item: VideoItem, settings: dict[str, Any]) -> ResolvedStream:
        cfg = site.get("config") or {}
        base = (site.get("base_url") or "").rstrip("/")
        referer = (base + "/") if base else item.url
        quality = settings.get("video_quality", "best")
        return ResolvedStream(
            mode="ytdlp",
            url=item.url,
            headers=browser_headers(referer=referer),
            format=str(cfg.get("format") or "").strip() or default_ytdlp_format(quality),
            impersonate=bool(cfg.get("impersonate")),
            label="yt-dlp",
            referer=referer,
        )


# ----------------------------------------------------------------------------- Private Adapter (Laufzeit-Plugins)
PRIVATE_ADAPTERS_DIR = Path(os.environ.get(
    "PRIVATE_ADAPTERS_DIR",
    os.path.join(os.environ.get("CONFIG_DIR", "/config"), "adapters"),
))
_PRIVATE_REGISTRY: dict[str, Any] = {}
_PRIVATE_INFO: dict[str, dict[str, Any]] = {}


def register_adapter(adapter_type: str, adapter: Any, info: dict[str, Any] | None = None) -> None:
    """Wird von privaten Adapter-Modulen (z. B. /config/adapters/*.py) aufgerufen."""
    key = re.sub(r"[^a-z0-9_-]+", "-", str(adapter_type or "").strip().lower())
    if not key:
        raise ValueError("Adapter-Typ fehlt")
    info = dict(info or {})
    try:
        sorts = adapter.sorts_for({})
    except Exception:
        sorts = []
    entry = {
        "label": str(info.get("label") or getattr(adapter, "label", key)),
        "description": str(info.get("description") or ""),
        "sorts": sorts,
        "needs_config": bool(info.get("needs_config", False)),
        "builtin": True,
        "base_url": str(info.get("base_url") or ""),
        "default_sort": str(info.get("default_sort") or (sorts[0]["key"] if sorts else "")),
    }
    _PRIVATE_REGISTRY[key] = adapter
    _PRIVATE_INFO[key] = entry


def _load_private_adapters() -> None:
    if not PRIVATE_ADAPTERS_DIR.is_dir():
        return
    for path in sorted(PRIVATE_ADAPTERS_DIR.glob("*.py")):
        if path.name.startswith("_"):
            continue
        mod_name = f"tube2rtsp_private_{path.stem}"
        try:
            spec = importlib.util.spec_from_file_location(mod_name, path)
            if spec is None or spec.loader is None:
                continue
            module = importlib.util.module_from_spec(spec)
            sys.modules[mod_name] = module
            spec.loader.exec_module(module)
            log.info("Privater Adapter geladen: %s", path.name)
        except Exception:
            log.exception("Privater Adapter %s konnte nicht geladen werden", path)


_ADAPTERS: dict[str, Any] = {
    "html": HtmlAdapter(),
    "ytdlp": YtDlpAdapter(),
}
_load_private_adapters()
_ADAPTERS.update(_PRIVATE_REGISTRY)


def available_adapters() -> list[str]:
    return list(_PRIVATE_REGISTRY.keys()) + ["html", "ytdlp"]


def is_builtin_adapter(adapter_type: str) -> bool:
    return adapter_type in _PRIVATE_REGISTRY


def get_adapter(site: dict[str, Any]) -> Any:
    adapter = _ADAPTERS.get(site.get("adapter"))
    if adapter is None:
        raise AdapterError(f"Unbekannter Adapter-Typ: {site.get('adapter')}")
    return adapter


def adapter_sorts(site: dict[str, Any]) -> list[dict[str, str]]:
    try:
        return get_adapter(site).sorts_for(site)
    except Exception:
        return []


async def list_page(site: dict[str, Any], sort_key: str, page: int) -> list[VideoItem]:
    return await get_adapter(site).list_page(site, sort_key, page)


async def resolve(site: dict[str, Any], item: VideoItem, settings: dict[str, Any]) -> ResolvedStream:
    return await get_adapter(site).resolve(site, item, settings)


# ----------------------------------------------------------------------------- Metadaten für die WebUI
ADAPTER_INFO: dict[str, dict[str, Any]] = {}
for _key, _entry in _PRIVATE_INFO.items():
    ADAPTER_INFO[_key] = _entry
ADAPTER_INFO["html"] = {
    "label": "Eigene HTML-Seite",
    "description": "Beliebige Seite per CSS-Selektoren für die Liste und Regex (oder yt-dlp) für die Video-URL.",
    "needs_config": True,
    "builtin": False,
}
ADAPTER_INFO["ytdlp"] = {
    "label": "yt-dlp (generisch)",
    "description": "Liste und Auflösung über yt-dlp – für Seiten, die yt-dlp unterstützt (auch Playlists/Channels).",
    "needs_config": True,
    "builtin": False,
}
ADAPTER_ORDER: list[str] = list(_PRIVATE_REGISTRY.keys()) + ["html", "ytdlp"]

HTML_TEMPLATES: dict[str, dict[str, Any]] = {
    "wptube": {
        "title": "WP-Tube-Stil (Tube-Theme mit video-block-Karten)",
        "description": "Für Tube-Seiten mit video-block-Karten und <source title=\"high/low\">. Sortier-URLs ggf. anpassen.",
        "config": {
            "sorts": [
                {
                    "key": "most-viewed",
                    "label": "Beliebt (Most Viewed)",
                    "url": "{base}/page/{page}/?filter=most-viewed",
                    "first_url": "{base}/?filter=most-viewed",
                },
                {
                    "key": "latest",
                    "label": "Neueste (Latest)",
                    "url": "{base}/page/{page}/?filter=latest",
                    "first_url": "{base}/?filter=latest",
                },
                {
                    "key": "longest",
                    "label": "Längste (Longest)",
                    "url": "{base}/page/{page}/?filter=longest",
                    "first_url": "{base}/?filter=longest",
                },
            ],
            "item_selector": "div.video-block",
            "link_selector": "a.thumb",
            "link_attr": "href",
            "title_selector": "span.title",
            "duration_selector": "span.duration",
            "resolve_type": "regex",
            "patterns": [
                {
                    "label": "High (source)",
                    "quality": "high",
                    "regex": "<source[^>]+src=\"([^\"]+)\"[^>]*title=\"high\"",
                },
                {
                    "label": "High (source, umgekehrte Reihenfolge)",
                    "quality": "high",
                    "regex": "<source[^>]+title=\"high\"[^>]*src=\"([^\"]+)\"",
                },
                {
                    "label": "Video-Tag",
                    "quality": "high",
                    "regex": "<video[^>]+src=\"([^\"]+)\"",
                },
                {
                    "label": "HLS (m3u8)",
                    "quality": "high",
                    "regex": "(https?://[^\"'\\s<>]+\\.m3u8[^\"'\\s<>]*)",
                },
                {
                    "label": "Low (source)",
                    "quality": "low",
                    "regex": "<source[^>]+src=\"([^\"]+)\"[^>]*title=\"low\"",
                },
                {
                    "label": "Low (source, umgekehrte Reihenfolge)",
                    "quality": "low",
                    "regex": "<source[^>]+title=\"low\"[^>]*src=\"([^\"]+)\"",
                },
            ],
            "ytdlp_format": "",
            "ytdlp_impersonate": False,
        },
    },
    "blank": {
        "title": "Leere HTML-Vorlage",
        "description": "Alles selbst ausfüllen.",
        "config": {
            "sorts": [{"key": "default", "label": "Standard", "url": "{base}/page/{page}/", "first_url": "{base}/"}],
            "item_selector": "",
            "link_selector": "a",
            "link_attr": "href",
            "title_selector": "",
            "duration_selector": "",
            "resolve_type": "regex",
            "patterns": [],
            "ytdlp_format": "",
            "ytdlp_impersonate": False,
        },
    },
}
