"""Hàng đợi tuần tự, mỗi tác vụ dùng một thư mục tạm riêng."""

from __future__ import annotations

import os
import re
import tempfile
import threading
import time
from pathlib import Path

import office
from core import (
    DEFAULT_DIR,
    FINISHED,
    MODES,
    Cancelled,
    Options,
    Problem,
    QueueItem,
    Source,
    describe,
    local_path,
    publish,
)
from documents import PAPER, PageInput, build_pdf, existing_pdf, manifest
from drive import Drive, parse_link
from video import EXTENSIONS, prepare_video

NATIVE = {
    "application/vnd.google-apps." + name for name in ("document", "spreadsheet", "presentation", "drawing")
}
PDF = "application/pdf"
IMAGES = {"image/jpeg", "image/png"}
LIMIT = 100


def parse_order(data):
    threads = data.get("threads", 4)
    expected = data.get("expected", 0)
    if (
        type(threads) != int
        or not 1 <= threads <= 16
        or type(expected) != int
        or not 0 <= expected <= 20000
    ):
        raise Problem("Số luồng hoặc số trang ngoài giới hạn.")
    mode = data.get("pdf", "auto")
    video = data.get("preferred_quality", "best")
    ocr = data.get("ocr", "")
    text = data.get("text", True)
    paper = data.get("paper", "auto")
    if mode not in MODES or video not in ("best", "1080p", "720p", "360p") or paper not in ("auto", *PAPER):
        raise Problem("Chế độ chất lượng hoặc khổ giấy không hợp lệ.")
    if (
        type(text) != bool
        or ocr not in ("", "eng", "vie", "vie+eng")
        or ocr
        and (not text or mode == "original")
    ):
        raise Problem("Chỉ bật OCR khi tạo lớp chữ cho bản xử lý.")
    folder = local_path(data["folder"]) if data.get("folder") else DEFAULT_DIR
    opts = Options(folder, mode, video, threads, text, ocr, paper, expected)
    if data.get("local"):
        path = local_path(data["local"])
        if path.suffix.lower() not in (".pdf", ".json", ".jpg", ".jpeg", ".png") or not path.is_file():
            raise Problem("Hãy chọn tệp PDF, PNG, JPEG hoặc manifest JSON trên máy.")
        return [QueueItem(Source(path=path), opts)]
    raw = data.get("urls", [])
    if isinstance(raw, str):
        raw = [raw]
    if not isinstance(raw, list) or not all(isinstance(x, str) for x in raw):
        raise Problem("Danh sách liên kết không hợp lệ.")
    sources = {}
    for row in raw:
        for url in re.split(r"[\s,]+", row.strip()):
            if url:
                s = parse_link(url)
                sources[s.file_id] = s
    if not 1 <= len(sources) <= 50:
        raise Problem("Nhập từ 1 đến 50 liên kết mỗi lần.")
    return [QueueItem(item, opts) for item in sources.values()]


def prepare(job, folder, auth):
    local = job.source.path
    opts = job.options
    job.stage("Phân tích tài liệu và loại tệp", 1)
    if local:
        job.stage("Kiểm tra quyền đọc tệp cục bộ", 3)
        if not local.is_file():
            raise Problem("Không tìm thấy tệp đã chọn.")
        suffix = local.suffix.lower()
        job.update(type={".pdf": "PDF", ".json": "Bộ trang JSON"}.get(suffix, "Ảnh"), status="downloading")
        job.stage("Đọc dữ liệu nguồn cục bộ", 5)
        if suffix == ".pdf":
            copy = folder / "copy.pdf"
            before = local.stat()
            count = 0
            with local.open("rb") as src, copy.open("xb") as dst:
                while block := src.read(262144):
                    job.check()
                    dst.write(block)
                    count += len(block)
                    job.stage("Sao chép PDF cục bộ", 5 + 50 * count / max(before.st_size, 1), record=False)
            if local.stat().st_mtime_ns != before.st_mtime_ns or count != before.st_size:
                raise Problem("Tệp nguồn vừa thay đổi. Hãy thử lại.")
            return existing_pdf(copy, folder, job), "pdf"
        if opts.pdf == "original":
            raise Problem("Nguồn ảnh không có PDF gốc. Hãy chọn Lossless để tạo bản mới.")
        job.log("Không có PDF gốc. Tạo Reconstructed PDF từ ảnh được chọn.")
        entries = manifest(local, job) if suffix == ".json" else [PageInput(local)]
        return build_pdf(entries, folder, job), "pdf"
    drive = Drive(job, auth)
    job.stage("Kiểm tra quyền tải trên Google Drive", 3)
    meta = drive.metadata()
    mime = meta["mimeType"]
    title = str(meta.get("name") or "Drive")[:512]
    job.update(title=title, type=mime)
    if mime.startswith("video/"):
        if mime not in EXTENSIONS:
            raise Problem("Chưa hỗ trợ định dạng video này. Không chuyển video thành tài liệu.")
        job.update(quality=opts.video, kind="Video")
        source = folder / ("video." + EXTENSIONS[mime])
        drive.download(meta, source, opts.threads)
        return prepare_video(source, meta, job)
    if mime != PDF and opts.pdf == "original":
        raise Problem("Không có Original PDF cho loại tệp này. Hãy chọn chế độ tái tạo.")
    if mime == PDF or mime in NATIVE:
        export = mime in NATIVE
        if export:
            job.log("Không có PDF gốc. Dùng bản xuất PDF của Google, giới hạn 10 MB.")
        job.update(kind="Reconstructed PDF" if export else "Original PDF")
        source = folder / "source.pdf"
        drive.download(meta, source, export=export)
        return existing_pdf(source, folder, job, not export), "pdf"
    if mime in IMAGES:
        job.log("Nguồn ảnh được phép tải. Tạo Reconstructed PDF từ ảnh gốc.")
        source = folder / "source.img"
        drive.download(meta, source)
        return build_pdf([PageInput(source)], folder, job), "pdf"
    if mime in office.OFFICE:
        job.log("Không có PDF gốc. Dùng LibreOffice để xuất PDF trên máy.")
        office.executable()
        source = folder / ("office." + office.OFFICE[mime])
        drive.download(meta, source)
        return existing_pdf(office.convert(source, job), folder, job, False), "pdf"
    raise Problem(
        "Loại tệp không được hỗ trợ. Hãy chọn PDF, ảnh, tài liệu, trang tính, trang trình bày hoặc video."
    )


def execute(job, auth):
    try:
        with job.lock:
            if job.status in FINISHED:
                return
            job.start = time.monotonic()
            job.check()
            job.update(status="fetching")
        directory = job.options.folder
        directory.mkdir(parents=True, exist_ok=True)
        if not directory.is_dir():
            raise Problem("Đường dẫn lưu không phải thư mục.")
        with tempfile.TemporaryDirectory(dir=directory, prefix=".dmd-") as temp:
            folder = Path(temp)
            result, ext = prepare(job, folder, auth)
            size = result.stat().st_size
            with job.lock:
                job.check()
                title = job.data["title"]
                if job.data["kind"] == "Reconstructed PDF":
                    title = Path(title).stem + " - reconstructed.pdf"
                job.output = publish(result, directory, title, ext)
                job.update(filename=str(job.output), output_size=size)
                job.finish("completed", "Hoàn thành")
    except Cancelled:
        job.finish("cancelled", "Đã hủy")
    except Exception as exc:
        if job.output:
            job.log("Đã lưu tệp nhưng chưa dọn hết tệp tạm. " + describe(exc))
        elif job.cancel_event.is_set():
            job.finish("cancelled", "Đã hủy")
        else:
            job.finish("failed", describe(exc))


class Queue:
    def __init__(self, auth):
        self.auth = auth
        self.items = []
        self.condition = threading.Condition()
        self.closed = False
        self.worker = threading.Thread(target=self.queue_worker, name="drive-queue")

    def queue_worker(self):
        while True:
            with self.condition:
                self.condition.wait_for(
                    lambda: self.closed or any(j.status == "waiting" for j in self.items)
                )
                if self.closed:
                    return
                job = next(j for j in self.items if j.status == "waiting")
                job.update(status="fetching")
            execute(job, self.auth)

    def add(self, jobs):
        with self.condition:
            if self.closed or len(self.items) + len(jobs) > LIMIT:
                raise Problem("Hàng đợi đã đầy. Hãy dọn các mục đã kết thúc.")
            self.items.extend(jobs)
            self.condition.notify()
            return {"ids": [j.id for j in jobs]}

    def find(self, ident):
        with self.condition:
            for j in self.items:
                if ident == j.id:
                    return j
        raise Problem("Không tìm thấy tác vụ.")

    def status(self, selected):
        with self.condition:
            active = next((j for j in self.items if j.status not in FINISHED), None)
            fallback = active or (self.items[-1] if self.items else None)
            chosen = next((j for j in self.items if j.id == selected), fallback)
            return {
                "queue": [j.to_dict(j is chosen) for j in self.items],
                "selected": chosen.id if chosen else "",
            }

    def action(self, action, ident):
        with self.condition:
            if action == "clear":
                self.items[:] = [j for j in self.items if j.status not in FINISHED]
            elif action == "cancel":
                for j in [self.find(ident)] if ident else self.items:
                    j.cancel()
            elif action == "retry":
                job = self.find(ident)
                if job.status not in ("failed", "cancelled"):
                    raise Problem("Chỉ thử lại tác vụ lỗi hoặc đã hủy.")
                self.items.remove(job)
                return self.add([QueueItem(job.source, job.options)])
            elif action == "open":
                self.open_output(ident)
            else:
                raise Problem("Thao tác không hợp lệ.")
            return {}

    def open_output(self, ident, folder=False):
        if os.name != "nt":
            raise Problem("Mở tệp trực tiếp chỉ được hỗ trợ trên Windows.")
        job = self.find(ident)
        target = job.output
        if (
            not target
            or job.status != "completed"
            or not target.is_file()
            or target.is_symlink()
            or target.resolve().parent != job.options.folder
        ):
            raise Problem("Không tìm thấy tệp đầu ra đã kiểm tra.")
        os.startfile(str(target.parent if folder else target))

    def shutdown(self):
        with self.condition:
            self.closed = True
            for j in self.items:
                j.cancel()
            self.condition.notify_all()
        if self.worker.is_alive():
            self.worker.join()
