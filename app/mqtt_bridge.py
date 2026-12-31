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
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import time
from typing import Any, Awaitable, Callable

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
    def _publish(self, topic: str, payload: str, retain: bool = False, qos: int = 1) -> None:
        client = self._client
        if client is None or not self._connected:
            return
        with contextlib.suppress(Exception):
            client.publish(topic, payload, qos=qos, retain=retain)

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
        button_cfg = {
            **common,
            "name": "Nächstes Video",
            "unique_id": "tube2rtsp_mix_next_button",
            "command_topic": self._command_topic,
            "payload_press": "next",
            "icon": "mdi:skip-next",
        }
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
            current = {
                "title": str(cur.get("title") or ""),
                "site": str(cur.get("site_name") or ""),
                "site_id": str(cur.get("site_id") or ""),
                "uid": str(cur.get("uid") or ""),
                "duration": cur.get("duration"),
                "position": cur.get("position"),
                "width": cur.get("width"),
                "height": cur.get("height"),
                "vcodec": str(cur.get("vcodec") or ""),
                "status": str(mix.get("status") or ""),
                "readers": int(mix.get("readers") or 0),
                "live": bool(mix.get("live")),
                "updated_at": now,
            }
            cur_key = (
                "video", current["uid"], current["title"], current["site"],
                current["status"], current["readers"], current["live"],
            )
        else:
            current = {
                "title": "",
                "site": "",
                "site_id": "",
                "uid": "",
                "duration": None,
                "position": None,
                "width": None,
                "height": None,
                "vcodec": "",
                "status": str(mix.get("status") or "idle"),
                "readers": int(mix.get("readers") or 0),
                "live": bool(mix.get("live")),
                "updated_at": now,
            }
            cur_key = ("none", current["status"], current["readers"], current["live"])
        upcoming = mix.get("upcoming") or []
        nxt = upcoming[0] if upcoming else {}
        if nxt:
            next_video = {
                "title": str(nxt.get("title") or ""),
                "site": str(nxt.get("site_name") or ""),
                "site_id": str(nxt.get("site_id") or ""),
                "uid": str(nxt.get("uid") or ""),
                "duration": nxt.get("duration"),
                "state": str(nxt.get("state") or ""),
                "phase": str(nxt.get("phase") or ""),
                "pct": nxt.get("pct"),
                "detail": str(nxt.get("detail") or ""),
                "updated_at": now,
            }
            next_key = (
                next_video["uid"], next_video["title"], next_video["site"],
                next_video["state"], next_video["phase"],
            )
        else:
            next_video = {
                "title": "", "site": "", "site_id": "", "uid": "", "duration": "",
                "state": "", "phase": "", "pct": None, "detail": "", "updated_at": now,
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
