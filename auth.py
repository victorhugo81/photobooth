"""Admin PIN protection + guest retake tokens.

Set ADMIN_PIN in .env to protect the admin page and every route that changes
state. When ADMIN_PIN is empty the app stays open (backwards compatible) and the
admin page shows a warning.

Guests never log in. They may:
  * use the booth (GET pages, MJPEG stream, POST /capture)
  * view gallery / live-show / photo pages
  * delete *their own* just-taken photo (Retake) with a single-use token that
    /capture returns as ``delete_token``.
"""
from __future__ import annotations

import datetime
import hmac
import logging
import os
import re
import secrets
import threading
import time
from pathlib import Path

from flask import (Flask, jsonify, redirect, render_template, request,
                   session, url_for)

logger = logging.getLogger(__name__)

# Photo keys look like "2026-12-23/photo_20261223_143022.jpg"
_PHOTO_KEY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}/photo_[A-Za-z0-9_-]+\.jpg$")

# Endpoints that need admin even for GET (they reveal private data)
_ADMIN_GET_ENDPOINTS = {"admin", "get_env_route", "list_events"}

# State-changing endpoints guests are allowed to call
_PUBLIC_WRITE_ENDPOINTS = {"capture", "delete_photo_route", "login"}

# ── Login rate limiting ──────────────────────────────────────────────────────
_MAX_FAILS = 5
_LOCKOUT_S = 60
_fails: dict[str, list[float]] = {}
_fails_lock = threading.Lock()

# ── Retake tokens: token → (photo key, expiry) ───────────────────────────────
_TOKEN_TTL_S = 15 * 60
_tokens: dict[str, tuple[str, float]] = {}
_tokens_lock = threading.Lock()


def admin_pin() -> str:
    return (os.environ.get("ADMIN_PIN") or "").strip()


def is_admin() -> bool:
    return not admin_pin() or bool(session.get("admin"))


def safe_photo_path(photos_dir: Path, key: str) -> Path | None:
    """Return the on-disk path for *key* if it is a well-formed photo key that
    stays inside *photos_dir*; otherwise None (blocks ../ traversal)."""
    if not key or not _PHOTO_KEY_RE.match(key):
        return None
    base = photos_dir.resolve()
    path = (base / key).resolve()
    if base not in path.parents:
        return None
    return path


def issue_delete_token(key: str) -> str:
    token = secrets.token_urlsafe(16)
    now = time.time()
    with _tokens_lock:
        for t, (_, exp) in list(_tokens.items()):   # drop expired
            if exp < now:
                del _tokens[t]
        _tokens[token] = (key, now + _TOKEN_TTL_S)
    return token


def consume_delete_token(key: str, token: str | None) -> bool:
    if not token:
        return False
    with _tokens_lock:
        entry = _tokens.get(token)
        if not entry or entry[0] != key or entry[1] < time.time():
            return False
        del _tokens[token]
    return True


def _client_ip() -> str:
    return request.remote_addr or "?"


def _locked_out(ip: str) -> int:
    """Seconds remaining in lockout for *ip* (0 = not locked)."""
    now = time.time()
    with _fails_lock:
        recent = [t for t in _fails.get(ip, []) if now - t < _LOCKOUT_S]
        _fails[ip] = recent
        if len(recent) >= _MAX_FAILS:
            return int(_LOCKOUT_S - (now - recent[0])) + 1
    return 0


def _record_fail(ip: str) -> None:
    with _fails_lock:
        _fails.setdefault(ip, []).append(time.time())


def _load_secret_key(app: Flask) -> str:
    """Persistent session key in instance/secret_key (gitignored)."""
    env_key = os.environ.get("SECRET_KEY")
    if env_key:
        return env_key
    path = Path(app.instance_path) / "secret_key"
    try:
        return path.read_text().strip()
    except FileNotFoundError:
        path.parent.mkdir(parents=True, exist_ok=True)
        key = secrets.token_hex(32)
        path.write_text(key)
        try:
            path.chmod(0o600)
        except OSError:
            pass
        return key


def _safe_next(target: str | None) -> str:
    # Only allow local paths, never "//evil.com" or absolute URLs
    if target and target.startswith("/") and not target.startswith("//"):
        return target
    return "/admin"


def init_auth(app: Flask) -> None:
    app.secret_key = _load_secret_key(app)
    app.config.update(
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",          # blocks cross-site POSTs
        PERMANENT_SESSION_LIFETIME=datetime.timedelta(hours=12),
    )

    @app.context_processor
    def _inject_auth():
        return {"is_admin": is_admin(), "admin_pin_set": bool(admin_pin())}

    @app.before_request
    def _require_admin():
        if not admin_pin() or session.get("admin"):
            return None
        endpoint = request.endpoint or ""
        if endpoint in ("static", "login", "logout"):
            return None
        needs_admin = (
            endpoint in _ADMIN_GET_ENDPOINTS
            or (request.method not in ("GET", "HEAD", "OPTIONS")
                and endpoint not in _PUBLIC_WRITE_ENDPOINTS)
        )
        if not needs_admin:
            return None
        if request.method == "GET" and not request.path.startswith("/api/"):
            return redirect(url_for("login", next=request.full_path.rstrip("?")))
        return jsonify({"error": "Admin login required"}), 401

    @app.route("/login", methods=["GET", "POST"])
    def login():
        if not admin_pin():
            return redirect("/admin")
        error = ""
        next_url = _safe_next(request.values.get("next"))
        if request.method == "POST":
            ip = _client_ip()
            wait = _locked_out(ip)
            if wait:
                error = f"Too many attempts — try again in {wait}s"
            elif hmac.compare_digest(request.form.get("pin", "").strip().encode(),
                                     admin_pin().encode()):
                session.clear()
                session["admin"] = True
                session.permanent = True
                with _fails_lock:
                    _fails.pop(ip, None)
                logger.info("Admin login from %s", ip)
                return redirect(next_url)
            else:
                _record_fail(ip)
                logger.warning("Failed admin login from %s", ip)
                error = "Wrong PIN"
        return render_template("login.html", error=error, next_url=next_url,
                               ui_theme=_ui_theme(app)), (401 if error else 200)

    @app.route("/logout", methods=["GET", "POST"])
    def logout():
        session.clear()
        return redirect("/")


def _ui_theme(app: Flask) -> str:
    getter = app.config.get("UI_THEME_GETTER")
    try:
        return getter() if getter else "dark"
    except Exception:
        return "dark"
