FROM python:3.12-slim-bookworm

LABEL org.opencontainers.image.title="tube2rtsp" \
      org.opencontainers.image.description="Spielt Videos von Videowebseiten als RTSP-Stream ab (dauerhaft laufender Mix-Kanal, On-Demand-Seitenkanäle, WebUI, Vorladen, Lautheitsanpassung)" \
      org.opencontainers.image.source="https://github.com/m1anuel/tube2rtsp" \
      org.opencontainers.image.url="https://github.com/m1anuel/tube2rtsp"

ARG TARGETARCH=amd64
ARG MEDIAMTX_VERSION=v1.23.0

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    CONFIG_DIR=/config \
    RTSP_PORT=8554 \
    WEBUI_PORT=8080 \
    TZ=Europe/Berlin

RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        ffmpeg ca-certificates curl tini fonts-dejavu-core \
    && rm -rf /var/lib/apt/lists/*

# MediaMTX (RTSP-Server) als statisches Binary
RUN set -eux; \
    arch="${TARGETARCH:-amd64}"; \
    curl -fsSL "https://github.com/bluenviron/mediamtx/releases/download/${MEDIAMTX_VERSION}/mediamtx_${MEDIAMTX_VERSION}_linux_${arch}.tar.gz" | tar -xz -C /tmp; \
    install -m 0755 /tmp/mediamtx /usr/local/bin/mediamtx; \
    rm -rf /tmp/mediamtx /tmp/LICENSE /tmp/mediamtx.yml

WORKDIR /app

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app
COPY scripts ./scripts

RUN mkdir -p /config/cache

EXPOSE 8080 8554
VOLUME ["/config"]

HEALTHCHECK --interval=30s --timeout=5s --start-period=25s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/api/health', timeout=4)" || exit 1

ENTRYPOINT ["/usr/bin/tini", "--"]
CMD ["python", "-m", "app.main"]
