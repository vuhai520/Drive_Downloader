"""Trạng thái dùng chung, kiểm soát hủy và công bố tệp đã kiểm tra."""

from __future__ import annotations

import errno
import os
import re
import subprocess
import threading
import time
import unicodedata
import uuid
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path

NAME = "Drive Media Downloader"
ROOT = Path(__file__).resolve().parent
DEFAULT_DIR = Path.home() / "Downloads" / NAME
FINISHED = {"completed", "cancelled", "failed"}
MODES = {
    "auto": "Tốt nhất",
    "original": "Original PDF",
    "lossless": "Lossless",
    "high": "High Quality",
    "balanced": "Balanced",
    "compact": "Compact",
}


class Problem(Exception):
    """Thông báo có thể hiển thị an toàn."""


class Cancelled(Exception):
    pass


def describe(error):
    if isinstance(error, Problem):
        return str(error)
    if isinstance(error, PermissionError):
        return "Không có quyền đọc hoặc ghi tệp. Kiểm tra thư mục lưu và tệp đang mở."
    if isinstance(error, FileNotFoundError):
        return "Không tìm thấy tệp, thư mục hoặc chương trình cần thiết."
    if isinstance(error, OSError):
        if error.errno == errno.ENOSPC or getattr(error, "winerror", None) == 112:
            return "Ổ đĩa hết dung lượng. Hãy giải phóng chỗ trống rồi thử lại."
        return f"Lỗi đọc/ghi tệp (mã {error.errno}). Kiểm tra đường dẫn và ổ đĩa."
    return f"Không thể hoàn thành bước hiện tại ({type(error).__name__})."


def local_path(value: str) -> Path:
    if not isinstance(value, str) or not value or len(value) > 1024 or any(ord(c) < 32 for c in value):
        raise Problem("Đường dẫn không hợp lệ.")
    if value.startswith(("\\\\", "//")) or not Path(value).is_absolute() or ":" in value[2:]:
        raise Problem("Hãy chọn đường dẫn tuyệt đối trên ổ đĩa cục bộ.")
    return Path(value).resolve()


def safe_stem(title):
    name = unicodedata.normalize("NFC", title)
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069]', "_", name).strip(" .")
    name = name.encode("utf8", "replace")[:160].decode("utf8", "ignore").rstrip(" .") or "Tai lieu"
    if re.fullmatch(
        r"(?:con|nul|prn|aux|conin\$|conout\$|(?:com|lpt)[0-9¹²³])", name.split(".")[0].rstrip(), re.I
    ):
        name = "_" + name
    return name


def publish(source: Path, directory: Path, title: str, ext: str) -> Path:
    """Dùng rename không thay thế trên Windows, hard link nguyên tử trên POSIX."""
    stem = safe_stem(title.removesuffix(Path(title).suffix))
    if os.name == "nt":
        available = 240 - len(str(directory).encode("utf-16-le")) // 2
        if available < 1:
            raise Problem("Đường dẫn lưu quá dài. Hãy chọn thư mục ngắn hơn.")
        stem = stem.encode("utf-16-le")[: available * 2].decode("utf-16-le", "ignore").rstrip(" .") or "T"
        stem = safe_stem(stem)
    for n in range(10000):
        dest = directory / f"{stem}{f' ({n})' if n else ''}.{ext}"
        try:
            if os.name == "nt":
                source.rename(dest)
            else:
                os.link(source, dest)
            return dest
        except FileExistsError:
            continue
    raise Problem("Có quá nhiều tệp trùng tên trong thư mục lưu.")


@dataclass(frozen=True)
class Options:
    folder: Path = DEFAULT_DIR
    pdf: str = "auto"
    video: str = "best"
    threads: int = 4
    text: bool = True
    ocr: str = ""
    paper: str = "auto"
    expected: int = 0


@dataclass(frozen=True)
class Source:
    file_id: str = ""
    resource_key: str = field(default="", repr=False)
    path: Path | None = None


class QueueItem:
    def __init__(self, source: Source, options: Options):
        self.id = uuid.uuid4().hex
        self.source = source
        self.options = options
        self.lock = threading.RLock()
        self.cancel_event = threading.Event()
        self.logs = deque(maxlen=150)
        self.start = self.end = self.net_start = self.net_end = 0.0
        self.output = None
        self.data = dict(
            id=self.id,
            status="waiting",
            title=source.path.name if source.path else "Drive · " + source.file_id[:12] + "…",
            stage="Đang chờ",
            type="",
            kind="",
            quality=MODES[options.pdf],
            threads=options.threads,
            preferred_quality=options.video,
            actual_threads=0,
            total_size=0,
            downloaded_bytes=0,
            output_size=0,
            total_pages=options.expected,
            processed=0,
            good=0,
            failed=0,
            searchable=0,
            ocr_pages=0,
            pixels="",
            dpi="",
            paper="",
            text_status="Đang chờ" if options.text else "Tắt tạo lớp mới",
            ocr=options.ocr or "Tắt",
            filename="",
            error_message="",
            progress=0.0,
        )

    @property
    def status(self):
        with self.lock:
            return self.data["status"]

    def update(self, **fields):
        with self.lock:
            self.data.update(fields)

    def check(self):
        if self.cancel_event.is_set():
            raise Cancelled()

    def log(self, msg):
        with self.lock:
            self.logs.append(time.strftime("[%H:%M:%S] ") + msg)

    def stage(self, msg, progress=None, *, record=True, **fields):
        self.check()
        with self.lock:
            if progress is not None:
                self.data["progress"] = min(99, max(progress, self.data["progress"]))
            self.update(stage=msg, **fields)
            if record:
                self.log(msg)

    def cancel(self):
        with self.lock:
            if self.status in FINISHED:
                return
            self.cancel_event.set()
            if self.status == "waiting":
                self.finish("cancelled", "Đã hủy")
            else:
                self.update(status="cancelling", stage="Đang hủy và dọn tệp tạm")

    def finish(self, status, msg):
        with self.lock:
            self.end = time.monotonic()
            self.update(status=status, stage=msg)
            if status == "completed":
                self.update(progress=100)
            if status == "failed":
                self.update(error_message=msg)
            self.log(msg)

    def network(self, total):
        with self.lock:
            self.net_start = time.monotonic()
            self.net_end = 0
            self.update(total_size=total, downloaded_bytes=0)

    def advance(self, count):
        with self.lock:
            d = self.data
            d["downloaded_bytes"] += count
            if d["total_size"]:
                d["progress"] = min(60, 5 + 55 * d["downloaded_bytes"] / d["total_size"])

    def to_dict(self, detail=True):
        with self.lock:
            now = time.monotonic()
            d = self.data.copy()
            elapsed = (self.end or now) - self.start if self.start else 0
            dur = (self.net_end or self.end or now) - self.net_start if self.net_start else 0
            speed = d["downloaded_bytes"] / dur if dur > 0 else None
            remain = d["total_size"] - d["downloaded_bytes"]
            eta = remain / speed if speed and remain > 0 and not self.net_end and not self.end else None
            d.update(elapsed=elapsed if self.start else None, speed=speed, eta=eta)
            if detail:
                d["logs"] = list(self.logs)
            return d


def run_process(args, job, timeout, log_path=None):
    """Không gọi shell. Chỉ chờ tiến trình trong thời hạn đã đặt."""
    job.check()
    with open(log_path or os.devnull, "wb") as log:
        with subprocess.Popen(
            args,
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=log,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        ) as proc:
            deadline = time.monotonic() + timeout
            try:
                while proc.poll() is None:
                    if job.cancel_event.wait(0.12):
                        raise Cancelled()
                    if time.monotonic() > deadline:
                        raise Problem("Chương trình xử lý cục bộ đã quá thời gian cho phép.")
                job.check()
                return proc.returncode
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait()
