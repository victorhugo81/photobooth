"""Camera abstraction with five tiers:
  1. picamera2 — Raspberry Pi camera module (production)
  2. USB webcam (cv2, MJPEG) — any UVC camera found under /dev/video*
  3. GStreamer (libcamerasrc / pipewiresrc) — libcamera-only laptop cameras
     such as Intel IPU6 MIPI sensors that cv2 cannot open directly
  4. cv2.VideoCapture(0) — other laptop camera (development)
  5. Synthetic test pattern — no hardware at all (CI / design)
"""
import io
import logging
import os
import shutil
import subprocess
import threading
import time

from PIL import Image, ImageDraw

logger = logging.getLogger(__name__)

try:
    from picamera2 import Picamera2  # type: ignore[import]
    _PICAMERA2 = True
except ImportError:
    _PICAMERA2 = False

try:
    import cv2  # type: ignore[import]
    _CV2 = True
except ImportError:
    _CV2 = False


class Camera:
    def __init__(self, width: int = 1280, height: int = 720) -> None:
        self.width = width
        self.height = height
        self._lock = threading.Lock()
        self._frame: bytes | None = None
        self._thread: threading.Thread | None = None
        self._running = False
        self._picam = None
        self._cap = None  # cv2.VideoCapture
        self._gst: subprocess.Popen | None = None
        self._gst_frame: bytes | None = None
        self._gst_thread: threading.Thread | None = None

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    def start(self) -> None:
        if _PICAMERA2:
            self._picam = Picamera2()
            config = self._picam.create_video_configuration(
                main={"size": (self.width, self.height), "format": "RGB888"},
            )
            self._picam.configure(config)
            self._picam.start()
            logger.info("picamera2 started (%dx%d)", self.width, self.height)
        elif self._start_usb_webcam():
            pass
        elif self._start_gstreamer():
            pass
        elif _CV2:
            cap = cv2.VideoCapture(0)
            if cap.isOpened() and cap.read()[0]:
                cap.set(cv2.CAP_PROP_FRAME_WIDTH, self.width)
                cap.set(cv2.CAP_PROP_FRAME_HEIGHT, self.height)
                self._cap = cap
                logger.info("cv2.VideoCapture fallback started")
            else:
                cap.release()
                logger.warning("cv2.VideoCapture(0) failed — using test pattern")
        else:
            logger.warning("No camera library available — using test pattern")

        self._running = True
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._running = False
        if self._thread:
            self._thread.join(timeout=2)
        if self._picam:
            self._picam.stop()
            self._picam.close()
            self._picam = None
        if self._cap:
            self._cap.release()
            self._cap = None
        self._stop_gstreamer()

    # ------------------------------------------------------------------
    # USB webcam tier (UVC devices via cv2)
    # ------------------------------------------------------------------

    def _start_usb_webcam(self) -> bool:
        """Open the first UVC webcam that delivers a frame.

        Checked before GStreamer because libcamerasrc also picks up UVC
        webcams and may choose an uncompressed 4K mode that never delivers
        frames. cv2.VideoCapture(0) alone isn't enough either: on laptops
        with Intel IPU6, /dev/video0 is a raw sensor node, not the webcam.
        """
        if not _CV2:
            return False
        sysfs = "/sys/class/video4linux"
        if not os.path.isdir(sysfs):
            return False

        def index(name: str) -> int:
            return int(name[5:]) if name[5:].isdigit() else 1 << 30

        for name in sorted(os.listdir(sysfs), key=index):
            if not name.startswith("video"):
                continue
            driver = os.path.realpath(os.path.join(sysfs, name, "device", "driver"))
            if os.path.basename(driver) != "uvcvideo":
                continue
            cap = cv2.VideoCapture(f"/dev/{name}", cv2.CAP_V4L2)
            if not cap.isOpened():
                cap.release()
                continue
            # MJPEG keeps HD frames within USB 2 bandwidth.
            cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))
            cap.set(cv2.CAP_PROP_FRAME_WIDTH, self.width)
            cap.set(cv2.CAP_PROP_FRAME_HEIGHT, self.height)
            if cap.read()[0]:
                self._cap = cap
                try:
                    with open(os.path.join(sysfs, name, "name")) as f:
                        label = f.read().strip()
                except OSError:
                    label = name
                logger.info("USB webcam started: /dev/%s (%s)", name, label)
                return True
            cap.release()
        return False

    # ------------------------------------------------------------------
    # GStreamer tier (libcamera cameras, e.g. Intel IPU6)
    # ------------------------------------------------------------------

    def _start_gstreamer(self) -> bool:
        if not shutil.which("gst-launch-1.0") or not shutil.which("gst-inspect-1.0"):
            return False
        for source in ("libcamerasrc", "pipewiresrc"):
            if subprocess.run(
                ["gst-inspect-1.0", "--exists", source],
                capture_output=True,
            ).returncode != 0:
                continue
            cmd = [
                "gst-launch-1.0", "-q", source, "!",
                "videoconvert", "!", "videoscale", "!",
                f"video/x-raw,width={self.width},height={self.height}", "!",
                "jpegenc", "quality=90", "!", "fdsink", "fd=1",
            ]
            # libcamera's GPU (EGL) debayer fails on some drivers (e.g. NVIDIA)
            # and silently produces no frames; CPU debayer works everywhere.
            env = {**os.environ, "LIBCAMERA_SOFTISP_MODE": os.environ.get("LIBCAMERA_SOFTISP_MODE", "cpu")}
            self._gst = subprocess.Popen(
                cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=0, env=env,
            )
            self._gst_thread = threading.Thread(target=self._gst_reader, daemon=True)
            self._gst_thread.start()
            deadline = time.time() + 8
            while time.time() < deadline and self._gst.poll() is None:
                if self._gst_frame is not None:
                    logger.info("GStreamer %s started (%dx%d)", source, self.width, self.height)
                    return True
                time.sleep(0.1)
            logger.warning("GStreamer %s produced no frames", source)
            self._stop_gstreamer()
        return False

    def _gst_reader(self) -> None:
        """Split the concatenated JPEG stream on SOI/EOI markers."""
        proc = self._gst
        buf = b""
        while proc and proc.poll() is None:
            chunk = proc.stdout.read(65536)
            if not chunk:
                break
            buf += chunk
            while True:
                start = buf.find(b"\xff\xd8")
                if start < 0:
                    buf = b""
                    break
                end = buf.find(b"\xff\xd9", start + 2)
                if end < 0:
                    buf = buf[start:]
                    break
                self._gst_frame = buf[start:end + 2]
                buf = buf[end + 2:]

    def _stop_gstreamer(self) -> None:
        if self._gst:
            self._gst.terminate()
            try:
                self._gst.wait(timeout=2)
            except subprocess.TimeoutExpired:
                self._gst.kill()
            self._gst = None
        self._gst_frame = None

    # ------------------------------------------------------------------
    # Frame capture loop
    # ------------------------------------------------------------------

    def _run(self) -> None:
        while self._running:
            try:
                frame = self._capture_frame()
                with self._lock:
                    self._frame = frame
            except Exception:
                logger.exception("Frame capture error")
            time.sleep(0.033)  # ~30 fps

    def _capture_frame(self) -> bytes:
        if self._gst is not None and self._gst_frame is not None:
            return self._gst_frame
        img = self._capture_image()
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=80)
        return buf.getvalue()

    def _capture_image(self) -> Image.Image:
        if self._picam is not None:
            arr = self._picam.capture_array()
            return Image.fromarray(arr[:, :, ::-1])  # BGR→RGB (picamera2 RGB888 is BGR in memory)
        if self._cap is not None:
            ret, frame = self._cap.read()
            if ret:
                rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
                return Image.fromarray(rgb)
        return self._test_pattern()

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def get_frame(self) -> bytes | None:
        with self._lock:
            return self._frame

    def capture_photo(self, filepath: str) -> None:
        """Save a full-resolution still to *filepath* (JPEG)."""
        if self._picam is not None:
            # Switch to the camera's native still resolution (full sensor),
            # capture, then automatically switch back to the video stream.
            still_config = self._picam.create_still_configuration()
            self._picam.switch_mode_and_capture_file(still_config, filepath)
            return
        elif self._gst is not None and self._gst_frame is not None:
            with open(filepath, "wb") as f:
                f.write(self._gst_frame)
            return
        elif self._cap is not None:
            ret, frame = self._cap.read()
            if ret:
                cv2.imwrite(filepath, frame, [cv2.IMWRITE_JPEG_QUALITY, 95])
                return
            # fall through to PIL save
        img = self._test_pattern(add_timestamp=True)
        img.save(filepath, "JPEG", quality=95)

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _test_pattern(self, add_timestamp: bool = False) -> Image.Image:
        img = Image.new("RGB", (self.width, self.height), (28, 28, 46))
        draw = ImageDraw.Draw(img)
        lines = [
            "PHOTOBOOTH",
            "No Camera Connected",
        ]
        if add_timestamp:
            import datetime
            lines.append(datetime.datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S UTC"))

        y = self.height // 2 - len(lines) * 14
        for line in lines:
            # Rough centering: default PIL font is 6px wide per char
            x = max(0, self.width // 2 - len(line) * 4)
            draw.text((x, y), line, fill=(180, 180, 220))
            y += 28
        return img


# ------------------------------------------------------------------
# MJPEG generator (Flask streaming response)
# ------------------------------------------------------------------

def mjpeg_generator(camera: Camera):
    """Yield MJPEG boundary frames forever."""
    while True:
        frame = camera.get_frame()
        if frame:
            yield (
                b"--frame\r\n"
                b"Content-Type: image/jpeg\r\n\r\n" + frame + b"\r\n"
            )
        time.sleep(0.033)
