#!/bin/bash
# Installer/updater for the container and its deployment template.
set -euo pipefail

IMAGE="${IMAGE:-ghcr.io/m1anuel/tube2rtsp:latest}"
TEMPLATE_URL="${TEMPLATE_URL:-https://raw.githubusercontent.com/m1anuel/tube2rtsp/main/unraid/my-tube2rtsp.xml}"
TEMPLATE_DIR="${TEMPLATE_DIR:-/boot/config/plugins/dockerMan/templates-user}"
NAME="${NAME:-tube2rtsp}"
APPDATA="${APPDATA:-/mnt/user/appdata/tube2rtsp}"
WEBUI="${WEBUI_PORT:-8080}"
RTSP="${RTSP_PORT:-8554}"

# Install or update the deployment template when the host provides a template directory.
if mkdir -p "$TEMPLATE_DIR" 2>/dev/null && curl -fsSL "$TEMPLATE_URL" -o "$TEMPLATE_DIR/my-${NAME}.xml" 2>/dev/null; then
  echo "Deployment template installed: $TEMPLATE_DIR/my-${NAME}.xml"
else
  echo "Deployment template not installed (template directory unavailable)."
fi

mkdir -p "$APPDATA"
docker pull "$IMAGE"
docker rm -f "$NAME" >/dev/null 2>&1 || true
docker run -d \
  --name "$NAME" \
  --restart unless-stopped \
  --dns 1.1.1.1 \
  --dns 8.8.8.8 \
  --label "net.unraid.docker.managed=dockerman" \
  --label "net.unraid.docker.webui=http://[IP]:[PORT:8080]/" \
  --label "net.unraid.docker.icon=https://raw.githubusercontent.com/m1anuel/tube2rtsp/main/icon.png" \
  -p "${WEBUI}:8080" \
  -p "${RTSP}:8554" \
  -e "WEBUI_PORT=8080" \
  -e "RTSP_PORT=8554" \
  -v "${APPDATA}:/config" \
  "$IMAGE"
echo "Container updated from ${IMAGE}."
echo "Web UI: http://<host-ip>:${WEBUI}/   RTSP: rtsp://<host-ip>:${RTSP}/mix"
