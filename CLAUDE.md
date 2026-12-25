# Raspberry Pi Photobooth

Flask app that runs on a Raspberry Pi (or any machine for development). Controls
the camera, applies photo frame themes, optionally uploads photos to Cloudflare R2,
generates a QR code, and displays a live MJPEG preview. Includes a full admin UI,
a gallery with bulk delete, a single-photo detail page, and a full-screen live-show display.

## Tech Stack

| Layer      | Library                                 |
|------------|-----------------------------------------|
| Web        | Flask 3                                 |
| Camera     | picamera2 (Pi, via apt) / GStreamer libcamera / cv2 fallback |
| Upload     | boto3 (Cloudflare R2, S3-compatible)    |
| QR code    | qrcode[pil]                             |
| Streaming  | opencv-python-headless (MJPEG frames)   |
| Themes     | Pillow compositing                      |
| BG removal | rembg (U2Net AI) / OpenCV HSV chroma-key|
| Database   | SQLAlchemy 2 + SQLite                   |
| GPIO       | gpiozero (optional, pin 17, via apt)    |
| Config     | python-dotenv                           |
| Packaging  | uv (`package = false`)                  |

## Routes

### Pages

| Method | Path                    | Description                                                         |
|--------|-------------------------|---------------------------------------------------------------------|
| GET    | `/`                     | Main UI — full-screen guest step flow (kiosk); also at `/booth`     |
| GET    | `/classic`              | Previous single-page UI — live preview, background picker, capture  |
| GET    | `/admin`                | Settings — events, label, removal mode, QR URL, online access, theme|
| GET    | `/gallery`              | Photo gallery (24 per page, lightbox; admin: select / delete all); auto-redirects to active event; `?all=1` shows everything |
| GET    | `/live-show`            | Full-screen live display — 3 × 2 photo wall (latest top-left) + QR pop-up; auto-redirects to active event|
| GET    | `/photo/<path:filename>`| Single-photo detail page with download button                       |
| GET    | `/gallery/download`     | ZIP of every photo in a scope (`?event=` / `?all=1` / `?date=`; none → active event). Public |

Both `/gallery` and `/live-show` accept `?event=evt_abc123` and `?date=YYYY-MM-DD`
query parameters. When an event is active and no filter is in the URL, both routes
redirect automatically to include `?event=<active-id>`.

### API

| Method | Path                            | Description                                                      |
|--------|---------------------------------|------------------------------------------------------------------|
| GET    | `/video_feed`                   | MJPEG stream (multipart/x-mixed-replace)                         |
| POST   | `/capture`                      | Trigger capture → theme → upload → QR; returns JSON              |
| GET    | `/themes`                       | JSON list of available photo frame themes                        |
| GET    | `/backgrounds`                  | JSON list of uploaded background images                          |
| POST   | `/backgrounds/upload`           | Upload a new background image                                    |
| DELETE | `/backgrounds/<id>`             | Delete a background image                                        |
| GET    | `/backgrounds/<id>/color`       | Dominant colour of a background                                  |
| GET    | `/photos/<path:filename>`       | Serve a locally-stored photo (used when online access is off)    |
| GET    | `/api/photos`                   | JSON array of photos; accepts `?event=` or `?date=` filter       |
| GET    | `/api/events`                   | List all event records (admin)                                   |
| GET    | `/api/events/active`            | Public: `{id, name}` of the active event, or null                |
| GET/POST | `/login`                      | Operator PIN pad (only when `ADMIN_PIN` is set)                  |
| GET    | `/logout`                       | End admin session                                                |
| POST   | `/api/events`                   | Create event `{name, date, label?}` — activates immediately      |
| POST   | `/api/events/<id>/activate`     | Set event as active (deactivates all others)                     |
| POST   | `/api/events/deactivate`        | Deactivate all events (no active event)                          |
| PATCH  | `/api/events/<id>`              | Edit event `{name?, date?, label?}`; also updates its `event_photos/<id>.json` |
| DELETE | `/api/events/<id>`              | Delete event (must be inactive first)                            |
| DELETE | `/api/photos/<path:filename>`   | Delete photo from SQLite, local disk, and R2                     |
| POST   | `/api/photos/bulk-delete`       | Admin: `{filenames:[…]}` or `{all:true, event?|date?}` → `{deleted, failed}` |
| GET    | `/api/start-screen`             | Public: start-screen background `{background, url, scope, event_name}` |
| GET    | `/api/booth-backgrounds`        | Public: backgrounds guests may pick `{backgrounds, scope, event_name, max}` |
| POST   | `/api/booth-backgrounds`        | Set them (`{"backgrounds": [ids]}`, max 3) for active event or default |
| POST   | `/api/start-screen`             | Set it (`{"background": "<bg id>" \| "none"}`) for active event or default |
| GET    | `/api/countdown`                | Public: `{seconds, choices}` — booth countdown length (default 5) |
| POST   | `/api/countdown`                | Set it (`{"seconds": 3\|5\|7\|10\|15}`)                         |
| GET    | `/api/event`                    | Get current decorative event type                                |
| POST   | `/api/event`                    | Set decorative event type                                        |
| GET    | `/api/label`                    | Photo label `{text, own, default, scope, event_name}`            |
| POST   | `/api/label`                    | Set label for active event (blank → use default) or the default  |
| GET    | `/api/qr-url`                   | Get QR code base URL                                             |
| POST   | `/api/qr-url`                   | Set QR code base URL                                             |
| GET    | `/api/ui-theme`                 | Get active UI theme                                              |
| POST   | `/api/ui-theme`                 | Set UI theme                                                     |
| GET    | `/api/date-filter`              | Get active date filter (`{"date":"YYYY-MM-DD"}` or null)         |
| POST   | `/api/date-filter`              | Set date filter (`{"date":"YYYY-MM-DD"}` or `null`)              |
| GET    | `/api/online-access`            | Get online access setting + R2 config status                     |
| POST   | `/api/online-access`            | Enable/disable cloud upload (`{"enabled": true/false}`)          |
| POST   | `/api/bulk-upload`              | Upload all local photos to R2                                    |
| GET    | `/api/removal-mode`             | Get background removal mode + rembg availability                 |
| POST   | `/api/removal-mode`             | Set removal mode (`{"mode": "greenscreen" \| "ai" \| "regular" \| "choose"}`) |
| GET    | `/api/env`                      | Read current `.env` values (all editable keys)                   |
| POST   | `/api/env`                      | Write key/value pairs to `.env` and reload                       |
| GET    | `/qr-image`                     | Serve QR code as PNG; encodes event link when event is active    |
| GET    | `/status`                       | JSON of the last capture result                                  |
| GET    | `/capabilities`                 | JSON of available features (`{"rembg": true/false}`)             |

**Admin PIN (`auth.py`).** When `ADMIN_PIN` is set, a `before_request` hook
requires a logged-in session (`/login` PIN pad, 12 h, `SameSite=Lax`) for `/admin`,
`GET /api/env`, `GET /api/events`, and every non-GET route except `/capture` and
`DELETE /api/photos/…`. Guests may delete only the photo they just took, using the
single-use `delete_token` returned by `/capture` (15 min TTL, not stored in
`/status`). Login is rate-limited (5 failures → 60 s lockout per IP). Session key
lives in `instance/secret_key` (or `SECRET_KEY` env). With `ADMIN_PIN` empty,
everything is open and admin shows a warning. `GET /api/env` never returns
`R2_ACCESS_KEY_ID`, `R2_SECRET_ACCESS_KEY` or `ADMIN_PIN`; a blank value on save
keeps the stored one. Photo keys are validated by `safe_photo_path()`
(`YYYY-MM-DD/photo_*.jpg`, must resolve inside `templates/photos/`) before deletion.

`/capture` accepts JSON body: `{ "theme": "classic", "background": "none" }`.
Removal mode is read server-side from `removal_mode.json` — not sent by the client.

`/api/photos` filter priority: `?event=` > `?date=` > server-side date filter.

## Environment Variables

Stored in `.env` at the repo root. Editable via Admin → System without restarting — changes to R2/share-site credentials
require a restart to fully take effect.

| Variable               | Description                                          |
|------------------------|------------------------------------------------------|
| `R2_ACCOUNT_ID`        | Cloudflare account ID (from R2 dashboard)            |
| `R2_ACCESS_KEY_ID`     | R2 API token access key                              |
| `R2_SECRET_ACCESS_KEY` | R2 API token secret                                  |
| `R2_BUCKET_NAME`       | R2 bucket name                                       |
| `R2_PUBLIC_URL`        | Public base URL of bucket (no trailing slash)        |
| `SHARE_SITE_URL`       | URL of the deployed share site (no trailing slash)   |
| `PHOTOSLIDE_URL`       | Optional gallery link shown in the header            |
| `ADMIN_PIN`            | 4–12 digit PIN protecting admin + all changes        |
| `FLASK_ENV`            | `production` or `development`                        |
| `FLASK_RUN_HOST`       | Bind address (default `0.0.0.0`)                     |
| `FLASK_RUN_PORT`       | Port (default `5000`)                                |
| `REMBG_MODEL`          | rembg model (default `u2net`); not in `_ENV_KEYS`    |
| `LIBCAMERA_SOFTISP_MODE` | `cpu` (default) / `gpu` for the GStreamer tier; not in `_ENV_KEYS` |

`.env.example` lists every key with blank values.

All R2 variables are optional — if `R2_ACCOUNT_ID` is missing the app runs in
local-only mode automatically.

## Installation & Run

### Development (Windows / Mac / Linux — uses webcam or test pattern)

```bash
uv sync
cp .env.example .env   # fill in real values, or leave R2 vars empty for local-only
uv run flask --app app:create_app run --host 0.0.0.0 --port 5000
```

### Raspberry Pi

picamera2 and gpiozero are **not** in pyproject.toml (system libraries only).
Install them via apt, then run the setup script:

```bash
sudo apt install python3-picamera2 python3-gpiozero
cp .env.example .env
./setup-pi.sh
uv run flask --app app:create_app run --host 0.0.0.0 --port 5000
```

`setup-pi.sh` runs `uv sync` and writes a `.pth` file that exposes
`/usr/lib/python3/dist-packages` inside the venv (detects the Python version
automatically, so it works across Pi OS releases). Re-run it after any `uv sync`
that wipes the venv.

> **Why the `.pth` file?** uv isolates its venv from system site-packages.
> On Raspberry Pi OS, apt packages land in `/usr/lib/python3/dist-packages`
> (not the standard `site-packages`), so even `--system-site-packages` doesn't
> expose them. The `.pth` file adds that path permanently without being removed
> by `uv sync`.

For kiosk / autostart use gunicorn:

```bash
uv run gunicorn "app:create_app()" --bind 0.0.0.0:5000 --workers 1 --threads 4
```

## Camera Fallback Tiers

1. **picamera2** — Pi camera module; stills via `switch_mode_and_capture_file`.
   Preview frames are captured as `RGB888` (which picamera2 stores as BGR in
   memory) and flipped to RGB before being handed to Pillow.
2. **USB webcam** — first `uvcvideo` device under `/sys/class/video4linux` that
   delivers a frame, opened via cv2 with MJPEG at 1280×720. Checked before
   GStreamer because libcamerasrc also picks up UVC webcams and may choose an
   uncompressed 4K mode that never delivers frames.
3. **GStreamer subprocess** — `gst-launch-1.0 libcamerasrc` (then `pipewiresrc`)
   piping JPEGs to stdout; a reader thread splits frames on SOI/EOI markers.
   For libcamera-only cameras (e.g. Intel IPU6 MIPI sensors) that cv2 can't read.
   Needs `gstreamer1.0-libcamera`. Sets `LIBCAMERA_SOFTISP_MODE=cpu` by default
   because libcamera's GPU (EGL) debayer fails on NVIDIA and yields no frames.
   Stills are the latest preview JPEG. Only used if a frame arrives within 8 s.
4. **cv2.VideoCapture(0)** — USB webcam or UVC laptop camera; only used if
   `read()` returns a frame (raw IPU6 nodes open but don't deliver frames)
5. **Synthetic test pattern** — rendered by Pillow (no hardware / CI)

## Event Management

Events associate photos with a named session and generate a private gallery link.

- Events are stored in `templates/data/events.json` (array, newest first), synced to R2.
- Only one event can be active at a time. Creating a new event deactivates the previous one.
- Every photo captured while an event is active has its `event_id` stored in SQLite.
- The share link for an event is `http://<host>/live-show?event=<id>`. Guests who open
  that link see only photos tagged to that event — no cross-event leakage.
- The post-capture QR and the live-show QR both encode the event link when an event is active.
- If no QR URL base is configured in admin, `/qr-image` auto-uses `{request.url_root}live-show`.

## Online Access & Storage

Toggled in Admin → Sharing → **Cloud upload**.

- **Yes (enabled):** photos uploaded to R2 after capture; `photos.json` updated.
  QR target priority: event link (if active + QR URL set) > per-photo share URL > date link.
  If the upload fails, the photo is saved locally and the result includes `upload_error`.
- **No (disabled):** photos saved only to `templates/photos/YYYY-MM-DD/`; served
  locally via `/photos/<path>`. Use **Sharing → Maintenance → Upload** in
  admin to bulk-push them to R2 later (`POST /api/bulk-upload`).

### Cloud → local sync

Each event's photo list lives in R2 at `data/event_photos/<id>.json`. Photos taken on
another device (e.g. the Pi) are in R2 but not in this machine's SQLite, so
`_sync_photos_from_cloud()` (app.py) copies those indexes locally and adds a `Photo`
row (R2 public URL, timestamp parsed from `photo_YYYYMMDD_HHMMSS.jpg`) for every
missing key. Runs at startup (all events) and, throttled to once per 30 s per scope,
when `/gallery?event=` / `?all=1` or `/api/photos?event=` (live show) is requested.
Add-only: never deletes rows, files or cloud objects. Needs `R2_PUBLIC_URL`.

**Index writes merge with the cloud.** The Pi and other devices write the same
`event_photos/<id>.json`; `_update_event_index()` re-reads the R2 copy and applies
only its change (add / remove / rename), so one device no longer drops the other's
photos (the old code uploaded its whole local copy). Used by capture, delete,
event edit and *Rebuild index*.

**Orphan recovery** (startup sync only): photos in R2 that no index lists are found
via a bucket listing. Their event comes from this device's SQLite row, else the
object's `event-id` metadata (set by `upload_photo()` since this change); known →
re-added to that event's index, unknown → shown with no event (under *All photos*).

## Background Removal

Set in Admin → Booth → **Background removal** (applies to all captures).

| Mode          | How it works                                           |
|---------------|--------------------------------------------------------|
| `greenscreen` | OpenCV HSV chroma-key — requires a physical green screen |
| `ai`          | rembg U2Net model — works on any background, slower   |
| `regular`     | No removal — photo kept as taken; the booth skips the background picker (`/api/booth-backgrounds` returns `removal_mode`) and `/capture` ignores any `background` |
| `choose`      | Booth asks each guest (`#screen-mode`): **Green Screen** → normal background step, **Regular Picture** → `background: "none"`. Captures use `greenscreen`. Skipped (regular) if no backgrounds are allowed |

If `ai` is selected but rembg is unavailable, the app falls back to `greenscreen`
automatically at capture time.

## Photo Frame Themes

Applied after capture, before upload, via Pillow compositing in `themes.py`.

| ID         | Name      | Effect                                                      |
|------------|-----------|-------------------------------------------------------------|
| `none`     | Original  | No modification                                             |
| `classic`  | Classic   | White polaroid border (wider at bottom, label + date)       |
| `birthday` | Birthday  | Rainbow stripe border                                       |
| `vintage`  | Vintage   | Sepia + reduced contrast + warm brown border                |

To add a theme: add a function in `themes.py`, register in `THEMES`, add button +
CSS in `templates/index.html`.

**Photo label is per event.** `_photo_label(app, event)` in `app.py` returns the event's
`label` if set, else `label.json`. Captures use the active event's label (passed to
`apply_theme(..., label=)`); `/gallery` and `/live-show` use the `?event=` event's label;
the booth start title follows `/api/start-screen`'s `label`.

The classic caption is two lines: the label in Pacifico (script, auto-shrinks to
fit) and the date in letter-spaced Montserrat SemiBold. Fonts are bundled in
`static/fonts/` (OFL licences alongside) so output doesn't depend on system fonts.
To use different fonts, drop `label.ttf` and/or `date.ttf` into `static/fonts/`.

## Decorative Event Types

Selected in Admin → Appearance → **Gallery decoration**. Controls gallery/live-show background
pattern, colour palette (`gallery.css` `body.event-*` overrides), and header emoji.
Separate from event records — this is purely cosmetic.

| Key              | Label           |
|------------------|-----------------|
| `default`        | Default         |
| `christmas`      | Christmas       |
| `birthday`       | Birthday        |
| `graduation`     | Graduation      |
| `wedding`        | Wedding         |
| `girls_birthday` | Girl's Birthday |
| `boys_birthday`  | Boy's Birthday  |
| `new_years`      | New Year's      |
| `halloween`      | Halloween       |
| `fourth_of_july` | 4th of July     |

To add: add key to `_VALID_EVENTS` in `app.py`, add `body.event-<key>` block in
`gallery.css`, add icon in `gallery.html` + `live-show.html`, add button + swatch
in `admin.html` / `admin.css`.

## UI Themes

Selected in Admin → Appearance → **Colour theme**. Controls colour palette via CSS custom properties in `main.css`.

| Key          | Description                 |
|--------------|-----------------------------|
| `dark`       | Dark grey (default)         |
| `white`      | Clean white                 |
| `luxury`     | Black with gold accents     |
| `black-rose` | Dark with rose-pink accents |

To add a theme: add `body.theme-<key>` block in `main.css`, add key to
`_VALID_UI_THEMES` in `app.py`, add button + swatch in `admin.html` / `admin.css`.

## Settings Persistence (data files)

All settings stored as JSON in `templates/data/` and synced to `data/<filename>`
in R2 on every save. On startup the app restores all files from R2 so settings
survive Pi reboots.

| File                  | Contents                                                        |
|-----------------------|-----------------------------------------------------------------|
| `events.json`         | `[{id, name, date, active, created_at, label, start_background, booth_backgrounds}, …]` (newest first) |
| `start_screen.json`   | `{ "background": "<bg id>", "backgrounds": [ids] }` — start screen + booth backgrounds when no event active |
| `event.json`          | `{ "event": "default" }` — decorative event type               |
| `label.json`          | `{ "text": "PHOTOBOOTH" }` — default label (events without their own) |
| `ui_theme.json`       | `{ "theme": "dark" }`                                           |
| `qr_url.json`         | `{ "url": "" }` — QR base URL                                   |
| `date_filter.json`    | `{ "date": "YYYY-MM-DD" }` or `{ "date": null }`                |
| `online_access.json`  | `{ "enabled": true }`                                           |
| `removal_mode.json`   | `{ "mode": "greenscreen" }`                                     |
| `countdown.json`      | `{ "seconds": 5 }` — booth countdown (3, 5, 7, 10 or 15)        |
| `photos.json`         | `["YYYY-MM-DD/photo_….jpg", …]` (newest first)                  |

## R2 Storage Layout

```
<bucket>/
├── data/
│   ├── events.json
│   ├── event.json
│   ├── label.json
│   ├── ui_theme.json
│   ├── qr_url.json
│   ├── date_filter.json
│   ├── online_access.json
│   ├── removal_mode.json
│   ├── photos.json
│   └── qr_codes/
│       └── qr_event_<id>.png   ← one per event
└── YYYY-MM-DD/
    └── photo_YYYYMMDD_HHMMSS.jpg
```

`photos.json` entries and the SQLite `filename` column store the full key
(e.g. `2024-06-01/photo_20240601_143022.jpg`).

## Live Show Page (`/live-show`)

`live-show.html` + `live-show.css` + `live-show.js` (no Bootstrap; `main.css` theme
and `gallery.css` decoration palette supply the colours). Fits the viewport, no scrolling.

- **Layout:** slim top bar (event label, **QR code** button, pulsing LIVE pill, photo
  count) · 3 × 2 photo wall: newest top-left (slot 0, "Latest" badge), 5 cycling. The QR button opens a
  pop-up of `/qr-image` (tap / Esc / 60 s closes); only rendered when there's a QR.
  Portrait / ≤ 1000 px and phones: 2 columns × 3 rows.
  Phones (≤ 640 px, i.e. guests who scanned the QR): no QR button, and a
  "Download your photos" button → `/gallery?event=`.
- **Slot 0:** newest photo, polled every 3 s; on a new capture it fades in with an
  accent glow and a "Latest · 2 min ago" badge (JS pins it to the photo corner).
- **Tiles:** cycle through the rest in batches (one per tile), every 15 s; with
  too few photos the spare tiles show a dashed "Your photo here" placeholder.
  Tile count comes from the DOM (`#photo-grid .slot`), so adding a slot just works.
- Clicking a photo opens `SHARE_SITE_URL/?f=…`, or `/photo/<file>` if unset.
- Kiosk: nav links + fullscreen button and the cursor hide after 3 s without mouse movement.
- **Event filter**: `?event=evt_abc123` (or `?date=`) is passed to `/api/photos`.
  When an active event exists and no filter is given, the route auto-redirects.

## Gallery Page (`/gallery`)

`gallery.html` + `gallery-page.css` + `gallery-page.js` (no Bootstrap; `gallery.css`
still loaded for the decorative event palette). Scope priority: `?event=` > `?all=1`
> `?date=` > server date filter. Lists every photo of the event stored in the cloud, including ones taken on other
devices (see *Cloud → local sync*). **Download all N** (everyone) → `/gallery/download?<scope>`: streamed ZIP (stored, no
compression), photos read from local disk, else R2 (`iter_r2_object`), else the public URL;
a photo that can't be fetched is skipped. Clicking a photo opens a lightbox (←/→, swipe, Esc,
Download). Admin only: scope dropdown (each event / All photos), hover trash, **Select**
mode (bottom bar: select all on page, delete selected) and **Delete all N** — deletes
every photo in the current scope (all pages) via `POST /api/photos/bulk-delete`, which
rewrites event indexes and `photos.json` once. All deletes go through a confirm dialog.

## Guest Step Flow (`/`, also `/booth`)

The main guest page (the old single-page UI is at `/classic`, `templates/index.html`): `templates/booth.html`, `static/css/booth.css`,
`static/js/booth.js`. One full-screen `<section class="screen">` is visible at a
time, selected by `body[data-screen]`.

`start → [mode] → background → countdown → processing → review → share → thanks → start`

(`mode` — green screen or regular picture — only appears when removal mode is `choose`.)

- **Start:** the background chosen in Admin → Start Screen (active event's
  `start_background`, else `start_screen.json` default; theme-colour glow if none),
  "Tap anywhere to start". Re-checked every 30 s and on each return to start.
  Tapping enters fullscreen + requests a screen wake lock.
  Bottom-right links (`.start-links`, taps don't start the flow): **Live show**
  (`/live-show`, new tab) and **QR code** (pop-up of `/qr-image`; 204 → "no QR code yet"
  message; tap / Esc / 60 s closes).
- **Background:** tiles from `/api/booth-backgrounds` — only the (max 3) backgrounds
  ticked in Admin → Booth Backgrounds. 0 ticked → picker skipped, no background;
  1 ticked → picker skipped, that one used; 2–3 → picker shown.
  The event's start-screen background is pre-selected (shown first, "★ Event"
  badge) and re-selected for every new guest; falls back to `none` if deleted.
- **Countdown:** ring (length from Admin → Booth → Countdown, `/api/countdown`, default 5 s) + random pose prompt, generated beeps/shutter (WebAudio),
  white flash, then `POST /capture`.
- **Review:** Keep or Retake (max 2). Retake calls `DELETE /api/photos/<file>`.
- **Share:** photo + QR (`qr_url` from the capture result); auto-advances after 30 s.
- Idle timeouts return to start (background 60 s; review auto-keeps after 30 s).
- One `<img id="preview">` carries `/video_feed` and is moved between screens; the
  stream is stopped on the start screen.
- Operator access: 4 taps in the top-left corner within 2 s → `/admin`.
- Tunables (`COUNTDOWN_SECS`, `MAX_RETAKES`, `PROMPTS`, …) are at the top of `booth.js`.

## Admin Page (`/admin`)

Sidebar + card layout (`admin.html`, `admin.css`, Inter font, no Bootstrap). Five
pages switched client-side by URL hash (`#event`, `#booth`, `#sharing`,
`#appearance`, `#system`); all sections stay in the DOM, so `admin.js` loads
everything once. Sidebar shows the active event (`/api/events/active`).

| Page           | Cards                                                                 |
|----------------|-----------------------------------------------------------------------|
| **Event**      | Events (create / edit name+date+label inline / activate / stop / copy link) · Photo label (active event's, else default)           |
| **Booth**      | Start screen · Guest backgrounds (max 3) · Background removal · Countdown · Image library (upload) |
| **Sharing**    | QR code link · Cloud upload (+ collapsible Maintenance: bulk upload, rebuild index) · Date filter |
| **Appearance** | Colour theme (UI theme) · Gallery decoration (decorative event type)  |
| **System**     | Security (Admin PIN) · Cloudflare R2 · Links · Server — one "Save system settings" button writes `.env` |

Element IDs used by `admin.js` are unchanged from the old single-column layout.

## File Layout

```
photobooth/               ← repo root
├── app.py                Flask app factory + routes + GPIO listener
├── camera.py             Camera class + mjpeg_generator()
├── themes.py             Pillow frame compositing
├── uploader.py           R2 upload, photos.json update, data file sync
├── qr_generator.py       QR PNG generation (file and in-memory)
├── auth.py               Admin PIN login, route protection, retake tokens, safe photo paths
├── models.py             SQLAlchemy Photo model (+ event_id column) + init_db()
├── backgrounds.py        Background image management + rembg wrapper
├── pyproject.toml        uv project — dependencies
├── .env                  Runtime secrets (gitignored)
├── .env.example          Template for .env (committed)
├── setup-pi.sh           Pi setup: uv sync + .pth for apt packages
├── start-photobooth.sh   Desktop launcher: start server in background (logs/), open browser
├── stop-photobooth.sh    Stop the server started by start-photobooth.sh
├── photobooth.db         SQLite database (gitignored)
├── templates/
│   ├── booth.html        Main guest UI — full-screen step flow (kiosk), served at /
│   ├── index.html        Previous single-page UI, served at /classic
│   ├── admin.html        Settings page
│   ├── gallery.html      Photo gallery: grid, lightbox, admin select / delete all
│   ├── live-show.html    Full-screen live display
│   ├── photo.html        Single-photo detail view
│   ├── login.html        Operator PIN pad (admin login)
│   └── data/             Persisted settings JSON files (incl. events.json)
├── static/
│   ├── css/
│   │   ├── main.css          Shared variables + header + UI themes
│   │   ├── booth.css         Guest step-flow styles (/)
│   │   ├── index.css         Classic page styles (/classic)
│   │   ├── admin.css         Admin page styles (incl. event record rows)
│   │   ├── gallery.css       Event theme palettes (gallery, live show, photo page)
│   │   ├── gallery-page.css  Gallery page layout: grid, lightbox, selection, dialog
│   │   └── live-show.css     Live-show layout: top bar, photo wall, QR pop-up
│   ├── js/
│   │   ├── booth.js          Guest step flow: screens, countdown, retake, share (/)
│   │   ├── index.js          Classic page capture flow (/classic)
│   │   ├── admin.js          Settings save/load, event management, background upload
│   │   ├── live-show.js      Live-show polling, cycling tiles, kiosk idle (reads ?event= / ?date=)
│   │   └── gallery-page.js   Gallery lightbox, selection mode, bulk delete
│   ├── backgrounds/          Uploaded background images
│   └── qr_codes/             Generated QR PNGs (gitignored)
└── photos/                   Captured JPEGs (gitignored, local-only mode)
```
