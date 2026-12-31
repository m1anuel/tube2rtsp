"""Playlist-Logik: Listen nachladen, zuletzt Gespieltes überspringen, Fehler verwalten."""
from __future__ import annotations

import asyncio
import html as html_mod
import logging
import re
import time
from collections import OrderedDict, deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import adapters
from .adapters import AdapterError, VideoItem
from .config import HISTORY_FILE, ConfigStore
from .util import atomic_write_json, read_json

log = logging.getLogger("tube2rtsp.scheduler")

MAX_PAGES_PER_PICK = 8          # so viele Listenseiten pro Auswahl maximal scannen
MAX_PAGE_NUMBER = 2000          # Schutz vor Endlosschleifen bei riesigen Listen
TITLE_HISTORY_MIN_LEN = 10      # kürzere/generische Titel nicht zum Deduplizieren nutzen


def parse_duration_seconds(raw: Any) -> float | None:
    """Dauerangaben der Adapter (z. B. "12:34", "1:02:03", "15 min", "90 sec") in Sekunden."""
    if raw is None:
        return None
    if isinstance(raw, (int, float)):
        return float(raw) if raw > 0 else None
    s = str(raw).strip().lower()
    if not s:
        return None
    s = s.replace(",", ".")
    if ":" in s:
        parts = re.findall(r"\d+(?:\.\d+)?", s)
        if len(parts) >= 2:
            nums = [float(p) for p in parts]
            if len(nums) >= 3:
                return nums[0] * 3600 + nums[1] * 60 + nums[2]
            return nums[0] * 60 + nums[1]
    total = 0.0
    found = False
    unit_re = r"(std|stunden|stunde|sekunden|sekunde|minuten|minute|min|sec|sek|st|h|m|s)"
    for m in re.finditer(r"(\d+(?:\.\d+)?)\s*" + unit_re + r"\b", s):
        val = float(m.group(1))
        unit = m.group(2)
        found = True
        if unit in ("h", "std", "stunde", "stunden"):
            total += val * 3600
        elif unit in ("m", "min", "minute", "minuten"):
            total += val * 60
        else:
            total += val
    if found:
        return total if total > 0 else None
    m = re.search(r"\d+(?:\.\d+)?", s)
    if m:
        val = float(m.group(0))
        return val if val > 0 else None
    return None


@dataclass
class SiteRuntime:
    history: "OrderedDict[str, float]" = field(default_factory=OrderedDict)  # id -> Zeitpunkt (älteste zuerst)
    failed: dict[str, tuple[int, float]] = field(default_factory=dict)       # id -> (Anzahl, Zeitpunkt)
    filtered: set[str] = field(default_factory=set)                          # zu kurz / gefiltert (nicht im Verlauf)
    upcoming: deque[VideoItem] = field(default_factory=deque)
    upcoming_ids: set[str] = field(default_factory=set)
    seen: int = 0                # wie viele Einträge der aktuellen Sortierung bereits übernommen wurden (für max_videos_per_site)
    pool: list[VideoItem] = field(default_factory=list)  # Top-N Kandidaten (für Wiederholung innerhalb des Limits)
    next_page: int = 1
    last_refresh: float = 0.0
    last_error: str = ""
    last_success: float = 0.0
    picks: int = 0


class PlaylistManager:
    def __init__(self, store: ConfigStore, history_file: Path | None = None) -> None:
        self.store = store
        self.history_file = history_file or HISTORY_FILE
        self.runtimes: dict[str, SiteRuntime] = {}
        self.in_use: set[str] = set()
        self._locks: dict[str, asyncio.Lock] = {}
        self._history_loaded = False
        # Zusätzlicher, seitenübergreifender Titel-Verlauf gegen Wiederholungen
        # (gleiche Videos mit anderer ID/URL oder über Aggregator-Seiten hinweg).
        self.title_history: "OrderedDict[str, float]" = OrderedDict()
        self._taken_titles: dict[str, str] = {}

    # ------------------------------------------------------------------ Setup / Historie
    def ensure_loaded(self) -> None:
        if self._history_loaded:
            return
        self._history_loaded = True
        raw = read_json(self.history_file, {}) or {}
        if isinstance(raw, dict):
            for site in self.store.sites:
                rt = self.runtime(site["id"])
                entries = raw.get(site["id"]) or []
                if isinstance(entries, list):
                    for pair in entries:
                        try:
                            vid, ts = str(pair[0]), float(pair[1])
                        except Exception:
                            continue
                        rt.history[vid] = ts
                    self._trim_history(rt)
            titles = raw.get("_played_titles")
            if isinstance(titles, list):
                for pair in titles:
                    try:
                        key, ts = str(pair[0]), float(pair[1])
                    except Exception:
                        continue
                    if key:
                        self.title_history[key] = ts
                self._trim_title_history()
        self._save_history()

    def _save_history(self) -> None:
        data: dict[str, Any] = {}
        for site in self.store.sites:
            rt = self.runtime(site["id"])
            if rt.history:
                data[site["id"]] = [[vid, ts] for vid, ts in rt.history.items()]
        if self.title_history:
            data["_played_titles"] = [[key, ts] for key, ts in self.title_history.items()]
        try:
            atomic_write_json(self.history_file, data)
        except Exception as exc:  # pragma: no cover
            log.warning("Verlauf konnte nicht gespeichert werden: %s", exc)

    def _trim_history(self, rt: SiteRuntime) -> None:
        limit = int(self.store.settings.get("history_size", 150))
        while len(rt.history) > limit:
            rt.history.popitem(last=False)

    @staticmethod
    def _title_key(title: Any) -> str:
        """Normalisierter Titelschlüssel; kurze/generische Titel werden ignoriert."""
        s = html_mod.unescape(str(title or "")).lower()
        s = re.sub(r"[^\w]+", " ", s, flags=re.UNICODE)
        s = re.sub(r"\s+", " ", s).strip()
        return s if len(s) >= TITLE_HISTORY_MIN_LEN else ""

    def _title_limit(self) -> int:
        # Gleiche Einstellung wie für die ID-Historie: "Verlauf: Gespieltes überspringen".
        try:
            return max(0, int(self.store.settings.get("history_size", 150) or 0))
        except Exception:
            return 150

    def _trim_title_history(self) -> None:
        limit = self._title_limit()
        while len(self.title_history) > limit:
            self.title_history.popitem(last=False)

    def trim_histories(self) -> None:
        """Nach Änderung der Verlaufs-Einstellung beide Listen sofort kürzen."""
        for rt in self.runtimes.values():
            self._trim_history(rt)
        self._trim_title_history()
        self._save_history()

    def _title_seen(self, item: VideoItem) -> bool:
        key = self._title_key(item.title)
        return bool(key and key in self.title_history)

    def _remember_title(self, key: str, ts: float) -> None:
        if not key:
            return
        self.title_history[key] = ts
        self.title_history.move_to_end(key)
        self._trim_title_history()

    def runtime(self, site_id: str) -> SiteRuntime:
        rt = self.runtimes.get(site_id)
        if rt is None:
            rt = SiteRuntime()
            self.runtimes[site_id] = rt
        return rt

    def _lock(self, site_id: str) -> asyncio.Lock:
        lock = self._locks.get(site_id)
        if lock is None:
            lock = asyncio.Lock()
            self._locks[site_id] = lock
        return lock

    # ------------------------------------------------------------------ Verwalten
    def remove_site(self, site_id: str) -> None:
        self.runtimes.pop(site_id, None)
        self._locks.pop(site_id, None)
        prefix = f"{site_id}:"
        self.in_use = {u for u in self.in_use if not u.startswith(prefix)}
        self._save_history()

    async def reset_site(self, site_id: str, clear_history: bool = False) -> None:
        async with self._lock(site_id):
            rt = self.runtime(site_id)
            rt.upcoming.clear()
            rt.upcoming_ids.clear()
            rt.seen = 0
            rt.pool.clear()
            rt.next_page = 1
            rt.last_refresh = 0.0
            rt.failed.clear()
            rt.filtered.clear()
            if clear_history:
                rt.history.clear()
        self._save_history()

    async def reset_all(self, clear_history: bool = False) -> None:
        for site in self.store.sites:
            await self.reset_site(site["id"], clear_history=clear_history)
        if clear_history:
            self.title_history.clear()
            self._taken_titles.clear()
            self._save_history()

    async def refresh_all_lists(self) -> int:
        """Alle aktivierten Listen neu laden (Seite 1) und die Auswahl wieder oben beginnen lassen."""
        count = 0
        for site in self.store.enabled_sites():
            site_id = site["id"]
            rt = self.runtime(site_id)
            try:
                adapter = adapters.get_adapter(site)
            except Exception as exc:
                log.warning("%s: Adapter nicht verfügbar: %s", site.get("name", site_id), exc)
                continue
            sort_key = site.get("sort") or (adapters.adapter_sorts(site) or [{"key": ""}])[0]["key"]
            async with self._lock(site_id):
                try:
                    items = await adapter.list_page(site, sort_key, 1)
                except Exception as exc:
                    msg = str(exc) or exc.__class__.__name__
                    rt.last_error = msg
                    log.warning("%s: Liste konnte nicht neu geladen werden: %s", site.get("name", site_id), msg[:200])
                    continue
                now = time.time()
                rt.upcoming.clear()
                rt.upcoming_ids.clear()
                rt.seen = 0
                rt.pool.clear()
                cap = self.max_videos_per_site()
                for it in items:
                    if it.id in rt.upcoming_ids:
                        continue
                    if cap and rt.seen >= cap:
                        break
                    rt.upcoming.append(it)
                    rt.upcoming_ids.add(it.id)
                    rt.pool.append(it)
                    rt.seen += 1
                rt.next_page = 2 if items else 1
                rt.last_refresh = now
                rt.last_success = now
                rt.last_error = ""
                count += 1
                log.info(
                    "%s: Liste neu geladen (%d Einträge, Sortierung %s)",
                    site.get("name", site_id), len(items), sort_key,
                )
        return count

    def release(self, uid: str) -> None:
        self.in_use.discard(uid)

    def min_video_seconds(self) -> float:
        try:
            return max(0.0, float(self.store.settings.get("min_video_minutes", 0) or 0) * 60.0)
        except Exception:
            return 0.0

    def max_video_seconds(self) -> float:
        try:
            return max(0.0, float(self.store.settings.get("max_video_minutes", 0) or 0) * 60.0)
        except Exception:
            return 0.0

    def max_videos_per_site(self) -> int:
        """0 = unbegrenzt; sonst nur die ersten N Videos der Sortierung pro Seite verwenden."""
        try:
            return max(0, int(self.store.settings.get("max_videos_per_site", 0) or 0))
        except Exception:
            return 0

    def _too_short(self, rt: SiteRuntime, item: VideoItem) -> bool:
        if item.id in rt.filtered:
            return True
        minimum = self.min_video_seconds()
        if minimum <= 0:
            return False
        dur = parse_duration_seconds(item.duration)
        return dur is not None and dur < minimum - 0.5

    def _too_long(self, rt: SiteRuntime, item: VideoItem) -> bool:
        if item.id in rt.filtered:
            return True
        maximum = self.max_video_seconds()
        if maximum <= 0:
            return False
        dur = parse_duration_seconds(item.duration)
        return dur is not None and dur > maximum + 0.5

    def mark_filtered(self, item: VideoItem, reason: str = "") -> None:
        """Video wegen Dauerfilter (zu kurz/lang) aus der Auswahl nehmen (nicht als Fehler/Verlauf)."""
        rt = self.runtime(item.site_id)
        rt.filtered.add(item.id)
        self.in_use.discard(item.uid)
        if reason:
            log.debug("%s: Video gefiltert (%s): %s", item.site_name, item.title[:60], reason)

    def clear_filtered(self) -> None:
        for rt in self.runtimes.values():
            rt.filtered.clear()

    def forget_taken(self, uid: str) -> None:
        """Nur die interne uid→Titel-Zuordnung eines gespielten Videos aufräumen."""
        self._taken_titles.pop(uid, None)

    def register_restored(self, item: VideoItem) -> None:
        """Wiederhergestelltes Vorratsvideo als ausgewählt/reserviert eintragen."""
        now = time.time()
        self.in_use.add(item.uid)
        rt = self.runtime(item.site_id)
        rt.history[item.id] = rt.history.get(item.id, now)
        rt.history.move_to_end(item.id)
        self._trim_history(rt)
        key = self._title_key(item.title)
        if key:
            self._taken_titles[item.uid] = key
            if key not in self.title_history:
                self._remember_title(key, now)
        self._save_history()

    def unpick(self, uid: str) -> None:
        """Nie gespieltes, nur vorausgewähltes Video wieder freigeben (nicht im Verlauf behalten)."""
        self.in_use.discard(uid)
        key = self._taken_titles.pop(uid, None)
        if key and key not in self._taken_titles.values():
            self.title_history.pop(key, None)
        site_id, sep, vid = uid.partition(":")
        if not sep or not vid:
            return
        rt = self.runtimes.get(site_id)
        if rt is not None and vid in rt.history:
            rt.history.pop(vid, None)
            self._save_history()

    def requeue_unplayed(self, item: VideoItem) -> None:
        """Vorausgewähltes, nie gespieltes Video wieder an den Anfang der Liste legen."""
        self.unpick(item.uid)
        rt = self.runtime(item.site_id)
        if item.id not in rt.upcoming_ids and item.id not in rt.history:
            rt.upcoming.appendleft(item)
            rt.upcoming_ids.add(item.id)

    def release_many(self, uids: set[str] | list[str]) -> None:
        for uid in list(uids):
            self.in_use.discard(uid)

    def mark_played(self, item: VideoItem) -> None:
        rt = self.runtime(item.site_id)
        now = time.time()
        rt.history[item.id] = now
        rt.history.move_to_end(item.id)
        self._trim_history(rt)
        key = self._title_key(item.title) or self._taken_titles.pop(item.uid, "")
        self._taken_titles.pop(item.uid, None)
        self._remember_title(key, now)
        rt.failed.pop(item.id, None)
        rt.picks += 1
        self.in_use.discard(item.uid)
        self._save_history()

    def mark_played_uid(self, uid: str) -> bool:
        """Video anhand seiner uid (site_id:video_id) als gespielt merken."""
        site_id, sep, vid = uid.partition(":")
        if not sep or not vid:
            return False
        rt = self.runtimes.get(site_id)
        if rt is None:
            return False
        now = time.time()
        rt.history[vid] = now
        rt.history.move_to_end(vid)
        self._trim_history(rt)
        key = self._taken_titles.pop(uid, "")
        self._remember_title(key, now)
        rt.failed.pop(vid, None)
        rt.picks += 1
        self.in_use.discard(uid)
        self._save_history()
        return True

    def mark_failed(self, item: VideoItem, error: str = "") -> None:
        rt = self.runtime(item.site_id)
        count, _ = rt.failed.get(item.id, (0, 0.0))
        rt.failed[item.id] = (count + 1, time.time())
        rt.last_error = error or rt.last_error
        self.in_use.discard(item.uid)
        if len(rt.failed) > 500:
            # die ältesten Fehlschläge vergessen
            for vid, _ in sorted(rt.failed.items(), key=lambda kv: kv[1][1])[: len(rt.failed) - 400]:
                rt.failed.pop(vid, None)

    @staticmethod
    def _is_failed(rt: SiteRuntime, vid: str) -> bool:
        entry = rt.failed.get(vid)
        if not entry:
            return False
        count, ts = entry
        backoff = 600.0 if count <= 1 else (1800.0 if count == 2 else 3600.0)
        if time.time() - ts >= backoff:
            rt.failed.pop(vid, None)
            return False
        return True

    # ------------------------------------------------------------------ Auswahl
    async def pick_for_site(self, site: dict[str, Any]) -> VideoItem | None:
        """Nächstes noch nicht (kürzlich) gespieltes Video einer Seite wählen.

        Gibt None zurück, wenn gerade keins verfügbar ist (Fehler, Liste leer, alles in Benutzung).
        """
        self.ensure_loaded()
        site_id = site["id"]
        rt = self.runtime(site_id)
        settings = self.store.settings
        adapter = adapters.get_adapter(site)
        sort_key = site.get("sort") or (adapters.adapter_sorts(site) or [{"key": ""}])[0]["key"]

        async with self._lock(site_id):
            self._trim_history(rt)
            self._trim_title_history()
            now = time.time()
            try:
                refresh_minutes = float(settings.get("refresh_interval_minutes", 10) or 10)
            except Exception:
                refresh_minutes = 10.0
            refresh_interval = max(1.0, refresh_minutes * 60.0)
            if rt.last_refresh <= 0 or now - rt.last_refresh >= refresh_interval:
                # Neuer Durchlauf: oben in der aktuellen Sortierung beginnen.
                rt.upcoming.clear()
                rt.upcoming_ids.clear()
                rt.seen = 0
                rt.pool.clear()
                rt.next_page = 1
                rt.last_refresh = now
                log.debug("%s: Liste wird neu geladen (Sortierung %s)", site["name"], sort_key)

            cap = self.max_videos_per_site()
            fallback: list[VideoItem] = []
            pages_fetched = 0
            wraps = 0
            errors = 0

            while True:
                # 1) Vorhandene Kandidaten prüfen
                while rt.upcoming:
                    it = rt.upcoming.popleft()
                    rt.upcoming_ids.discard(it.id)
                    if it.id in rt.history or self._title_seen(it):
                        fallback.append(it)
                        continue
                    if self._is_failed(rt, it.id):
                        continue
                    if self._too_short(rt, it) or self._too_long(rt, it):
                        continue
                    if it.uid in self.in_use:
                        fallback.append(it)
                        continue
                    return self._take(rt, it)

                if cap and rt.seen >= cap:
                    # Nur die Top-N werden verwendet – keine weiteren Seiten holen.
                    break
                if pages_fetched >= MAX_PAGES_PER_PICK or wraps >= 2:
                    break

                # 2) Nächste Listenseite holen
                page = rt.next_page
                if page > MAX_PAGE_NUMBER:
                    rt.next_page = 1
                    wraps += 1
                    continue
                try:
                    items = await adapter.list_page(site, sort_key, page)
                except Exception as exc:
                    errors += 1
                    msg = str(exc) or exc.__class__.__name__
                    if errors == 1:
                        log.warning("%s: Listenseite %s fehlgeschlagen: %s", site["name"], page, msg)
                    rt.last_error = msg
                    if errors >= 2:
                        break
                    await asyncio.sleep(0.5)
                    continue
                pages_fetched += 1
                rt.last_success = time.time()
                rt.last_error = ""
                if not items:
                    if page <= 1:
                        # Seite 1 leer: nichts spielbar
                        break
                    # Listenende erreicht → wieder von vorn
                    rt.next_page = 1
                    wraps += 1
                    rt.last_refresh = time.time()
                    rt.upcoming.clear()
                    rt.upcoming_ids.clear()
                    rt.seen = 0
                    rt.pool.clear()
                    continue
                rt.next_page = page + 1
                for it in items:
                    if it.id in rt.upcoming_ids:
                        continue
                    if cap and rt.seen >= cap:
                        break
                    rt.upcoming.append(it)
                    rt.upcoming_ids.add(it.id)
                    rt.pool.append(it)
                    rt.seen += 1

            # 3) Nichts Neues gefunden → wiederholen (älteste/bereits gespielte Kandidaten freigeben)
            replay_pool = fallback if fallback else (rt.pool if cap else [])
            # Ältestes zuerst, damit die Wiederholung fair durchrotiert statt am ersten hängen zu bleiben.
            def _replay_key(it: VideoItem) -> tuple[bool, float]:
                key = self._title_key(it.title)
                times: list[float] = []
                if it.id in rt.history:
                    times.append(rt.history[it.id])
                if key and key in self.title_history:
                    times.append(self.title_history[key])
                return (bool(times), min(times) if times else 0.0)

            ordered = sorted(replay_pool, key=_replay_key)
            for it in ordered:
                if self._is_failed(rt, it.id):
                    continue
                if self._too_short(rt, it) or self._too_long(rt, it):
                    continue
                if it.uid in self.in_use:
                    continue
                rt.history.pop(it.id, None)
                key = self._title_key(it.title)
                if key:
                    self.title_history.pop(key, None)
                log.debug("%s: Wiederholung erlaubt für %s", site["name"], it.title[:60])
                return self._take(rt, it)
            return None

    def _take(self, rt: SiteRuntime, item: VideoItem) -> VideoItem:
        self.in_use.add(item.uid)
        now = time.time()
        rt.history[item.id] = now
        rt.history.move_to_end(item.id)
        self._trim_history(rt)
        key = self._title_key(item.title)
        if key:
            self._taken_titles[item.uid] = key
            self._remember_title(key, now)
        rt.failed.pop(item.id, None)
        rt.picks += 1
        self._save_history()
        return item

    # ------------------------------------------------------------------ Status
    def site_status(self, site: dict[str, Any]) -> dict[str, Any]:
        rt = self.runtime(site["id"])
        now = time.time()
        last_refresh = int(now - rt.last_refresh) if rt.last_refresh else None
        return {
            "history_count": len(rt.history),
            "queued": len(rt.upcoming),
            "next_page": rt.next_page,
            "last_refresh_age": last_refresh,
            "failed_count": len(rt.failed),
            "last_error": rt.last_error,
            "picks": rt.picks,
            "in_use": sum(1 for u in self.in_use if u.startswith(f"{site['id']}:")),
        }
