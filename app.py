import datetime
import json
import logging
import os
import re
import threading
import time
import urllib.request
import zipfile
from pathlib import Path

from dotenv import dotenv_values, load_dotenv, set_key
from PIL import Image as PILImage
from flask import Flask, Response, jsonify, redirect, render_template, request, session
from werkzeug.utils import secure_filename

from auth import consume_delete_token, init_auth, is_admin, issue_delete_token, safe_photo_path
from camera import Camera, mjpeg_generator
import secrets

from models import Photo, init_db
from qr_generator import generate_qr, generate_qr_bytes
from backgrounds import (
    apply_background, apply_background_ai, background_list,
    delete_background, get_dominant_color, rembg_available, save_background,
)
from themes import apply_theme, theme_list
from uploader import (
    delete_from_r2, download_data_file, iter_r2_object, list_r2_keys, photo_event_tag,
    update_photos_json,
    upload_bytes_to_r2, upload_data_file, upload_photo,
)

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# Module-level singletons — one camera + one DB session factory per process
_camera: Camera | None = None
_Session = None
_last_status: dict = {}
_capture_lock = threading.Lock()


_ENV_KEYS = (
    "R2_ACCOUNT_ID", "R2_ACCESS_KEY_ID", "R2_SECRET_ACCESS_KEY",
    "R2_BUCKET_NAME", "R2_PUBLIC_URL", "SHARE_SITE_URL",
    "PHOTOSLIDE_URL", "FLASK_ENV", "FLASK_RUN_HOST", "FLASK_RUN_PORT",
    "ADMIN_PIN",
)
# Never sent back to the browser; an empty value on save means "keep current"
_SECRET_ENV_KEYS = {"R2_ACCESS_KEY_ID", "R2_SECRET_ACCESS_KEY", "ADMIN_PIN"}

_VALID_EVENTS = {
    "default", "christmas", "birthday", "graduation", "wedding",
    "girls_birthday", "boys_birthday", "new_years", "halloween",
    "fourth_of_july",
}

_VALID_UI_THEMES = {"dark", "white", "luxury", "black-rose"}

_DATA_FILES = ("event.json", "label.json", "ui_theme.json", "qr_url.json", "date_filter.json", "online_access.json", "removal_mode.json", "events.json", "start_screen.json", "countdown.json")
# photos.json is intentionally excluded — it's rebuilt via /api/rebuild-photos-json
# rather than blindly restored from R2, which could re-introduce deleted entries.


def _data_dir(app: Flask) -> Path:
    return Path(app.root_path) / "templates" / "data"


def _sync_to_r2(filename: str, content: str) -> None:
    """Best-effort upload of a data JSON file to R2. Never raises."""
    if not os.environ.get("R2_ACCOUNT_ID"):
        return
    try:
        upload_data_file(filename, content.encode())
    except Exception:
        logger.warning("Could not sync %s to R2", filename, exc_info=True)


def _restore_data_from_r2(app: Flask) -> None:
    """On startup, pull the latest settings from R2 and overwrite local copies."""
    if not os.environ.get("R2_ACCOUNT_ID"):
        return
    data_dir = _data_dir(app)
    for filename in _DATA_FILES:
        try:
            content = download_data_file(filename)
            if content:
                (data_dir / filename).write_bytes(content)
                logger.info("Restored %s from R2", filename)
        except Exception:
            logger.warning("Could not restore %s from R2", filename, exc_info=True)


def _rebuild_photos_json(app: Flask) -> list:
    """Rebuild photos.json from all event_photos/*.json files, write locally, and sync to R2."""
    event_photos_dir = _data_dir(app) / "event_photos"
    seen: set[str] = set()
    keys: list[str] = []
    for f in sorted(event_photos_dir.glob("*.json")):
        try:
            data = json.loads(f.read_text())
            for key in data.get("photos", []):
                if key not in seen:
                    seen.add(key)
                    keys.append(key)
        except Exception:
            logger.warning("Could not read %s while rebuilding photos.json", f)
    keys.sort(reverse=True)
    body = json.dumps(keys, indent=2)
    (_data_dir(app) / "photos.json").write_text(body)
    logger.info("photos.json rebuilt from event_photos — %d entries", len(keys))
    if os.environ.get("R2_ACCOUNT_ID"):
        try:
            upload_bytes_to_r2("data/photos.json", body.encode(), "application/json")
        except Exception:
            logger.warning("Failed to sync photos.json to R2", exc_info=True)
    return keys


def _delete_photo_files(app: Flask, filename: str) -> None:
    """Remove a photo from SQLite, local disk, and R2. Does not touch event indexes."""
    local_path = safe_photo_path(Path(app.root_path) / "templates" / "photos", filename)
    if local_path is None:
        raise ValueError(f"Invalid photo filename: {filename!r}")

    with _Session() as session:
        photo = session.query(Photo).filter_by(filename=filename).first()
        if photo:
            session.delete(photo)
            session.commit()

    if local_path.exists():
        local_path.unlink()
        try:
            local_path.parent.rmdir()  # remove date dir if now empty
        except OSError:
            pass

    if os.environ.get("R2_ACCOUNT_ID"):
        try:
            delete_from_r2(filename)
        except Exception:
            logger.warning("Failed to delete %s from R2", filename, exc_info=True)


def _delete_photo(app: Flask, filename: str) -> None:
    """Full delete: files + all event_photos indexes + photos.json rebuild."""
    _delete_photo_files(app, filename)
    _prune_event_indexes(app, {filename})
    _rebuild_photos_json(app)


def _delete_photos(app: Flask, filenames: list[str]) -> tuple[list[str], list[str]]:
    """Delete many photos; event indexes and photos.json are rewritten once at the end.

    Returns (deleted, failed).
    """
    deleted: list[str] = []
    failed: list[str] = []
    for name in dict.fromkeys(filenames):  # de-duplicate, keep order
        try:
            _delete_photo_files(app, name)
            deleted.append(name)
        except Exception:
            logger.warning("Bulk delete failed for %r", name, exc_info=True)
            failed.append(name)
    if deleted:
        _prune_event_indexes(app, set(deleted))
        _rebuild_photos_json(app)
    return deleted, failed


def _prune_event_indexes(app: Flask, filenames: set[str]) -> None:
    """Remove *filenames* from every data/event_photos/*.json (local + R2)."""
    event_photos_dir = _data_dir(app) / "event_photos"
    for f in event_photos_dir.glob("*.json"):
        try:
            photos = json.loads(f.read_text()).get("photos", [])
            if not filenames.intersection(photos):
                continue
            # Merge with the cloud copy so other devices' photos survive
            _update_event_index(app, f.stem, remove=filenames)
        except Exception:
            logger.warning("Could not update %s while deleting photos", f, exc_info=True)


def _photo_scope_query(session, event_id: str | None, date: str | None):
    """Photo query for a gallery scope: an event, one day, or everything."""
    q = session.query(Photo)
    if event_id:
        return q.filter(Photo.event_id == event_id)
    if date:
        d     = datetime.date.fromisoformat(date)
        start = datetime.datetime(d.year, d.month, d.day)
        return q.filter(Photo.timestamp >= start, Photo.timestamp < start + datetime.timedelta(days=1))
    return q


class _ZipStream:
    """Write-only file object that collects bytes for a streamed response."""
    def __init__(self):
        self.chunks: list[bytes] = []
        self.pos = 0

    def write(self, b) -> int:
        self.chunks.append(bytes(b))
        self.pos += len(b)
        return len(b)

    def tell(self) -> int:
        return self.pos

    def flush(self) -> None:
        pass

    def take(self) -> bytes:
        out, self.chunks = b"".join(self.chunks), []
        return out


def _photo_bytes(app: Flask, photo: dict):
    """Yield a photo's bytes: local file if present, else R2, else its public URL."""
    local = safe_photo_path(Path(app.root_path) / "templates" / "photos", photo["filename"])
    if local is not None and local.exists():
        with open(local, "rb") as f:
            while chunk := f.read(256 * 1024):
                yield chunk
        return
    if os.environ.get("R2_ACCOUNT_ID"):
        yield from iter_r2_object(photo["filename"])
        return
    if photo["r2_url"].startswith("http"):
        with urllib.request.urlopen(photo["r2_url"], timeout=30) as resp:
            while chunk := resp.read(256 * 1024):
                yield chunk
        return
    raise FileNotFoundError(photo["filename"])


def _zip_photos(app: Flask, photos: list[dict]):
    """Stream a ZIP of *photos* (stored, not compressed — JPEGs don't shrink)."""
    out = _ZipStream()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_STORED) as zf:
        for photo in photos:
            name = Path(photo["filename"]).name
            try:
                # Whole photo first, so a failed fetch can't leave a broken entry
                data = b"".join(_photo_bytes(app, photo))
            except Exception:
                logger.warning("Download all: skipped %s", photo["filename"], exc_info=True)
                continue
            info = zipfile.ZipInfo(name, date_time=_photo_time_from_key(name).timetuple()[:6])
            zf.writestr(info, data)
            yield out.take()
    yield out.take()


def _get_event(app: Flask) -> str:
    try:
        data = json.loads((_data_dir(app) / "event.json").read_text())
        return data.get("event", "default")
    except Exception:
        return "default"


def _set_event(app: Flask, event: str) -> None:
    content = json.dumps({"event": event})
    (_data_dir(app) / "event.json").write_text(content)
    _sync_to_r2("event.json", content)


def _get_ui_theme(app: Flask) -> str:
    try:
        data = json.loads((_data_dir(app) / "ui_theme.json").read_text())
        return data.get("theme", "dark")
    except Exception:
        return "dark"


def _set_ui_theme(app: Flask, theme: str) -> None:
    content = json.dumps({"theme": theme})
    (_data_dir(app) / "ui_theme.json").write_text(content)
    _sync_to_r2("ui_theme.json", content)


def _get_qr_url(app: Flask) -> str:
    try:
        data = json.loads((_data_dir(app) / "qr_url.json").read_text())
        return data.get("url", "")
    except Exception:
        return ""


def _set_qr_url(app: Flask, url: str) -> None:
    content = json.dumps({"url": url})
    (_data_dir(app) / "qr_url.json").write_text(content)
    _sync_to_r2("qr_url.json", content)


# Seconds the booth counts down before taking the photo
_COUNTDOWN_CHOICES = (3, 5, 7, 10, 15)
_DEFAULT_COUNTDOWN = 5


def _get_countdown(app: Flask) -> int:
    try:
        secs = json.loads((_data_dir(app) / "countdown.json").read_text()).get("seconds")
        return secs if secs in _COUNTDOWN_CHOICES else _DEFAULT_COUNTDOWN
    except Exception:
        return _DEFAULT_COUNTDOWN


def _set_countdown(app: Flask, seconds: int) -> None:
    content = json.dumps({"seconds": seconds})
    (_data_dir(app) / "countdown.json").write_text(content)
    _sync_to_r2("countdown.json", content)


def _get_date_filter(app: Flask) -> str | None:
    try:
        data = json.loads((_data_dir(app) / "date_filter.json").read_text())
        return data.get("date") or None
    except Exception:
        return None


def _set_date_filter(app: Flask, date: str | None) -> None:
    content = json.dumps({"date": date})
    (_data_dir(app) / "date_filter.json").write_text(content)
    _sync_to_r2("date_filter.json", content)


def _get_online_access(app: Flask) -> bool:
    try:
        data = json.loads((_data_dir(app) / "online_access.json").read_text())
        return bool(data.get("enabled", True))
    except Exception:
        return True


def _set_online_access(app: Flask, enabled: bool) -> None:
    content = json.dumps({"enabled": enabled})
    (_data_dir(app) / "online_access.json").write_text(content)
    _sync_to_r2("online_access.json", content)


# "regular" = plain photo: no background replacement, booth skips the picker.
# "choose"  = the booth asks each guest: green screen or regular picture.
#             Captures use green screen; a regular pick sends background "none".
_VALID_REMOVAL_MODES = ("greenscreen", "ai", "regular", "choose")


def _get_removal_mode(app: Flask) -> str:
    try:
        data = json.loads((_data_dir(app) / "removal_mode.json").read_text())
        return data.get("mode", "greenscreen")
    except Exception:
        return "greenscreen"


def _set_removal_mode(app: Flask, mode: str) -> None:
    content = json.dumps({"mode": mode})
    (_data_dir(app) / "removal_mode.json").write_text(content)
    _sync_to_r2("removal_mode.json", content)


def _get_events(app: Flask) -> list[dict]:
    try:
        return json.loads((_data_dir(app) / "events.json").read_text())
    except Exception:
        return []


def _save_events(app: Flask, events: list[dict]) -> None:
    content = json.dumps(events, indent=2)
    (_data_dir(app) / "events.json").write_text(content)
    _sync_to_r2("events.json", content)


def _get_active_event(app: Flask) -> dict | None:
    return next((e for e in _get_events(app) if e.get("active")), None)


_DEFAULT_LABEL = "PHOTOBOOTH"
_MAX_LABEL_LEN = 80


def _default_label(app: Flask) -> str:
    try:
        text = json.loads((_data_dir(app) / "label.json").read_text()).get("text", "")
    except Exception:
        text = ""
    return (text or "").strip() or _DEFAULT_LABEL


def _event_by_id(app: Flask, event_id: str | None) -> dict | None:
    """The event record with *event_id*, or None (→ callers fall back to the active event)."""
    if not event_id:
        return None
    return next((e for e in _get_events(app) if e["id"] == event_id), None)


def _photo_label(app: Flask, event: dict | None = None) -> str:
    """Label printed on photos: the event's own ``label`` if set, else the default.

    *event* defaults to the active event.
    """
    ev = event if event is not None else _get_active_event(app)
    return ((ev or {}).get("label") or "").strip() or _default_label(app)


def _start_screen(app: Flask) -> dict:
    """Background shown on the booth start screen.

    The active event's ``start_background`` wins; otherwise the default from
    start_screen.json. Returns {background, url, scope, event_name}; url is None
    when nothing is chosen or the image was deleted.
    """
    active = _get_active_event(app)
    if active:
        bg_id, scope = active.get("start_background"), "event"
    else:
        try:
            bg_id = json.loads((_data_dir(app) / "start_screen.json").read_text()).get("background")
        except Exception:
            bg_id = None
        scope = "default"
    url = None
    if bg_id and bg_id != "none":
        url = next((b["preview"] for b in background_list() if b["id"] == bg_id), None)
    return {"background": bg_id if url else None, "url": url, "scope": scope,
            "event_name": active.get("name") if active else None,
            "label": _photo_label(app, active)}


_MAX_BOOTH_BACKGROUNDS = 3


def _booth_backgrounds(app: Flask) -> dict:
    """Backgrounds guests may pick on the booth, chosen in Admin → Booth Backgrounds.

    Stored on the active event as ``booth_backgrounds`` (list of ids), or in
    start_screen.json["backgrounds"] when no event is active. Ids whose image
    was deleted are dropped. Order follows the background list.
    """
    active = _get_active_event(app)
    if active:
        chosen, scope = active.get("booth_backgrounds") or [], "event"
    else:
        try:
            chosen = json.loads((_data_dir(app) / "start_screen.json").read_text()).get("backgrounds") or []
        except Exception:
            chosen = []
        scope = "default"
    wanted = set(chosen)
    items = [b for b in background_list() if b["id"] in wanted][:_MAX_BOOTH_BACKGROUNDS]
    return {"backgrounds": items, "scope": scope,
            "event_name": active.get("name") if active else None}


def _new_event_id() -> str:
    return "evt_" + secrets.token_urlsafe(6)


def _event_photos_path(app: Flask, event_id: str) -> Path:
    return _data_dir(app) / "event_photos" / f"{event_id}.json"


def _get_event_photos_data(app: Flask, event_id: str) -> dict:
    """Return event photo index dict. Falls back to rebuilding from SQLite if local file is missing."""
    path = _event_photos_path(app, event_id)
    if path.exists():
        try:
            return json.loads(path.read_text())
        except Exception:
            pass
    ev = next((e for e in _get_events(app) if e["id"] == event_id), {})
    with _Session() as session:
        rows = (session.query(Photo)
                .filter(Photo.event_id == event_id)
                .order_by(Photo.timestamp.asc())
                .all())
        keys = [r.filename for r in rows]
    return {"id": event_id, "name": ev.get("name", event_id), "date": ev.get("date", ""), "photos": keys}


def _save_event_photos(app: Flask, event_id: str, data: dict) -> None:
    path = _event_photos_path(app, event_id)
    path.parent.mkdir(exist_ok=True)
    content = json.dumps(data)
    path.write_text(content)
    if os.environ.get("R2_ACCOUNT_ID"):
        try:
            upload_bytes_to_r2(f"data/event_photos/{event_id}.json", content.encode(), "application/json")
        except Exception:
            logger.warning("Failed to sync event_photos/%s.json to R2", event_id, exc_info=True)


def _update_event_index(app: Flask, event_id: str, add=(), remove=(),
                        meta: dict | None = None) -> None:
    """Change an event's photo index, starting from the cloud copy.

    Several devices (Pi, laptop) write the same index. Each used to upload its
    whole local copy, silently dropping photos the other device had added, so
    always re-read R2 first and apply only this change on top of it.
    """
    base = None
    if os.environ.get("R2_ACCOUNT_ID"):
        raw = download_data_file(f"event_photos/{event_id}.json")
        if raw:
            try:
                base = json.loads(raw)
            except Exception:
                base = None
    if base is None:
        base = _get_event_photos_data(app, event_id)
    remove = set(remove)
    photos = [p for p in base.get("photos", []) if p not in remove]
    for key in add:
        if key not in photos:
            photos.append(key)
    ev = _event_by_id(app, event_id) or {}
    base.setdefault("id", event_id)
    base.setdefault("name", ev.get("name", event_id))
    base.setdefault("date", ev.get("date", ""))
    base.update(meta or {})
    base["photos"] = photos
    _save_event_photos(app, event_id, base)


def _append_to_event_photos(app: Flask, event_id: str, photo_key: str) -> None:
    _update_event_index(app, event_id, add=[photo_key])


# ------------------------------------------------------------------ #
# Cloud → local photo sync
# ------------------------------------------------------------------ #
# Each event's photo list lives in R2 at data/event_photos/<id>.json. Photos
# taken on another device (e.g. the Pi) are in R2 but not in this machine's
# SQLite, so the gallery / live show wouldn't list them. Syncing copies the
# cloud index locally and adds a Photo row for every key SQLite is missing.
# It only ever adds — nothing is deleted locally or in the cloud.

_CLOUD_SYNC_SECS = 30                 # min. seconds between syncs of one scope
_cloud_sync_last: dict[str, float] = {}
_cloud_sync_lock = threading.Lock()


def _photo_time_from_key(key: str) -> datetime.datetime:
    """photo_YYYYMMDD_HHMMSS.jpg → datetime (falls back to now)."""
    stem = Path(key).stem                       # photo_20261225_091354
    try:
        return datetime.datetime.strptime(stem[len("photo_"):][:15], "%Y%m%d_%H%M%S")
    except ValueError:
        return datetime.datetime.now()


def _sync_photos_from_cloud(app: Flask, event_id: str | None = None,
                            force: bool = False) -> int:
    """Pull event photo indexes from R2 and add missing photos to SQLite.

    event_id=None syncs every event. Throttled per scope unless *force*.
    Returns the number of photos added. Never raises.
    """
    public = os.environ.get("R2_PUBLIC_URL", "").rstrip("/")
    if not (os.environ.get("R2_ACCOUNT_ID") and public and _Session):
        return 0
    scope = event_id or "*"
    with _cloud_sync_lock:
        now = time.monotonic()
        if not force and now - _cloud_sync_last.get(scope, -1e9) < _CLOUD_SYNC_SECS:
            return 0
        _cloud_sync_last[scope] = now

    try:
        if event_id:
            ids = [event_id]
        else:
            ids = sorted({Path(k).stem for k in list_r2_keys("data/event_photos/")
                          if k.endswith(".json")} | {e["id"] for e in _get_events(app)})
    except Exception:
        logger.warning("Cloud sync: could not list event indexes", exc_info=True)
        return 0

    added = 0
    indexed: set[str] = set()
    for eid in ids:
        raw = download_data_file(f"event_photos/{eid}.json")
        if not raw:
            continue
        try:
            data = json.loads(raw)
            keys = [k for k in data.get("photos", []) if isinstance(k, str)]
        except Exception:
            logger.warning("Cloud sync: bad index for %s", eid, exc_info=True)
            continue
        indexed.update(keys)
        path = _event_photos_path(app, eid)
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(raw)                    # cloud copy is authoritative
        if not keys:
            continue
        with _Session() as session:
            existing = {p.filename: p for p in
                        session.query(Photo).filter(Photo.filename.in_(keys))}
            for key in keys:
                row = existing.get(key)
                if row is None:
                    session.add(Photo(filename=key, r2_url=f"{public}/{key}",
                                      timestamp=_photo_time_from_key(key), event_id=eid))
                    added += 1
                elif not row.event_id:
                    row.event_id = eid
            try:
                session.commit()
            except Exception:                    # e.g. a concurrent sync added the same row
                session.rollback()
                logger.warning("Cloud sync: commit failed for %s", eid, exc_info=True)
    if not event_id:
        added += _recover_orphan_photos(app, public, indexed)
    if added:
        logger.info("Cloud sync: added %d photo(s) from R2 (%s)", added, scope)
    return added


_PHOTO_KEY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}/photo_[\w-]+\.jpg$")


def _recover_orphan_photos(app: Flask, public: str, indexed: set[str]) -> int:
    """Find photos in R2 that no event index lists (e.g. dropped by an older
    version's index overwrites) and make them visible again.

    The event comes from this device's SQLite row, else the object's event-id
    metadata. Known event → re-added to that event's index; unknown → listed
    with no event ("All photos"). Returns the number of new SQLite rows.
    """
    try:
        orphans = [k for k in list_r2_keys("") if _PHOTO_KEY_RE.match(k) and k not in indexed]
    except Exception:
        logger.warning("Cloud sync: could not list photos for orphan check", exc_info=True)
        return 0
    if not orphans:
        return 0
    valid = {e["id"] for e in _get_events(app)}
    by_event: dict[str, list[str]] = {}
    added = 0
    with _Session() as session:
        rows = {p.filename: p for p in session.query(Photo).filter(Photo.filename.in_(orphans))}
        for key in orphans:
            row = rows.get(key)
            eid = (row.event_id if row else None) or photo_event_tag(key)
            if eid not in valid:
                eid = None
            if row is None:
                session.add(Photo(filename=key, r2_url=f"{public}/{key}",
                                  timestamp=_photo_time_from_key(key), event_id=eid))
                added += 1
            elif eid and not row.event_id:
                row.event_id = eid
            if eid:
                by_event.setdefault(eid, []).append(key)
        try:
            session.commit()
        except Exception:
            session.rollback()
            logger.warning("Cloud sync: orphan commit failed", exc_info=True)
            return 0
    for eid, keys in by_event.items():
        _update_event_index(app, eid, add=sorted(keys))
    untagged = len(orphans) - sum(len(v) for v in by_event.values())
    logger.info("Cloud sync: %d photo(s) were in no event index — %d re-added to their event, "
                "%d shown without an event", len(orphans), len(orphans) - untagged, untagged)
    return added


def create_app() -> Flask:
    load_dotenv()

    app = Flask(__name__)
    app.config["UI_THEME_GETTER"] = lambda: _get_ui_theme(app)
    init_auth(app)

    # Ensure runtime directories exist
    photos_dir = Path(app.root_path) / "templates" / "photos"
    qr_dir = Path(app.root_path) / "static" / "qr_codes"
    _data_dir(app).mkdir(parents=True, exist_ok=True)
    (_data_dir(app) / "qr_codes").mkdir(exist_ok=True)
    (_data_dir(app) / "event_photos").mkdir(exist_ok=True)
    photos_dir.mkdir(parents=True, exist_ok=True)
    qr_dir.mkdir(parents=True, exist_ok=True)

    # Restore settings from R2 so they survive Pi reboots / redeployments
    _restore_data_from_r2(app)

    # SQLite via plain SQLAlchemy (works inside and outside request context)
    global _Session
    _Session = init_db(Path(app.root_path) / "photobooth.db")

    # Pull every event's photo list from R2 (photos taken on other devices)
    _sync_photos_from_cloud(app, force=True)

    # Rebuild photos.json from event_photos files (authoritative source)
    _rebuild_photos_json(app)

    # Start camera background thread
    global _camera
    _camera = Camera()
    _camera.start()

    # Optional GPIO button on pin 17 (Pi only)
    _start_gpio(app)

    # ------------------------------------------------------------------ #
    # Routes
    # ------------------------------------------------------------------ #

    @app.route("/classic")
    def index():
        """Previous single-page photobooth UI (kept as a fallback)."""
        gallery_url = os.environ.get("PHOTOSLIDE_URL", "")
        img_label = _photo_label(app)
        return render_template("index.html", gallery_url=gallery_url,
                               ui_theme=_get_ui_theme(app), img_label=img_label)

    @app.route("/")
    @app.route("/booth")
    def booth():
        """Full-screen guest step flow: start → background → countdown → review → share."""
        img_label = _photo_label(app)
        return render_template("booth.html", ui_theme=_get_ui_theme(app), img_label=img_label,
                               start_bg_url=_start_screen(app)["url"])

    @app.route("/api/start-screen", methods=["GET"])
    def get_start_screen():
        return jsonify(_start_screen(app))

    @app.route("/api/booth-backgrounds", methods=["GET"])
    def get_booth_backgrounds():
        """Public: only the backgrounds the admin allowed for the booth.

        removal_mode "regular" → the booth hides the picker (admin still sees the ticks).
        """
        return jsonify(dict(_booth_backgrounds(app), max=_MAX_BOOTH_BACKGROUNDS,
                            removal_mode=_get_removal_mode(app)))

    @app.route("/api/booth-backgrounds", methods=["POST"])
    def set_booth_backgrounds():
        ids = (request.get_json(silent=True) or {}).get("backgrounds")
        if not isinstance(ids, list):
            return jsonify({"error": "Expected {\"backgrounds\": [ids]}"}), 400
        valid = {b["id"] for b in background_list()}
        ids = [i for i in dict.fromkeys(ids) if isinstance(i, str) and i in valid]
        if len(ids) > _MAX_BOOTH_BACKGROUNDS:
            return jsonify({"error": f"Select up to {_MAX_BOOTH_BACKGROUNDS} backgrounds"}), 400
        events = _get_events(app)
        active = next((e for e in events if e.get("active")), None)
        if active:
            active["booth_backgrounds"] = ids
            _save_events(app, events)
        else:
            path = _data_dir(app) / "start_screen.json"
            try:
                data = json.loads(path.read_text())
            except Exception:
                data = {}
            data["backgrounds"] = ids
            content = json.dumps(data)
            path.write_text(content)
            _sync_to_r2("start_screen.json", content)
        return jsonify(dict(_booth_backgrounds(app), max=_MAX_BOOTH_BACKGROUNDS))

    @app.route("/api/start-screen", methods=["POST"])
    def set_start_screen():
        """Set the start-screen background for the active event (or the default)."""
        bg_id = (request.get_json(silent=True) or {}).get("background") or None
        if bg_id == "none":
            bg_id = None
        if bg_id and bg_id not in {b["id"] for b in background_list()}:
            return jsonify({"error": "Unknown background"}), 400
        events = _get_events(app)
        active = next((e for e in events if e.get("active")), None)
        if active:
            active["start_background"] = bg_id
            _save_events(app, events)
        else:
            path = _data_dir(app) / "start_screen.json"
            try:
                data = json.loads(path.read_text())
            except Exception:
                data = {}
            data["background"] = bg_id
            content = json.dumps(data)
            path.write_text(content)
            _sync_to_r2("start_screen.json", content)
        return jsonify(_start_screen(app))

    @app.route("/admin")
    def admin():
        gallery_url = os.environ.get("PHOTOSLIDE_URL", "")
        return render_template("admin.html", gallery_url=gallery_url, ui_theme=_get_ui_theme(app))

    @app.route("/gallery")
    def gallery():
        event_type  = _get_event(app)
        date_filter = _get_date_filter(app)
        event_id    = request.args.get("event")
        show_all    = request.args.get("all") == "1"
        # Auto-apply active event when no filter is specified
        if not event_id and not request.args.get("date") and not show_all:
            active = _get_active_event(app)
            if active:
                return redirect(f"/gallery?event={active['id']}")
        if show_all:
            event_id, date_filter = None, None
        per_page    = 24
        page        = max(1, request.args.get("page", 1, type=int))
        event_record_dict = _event_by_id(app, event_id)
        if not event_record_dict:
            event_id = None
        # ?event= > ?date= > server-side date filter (same as /api/photos)
        date_param = request.args.get("date")
        try:
            if date_param and not show_all:
                datetime.date.fromisoformat(date_param)
                date_filter = date_param
        except ValueError:
            pass
        if event_id:
            date_filter = None
        # Show photos taken on other devices too (throttled R2 check)
        if event_id or show_all:
            _sync_photos_from_cloud(app, event_id)
        img_label = _photo_label(app, event_record_dict)
        with _Session() as session:
            q = _photo_scope_query(session, event_id, date_filter)
            total       = q.count()
            total_pages = max(1, (total + per_page - 1) // per_page)
            page        = min(page, total_pages)
            rows        = (q.order_by(Photo.timestamp.desc())
                            .offset((page - 1) * per_page)
                            .limit(per_page)
                            .all())
            photos_data = [p.to_dict() for p in rows]
        return render_template("gallery.html",
                               photos=photos_data,
                               event=event_type,
                               img_label=img_label,
                               ui_theme=_get_ui_theme(app),
                               page=page,
                               total_pages=total_pages,
                               total=total,
                               date_filter=date_filter,
                               event_id=event_id,
                               event_record=event_record_dict,
                               show_all=show_all,
                               events=_get_events(app) if is_admin() else [],
                               cloud=bool(os.environ.get("R2_ACCOUNT_ID")))

    @app.route("/gallery/download")
    def gallery_download():
        """ZIP of every photo in a gallery scope: ?event= / ?all=1 / ?date=."""
        event_id = request.args.get("event")
        show_all = request.args.get("all") == "1"
        date_param = request.args.get("date")
        if not event_id and not show_all and not date_param:
            active = _get_active_event(app)
            event_id = active["id"] if active else None
        event_rec = _event_by_id(app, event_id) if event_id else None
        if event_id and not event_rec:
            return jsonify({"error": "Unknown event"}), 404
        date_filter = None
        if not event_rec and not show_all:
            try:
                date_filter = date_param or _get_date_filter(app)
                if date_filter:
                    datetime.date.fromisoformat(date_filter)
            except ValueError:
                return jsonify({"error": "Invalid date"}), 400
        if event_rec:
            _sync_photos_from_cloud(app, event_id)
        with _Session() as session:
            photos = [p.to_dict() for p in
                      _photo_scope_query(session, event_id if event_rec else None, date_filter)
                      .order_by(Photo.timestamp.asc()).all()]
        if not photos:
            return jsonify({"error": "No photos to download"}), 404
        label = event_rec["name"] if event_rec else (date_filter or "all")
        slug = re.sub(r"[^A-Za-z0-9]+", "-", label).strip("-") or "photos"
        logger.info("Download all: %d photo(s) as %s-photos.zip", len(photos), slug)
        return Response(_zip_photos(app, photos), mimetype="application/zip", headers={
            "Content-Disposition": f'attachment; filename="{slug}-photos.zip"',
            "Cache-Control": "no-store",
        })

    @app.route("/live-show")
    def live_show():
        share_site_url = os.environ.get("SHARE_SITE_URL", "").rstrip("/")
        event = _get_event(app)
        event_id = request.args.get("event")
        # Auto-apply active event when no filter is specified
        if not event_id and not request.args.get("date"):
            active = _get_active_event(app)
            if active:
                return redirect(f"/live-show?event={active['id']}")
        img_label = _photo_label(app, _event_by_id(app, event_id))
        show_qr = bool(_get_qr_url(app) or _get_active_event(app))
        return render_template("live-show.html",
                               share_site_url=share_site_url,
                               event=event,
                               event_id=event_id,
                               img_label=img_label,
                               ui_theme=_get_ui_theme(app),
                               qr_url=show_qr)

    @app.route("/photo/<path:filename>")
    def photo_detail(filename):
        share_site_url = os.environ.get("SHARE_SITE_URL", "").rstrip("/")
        event = _get_event(app)
        img_label = _photo_label(app)
        with _Session() as session:
            photo = session.query(Photo).filter(Photo.filename == filename).first()
            if not photo:
                return "Photo not found", 404
            photo_data = photo.to_dict()
        # Share URL only available when the photo is stored in R2 (not local)
        share_url = ""
        if share_site_url and not photo_data["r2_url"].startswith("/"):
            share_url = f"{share_site_url}/?f={filename}"
        return render_template("photo.html",
                               photo=photo_data,
                               share_url=share_url,
                               event=event,
                               img_label=img_label,
                               ui_theme=_get_ui_theme(app))

    @app.route("/api/event", methods=["GET"])
    def get_event_route():
        return jsonify({"event": _get_event(app)})

    @app.route("/api/event", methods=["POST"])
    def set_event_route():
        data = request.get_json(silent=True) or {}
        event = data.get("event", "default")
        if event not in _VALID_EVENTS:
            return jsonify({"error": "Invalid event type"}), 400
        _set_event(app, event)
        return jsonify({"event": event})

    # ── Event record management (stored in events.json) ─────────────── #

    @app.route("/api/events", methods=["GET"])
    def list_events():
        return jsonify(_get_events(app))

    @app.route("/api/events/active", methods=["GET"])
    def active_event():
        """Public: just the active event's id + name (the full list is admin-only)."""
        ev = _get_active_event(app)
        return jsonify({"id": ev["id"], "name": ev.get("name", "")} if ev else None)

    @app.route("/api/events", methods=["POST"])
    def create_event():
        data = request.get_json(silent=True) or {}
        name = data.get("name", "").strip()
        date = data.get("date", "").strip()
        if not name or len(name) > 200:
            return jsonify({"error": "Name required (max 200 chars)"}), 400
        if not date:
            return jsonify({"error": "Date required"}), 400
        try:
            datetime.date.fromisoformat(date)
        except ValueError:
            return jsonify({"error": "Invalid date, expected YYYY-MM-DD"}), 400
        label = str(data.get("label") or "").strip()
        if len(label) > _MAX_LABEL_LEN:
            return jsonify({"error": f"Label must be at most {_MAX_LABEL_LEN} characters"}), 400
        events = _get_events(app)
        for ev in events:
            ev["active"] = False
        new_ev = {
            "id": _new_event_id(),
            "name": name,
            "date": date,
            "active": True,
            "created_at": datetime.datetime.utcnow().isoformat(),
            "label": label,
        }
        events.insert(0, new_ev)
        _save_events(app, events)
        return jsonify(new_ev), 201

    @app.route("/api/events/<event_id>/activate", methods=["POST"])
    def activate_event(event_id):
        events = _get_events(app)
        target = next((e for e in events if e["id"] == event_id), None)
        if not target:
            return jsonify({"error": "Not found"}), 404
        for ev in events:
            ev["active"] = ev["id"] == event_id
        _save_events(app, events)
        return jsonify(target)

    @app.route("/api/events/deactivate", methods=["POST"])
    def deactivate_events():
        events = _get_events(app)
        for ev in events:
            ev["active"] = False
        _save_events(app, events)
        return jsonify({"ok": True})

    @app.route("/api/events/<event_id>", methods=["PATCH"])
    def update_event(event_id):
        data = request.get_json(silent=True) or {}
        events = _get_events(app)
        target = next((e for e in events if e["id"] == event_id), None)
        if not target:
            return jsonify({"error": "Event not found"}), 404
        if "name" in data:
            name = str(data.get("name") or "").strip()
            if not name or len(name) > 200:
                return jsonify({"error": "Name required (max 200 chars)"}), 400
            target["name"] = name
        if "date" in data:
            date = str(data.get("date") or "").strip()
            try:
                datetime.date.fromisoformat(date)
            except ValueError:
                return jsonify({"error": "Invalid date, expected YYYY-MM-DD"}), 400
            target["date"] = date
        if "label" in data:
            label = str(data.get("label") or "").strip()
            if len(label) > _MAX_LABEL_LEN:
                return jsonify({"error": f"Label must be at most {_MAX_LABEL_LEN} characters"}), 400
            target["label"] = label  # empty → use the default label
        _save_events(app, events)
        # Keep the per-event photo index (used by the share site) in step.
        if _event_photos_path(app, event_id).exists():
            _update_event_index(app, event_id,
                                meta={"name": target["name"], "date": target["date"]})
        return jsonify(target)

    @app.route("/api/events/<event_id>", methods=["DELETE"])
    def delete_event(event_id):
        events = _get_events(app)
        target = next((e for e in events if e["id"] == event_id), None)
        if not target:
            return jsonify({"error": "Not found"}), 404
        if target.get("active"):
            return jsonify({"error": "Deactivate the event before deleting it"}), 400

        # Delete all photos belonging to this event
        ep_data = _get_event_photos_data(app, event_id)
        for photo_key in ep_data.get("photos", []):
            try:
                _delete_photo_files(app, photo_key)
            except Exception:
                logger.warning("Failed to delete photo %s for event %s", photo_key, event_id, exc_info=True)

        # Remove the event_photos index file
        ep_path = _event_photos_path(app, event_id)
        if ep_path.exists():
            ep_path.unlink()
        if os.environ.get("R2_ACCOUNT_ID"):
            try:
                delete_from_r2(f"data/event_photos/{event_id}.json")
            except Exception:
                pass

        _save_events(app, [e for e in events if e["id"] != event_id])
        _rebuild_photos_json(app)
        return jsonify({"ok": True})

    @app.route("/api/photos/<path:filename>", methods=["DELETE"])
    def delete_photo_route(filename):
        photos_dir = Path(app.root_path) / "templates" / "photos"
        if safe_photo_path(photos_dir, filename) is None:
            return jsonify({"error": "Invalid photo filename"}), 400
        # Admins may delete anything; guests only the photo they just took (Retake)
        token = request.args.get("token") or (request.get_json(silent=True) or {}).get("token")
        if not is_admin() and not consume_delete_token(filename, token):
            return jsonify({"error": "Not allowed"}), 403
        try:
            _delete_photo(app, filename)
            return jsonify({"ok": True})
        except Exception as exc:
            logger.exception("Failed to delete photo %s", filename)
            return jsonify({"error": str(exc)}), 500

    @app.route("/api/photos/bulk-delete", methods=["POST"])
    def bulk_delete_photos():
        """Admin: delete several photos at once.

        Body: {"filenames": [...]} for a selection, or {"all": true, "event": id}
        / {"all": true, "date": "YYYY-MM-DD"} / {"all": true} for every photo
        in a gallery scope.
        """
        data = request.get_json(silent=True) or {}
        if data.get("all") is True:
            event_id = data.get("event") or None
            date = data.get("date") or None
            if event_id and not _event_by_id(app, event_id):
                return jsonify({"error": "Event not found"}), 404
            if date and not event_id:
                try:
                    datetime.date.fromisoformat(date)
                except ValueError:
                    return jsonify({"error": "Invalid date, expected YYYY-MM-DD"}), 400
            with _Session() as session:
                filenames = [p.filename for p in
                             _photo_scope_query(session, event_id, None if event_id else date).all()]
        else:
            filenames = data.get("filenames")
            if not isinstance(filenames, list) or not filenames \
                    or not all(isinstance(f, str) for f in filenames):
                return jsonify({"error": "Send a list of filenames, or all: true"}), 400
            if len(filenames) > 1000:
                return jsonify({"error": "At most 1000 photos per request"}), 400
        deleted, failed = _delete_photos(app, filenames)
        logger.info("Bulk delete: %d deleted, %d failed", len(deleted), len(failed))
        return jsonify({"deleted": len(deleted), "failed": failed})

    @app.route("/admin/backfill-event-photos", methods=["POST"])
    def backfill_event_photos():
        """Rebuild data/event_photos/{id}.json for every event that has tagged photos."""
        events_by_id = {e["id"]: e for e in _get_events(app)}
        buckets: dict[str, list[str]] = {}
        with _Session() as session:
            rows = (session.query(Photo)
                    .filter(Photo.event_id.isnot(None))
                    .order_by(Photo.timestamp.asc())
                    .all())
            for row in rows:
                buckets.setdefault(row.event_id, []).append(row.filename)
        written = 0
        for event_id, keys in buckets.items():
            ev = events_by_id.get(event_id, {})
            # Add on top of the cloud index (other devices' photos are kept)
            _update_event_index(app, event_id, add=keys,
                                meta={"name": ev.get("name", event_id), "date": ev.get("date", "")})
            written += 1
        total = sum(len(v) for v in buckets.values())
        logger.info("Backfill: wrote %d event photo files (%d photos total)", written, total)
        return jsonify({"ok": True, "events_written": written, "photos_indexed": total})

    @app.route("/video_feed")
    def video_feed():
        return Response(
            mjpeg_generator(_camera),
            mimetype="multipart/x-mixed-replace; boundary=frame",
        )

    @app.route("/capture", methods=["POST"])
    def capture():
        data = request.get_json(silent=True) or {}
        theme_id = data.get("theme", "classic")
        background_id = data.get("background", "none")
        if not _capture_lock.acquire(blocking=False):
            return jsonify({"error": "A capture is already in progress"}), 409
        try:
            result = _run_capture(app, theme_id, background_id)
            # Single-use token so the guest can Retake (delete) this photo only
            return jsonify(dict(result, delete_token=issue_delete_token(result["filename"])))
        except Exception as exc:
            logger.exception("Capture failed")
            return jsonify({"error": str(exc)}), 500
        finally:
            _capture_lock.release()

    @app.route("/themes")
    def themes():
        return jsonify(theme_list())

    @app.route("/backgrounds")
    def backgrounds():
        return jsonify(background_list())

    @app.route("/backgrounds/upload", methods=["POST"])
    def backgrounds_upload():
        if "file" not in request.files:
            return jsonify({"error": "No file provided"}), 400
        f = request.files["file"]
        if not f.filename:
            return jsonify({"error": "Empty filename"}), 400

        # Derive a safe, lowercase, slug-style name from the original filename
        stem = Path(secure_filename(f.filename)).stem
        slug = re.sub(r"[^a-z0-9]+", "_", stem.lower()).strip("_") or "background"

        try:
            bg = save_background(f.stream, slug)
            return jsonify(bg), 201
        except Exception as exc:
            logger.exception("Background upload failed")
            return jsonify({"error": str(exc)}), 500

    @app.route("/backgrounds/<bg_id>", methods=["DELETE"])
    def backgrounds_delete(bg_id):
        if not re.match(r"^[a-z0-9_-]+$", bg_id):
            return jsonify({"error": "Invalid background id"}), 400
        if delete_background(bg_id):
            return jsonify({"ok": True})
        return jsonify({"error": "Not found"}), 404

    @app.route("/backgrounds/<bg_id>/color")
    def backgrounds_color(bg_id):
        if not re.match(r"^[a-z0-9_-]+$", bg_id):
            return jsonify({"error": "Invalid id"}), 400
        color = get_dominant_color(bg_id)
        if color is None:
            return jsonify({"color": None})
        r, g, b = color
        return jsonify({"color": f"#{r:02x}{g:02x}{b:02x}", "rgb": [r, g, b]})

    def _label_state() -> dict:
        active = _get_active_event(app)
        own = ((active or {}).get("label") or "").strip()
        return {"text": _photo_label(app, active), "own": own,
                "default": _default_label(app),
                "scope": "event" if active else "default",
                "event_name": active.get("name") if active else None}

    @app.route("/api/label", methods=["GET"])
    def get_label():
        return jsonify(_label_state())

    @app.route("/api/label", methods=["POST"])
    def set_label():
        """Set the label for the active event, or the default when none is active.

        For an event, an empty text clears its label so it uses the default.
        """
        data = request.get_json(silent=True) or {}
        text = str(data.get("text") or "").strip()
        if len(text) > _MAX_LABEL_LEN:
            return jsonify({"error": f"Label must be at most {_MAX_LABEL_LEN} characters"}), 400
        events = _get_events(app)
        active = next((e for e in events if e.get("active")), None)
        if active:
            active["label"] = text
            _save_events(app, events)
        else:
            if not text:
                return jsonify({"error": f"Label must be 1–{_MAX_LABEL_LEN} characters"}), 400
            content = json.dumps({"text": text})
            (_data_dir(app) / "label.json").write_text(content)
            _sync_to_r2("label.json", content)
        return jsonify(_label_state())

    @app.route("/qr-image")
    def qr_image():
        active_ev_dict = _get_active_event(app)

        if active_ev_dict:
            # Use admin-configured base URL, or auto-use this server's /live-show
            base = _get_qr_url(app) or request.url_root.rstrip("/") + "/live-show"
            sep  = "&" if "?" in base else "?"
            url  = f"{base}{sep}event={active_ev_dict['id']}"
            # Always regenerate event QRs (base URL may have changed)
            png  = generate_qr_bytes(url).getvalue()
            try:
                qr_path = _data_dir(app) / "qr_codes" / f"qr_event_{active_ev_dict['id']}.png"
                qr_path.write_bytes(png)
                if os.environ.get("R2_ACCOUNT_ID"):
                    upload_bytes_to_r2(f"data/qr_codes/qr_event_{active_ev_dict['id']}.png", png, "image/png")
            except Exception:
                logger.warning("Failed to save event QR image", exc_info=True)
        else:
            base = _get_qr_url(app)
            if not base:
                return "", 204
            sep  = "&" if "?" in base else "?"
            date = _get_date_filter(app) or datetime.date.today().isoformat()
            url  = f"{base}{sep}date={date}"
            png  = generate_qr_bytes(url).getvalue()
            qr_path = _data_dir(app) / "qr_codes" / f"qr_{date}.png"
            if not qr_path.exists():
                try:
                    qr_path.write_bytes(png)
                    if os.environ.get("R2_ACCOUNT_ID"):
                        upload_bytes_to_r2(f"data/qr_codes/qr_{date}.png", png, "image/png")
                except Exception:
                    logger.warning("Failed to save date QR image", exc_info=True)

        return Response(png, mimetype="image/png",
                        headers={"Cache-Control": "no-store"})

    @app.route("/api/qr-url", methods=["GET"])
    def get_qr_url_route():
        return jsonify({"url": _get_qr_url(app)})

    @app.route("/api/qr-url", methods=["POST"])
    def set_qr_url_route():
        data = request.get_json(silent=True) or {}
        url = data.get("url", "").strip()
        if len(url) > 512:
            return jsonify({"error": "URL too long"}), 400
        _set_qr_url(app, url)
        return jsonify({"url": url})

    @app.route("/api/countdown", methods=["GET"])
    def get_countdown_route():
        return jsonify({"seconds": _get_countdown(app), "choices": list(_COUNTDOWN_CHOICES)})

    @app.route("/api/countdown", methods=["POST"])
    def set_countdown_route():
        secs = (request.get_json(silent=True) or {}).get("seconds")
        if isinstance(secs, bool) or secs not in _COUNTDOWN_CHOICES:
            return jsonify({"error": f"seconds must be one of {list(_COUNTDOWN_CHOICES)}"}), 400
        _set_countdown(app, secs)
        return jsonify({"seconds": secs})

    @app.route("/api/ui-theme", methods=["GET"])
    def get_ui_theme_route():
        return jsonify({"theme": _get_ui_theme(app)})

    @app.route("/api/ui-theme", methods=["POST"])
    def set_ui_theme_route():
        data = request.get_json(silent=True) or {}
        theme = data.get("theme", "dark")
        if theme not in _VALID_UI_THEMES:
            return jsonify({"error": "Invalid theme"}), 400
        _set_ui_theme(app, theme)
        return jsonify({"theme": theme})

    @app.route("/api/date-filter", methods=["GET"])
    def get_date_filter_route():
        return jsonify({"date": _get_date_filter(app)})

    @app.route("/api/date-filter", methods=["POST"])
    def set_date_filter_route():
        data = request.get_json(silent=True) or {}
        date = data.get("date") or None
        if date:
            try:
                datetime.date.fromisoformat(date)
            except ValueError:
                return jsonify({"error": "Invalid date format, expected YYYY-MM-DD"}), 400
        _set_date_filter(app, date)
        return jsonify({"date": date})

    @app.route("/api/online-access", methods=["GET"])
    def get_online_access_route():
        r2_configured = bool(
            os.environ.get("R2_ACCOUNT_ID") and os.environ.get("R2_BUCKET_NAME")
        )
        return jsonify({"enabled": _get_online_access(app), "r2_configured": r2_configured})

    @app.route("/api/online-access", methods=["POST"])
    def set_online_access_route():
        data = request.get_json(silent=True) or {}
        if "enabled" not in data:
            return jsonify({"error": "Missing 'enabled' field"}), 400
        enabled = bool(data["enabled"])
        _set_online_access(app, enabled)
        r2_configured = bool(
            os.environ.get("R2_ACCOUNT_ID") and os.environ.get("R2_BUCKET_NAME")
        )
        return jsonify({"enabled": enabled, "r2_configured": r2_configured})

    @app.route("/api/bulk-upload", methods=["POST"])
    def bulk_upload_route():
        if not os.environ.get("R2_ACCOUNT_ID") or not os.environ.get("R2_BUCKET_NAME"):
            return jsonify({"error": "R2 not configured"}), 400

        photos_dir = Path(app.root_path) / "templates" / "photos"
        local_photos_json = str(_data_dir(app) / "photos.json")
        uploaded = 0
        failed = 0

        with _Session() as session:
            local_photos = (
                session.query(Photo)
                .filter(Photo.r2_url.like("/photos/%"))
                .order_by(Photo.timestamp.asc())
                .all()
            )
            for photo in local_photos:
                local_path = photos_dir / photo.filename
                if not local_path.exists():
                    logger.warning("Bulk upload: missing file for %s", photo.filename)
                    failed += 1
                    continue
                try:
                    r2_url = upload_photo(str(local_path), photo.filename, photo.event_id)
                    photo.r2_url = r2_url
                    update_photos_json(photo.filename, local_path=local_photos_json)
                    uploaded += 1
                except Exception as exc:
                    logger.warning("Bulk upload failed for %s: %s", photo.filename, exc)
                    failed += 1
            if uploaded:
                session.commit()

        return jsonify({"uploaded": uploaded, "failed": failed})

    @app.route("/api/rebuild-photos-json", methods=["POST"])
    def rebuild_photos_json_route():
        try:
            keys = _rebuild_photos_json(app)
            return jsonify({"count": len(keys)})
        except Exception as exc:
            logger.exception("Failed to rebuild photos.json")
            return jsonify({"error": str(exc)}), 500

    @app.route("/api/removal-mode", methods=["GET"])
    def get_removal_mode_route():
        return jsonify({"mode": _get_removal_mode(app), "rembg": rembg_available()})

    @app.route("/api/removal-mode", methods=["POST"])
    def set_removal_mode_route():
        data = request.get_json(silent=True) or {}
        mode = data.get("mode", "greenscreen")
        if mode not in _VALID_REMOVAL_MODES:
            return jsonify({"error": "Invalid mode"}), 400
        _set_removal_mode(app, mode)
        return jsonify({"mode": mode})

    @app.route("/photos/<path:filename>")
    def serve_local_photo(filename):
        from flask import send_from_directory
        photos_dir = Path(app.root_path) / "templates" / "photos"
        return send_from_directory(str(photos_dir), filename)

    @app.route("/api/photos")
    def api_photos():
        event_id  = request.args.get("event")
        date_param = request.args.get("date")
        # event_id > date param > server-side date filter
        date_filter = None if event_id else (date_param or _get_date_filter(app))
        if event_id:
            _sync_photos_from_cloud(app, event_id)   # throttled R2 check
        with _Session() as session:
            q = session.query(Photo)
            if event_id:
                q = q.filter(Photo.event_id == event_id)
            elif date_filter:
                d     = datetime.date.fromisoformat(date_filter)
                start = datetime.datetime(d.year, d.month, d.day)
                end   = start + datetime.timedelta(days=1)
                q = q.filter(Photo.timestamp >= start, Photo.timestamp < end)
            rows = q.order_by(Photo.timestamp.desc()).limit(500).all()
            return jsonify([p.to_dict() for p in rows])

    @app.route("/capabilities")
    def capabilities():
        return jsonify({"rembg": rembg_available()})

    @app.route("/status")
    def status():
        return jsonify(_last_status)

    @app.route("/api/env", methods=["GET"])
    def get_env_route():
        env_path = Path(app.root_path) / ".env"
        try:
            values = dotenv_values(str(env_path))
        except Exception:
            values = {}
        out = {k: ("" if k in _SECRET_ENV_KEYS else values.get(k, "")) for k in _ENV_KEYS}
        out["_secret_set"] = {k: bool(values.get(k)) for k in _SECRET_ENV_KEYS}
        return jsonify(out)

    @app.route("/api/env", methods=["POST"])
    def set_env_route():
        data = request.get_json(silent=True) or {}
        env_path = Path(app.root_path) / ".env"
        new_pin = str(data.get("ADMIN_PIN") or "").strip()
        if new_pin and not re.fullmatch(r"\d{4,12}", new_pin):
            return jsonify({"error": "Admin PIN must be 4–12 digits"}), 400
        try:
            if not env_path.exists():
                env_path.touch(mode=0o600)
            for key in _ENV_KEYS:
                if key not in data:
                    continue
                value = str(data[key] or "").strip()
                if key in _SECRET_ENV_KEYS and not value:
                    continue  # blank secret = keep the saved value
                set_key(str(env_path), key, value)
            load_dotenv(str(env_path), override=True)
            if new_pin:
                # Keep the operator who just set the PIN logged in
                session["admin"] = True
                session.permanent = True
            return jsonify({"ok": True})
        except Exception as exc:
            logger.exception("Failed to write .env")
            return jsonify({"error": str(exc)}), 500

    return app


# ------------------------------------------------------------------ #
# Core capture logic — callable from route OR GPIO thread
# ------------------------------------------------------------------ #

def _run_capture(
    app: Flask,
    theme_id: str = "none",
    background_id: str = "none",
) -> dict:
    global _last_status

    removal_mode = _get_removal_mode(app)
    if removal_mode == "choose":
        removal_mode = "greenscreen"
    if removal_mode == "ai" and not rembg_available():
        removal_mode = "greenscreen"
        logger.warning("AI removal requested but rembg unavailable; falling back to green screen")

    # Resolve active event before capture
    active_ev = _get_active_event(app)
    active_event_id: str | None = active_ev["id"] if active_ev else None

    now = datetime.datetime.now()
    date_dir  = now.strftime('%Y-%m-%d')
    filename  = f"photo_{now.strftime('%Y%m%d_%H%M%S')}.jpg"
    r2_key    = f"{date_dir}/{filename}"
    local_path = Path(app.root_path) / "templates" / "photos" / date_dir / filename
    local_path.parent.mkdir(parents=True, exist_ok=True)

    # 1. Capture still image
    _camera.capture_photo(str(local_path))

    # 2. Background replacement (before frame so border sits on top)
    if removal_mode == "regular":
        background_id = "none"
    if background_id != "none":
        raw = PILImage.open(str(local_path))
        if removal_mode == "ai":
            composited = apply_background_ai(raw, background_id)
        else:
            composited = apply_background(raw, background_id)
        raw.close()
        composited.save(str(local_path), "JPEG", quality=95)
        logger.info("Applied background '%s' (%s) to %s", background_id, removal_mode, filename)

    # 3. Apply theme frame, matched to the background's dominant colour
    if theme_id != "none":
        frame_color = get_dominant_color(background_id) if background_id != "none" else None
        raw = PILImage.open(str(local_path))
        themed = apply_theme(raw, theme_id, frame_color=frame_color,
                             label=_photo_label(app, active_ev))
        raw.close()
        themed.save(str(local_path), "JPEG", quality=95)
        logger.info("Applied theme '%s' (frame_color=%s) to %s", theme_id, frame_color, filename)

    # 4. Conditionally upload to Cloudflare R2
    online_access = _get_online_access(app)
    upload_error: str | None = None
    if online_access:
        try:
            r2_url = upload_photo(str(local_path), r2_key, active_event_id)
            local_photos_json = str(_data_dir(app) / "photos.json")
            update_photos_json(r2_key, local_path=local_photos_json)
        except Exception as exc:
            logger.warning("R2 upload failed for %s: %s", r2_key, exc)
            r2_url = f"/photos/{r2_key}"
            upload_error = str(exc)
    else:
        r2_url = f"/photos/{r2_key}"

    # 5. Generate QR code
    share_site_url = os.environ.get("SHARE_SITE_URL", "").rstrip("/")
    qr_filename = f"qr_{filename.replace('.jpg', '.png')}"
    share_url = ""
    qr_url_path = ""
    if online_access and not upload_error and share_site_url:
        share_url = f"{share_site_url}/?f={r2_key}"

    # Priority: event link > per-photo share > date fallback
    qr_base = _get_qr_url(app)
    if active_event_id and qr_base:
        sep = "&" if "?" in qr_base else "?"
        qr_target = f"{qr_base}{sep}event={active_event_id}"
    elif share_url:
        qr_target = share_url
    elif qr_base:
        sep = "&" if "?" in qr_base else "?"
        qr_target = f"{qr_base}{sep}date={date_dir}"
    else:
        qr_target = ""
    if qr_target:
        qr_path = Path(app.root_path) / "static" / "qr_codes" / qr_filename
        generate_qr(qr_target, str(qr_path))
        qr_url_path = f"/static/qr_codes/{qr_filename}"

    # 6. Persist to SQLite
    with _Session() as session:
        session.add(Photo(filename=r2_key, r2_url=r2_url, timestamp=now, event_id=active_event_id))
        session.commit()

    # 7. Keep event photo index in sync (local + R2)
    if active_event_id:
        try:
            _append_to_event_photos(app, active_event_id, r2_key)
        except Exception:
            logger.warning("Failed to update event photo index for %s", active_event_id, exc_info=True)

    result = {
        "filename": r2_key,
        "r2_url": r2_url,
        "share_url": share_url,
        "qr_url": qr_url_path,
        "timestamp": now.isoformat() + "Z",
    }
    if upload_error:
        result["upload_error"] = upload_error
    _last_status = result
    logger.info("Capture complete: %s", r2_key)
    return result


# ------------------------------------------------------------------ #
# Optional GPIO listener (Pi only)
# ------------------------------------------------------------------ #

def _start_gpio(app: Flask) -> None:
    try:
        from gpiozero import Button  # type: ignore[import]
    except ImportError:
        return

    def _handler() -> None:
        if _capture_lock.acquire(blocking=False):
            try:
                _run_capture(app)
            except Exception:
                logger.exception("GPIO capture failed")
            finally:
                _capture_lock.release()

    try:
        btn = Button(17, bounce_time=0.1)
        # Run handler in a daemon thread so gpiozero's callback returns quickly
        btn.when_pressed = lambda: threading.Thread(
            target=_handler, daemon=True
        ).start()
        logger.info("GPIO button listener active on pin 17")
    except Exception:
        logger.warning("GPIO setup failed — running without physical button")


if __name__ == "__main__":
    app = create_app()
    app.run(host="0.0.0.0", port=5000, threaded=True)
