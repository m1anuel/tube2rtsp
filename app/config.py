"""Konfiguration: Einstellungen und Seiten in /config/config.json."""
from __future__ import annotations

import copy
import logging
import os
import re
import time
import uuid
from pathlib import Path
from typing import Any

from .util import atomic_write_json, clamp_int, read_json, slugify

log = logging.getLogger("tube2rtsp.config")

CONFIG_DIR = Path(os.environ.get("CONFIG_DIR", "/config"))
CONFIG_FILE = CONFIG_DIR / "config.json"
HISTORY_FILE = CONFIG_DIR / "history.json"
CACHE_DIR = CONFIG_DIR / "cache"

DEFAULT_SETTINGS: dict[str, Any] = {
    "video_quality": "best",      # best | 1080 | 720 | 480
    "refresh_interval_minutes": 10,  # Minuten, bis die Listen automatisch neu geladen werden
    "history_size": 150,          # so viele zuletzt gespielte Videos pro Seite überspringen
    "max_videos_per_site": 0,     # 0 = unbegrenzt; sonst nur die ersten N der Sortierung pro Seite verwenden
    "min_video_minutes": 0,       # Mindestdauer der verwendeten Videos in Minuten (0 = aus)
    "max_video_minutes": 0,       # Maximaldauer der verwendeten Videos in Minuten (0 = aus)
    "audio_sync_seconds": 0.0,    # Tonversatz in Sekunden (-10.0 bis +10.0; + = Ton später)
    "loudness_offset_db": 0.0,    # Lautstärke relativ zu YouTube (-20 bis +20 dB; 0 = YouTube-Niveau)
    "reencode_fallback": True,    # unbekannte Codecs notfalls zu H.264 wandeln
    "hls_low_latency": False,     # experimentelles LL-HLS (fMP4-Parts) statt klassischem MPEG-TS-HLS
    "short_gop_hls": False,       # Videos mit langen GOPs beim Vorladen auf H.264 mit 2-s-Keyframes wandeln
    "mix_enabled": True,          # Mix-Kanal aktiv
    "mix_on_demand": True,        # Mix-Kanal nur bei Zugriff starten, ohne Zuschauer stoppen
    "ondemand_minutes": 5,        # gemeinsamer On-Demand-Nachlauf (Mix + Seiten) in Minuten (5er-Schritte)
    "site_rotation_mode": "order",  # Seitenrotation: order (Reihenfolge) | random (Zufall)
    "mix_locked_site_id": "",       # dauerhaft gemerkte Seite für "Nur diese Seite" ("" = Rotation aktiv)
    "videos_before_site_switch": 3,  # global: so viele Videos pro Seite vor dem Seitenwechsel im Mix
    "preload_count": 2,           # so viele kommende Videos gesamt entlang der Mix-Rotation vorladen (0 = aus)
    "download_limit_mbps": 0,     # globales Download-Limit in Mbit/s (0 = unbegrenzt)
    "rtsp_port": 8554,
}

QUALITY_CHOICES = ["best", "1080", "720", "480"]
ADAPTER_KEY_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,39}$")
SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,30}$")
SITE_PATH_PREFIX = "site-"


def site_path(site: dict[str, Any]) -> str:
    return f"{SITE_PATH_PREFIX}{site['slug']}"


def default_sites() -> list[dict[str, Any]]:
    """Frische Installation startet ohne Seiten – der Nutzer legt sie in der WebUI an."""
    return []


def _clean_settings(raw: dict[str, Any] | None) -> dict[str, Any]:
    raw = raw or {}
    out = copy.deepcopy(DEFAULT_SETTINGS)
    if raw.get("video_quality") in QUALITY_CHOICES:
        out["video_quality"] = raw["video_quality"]
    # Migration: alte Einstellung in Sekunden -> Minuten
    if "refresh_interval_minutes" in raw:
        refresh_minutes = clamp_int(raw.get("refresh_interval_minutes", 10), 1, 1440, 10)
    elif "refresh_interval" in raw:
        try:
            refresh_minutes = clamp_int(round(int(raw.get("refresh_interval", 600)) / 60), 1, 1440, 10)
        except Exception:
            refresh_minutes = 10
    else:
        refresh_minutes = 10
    # Einstellbar in 10er-Schritten (10–1440 Minuten)
    refresh_minutes = max(10, min(1440, int(round(refresh_minutes / 10.0)) * 10))
    out["refresh_interval_minutes"] = refresh_minutes
    out["history_size"] = clamp_int(raw.get("history_size", 150), 0, 5000, 150)
    out["max_videos_per_site"] = clamp_int(raw.get("max_videos_per_site", 0), 0, 5000, 0)
    out["min_video_minutes"] = clamp_int(raw.get("min_video_minutes", 0), 0, 600, 0)
    out["max_video_minutes"] = clamp_int(raw.get("max_video_minutes", 0), 0, 600, 0)
    try:
        audio_sync = float(raw.get("audio_sync_seconds", 0.0) or 0.0)
    except Exception:
        audio_sync = 0.0
    out["audio_sync_seconds"] = round(max(-10.0, min(10.0, audio_sync)), 1)
    try:
        loud_raw = float(raw.get("loudness_offset_db", 0.0) or 0.0)
    except Exception:
        loud_raw = 0.0
    out["loudness_offset_db"] = round(max(-20.0, min(20.0, loud_raw)) * 2.0) / 2.0
    out["videos_before_site_switch"] = clamp_int(raw.get("videos_before_site_switch", 3), 1, 999, 3)
    if "reencode_fallback" in raw:
        out["reencode_fallback"] = bool(raw["reencode_fallback"])
    if "hls_low_latency" in raw:
        out["hls_low_latency"] = bool(raw["hls_low_latency"])
    if "short_gop_hls" in raw:
        out["short_gop_hls"] = bool(raw["short_gop_hls"])
    if "mix_enabled" in raw:
        out["mix_enabled"] = bool(raw["mix_enabled"])
    if "mix_on_demand" in raw:
        out["mix_on_demand"] = bool(raw["mix_on_demand"])
    # Gemeinsamer On-Demand-Nachlauf (Mix + Seitenkanäle) in 5-Minuten-Schritten (5–1440 Minuten).
    # Migration: alte getrennte Werte (Sekunden bzw. Mix-Minuten) zusammenführen.
    if "ondemand_minutes" in raw:
        od_min = clamp_int(raw.get("ondemand_minutes", 5), 5, 1440, 5)
    elif "mix_ondemand_minutes" in raw:
        od_min = clamp_int(raw.get("mix_ondemand_minutes", 5), 5, 1440, 5)
    elif "ondemand_close_after" in raw:
        try:
            od_min = int(round(float(raw.get("ondemand_close_after", 300)) / 60.0 / 5.0) * 5)
        except Exception:
            od_min = 5
        od_min = max(5, min(1440, od_min))
    else:
        od_min = 5
    out["ondemand_minutes"] = max(5, min(1440, int(round(od_min / 5.0)) * 5))
    out["site_rotation_mode"] = "random" if str(raw.get("site_rotation_mode") or "order").strip().lower() == "random" else "order"
    out["mix_locked_site_id"] = re.sub(r"[^A-Za-z0-9_-]", "", str(raw.get("mix_locked_site_id") or ""))[:80]
    # Migration: alte Einstellung „pro Seite“ wird zum allgemeinen Vorrat (gesamt).
    preload_raw = raw.get("preload_count", raw.get("preload_per_site", 2))
    out["preload_count"] = clamp_int(preload_raw, 0, 20, 2)
    # Download-Limit in 10er-Schritten (0–10000 Mbit/s; 0 = unbegrenzt)
    dl_val = clamp_int(raw.get("download_limit_mbps", 0), 0, 10000, 0)
    out["download_limit_mbps"] = max(0, min(10000, int(round(dl_val / 10.0)) * 10))
    out["rtsp_port"] = clamp_int(raw.get("rtsp_port", 8554), 1, 65535, 8554)
    return out


class ConfigStore:
    def __init__(self, config_file: Path | None = None) -> None:
        self.config_file = config_file or CONFIG_FILE
        self.data: dict[str, Any] = {"settings": copy.deepcopy(DEFAULT_SETTINGS), "sites": []}
        self.load()

    # ------------------------------------------------------------------ laden/speichern
    def load(self) -> None:
        raw = read_json(self.config_file)
        if not isinstance(raw, dict):
            self.data = {"settings": copy.deepcopy(DEFAULT_SETTINGS), "sites": default_sites()}
            self.save()
            log.info("Neue Konfiguration angelegt: %s", self.config_file)
            return
        self.data = {
            "settings": _clean_settings(raw.get("settings")),
            "sites": [self._clean_site(s) for s in raw.get("sites", []) if isinstance(s, dict)],
        }
        # Reihenfolge normalisieren
        for i, site in enumerate(self.sorted_sites(), start=1):
            site["order"] = i
        self.data["sites"].sort(key=lambda s: s["order"])

    def save(self) -> None:
        atomic_write_json(self.config_file, self.data)

    # ------------------------------------------------------------------ Einstellungen
    @property
    def settings(self) -> dict[str, Any]:
        return self.data["settings"]

    def update_settings(self, patch: dict[str, Any]) -> dict[str, Any]:
        merged = dict(self.settings)
        merged.update({k: v for k, v in (patch or {}).items() if k in DEFAULT_SETTINGS})
        # rtsp_port kommt aus der Umgebung/Container, nicht aus dem WebUI
        merged["rtsp_port"] = self.settings.get("rtsp_port", 8554)
        self.data["settings"] = _clean_settings(merged)
        self.save()
        return self.settings

    def videos_before_site_switch(self) -> int:
        """Global: so viele Videos pro Seite laufen im Mix, bevor die Seite gewechselt wird."""
        try:
            return max(1, min(999, int(self.settings.get("videos_before_site_switch", 3) or 3)))
        except Exception:
            return 3

    # ------------------------------------------------------------------ Seiten
    @property
    def sites(self) -> list[dict[str, Any]]:
        return self.data["sites"]

    def sorted_sites(self) -> list[dict[str, Any]]:
        return sorted(self.sites, key=lambda s: (int(s.get("order", 0)), s.get("name", "").lower()))

    def enabled_sites(self) -> list[dict[str, Any]]:
        return [s for s in self.sorted_sites() if s.get("enabled", True)]

    def get_site(self, site_id: str) -> dict[str, Any] | None:
        for s in self.sites:
            if s["id"] == site_id:
                return s
        return None

    def get_site_by_slug(self, slug: str) -> dict[str, Any] | None:
        for s in self.sites:
            if s["slug"] == slug:
                return s
        return None

    def get_site_by_path(self, path: str) -> dict[str, Any] | None:
        if not path.startswith(SITE_PATH_PREFIX):
            return None
        return self.get_site_by_slug(path[len(SITE_PATH_PREFIX):])

    def _clean_site(self, raw: dict[str, Any]) -> dict[str, Any]:
        adapter = str(raw.get("adapter") or "html").strip().lower()
        if not ADAPTER_KEY_RE.match(adapter):
            adapter = "html"
        site = {
            "id": str(raw.get("id") or uuid.uuid4().hex[:10]),
            "name": str(raw.get("name") or "Unbenannt").strip()[:80],
            "slug": str(raw.get("slug") or "").strip().lower(),
            "adapter": adapter,
            "enabled": bool(raw.get("enabled", True)),
            "base_url": str(raw.get("base_url") or "").strip().rstrip("/"),
            "sort": str(raw.get("sort") or "").strip(),
            "count_before_switch": clamp_int(raw.get("count_before_switch", 3), 1, 999, 3),
            "order": clamp_int(raw.get("order", 0), 0, 100000, 0),
            "config": raw.get("config") if isinstance(raw.get("config"), dict) else {},
        }
        if not site["slug"] or not SLUG_RE.match(site["slug"]):
            site["slug"] = self.unique_slug(slugify(site["name"]), exclude_id=site["id"])
        return site

    def unique_slug(self, base: str, exclude_id: str | None = None) -> str:
        base = slugify(base)[:28] or "seite"
        candidate = base
        n = 2
        while any(s["slug"] == candidate and s["id"] != exclude_id for s in self.sites):
            suffix = f"-{n}"
            candidate = base[: 28 - len(suffix)].rstrip("-") + suffix
            n += 1
        return candidate

    def add_site(self, site: dict[str, Any]) -> dict[str, Any]:
        site = dict(site)
        site["id"] = site.get("id") or uuid.uuid4().hex[:10]
        # Reihenfolge ans Ende
        orders = [int(s.get("order", 0)) for s in self.sites] or [0]
        site["order"] = max(orders) + 1
        site = self._clean_site(site)
        if not site["slug"] or any(s["slug"] == site["slug"] for s in self.sites):
            site["slug"] = self.unique_slug(slugify(site["name"]), exclude_id=site["id"])
        self.sites.append(site)
        self._renumber()
        self.save()
        log.info("Seite hinzugefügt: %s (%s, %s)", site["name"], site["slug"], site["adapter"])
        return site

    def update_site(self, site_id: str, patch: dict[str, Any]) -> dict[str, Any]:
        site = self.get_site(site_id)
        if not site:
            raise KeyError("Seite nicht gefunden")
        old_slug = site["slug"]
        for key in ("name", "slug", "adapter", "enabled", "base_url", "sort", "count_before_switch", "config"):
            if key in patch:
                site[key] = patch[key]
        # Sauber nachreinigen, ohne die ID zu verlieren
        old_order = site.get("order", 0)
        cleaned = self._clean_site(site)
        cleaned["id"] = site_id
        cleaned["order"] = old_order
        if not cleaned["slug"] or any(
            s["slug"] == cleaned["slug"] and s["id"] != site_id for s in self.sites
        ):
            cleaned["slug"] = self.unique_slug(slugify(cleaned["name"]), exclude_id=site_id)
        site.clear()
        site.update(cleaned)
        self._renumber()
        self.save()
        log.info(
            "Seite aktualisiert: %s (%s%s)",
            site["name"],
            site["slug"],
            f", vorher {old_slug}" if old_slug != site["slug"] else "",
        )
        return site

    def delete_site(self, site_id: str) -> dict[str, Any]:
        site = self.get_site(site_id)
        if not site:
            raise KeyError("Seite nicht gefunden")
        self.data["sites"] = [s for s in self.sites if s["id"] != site_id]
        self._renumber()
        self.save()
        log.info("Seite gelöscht: %s (%s)", site["name"], site["slug"])
        return site

    def move_site(self, site_id: str, direction: str) -> list[dict[str, Any]]:
        ordered = self.sorted_sites()
        idx = next((i for i, s in enumerate(ordered) if s["id"] == site_id), None)
        if idx is None:
            raise KeyError("Seite nicht gefunden")
        if direction == "up" and idx > 0:
            ordered[idx - 1], ordered[idx] = ordered[idx], ordered[idx - 1]
        elif direction == "down" and idx < len(ordered) - 1:
            ordered[idx + 1], ordered[idx] = ordered[idx], ordered[idx + 1]
        for i, s in enumerate(ordered, start=1):
            s["order"] = i
        self.data["sites"] = ordered
        self.save()
        return ordered

    def _renumber(self) -> None:
        ordered = self.sorted_sites()
        for i, s in enumerate(ordered, start=1):
            s["order"] = i
        self.data["sites"] = ordered

    # ------------------------------------------------------------------ Export
    def public_snapshot(self) -> dict[str, Any]:
        return copy.deepcopy({"settings": self.settings, "sites": self.sorted_sites()})

    def now(self) -> float:
        return time.time()
