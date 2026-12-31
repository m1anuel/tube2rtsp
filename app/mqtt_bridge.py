"""Optionale MQTT-Anbindung (Home Assistant): aktuelles/nächstes Video + Nächstes-Befehl.

Konfiguration ausschließlich über Umgebungsvariablen (keine Zugangsdaten im Image/Repo):
  MQTT_ENABLED=1
  MQTT_HOST=<broker-host>
  MQTT_PORT=1883
  MQTT_USERNAME=<user>          (optional)
  MQTT_PASSWORD=<passwort>      (optional)
  MQTT_CLIENT_ID=tube2rtsp      (optional)
  MQTT_TOPIC_PREFIX=tube2rtsp   (optional)
  MQTT_TLS=0                    (optional, 1 = TLS mit System-CAs)
  MQTT_DISCOVERY=1              (optional, 0 = keine HA-Discovery-Configs)
  MQTT_DISCOVERY_PREFIX=homeassistant
  MQTT_PUBLIC_BASE_URL=http://<tube2rtsp-host>:8080  (für entity_picture in HA)
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import time
from typing import Any, Awaitable, Callable

from .playout import thumb_exists, thumb_path
from .scheduler import parse_duration_seconds
from .util import fmt_duration

log = logging.getLogger("tube2rtsp.mqtt")


def _env_bool(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return str(raw).strip().lower() in ("1", "true", "yes", "on", "ja")


def _json(payload: Any) -> str:
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))


class MqttBridge:
    """Veröffentlicht Status per MQTT und verarbeitet den Nächstes-Video-Befehl.

    Nutzt paho-mqtt im eigenen Netzwerk-Thread; Callbacks werden sicher auf den
    asyncio-Eventloop der Anwendung gelegt.
    """

    def __init__(
        self,
        status_provider: Callable[[], Awaitable[dict[str, Any]]],
        command_handler: Callable[[], Awaitable[dict[str, Any]]],
        version: str = "",
    ) -> None:
        self.status_provider = status_provider
        self.command_handler = command_handler
        self.version = version
        self.enabled = _env_bool("MQTT_ENABLED", False)
        self.host = os.environ.get("MQTT_HOST", "").strip()
        self.port = int(os.environ.get("MQTT_PORT", "1883") or 1883)
        self.username = os.environ.get("MQTT_USERNAME", "").strip()
        self.password = os.environ.get("MQTT_PASSWORD", "")
        self.client_id = os.environ.get("MQTT_CLIENT_ID", "tube2rtsp").strip() or "tube2rtsp"
        self.topic_prefix = (os.environ.get("MQTT_TOPIC_PREFIX", "tube2rtsp").strip() or "tube2rtsp").strip("/")
        self.tls = _env_bool("MQTT_TLS", False)
        self.discovery = _env_bool("MQTT_DISCOVERY", True)
        self.discovery_prefix = (
            os.environ.get("MQTT_DISCOVERY_PREFIX", "homeassistant").strip() or "homeassistant"
        ).strip("/")
        self.public_base_url = os.environ.get("MQTT_PUBLIC_BASE_URL", "").strip().rstrip("/")
        self._base = self.topic_prefix
        self._mix = f"{self._base}/mix"
        self._command_topic = f"{self._mix}/next/set"
        self._client: Any = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._task: asyncio.Task | None = None
        self._stop_event: asyncio.Event | None = None
        self._active = False
        self._connected = False
        self._force_publish = False
        self._last_current: dict[str, Any] | None = None
        self._last_next: dict[str, Any] | None = None
        self._last_current_key: tuple[Any, ...] | None = None
        self._last_next_key: tuple[Any, ...] | None = None
        self._last_current_thumb = ""
        self._last_next_thumb = ""
        self._retain = True

    # ------------------------------------------------------------------ Lebenszyklus
    async def start(self) -> None:
        if not self.enabled:
            log.info("MQTT deaktiviert (MQTT_ENABLED=1 + MQTT_HOST setzen zum Aktivieren)")
            return
        if not self.host:
            log.warning("MQTT aktiviert, aber MQTT_HOST ist leer – MQTT bleibt aus")
            return
        try:
            import paho.mqtt.client as mqtt
        except Exception as exc:
            log.warning("MQTT: paho-mqtt nicht verfügbar (%s)", exc)
            return
        self._loop = asyncio.get_running_loop()
        self._stop_event = asyncio.Event()
        try:
            client = mqtt.Client(
                mqtt.CallbackAPIVersion.VERSION2,
                client_id=self.client_id,
                protocol=mqtt.MQTTv311,
                clean_session=True,
            )
        except Exception:
            # Fallback für ältere paho-Versionen
            client = mqtt.Client(client_id=self.client_id, protocol=mqtt.MQTTv311, clean_session=True)
        if self.username:
            client.username_pw_set(self.username, self.password or None)
        if self.tls:
            try:
                client.tls_set()
            except Exception as exc:
                log.warning("MQTT: TLS konnte nicht initialisiert werden (%s)", exc)
        client.will_set(f"{self._base}/status", "offline", qos=1, retain=True)
        client.on_connect = self._on_connect
        client.on_disconnect = self._on_disconnect
        client.on_message = self._on_message
        self._client = client
        try:
            client.connect_async(self.host, self.port, keepalive=60)
            client.loop_start()
        except Exception as exc:
            log.warning("MQTT: Verbindungsstart zu %s:%s fehlgeschlagen (%s)", self.host, self.port, exc)
            self._client = None
            return
        self._active = True
        self._task = asyncio.create_task(self._state_loop(), name="mqtt-state")
        log.info(
            "MQTT aktiviert: Broker %s:%s, Präfix '%s', Discovery %s",
            self.host, self.port, self._base,
            f"an ({self.discovery_prefix})" if self.discovery else "aus",
        )

    async def stop(self) -> None:
        if not self._active and self._client is None:
            return
        self._stop_event and self._stop_event.set()
        if self._task is not None and not self._task.done():
            self._task.cancel()
            with contextlib.suppress(BaseException):
                await self._task
            self._task = None
        client = self._client
        self._client = None
        self._active = False
        if client is not None:
            with contextlib.suppress(Exception):
                client.publish(f"{self._base}/status", "offline", qos=1, retain=True)
            await asyncio.sleep(0.15)
            with contextlib.suppress(Exception):
                client.disconnect()
            with contextlib.suppress(Exception):
                client.loop_stop()
        log.info("MQTT beendet")

    # ------------------------------------------------------------------ paho-Callbacks (Netzwerk-Thread)
    def _on_connect(self, client: Any, userdata: Any, flags: Any, reason_code: Any, properties: Any = None) -> None:
        ok = reason_code == 0
        if not ok and hasattr(reason_code, "is_failure"):
            ok = not bool(reason_code.is_failure)
        if not ok:
            log.warning("MQTT: Verbindung zu %s:%s abgelehnt (%s)", self.host, self.port, reason_code)
            return
        self._connected = True
        self._force_publish = True
        log.info("MQTT: verbunden mit %s:%s", self.host, self.port)
        with contextlib.suppress(Exception):
            client.publish(f"{self._base}/status", "online", qos=1, retain=self._retain)
        self._publish_discovery(client)
        with contextlib.suppress(Exception):
            client.subscribe(self._command_topic, qos=1)

    def _on_disconnect(self, client: Any, userdata: Any, disconnect_flags: Any = None,
                       reason_code: Any = None, properties: Any = None) -> None:
        was = self._connected
        self._connected = False
        if was and self._active:
            log.warning("MQTT: Verbindung getrennt (%s) – paho verbindet automatisch neu", reason_code)

    def _on_message(self, client: Any, userdata: Any, msg: Any) -> None:
        topic = str(getattr(msg, "topic", ""))
        if topic != self._command_topic:
            return
        try:
            payload = bytes(getattr(msg, "payload", b"") or b"").decode("utf-8", "replace").strip()
        except Exception:
            payload = ""
        if payload.lower() in ("0", "false", "off", "no", "aus"):
            return
        loop = self._loop
        if loop is None or loop.is_closed():
            return
        with contextlib.suppress(RuntimeError):
            asyncio.run_coroutine_threadsafe(self._handle_next_command(payload), loop)

    async def _handle_next_command(self, payload: str) -> None:
        try:
            result = await self.command_handler()
            ok = bool(result.get("ok", True)) if isinstance(result, dict) else True
            log.info("MQTT: Befehl 'nächstes Video' empfangen -> ok=%s", ok)
            self._publish_event({
                "event": "next_video_requested" if ok else "next_video_failed",
                "payload": payload[:100],
                "result": result if isinstance(result, dict) else {},
                "time": round(time.time(), 3),
            })
            if ok:
                self._force_publish = True
        except Exception as exc:
            log.exception("MQTT: Nächstes-Video-Befehl fehlgeschlagen")
            self._publish_event({
                "event": "next_video_failed",
                "payload": payload[:100],
                "error": str(exc),
                "time": round(time.time(), 3),
            })

    # ------------------------------------------------------------------ Veröffentlichen
    def _publish(self, topic: str, payload: str | bytes, retain: bool = False, qos: int = 1) -> None:
        client = self._client
        if client is None or not self._connected:
            return
        with contextlib.suppress(Exception):
            client.publish(topic, payload, qos=qos, retain=retain)

    @staticmethod
    def _thumb_bytes(uid: str) -> bytes:
        if not uid:
            return b""
        try:
            path = thumb_path(uid)
            if path.is_file():
                data = path.read_bytes()
                if data:
                    return data
        except OSError:
            pass
        return b""

    def _publish_event(self, event: dict[str, Any]) -> None:
        self._publish(f"{self._mix}/event", _json(event), retain=False, qos=1)

    def _publish_discovery(self, client: Any) -> None:
        if not self.discovery:
            return
        device = {
            "identifiers": ["tube2rtsp"],
            "name": "tube2rtsp",
            "manufacturer": "tube2rtsp",
            "model": "RTSP Video Channel",
        }
        if self.version:
            device["sw_version"] = self.version
        common = {
            "availability_topic": f"{self._base}/status",
            "payload_available": "online",
            "payload_not_available": "offline",
            "device": device,
        }
        # Kombinierte Sensor-Entitäten: Zustand = Videotitel, Attribute = Dauer/Site/usw.,
        # Vorschaubild über entity_picture (live-Endpunkt des WebUI-Ports).
        current_cfg = {
            **common,
            "name": "Aktuelles Video",
            "unique_id": "tube2rtsp_mix_current",
            "state_topic": f"{self._mix}/current",
            "value_template": "{{ value_json.title | default('') }}",
            "json_attributes_topic": f"{self._mix}/current",
            "icon": "mdi:play-circle",
        }
        next_cfg = {
            **common,
            "name": "Nächstes Video",
            "unique_id": "tube2rtsp_mix_next",
            "state_topic": f"{self._mix}/next",
            "value_template": "{{ value_json.title | default('') }}",
            "json_attributes_topic": f"{self._mix}/next",
            "icon": "mdi:skip-next-circle",
        }
        if self.public_base_url:
            current_cfg["entity_picture"] = f"{self.public_base_url}/api/thumb/live/current"
            next_cfg["entity_picture"] = f"{self.public_base_url}/api/thumb/live/next"
        button_cfg = {
            **common,
            "name": "Nächstes Video",
            "unique_id": "tube2rtsp_mix_next_button",
            "command_topic": self._command_topic,
            "payload_press": "next",
            "icon": "mdi:skip-next",
        }
        # Frühere getrennte Bild-/Vorschaubild-Entitäten aus Home Assistant entfernen.
        for old_topic in (
            f"{self.discovery_prefix}/image/tube2rtsp_mix_current/config",
            f"{self.discovery_prefix}/image/tube2rtsp_mix_next/config",
            f"{self.discovery_prefix}/image/tube2rtsp_mix_current_thumbnail/config",
            f"{self.discovery_prefix}/image/tube2rtsp_mix_next_thumbnail/config",
        ):
            with contextlib.suppress(Exception):
                client.publish(old_topic, b"", qos=1, retain=True)
        for component, object_id, cfg in (
            ("sensor", "tube2rtsp_mix_current", current_cfg),
            ("sensor", "tube2rtsp_mix_next", next_cfg),
            ("button", "tube2rtsp_mix_next_button", button_cfg),
        ):
            topic = f"{self.discovery_prefix}/{component}/{object_id}/config"
            with contextlib.suppress(Exception):
                client.publish(topic, _json(cfg), qos=1, retain=True)

    def publish_now(self, status: dict[str, Any] | None = None) -> None:
        """Sofort veröffentlichen (z. B. nach Befehlen); sonst erledigt das der Poll-Loop."""
        self._force_publish = True
        if status is not None:
            self._publish_from_status(status)

    def _publish_from_status(self, status: dict[str, Any]) -> None:
        mix = status.get("mix") or {}
        now = round(time.time(), 3)
        cur = mix.get("current") or {}
        if cur and not cur.get("system"):
            cur_uid = str(cur.get("uid") or "")
            try:
                cur_dur_s: float | None = (
                    float(cur.get("duration")) if cur.get("duration") is not None else None
                )
            except (TypeError, ValueError):
                cur_dur_s = None
            cur_has_thumb = bool(cur_uid and thumb_exists(cur_uid))
            current = {
                "title": str(cur.get("title") or ""),
                "site": str(cur.get("site_name") or ""),
                "site_id": str(cur.get("site_id") or ""),
                "uid": cur_uid,
                "duration": cur.get("duration"),
                "duration_seconds": round(cur_dur_s, 2) if cur_dur_s is not None else None,
                "duration_text": fmt_duration(cur_dur_s) if cur_dur_s and cur_dur_s > 0 else "",
                "position": cur.get("position"),
                "width": cur.get("width"),
                "height": cur.get("height"),
                "vcodec": str(cur.get("vcodec") or ""),
                "status": str(mix.get("status") or ""),
                "readers": int(mix.get("readers") or 0),
                "live": bool(mix.get("live")),
                "has_thumbnail": cur_has_thumb,
                "thumbnail_topic": f"{self._mix}/current/thumbnail",
                "updated_at": now,
            }
            cur_key = (
                "video", current["uid"], current["title"], current["site"],
                current["status"], current["readers"], current["live"], cur_has_thumb,
            )
        else:
            cur_uid = ""
            cur_has_thumb = False
            current = {
                "title": "",
                "site": "",
                "site_id": "",
                "uid": "",
                "duration": None,
                "duration_seconds": None,
                "duration_text": "",
                "position": None,
                "width": None,
                "height": None,
                "vcodec": "",
                "status": str(mix.get("status") or "idle"),
                "readers": int(mix.get("readers") or 0),
                "live": bool(mix.get("live")),
                "has_thumbnail": False,
                "thumbnail_topic": f"{self._mix}/current/thumbnail",
                "updated_at": now,
            }
            cur_key = ("none", current["status"], current["readers"], current["live"])
        upcoming = mix.get("upcoming") or []
        nxt = upcoming[0] if upcoming else {}
        if nxt:
            nxt_uid = str(nxt.get("uid") or "")
            raw_dur = nxt.get("duration")
            nxt_dur_s = parse_duration_seconds(raw_dur)
            nxt_has_thumb = bool(nxt_uid and thumb_exists(nxt_uid))
            next_video = {
                "title": str(nxt.get("title") or ""),
                "site": str(nxt.get("site_name") or ""),
                "site_id": str(nxt.get("site_id") or ""),
                "uid": nxt_uid,
                "duration": raw_dur if raw_dur is not None else "",
                "duration_seconds": round(float(nxt_dur_s), 2) if nxt_dur_s is not None else None,
                "duration_text": (
                    fmt_duration(nxt_dur_s) if nxt_dur_s is not None else str(raw_dur or "")
                ),
                "state": str(nxt.get("state") or ""),
                "phase": str(nxt.get("phase") or ""),
                "pct": nxt.get("pct"),
                "detail": str(nxt.get("detail") or ""),
                "has_thumbnail": nxt_has_thumb,
                "thumbnail_topic": f"{self._mix}/next/thumbnail",
                "updated_at": now,
            }
            next_key = (
                next_video["uid"], next_video["title"], next_video["site"],
                next_video["state"], next_video["phase"], nxt_has_thumb,
            )
        else:
            nxt_uid = ""
            nxt_has_thumb = False
            next_video = {
                "title": "", "site": "", "site_id": "", "uid": "",
                "duration": "", "duration_seconds": None, "duration_text": "",
                "state": "", "phase": "", "pct": None, "detail": "",
                "has_thumbnail": False,
                "thumbnail_topic": f"{self._mix}/next/thumbnail",
                "updated_at": now,
            }
            next_key = ("none",)
        if not self._connected:
            return
        force = self._force_publish
        if force or cur_key != self._last_current_key:
            self._publish(f"{self._mix}/current", _json(current), retain=True, qos=1)
            if self._last_current_key is not None and cur_key != self._last_current_key:
                self._publish_event({
                    "event": "current_changed",
                    "current": current,
                    "previous": self._last_current or {},
                    "time": now,
                })
            self._last_current_key = cur_key
            self._last_current = current
        cur_thumb_uid = cur_uid if cur_has_thumb else ""
        if force or cur_thumb_uid != self._last_current_thumb:
            self._publish(
                f"{self._mix}/current/thumbnail",
                self._thumb_bytes(cur_thumb_uid), retain=True, qos=1,
            )
            self._last_current_thumb = cur_thumb_uid
        if force or next_key != self._last_next_key:
            self._publish(f"{self._mix}/next", _json(next_video), retain=True, qos=1)
            if self._last_next_key is not None and next_key != self._last_next_key:
                self._publish_event({
                    "event": "next_changed",
                    "next": next_video,
                    "previous": self._last_next or {},
                    "time": now,
                })
            self._last_next_key = next_key
            self._last_next = next_video
        nxt_thumb_uid = nxt_uid if nxt_has_thumb else ""
        if force or nxt_thumb_uid != self._last_next_thumb:
            self._publish(
                f"{self._mix}/next/thumbnail",
                self._thumb_bytes(nxt_thumb_uid), retain=True, qos=1,
            )
            self._last_next_thumb = nxt_thumb_uid
        if force:
            self._force_publish = False

    async def _state_loop(self) -> None:
        while True:
            try:
                status = await self.status_provider()
                self._publish_from_status(status)
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("MQTT: Status konnte nicht veröffentlicht werden")
            assert self._stop_event is not None
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(self._stop_event.wait(), timeout=2.0)
