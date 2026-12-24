# Raspberry Pi Photobooth

A self-hosted photobooth built with Flask. Runs on a Raspberry Pi with a camera
module, or on any laptop/desktop using a webcam for development. Captures photos,
applies vintage frame themes, optionally uploads to Cloudflare R2, and displays
a real-time live show on a second screen.

## Features

- **Guest kiosk flow** — full-screen start screen → pick a background → 5-second countdown → review / retake → QR to share
- **Live MJPEG preview** — camera feed in the browser
- **Background replacement** — Green Screen (chroma-key) or AI Remove (rembg); admin picks up to 3 backgrounds guests may choose from
- **Photo frame themes** — Classic polaroid (script label + date), Birthday, Vintage
- **Events** — create, edit and switch between named events (e.g. "Smith Wedding"); photos are tagged to the active event, and each event has its own private link, photo label, start screen and backgrounds
- **Event PIN** — every event has a guest PIN; guests enter it before they can see the event's photos
- **Gallery** — clean photo grid with a full-screen viewer; admins can select photos or delete all of an event's photos in one go
- **Live Show page** — full-screen 3×2 grid for a second screen, auto-cycles with new photos
- **QR code** — shown after each capture and on the Live Show page; links to the active event
- **Cloudflare R2 upload** — photos stored in the cloud, with a local-only mode and one-click bulk upload for later
- **Decorative event themes** — 10 colour palettes for Christmas, Wedding, Halloween, etc.
- **Admin panel** — every setting in the browser, including `.env` editing, protected by an admin PIN

## Pages

| URL                  | Description                                                      |
|----------------------|------------------------------------------------------------------|
| `/`                  | Main photobooth UI — full-screen kiosk flow: start screen → background → countdown → review/retake → QR share (also at `/booth`) |
| `/classic`           | Previous single-page UI — preview, background picker, capture button |
| `/gallery`           | Photo gallery (24 per page, full-screen viewer; admins can select and delete) |
| `/live-show`         | Full-screen slideshow for a second display                       |
| `/photo/<file>`      | Single photo detail with download                                |
| `/admin`             | Settings panel                                                   |
| `/login`             | Operator PIN pad (when `ADMIN_PIN` is set)                       |
| `/event/<id>/unlock` | Guest PIN pad for an event's photos                              |

`/gallery` and `/live-show` accept `?event=evt_abc123` (and `?date=YYYY-MM-DD`).
When an event is active the app redirects to include it automatically.
`/gallery?all=1` shows every photo.

## Quick Start

### Requirements

- Python 3.11+
- [uv](https://docs.astral.sh/uv/) package manager
- Webcam (development) or Raspberry Pi camera module (Pi)
- Laptops with a MIPI camera (e.g. Intel IPU6): `sudo apt install gstreamer1.0-libcamera`
  — see [Camera Fallback](#camera-fallback)

### Run locally (development)

```bash
git clone <repo-url>
cd photobooth
uv sync
cp .env.example .env        # optional — leave R2 vars empty for local-only mode
uv run flask --app app:create_app run --host 0.0.0.0 --port 5000
```

Open `http://localhost:5000` in your browser.

### Run on Raspberry Pi

```bash
sudo apt install python3-picamera2 python3-gpiozero
cp .env.example .env
./setup-pi.sh
uv run flask --app app:create_app run --host 0.0.0.0 --port 5000
```

`setup-pi.sh` runs `uv sync` and writes a `.pth` file so the uv venv can import
the apt-installed `picamera2` and `gpiozero` (it detects the Python version
automatically). Re-run it after any `uv sync` that recreates the venv.

For kiosk / autostart:

```bash
uv run gunicorn "app:create_app()" --bind 0.0.0.0:5000 --workers 1 --threads 4
```

## Configuration

All settings can be changed live from the **Admin** page at `/admin`.
For R2 credentials and server settings, either copy `.env.example` to `.env` and
fill it in, or use **Admin → System** — changes are written to `.env` directly from the browser. Restart the
app after changing R2 credentials.

### Environment Variables

| Variable               | Required | Description                                   |
|------------------------|----------|-----------------------------------------------|
| `R2_ACCOUNT_ID`        | No       | Cloudflare account ID                         |
| `R2_ACCESS_KEY_ID`     | No       | R2 API token access key                       |
| `R2_SECRET_ACCESS_KEY` | No       | R2 API token secret                           |
| `R2_BUCKET_NAME`       | No       | R2 bucket name                                |
| `R2_PUBLIC_URL`        | No       | Public URL of bucket (no trailing slash)      |
| `SHARE_SITE_URL`       | No       | URL of the share site (no trailing slash)     |
| `PHOTOSLIDE_URL`       | No       | Optional gallery link in the header           |
| `ADMIN_PIN`            | Recommended | 4–12 digit PIN for the admin page          |
| `SHARE_PIN_SECRET`     | No          | Lets the photo website check event PINs (same value as the Worker's secret) |
| `FLASK_ENV`            | No       | `production` or `development`                 |
| `FLASK_RUN_HOST`       | No       | Bind address (default `0.0.0.0`)              |
| `FLASK_RUN_PORT`       | No       | Port (default `5000`)                         |
| `REMBG_MODEL`          | No       | rembg model (default `u2net`; `u2netp` is faster on a Pi) |
| `LIBCAMERA_SOFTISP_MODE` | No     | `cpu` (default) or `gpu` — libcamera debayer mode for the GStreamer camera tier |

All R2 variables are optional. When omitted the app runs in **local-only mode**
automatically — photos are saved to disk and served from `/photos/<path>`.

## Admin Settings

The admin page has five sections in the sidebar:

| Page           | What's there                                                             |
|----------------|--------------------------------------------------------------------------|
| **Event**      | Create / edit / activate / stop events, copy share links; photo label (per event, with a default) |
| **Booth**      | Start screen background and the up-to-3 backgrounds guests can pick (both per event); background removal mode; image library uploads |
| **Sharing**    | QR code link; cloud upload on/off (+ bulk upload and index rebuild); date filter |
| **Appearance** | Colour theme (Dark / White / Luxury / Black Rose); gallery decoration (Christmas, Wedding, …) |
| **System**     | Admin PIN, Cloudflare R2 credentials, links and server settings — saved to `.env` |

## Event Management

Events let you run separate photobooth sessions and give each group their own
private gallery.

**Workflow:**

1. Go to **Admin → Event**, enter a name, date and **guest PIN** (4–8 digits,
   required), and optionally a photo label. Click **Create event**. The event is
   activated immediately — all photos taken while it's active are tagged to it.
   Write the PIN down: it's stored scrambled, so it can't be shown again later
   (you can set a new one).
2. Click **Copy Link** to get a shareable URL like
   `http://192.168.1.x:5000/live-show?event=evt_abc123`, or let guests scan the
   QR code on the booth.
3. Tell guests the PIN. They enter it once per device and then see only their
   event's photos.
4. Use **Edit** on an event row to change its name, date, photo label or PIN.
5. When the event is over, click **Stop**, or create a new event (which
   activates automatically and deactivates the previous one).

**Per-event settings:** the photo label, the start screen background and the guest
backgrounds are saved on the active event. When no event is active the defaults
are used.

**QR code behaviour:**

- When an event is active the QR on the Live Show page and the QR shown after
  each capture both link to the event.
- If no **QR code link** base is configured in admin, the QR uses the Pi's own
  address (`http://<host>/live-show?event=evt_abc123`).

## Gallery

`/gallery` shows the active event's photos in a grid; click one for a full-screen
viewer (arrow keys or swipe, Download). When logged in as admin you also get:

- a dropdown to switch between events or **All photos**
- a trash icon on each photo, and **Select** mode to delete several at once
- **Delete all N** — removes every photo in the current view (all pages, not just
  the one on screen), from the device and from R2

Every delete asks for confirmation first.

## Photo Storage

### Cloud mode (Admin → Sharing → Cloud upload: on)
Photos are uploaded to a Cloudflare R2 bucket under `YYYY-MM-DD/photo_*.jpg`.
When an event is active the post-capture QR encodes the event link. When no event
is active, a per-photo share QR is generated pointing at `SHARE_SITE_URL/?f=<key>`.

### Local mode (Cloud upload: off)
Photos are saved to `templates/photos/YYYY-MM-DD/` and served by the app at
`/photos/<date>/<filename>`. Use **Admin → Sharing → Maintenance → Upload** to
bulk-push them to R2 later.

## Camera Fallback

1. **picamera2** — Raspberry Pi camera module
2. **GStreamer (`libcamerasrc`, then `pipewiresrc`)** — laptop cameras that only
   work through libcamera, such as Intel IPU6 MIPI sensors. Requires
   `gstreamer1.0-libcamera` (or `gstreamer1.0-pipewire`).
3. **cv2.VideoCapture(0)** — USB webcam or standard UVC laptop camera
4. **Synthetic test pattern** — Pillow-generated "No Camera Connected" image

The first tier that actually delivers a frame is used; the startup log says which
one (e.g. `GStreamer libcamerasrc started (1280x720)`).

### Troubleshooting: "No Camera Connected"

- **Laptop with Intel IPU6 / MIPI camera:** `cv2` can't read these cameras. Install
  the GStreamer plugin and restart the app:
  ```bash
  sudo apt install gstreamer1.0-libcamera
  ```
  Test it on its own with:
  ```bash
  LIBCAMERA_SOFTISP_MODE=cpu gst-launch-1.0 libcamerasrc ! videoconvert ! autovideosink
  ```
  libcamera's GPU debayer fails on some drivers (e.g. NVIDIA) and silently
  produces no frames, so the app forces CPU mode by default.
- **Camera in use:** only one program can hold the camera. Close other video apps
  and restart the Flask server (it does not reload on its own).
- **Pi camera:** check `sudo apt install python3-picamera2` and that
  `setup-pi.sh` has been run.

## Physical Button (Pi)

Connect a momentary push button to **GPIO pin 17** (and GND). The app detects
`gpiozero` at startup and registers a capture trigger — same as pressing the
on-screen button.

## Security

Set **`ADMIN_PIN`** (4–12 digits) in `.env` — or under **Admin → Environment
Configuration → Security** — to protect the admin page and every settings change
or deletion. Operators get a PIN pad at `/login`; from the booth, tap the
top-left corner 4 times to reach it. Guests can still take photos, retake their
own last photo, and view the gallery and live show.

- Without a PIN, settings are open to anyone on the network and admin shows a warning.
- R2 keys and the PIN are never sent back to the browser.
- Five wrong PINs lock login for 60 seconds.
- To remove the PIN, delete `ADMIN_PIN` from `.env` and restart.

The PIN keeps guests out of settings; it is not a substitute for keeping the booth
on a trusted network.

### Event PINs

Each event has a guest PIN. Guests who open the event's gallery, live show or a
photo page — by link or QR — get a PIN pad first; their device then stays
unlocked for 12 hours. Five wrong PINs lock that device out for 60 seconds.

- The booth always shows each guest their own photo on the review/share screens.
- Protected events' photos are left out of the date and "All photos" views until
  unlocked. An operator logged in with the admin PIN sees everything.
- PINs are stored as a keyed hash (keyed with `instance/secret_key`), never as
  plain text — the copy of `events.json` synced to R2 doesn't reveal them.
- Set an admin PIN too: without one, anyone can open Settings and change an
  event's PIN.
- **Photo website:** the photoshow site asks for the same PIN through its gallery
  Worker. Set **Admin → System → Website PIN secret** (Generate), put the same
  value in the Worker, then re-enter each event's PIN (badge: "Website ✓").
  Full steps: `photoshow/worker/README.md`. Until the bucket's public r2.dev
  access is turned off, anyone with a photo's exact R2 link can still open it.
- Events created before this feature have no PIN until you set one with **Edit**.

## Development Notes

- `uv sync` installs all Python dependencies into `.venv/`
- `rembg` (AI background removal) is included in `pyproject.toml` and installs on
  all platforms. If the model weights aren't downloaded yet, the first AI capture
  will be slow while rembg fetches them.
- `picamera2` and `gpiozero` are **system packages** — install via `apt` on Pi,
  not via `uv`. `setup-pi.sh` wires them into the venv.
- Settings survive reboots: on startup the app pulls all `templates/data/*.json`
  files from R2 (when configured) so admin settings persist across redeployments.
- Event records are stored in `templates/data/events.json` (synced to R2).
  Photo-to-event associations are stored in SQLite (`event_id` column on the
  `photos` table).
