"""Drive Media Downloader – chạy bằng python app.py"""

import argparse
import http.server
import importlib.util
import json
import os
import secrets
import subprocess
import sys
import threading
import urllib.parse
import webbrowser


def dependencies():
    packages = {
        "pymupdf": "PyMuPDF",
        "img2pdf": "img2pdf",
        "PIL": "Pillow",
        "pikepdf": "pikepdf",
        "imageio_ffmpeg": "imageio-ffmpeg",
    }
    missing = [pkg for mod, pkg in packages.items() if importlib.util.find_spec(mod) is None]
    if missing:
        raise SystemExit(
            "Thiếu " + ", ".join(missing) + ". Hãy chạy python -m pip install -r requirements.txt"
        )


if __name__ == "__main__":
    if sys.version_info < (3, 11):
        raise SystemExit("Cần Python 3.11 trở lên. Khuyến nghị Python 3.12 x64.")
    if sys.stdout and hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    dependencies()

from auth import Auth
from core import DEFAULT_DIR, NAME, ROOT, Options, Problem, QueueItem, describe
from drive import Drive, parse_link
from queue_manager import Queue, parse_order
from text_layer import tesseract

WEB = ROOT / "web"
STATIC = {
    "/": ("index.html", "text/html"),
    "/style.css": ("style.css", "text/css"),
    "/dashboard.js": ("dashboard.js", "text/javascript"),
    "/logo.svg": ("logo.svg", "image/svg+xml"),
}


class Dashboard(http.server.ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False

    def __init__(self, port=5000):
        self.auth = Auth()
        self.jobs = Queue(self.auth)
        self.nonce = secrets.token_urlsafe(32)
        self.picker = threading.Lock()
        super().__init__(("127.0.0.1", port), RequestHandler)
        self.host = f"127.0.0.1:{self.server_port}"
        self.base = "http://" + self.host

    def choose(self, what):
        if what not in ("file", "folder") or not self.picker.acquire(False):
            raise Problem("Hãy đóng hộp thoại chọn tệp đang mở.")
        try:
            result = subprocess.run(
                [sys.executable, str(ROOT / "picker.py"), what],
                timeout=180,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
            )
            if result.returncode:
                raise Problem("Không mở được hộp thoại. Có thể dán đường dẫn tuyệt đối.")
            return result.stdout.decode("utf-8").strip()
        finally:
            self.picker.release()


class RequestHandler(http.server.BaseHTTPRequestHandler):
    server: Dashboard

    def setup(self):
        super().setup()
        self.connection.settimeout(10)

    def log_message(self, *args):
        # Không ghi query OAuth, nội dung POST hoặc thông tin người dùng.
        return

    def reply(self, data, status=200, content_type="application/json"):
        if isinstance(data, dict):
            data = json.dumps(data, ensure_ascii=True).encode()
        self.send_response(status)
        self.send_header("Content-Type", content_type + "; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'",
        )
        self.end_headers()
        try:
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            return

    def permitted(self, api=False):
        s = self.server
        if self.headers.get_all("Host") != [s.host]:
            return False
        if api:
            if (
                self.headers.get("Origin", s.base) != s.base
                or self.headers.get("Sec-Fetch-Site", "same-origin") != "same-origin"
            ):
                return False
            return secrets.compare_digest(self.headers.get("X-DMD-Session", "").encode(), s.nonce.encode())
        return True

    def do_OPTIONS(self):
        self.reply({}, 403)

    def do_GET(self):
        url = urllib.parse.urlsplit(self.path)
        if not self.permitted(url.path.startswith("/api/")):
            return self.reply({}, 403)
        if url.path in STATIC:
            file, mime = STATIC[url.path]
            raw = (WEB / file).read_bytes()
            if file == "index.html":
                raw = raw.replace(b"__SESSION__", self.server.nonce.encode())
            return self.reply(raw, 200, mime)
        if url.path == "/oauth/callback":
            try:
                self.server.auth.callback(urllib.parse.parse_qs(url.query, max_num_fields=12))
                msg = "Đã đăng nhập. Bạn có thể đóng thẻ này và trở lại Drive Media Downloader."
            except Problem as exc:
                msg = str(exc)
            except Exception:
                msg = "Không hoàn tất đăng nhập."
            return self.reply(msg.encode(), 200, "text/plain")
        if url.path == "/api/init":
            return self.reply(
                dict(
                    folder=str(DEFAULT_DIR),
                    windows=os.name == "nt",
                    ocr=bool(tesseract()),
                    picker=os.name == "nt" and importlib.util.find_spec("tkinter") is not None,
                    auth=self.server.auth.info(),
                )
            )
        if url.path == "/api/queue/status":
            chosen = urllib.parse.parse_qs(url.query).get("selected", [""])[0]
            return self.reply({**self.server.jobs.status(chosen), "auth": self.server.auth.info()})
        self.reply({}, 404)

    def do_POST(self):
        if not self.permitted(True) or self.headers.get("Origin") != self.server.base:
            return self.reply({}, 403)
        if self.headers.get_content_type() != "application/json" or self.headers.get("Transfer-Encoding"):
            return self.reply({}, 415)
        try:
            lengths = self.headers.get_all("Content-Length", [])
            if len(lengths) != 1 or not 0 < int(lengths[0]) <= 131072:
                return self.reply({"error": "Dữ liệu quá dài hoặc thiếu độ dài."}, 413)
            data = json.loads(self.rfile.read(int(lengths[0])).decode("utf8"))
            if not isinstance(data, dict):
                raise ValueError()
            result = self.dispatch(data)
        except Problem as e:
            return self.reply({"error": str(e)}, 400)
        except (ValueError, TypeError, RecursionError, KeyError):
            return self.reply({"error": "Thông số hoặc dữ liệu JSON không hợp lệ."}, 400)
        except Exception as e:
            return self.reply({"error": describe(e)}, 500)
        self.reply(result)

    def dispatch(self, data):
        s = self.server
        if self.path == "/api/info":
            source = parse_link(data.get("url"))
            meta = Drive(QueueItem(source, Options()), s.auth).metadata()
            return {
                "title": meta.get("name", ""),
                "type": meta["mimeType"],
                "size": meta.get("size"),
                "video": meta.get("videoMediaMetadata", {}),
                "canDownload": True,
            }
        if self.path == "/api/queue/add":
            order = parse_order(data)
            if not order[0].source.path:
                s.auth.headers()
            return s.jobs.add(order)
        if self.path == "/api/choose":
            return {"path": s.choose(data.get("what"))}
        if self.path == "/api/auth/start":
            return {"url": s.auth.begin(s.base)}
        if self.path == "/api/auth/key":
            s.auth.set_key(data.get("key"))
            return {}
        if self.path == "/api/auth/clear":
            s.auth.clear()
            return {}
        if self.path == "/api/queue/folder":
            s.jobs.open_output(data.get("id"), True)
            return {}
        if self.path.startswith("/api/queue/"):
            return s.jobs.action(self.path[11:], data.get("id"))
        raise Problem("Đường dẫn không được hỗ trợ.")


def main():
    parser = argparse.ArgumentParser(description=NAME)
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--port", type=int, default=5000)
    args = parser.parse_args()
    try:
        server = Dashboard(args.port)
    except (OSError, Problem, OverflowError) as e:
        sys.exit(str(e) if isinstance(e, Problem) else "Không mở được cổng. Thử python app.py --port 5050")
    with server:
        print(f"\n{NAME}\nMở {server.base} bằng trình duyệt. Nhấn Ctrl+C để dừng.\n", flush=True)
        server.jobs.worker.start()
        try:
            if not args.no_browser:
                webbrowser.open(server.base)
            server.serve_forever()
        except KeyboardInterrupt:
            print("Đang hủy tác vụ và dọn dữ liệu tạm…")
        finally:
            server.jobs.shutdown()
            server.auth.clear()


if __name__ == "__main__":
    main()
