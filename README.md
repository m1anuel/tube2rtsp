# RTSP Video Channel

Turns videos from web pages into RTSP channels for a home network. A mix channel runs continuously
live and rotates through configured sites; each active site can additionally expose its own
on-demand RTSP channel. A web UI manages sites, sort orders, playback settings, background
preloading, and logs.

## Features

- **Mix channel** at `rtsp://<host>:<rtsp-port>/tube2rtsp`: plays active sites in order and switches to
  the next site after a configurable number of videos. On-demand is enabled by default and
  configurable: the mix starts on RTSP/HLS access and stops after the shared on-demand grace
  period without viewers (minutes, adjustable in 5-minute steps; applies to mix and site channels). It runs continuously live, independent of
  connected viewers.
- **Per-site channels** at `rtsp://<host>:<rtsp-port>/site-<slug>`: start on demand when a client
  connects and stop automatically after a configurable grace period without viewers.
- **Fullscreen web player** at `http://<host>:<web-port>/player` (optionally `?stream=site-<slug>`):
  HLS playback optimized for iOS Safari with a large "Next video" button; low CPU (remux only,
  no transcoding). The HLS stream is proxied through the web UI port (no extra port needed).
- **Web UI** at `http://<host>:<web-port>/`: add, edit, remove, reorder, enable, and test sites;
  choose sort orders and videos per site; view live status and logs. Available in German and
  English via the flag switcher in the top bar (choice is stored in the browser).
- **Background preload and pre-testing**: upcoming videos are resolved, downloaded, and
  validated in advance, so playback can start from a ready pool after a short remux.
- **No preconfigured sites**: a fresh installation starts with an empty site list.

## Deployment

The container image, ports, and volumes are deployment-specific:

- Publish a web UI port mapped to the internal web port, and an RTSP port mapped to the internal
  RTSP port.
- Mount a persistent configuration volume.
- Set environment variables for the internal web and RTSP ports if they differ from defaults.

Deployment templates and helper scripts are included in this repository. The helper script pulls
the image, installs the deployment template when a supported template directory is present, and
starts the container; replace image names, hosts, and volume paths with values for your
environment. Configuration data and optional private adapters are not part of the repository or
image, so restore them from a backup if you move to a new host.

The container uses the DNS servers provided by Docker/host networking (the DHCP-configured host
resolver); no custom DNS flags are set in the supplied template or helper script (`unraid/`).

## RTSP usage

Point any RTSP client or recorder at the mix channel or at a per-site channel. Replace `<host>`
and `<rtsp-port>` with your deployment values. The mix channel runs continuously while enabled
(configurable).

Video is passed through without re-encoding where possible; unsupported codecs can optionally
be converted to H.264. Resolution may change between videos; audio is normalized to stereo AAC
and adjusted to a consistent loudness (target −14 LUFS, peak-limited) so quiet videos stay
audible. The stream stays connected across videos.

## Sites and adapters

Each site has a name, a URL-friendly slug, an adapter type, a base URL, a sort order, a count of
videos before the mix switches to the next site, and an enabled switch. The test action fetches
the first list page for the selected sort order and resolves the first video.

Two generic adapters are included:

- **Custom HTML page**: list URLs per sort order with base and page placeholders, CSS selectors
  for items, links, title, and duration, and either regex patterns for the video URL on the
  detail page or resolution through an external downloader.
- **Downloader (generic)**: list URLs per sort order resolved by the downloader, with optional
  format selection and browser impersonation.

Additional private adapters can be placed in an optional adapter directory inside the
configuration volume. They are loaded at startup and are not part of the repository or image.
They provide list and resolve functions and register themselves with a label, base URL, default
sort order, and description.

## Playback behavior

- Sites rotate in order after the configured video count; failing or empty sites are skipped.
- Lists refresh on a configurable interval; recently played videos per site are skipped and a
  persistent normalized title list also skips the same video across sites / changed IDs. Both
  lists respect the configured history size ("skip played"); failed sources are retried with
  exponential backoff.
- Played videos are removed from the runtime cache and their preview image is deleted; the cache
  keeps only upcoming unplayed videos.
- Preloading keeps a configurable total number of upcoming videos along the mix rotation,
  including the following site's videos in time before a site switch. Large files are fetched in
  parallel parts when the source supports it. Unplayable entries are skipped before they reach
  playback. The ready pool has a fixed size cap and refills as videos are consumed. The web UI
  shows pool status per site.
- If the next scheduled video is not ready when it would be due, the nearest later ready video
  in the rotation is played first; the unready one stays in the pool for later.
- The pool fills after startup; slow sources may take a while until the first ready item exists.

## Settings

| Setting | Purpose |
|---|---|
| Video quality | Preferred or maximum quality |
| List refresh interval (minutes) | Automatically reload lists in the background and restart selection from the top of the chosen sort order |
| History size | Recently played videos per site to skip |
| Max videos per site (top N) | Use only the first N videos of the sort order per site and stay within them, cycling through them repeatedly (0 = unlimited, whole list) |
| Minimum video duration | Skip videos shorter than this many minutes (0 disables the filter) |
| Volume level (relative to YouTube) | All videos are normalized to the same loudness; this value shifts all of them together in dB (-20 to +20 in 0.5 steps). 0 dB = YouTube level, positive = louder, negative = quieter. Changing it rebuilds the preload pool with the new level. |
| Site rotation | Order = cycle through enabled sites in list order; Random = pick a random other enabled site after each site switch |
| Preload count | Total upcoming videos prepared in advance (finished videos already waiting in the mix queue count toward this total; nothing extra is downloaded once the configured number is ready); zero disables preloading |
| Max download speed | Global download limit in Mbit/s across preload and playback downloads (0 = unlimited); the next video to be played always loads without limit, further preloads are throttled |
| Mix channel enabled | Make the mix channel available |
| Mix channel on-demand | Start the mix only on RTSP/HLS access and stop it after the grace period without viewers |
| On-demand grace period (mix + site channels) | How long on-demand streams (mix and per-site channels) keep running without viewers before stopping, in minutes with 5-minute steps (default 5, range 5–1440) |
| Codec fallback to H.264 | Convert unsupported video codecs |
| Short-GOP for HLS | Re-encodes videos with long keyframe intervals (CPU libx264 veryfast, H.264, keyframes every 2 s) during preload for shorter HLS segments and more stable latency; higher CPU load; applies to newly prepared videos |
| LL-HLS (experimental) | Uses low-latency HLS (fMP4 parts, 200 ms) instead of classic MPEG-TS HLS; may not be supported by every TV player, takes effect after a container restart |
| RTSP port | Display only; set through the deployment environment |

## MQTT (optional, z. B. Home Assistant)

MQTT is disabled by default and is configured **only through environment variables** of the container
(credentials are never part of the repository or image). Set these in your Docker/Unraid settings:

| Variable | Default | Purpose |
|---|---|---|
| `MQTT_ENABLED` | `0` | `1` enables MQTT publishing and the next-video command |
| `MQTT_HOST` | empty | Broker host (for example your Home Assistant IP); empty keeps MQTT off |
| `MQTT_PORT` | `1883` | Broker port |
| `MQTT_USERNAME` | empty | Broker username (optional) |
| `MQTT_PASSWORD` | empty | Broker password (optional) |
| `MQTT_CLIENT_ID` | `tube2rtsp` | MQTT client id |
| `MQTT_TOPIC_PREFIX` | `tube2rtsp` | Prefix for all topics below |
| `MQTT_TLS` | `0` | `1` connects with TLS using system CA certificates |
| `MQTT_DISCOVERY` | `1` | Publishes Home Assistant discovery configs |
| `MQTT_DISCOVERY_PREFIX` | `homeassistant` | Home Assistant discovery prefix |
| `MQTT_PUBLIC_BASE_URL` | empty | Base URL of the tube2rtsp WebUI reachable from Home Assistant, e.g. `http://<tube2rtsp-host>:8080`; used for the sensor `entity_picture` preview URLs `/api/thumb/live/current` and `/api/thumb/live/next` |

Topics (with the default prefix):

- `<prefix>/status`: `online` / `offline` (retained, with Last Will).
- `<prefix>/mix/current`: retained JSON of the current video (`title`, `site`, `site_id`, `uid`,
  `duration` in seconds, `duration_seconds`, `duration_text`, `position`, `width`, `height`, `vcodec`,
  `status`, `readers`, `live`, `has_thumbnail`, `thumbnail_topic`, `updated_at`).
- `<prefix>/mix/next`: retained JSON of the next planned video (`title`, `site`, `site_id`, `uid`,
  `duration`, `duration_seconds`, `duration_text`, `state`, `phase`, `pct`, `detail`,
  `has_thumbnail`, `thumbnail_topic`, `updated_at`).
- `<prefix>/mix/current/thumbnail` and `<prefix>/mix/next/thumbnail`: retained JPEG preview image
  (binary `image/jpeg`, empty payload clears it when no preview exists).
- `<prefix>/mix/event`: non-retained JSON events (`current_changed`, `next_changed`,
  `next_video_requested`, `next_video_failed`).
- `<prefix>/mix/next/set`: command topic; publish `next` (or `1`/`true`) to switch the mix channel to
  the next video. Home Assistant discovery announces two combined sensor entities (state = title,
  attributes = duration/site/etc., preview image via `entity_picture` using `MQTT_PUBLIC_BASE_URL`)
  and one next button.

Example (placeholders only; use your own values in your deployment settings):

```yaml
environment:
  MQTT_ENABLED: "1"
  MQTT_HOST: "<your-ha-ip>"
  MQTT_PORT: "1883"
  MQTT_USERNAME: "<mqtt-user>"
  MQTT_PASSWORD: "<mqtt-password>"
  MQTT_TOPIC_PREFIX: "tube2rtsp"
```

## Web UI actions

- **Next video** on the mix channel skips the current video and continues with the next video of
  the rotation; the RTSP stream stays connected and clients keep playing without reconnecting.
- **Repeat** (toggle next to Next video) loops the current mix video until switched off; the
  stream stays connected, the rotation pauses and resumes afterwards. Preloading and processing
  of upcoming videos continue in the background while repeating.
- **Rotation chips** on the mix channel switch directly to a chosen active site; the RTSP stream
  stays connected and clients keep playing without reconnecting.
- Per site: test, reload list, next video (restarts that site's stream), stop stream, edit, delete.
  Mix and per-site channels are on demand: they start when a client connects and stop after the
  configured shared grace period without viewers (mix on-demand can be disabled separately).

## Architecture

A web backend serves the UI and API and manages configuration. A playlist scheduler handles site
rotation, history, and retries. Background preload workers download and validate upcoming
videos. Stream workers prepare each video, and a long-running publisher pushes a continuous
MPEG-TS stream to an RTSP server. A short slate and filler loop keep the stream alive while no
real video is ready. Temporary downloads and cache files are cleaned automatically.

## Limitations

- Publicly accessible sources only; DRM-protected streams are not supported.
- Some sites use browser challenges; page fetching uses browser-like TLS fingerprints. Layout
  changes can break selectors or patterns; use the adapter test action.
- Only use content you are allowed to access and record on your own network.
- The repository and image contain no site lists or private adapters; those live only in the
  configuration volume.
