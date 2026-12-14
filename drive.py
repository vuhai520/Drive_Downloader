"""Google Drive v3. Chỉ dùng tải tệp gốc và xuất tài liệu được phép."""

from __future__ import annotations

import hashlib
import http.client
import json
import re
import threading
import time
import urllib.error
import urllib.parse
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

from auth import send
from core import Problem, Source

API = "https://www.googleapis.com/drive/v3/files/"
FIELDS = "id,name,mimeType,size,version,md5Checksum,sha1Checksum,sha256Checksum,capabilities(canDownload),videoMediaMetadata(width,height,durationMillis)"
CHUNK = 256 * 1024
RETRY = (408, 429, 500, 502, 503, 504)


def parse_link(raw):
    if not isinstance(raw, str) or len(raw) > 4096:
        raise Problem("Liên kết không hợp lệ hoặc quá dài.")
    raw = raw.strip()
    key = ""
    if "://" in raw:
        url = urllib.parse.urlsplit(raw)
        if url.scheme != "https" or url.netloc.lower() not in ("drive.google.com", "docs.google.com"):
            raise Problem("Chỉ chấp nhận liên kết HTTPS của Drive, Docs hoặc ID tệp.")
        params = urllib.parse.parse_qs(url.query, max_num_fields=50)
        match = re.search(r"/d/([\w-]+)(?:/|$)", url.path)
        raw = match[1] if match else params.get("id", params.get("docid", [""]))[0]
        key = params.get("resourcekey", [""])[0]
    if not re.fullmatch("[A-Za-z0-9_-]{10,180}", raw) or not re.fullmatch("[A-Za-z0-9_-]{0,200}", key):
        raise Problem("Liên kết thiếu ID tệp hợp lệ hoặc là liên kết thư mục.")
    return Source(raw, key)


class Temporary(Exception):
    def __init__(self, message, delay=0):
        super().__init__(message)
        self.delay = delay


class NoRanges(Exception):
    pass


def retry_delay(value):
    if not value:
        return 0
    if value.isdigit():
        return int(value)
    try:
        return max(0, (parsedate_to_datetime(value) - datetime.now(timezone.utc)).total_seconds())
    except (TypeError, ValueError, OverflowError):
        return 0


def read(res, size):
    try:
        return res.read(size)
    except (OSError, http.client.HTTPException) as e:
        raise Temporary("Mạng bị ngắt hoặc quá thời gian đọc") from e


def content_length(res):
    val = res.headers.get("Content-Length")
    if val is not None and not re.fullmatch(r"[0-9]{1,18}", val):
        raise Problem("Content-Length không hợp lệ.")
    return int(val) if val else None


def hashes(meta):
    return {k: meta[k + "Checksum"].lower() for k in ("md5", "sha1", "sha256") if meta.get(k + "Checksum")}


class Drive:
    def __init__(self, job, auth):
        self.job = job
        self.auth = auth
        self.url = API + job.source.file_id
        self.stop = threading.Event()
        self.lock = threading.Lock()
        self.pause_until = 0

    def check(self):
        self.job.check()
        if self.stop.is_set():
            raise Problem("Đã dừng các luồng còn lại.")

    def retry(self, operation):
        for attempt in range(3):
            while True:
                self.check()
                delay = self.pause_until - time.monotonic()
                if delay <= 0:
                    break
                self.job.cancel_event.wait(min(0.2, delay))
            try:
                return operation()
            except Temporary as e:
                if attempt == 2 or e.delay > 60:
                    suffix = f" Thử lại sau ít nhất {int(e.delay) + 1} giây." if e.delay else ""
                    raise Problem(str(e) + "." + suffix) from e
                delay = max(2**attempt, e.delay)
                self.job.log(f"{e}. Thử lại sau {delay:.1f} giây ({attempt + 1}/2).")
                with self.lock:
                    self.pause_until = max(self.pause_until, time.monotonic() + delay)

    def request(self, mode, span=None):
        self.check()
        url = self.url
        if mode == "meta":
            url += "?supportsAllDrives=true&fields=" + urllib.parse.quote(FIELDS)
        elif mode == "export":
            url += "/export?mimeType=application%2Fpdf"
        else:
            url += "?alt=media&supportsAllDrives=true"
        headers = {"Accept-Encoding": "identity", **self.auth.headers()}
        s = self.job.source
        if s.resource_key:
            headers["X-Goog-Drive-Resource-Keys"] = s.file_id + "/" + s.resource_key
        if span:
            headers["Range"] = "bytes=%d-%d" % span
        try:
            return send(urllib.request.Request(url, headers=headers))
        except urllib.error.HTTPError as e:
            with e:
                if e.code in RETRY:
                    raise Temporary(
                        f"Google tạm thời trả HTTP {e.code}", retry_delay(e.headers.get("Retry-After"))
                    ) from e
                if e.code == 416 and span == (0, 0):
                    raise NoRanges() from e
                reason = {
                    400: "Yêu cầu hoặc API key không hợp lệ",
                    401: "Cần đăng nhập lại",
                    403: "Thiếu quyền tải, API chưa bật, hết hạn mức hoặc bản xuất vượt giới hạn",
                    404: "Không tìm thấy tệp hoặc tài khoản không có quyền xem",
                    416: "Khoảng byte không hợp lệ. Tệp có thể đã thay đổi",
                }.get(e.code, "Máy chủ từ chối yêu cầu")
                if 300 <= e.code < 400:
                    reason = "Đã chặn chuyển hướng để bảo vệ thông tin đăng nhập"
                raise Problem(f"{reason} (HTTP {e.code}).") from e
        except (OSError, http.client.HTTPException) as e:
            raise Temporary("Không kết nối được với Google hoặc đã hết thời gian chờ") from e

    def metadata(self):
        def get():
            with self.request("meta") as res:
                if res.status != 200:
                    raise Problem("Không đọc được thông tin tệp.")
                raw = read(res, 256 * 1024)
                if content_length(res) is not None and content_length(res) != len(raw):
                    raise Temporary("Thông tin tệp chưa đầy đủ")
                try:
                    obj = json.loads(raw)
                except ValueError as e:
                    raise Problem("Google không trả về metadata JSON hợp lệ.") from e
                if (
                    not isinstance(obj, dict)
                    or obj.get("id") != self.job.source.file_id
                    or not obj.get("mimeType")
                ):
                    raise Problem("Metadata không hợp lệ hoặc ID không khớp.")
                return obj

        meta = self.retry(get)
        if (meta.get("capabilities") or {}).get("canDownload") is not True:
            raise Problem(
                "Google không xác nhận quyền tải (canDownload). Đã dừng, không lấy dữ liệu xem trước."
            )
        return meta

    @staticmethod
    def verify_headers(res, first, last, total):
        if res.headers.get("Content-Encoding", "identity").lower() != "identity":
            raise Problem("Máy chủ thay đổi cách mã hóa dữ liệu tải.")
        if first is not None:
            expected = f"bytes {first}-{last}/{total}"
            if res.status != 206 or res.headers.get("Content-Range") != expected:
                raise Problem("Sai Content-Range hoặc máy chủ bỏ qua yêu cầu Range.")
            size = last - first + 1
        else:
            if res.status != 200 or res.headers.get("Content-Range"):
                raise Problem("Google không trả lại tệp đầy đủ.")
            size = total
        length = content_length(res)
        if size and length is not None and length != size:
            raise Problem("Dung lượng HTTP khác với dữ liệu nguồn.")
        if "text/html" in res.headers.get("Content-Type", "").lower():
            raise Problem("Nhận được trang HTML thay vì tệp.")
        return size or length or 0

    def probe(self, total):
        try:
            with self.request("media", (0, 0)) as res:
                if res.status == 200:
                    return False
                self.verify_headers(res, 0, 0, total)
                if len(read(res, 2)) != 1:
                    raise Temporary("Phản hồi thử Range chưa đầy đủ")
                return True
        except NoRanges:
            return False

    def part(self, path, total, first=None, last=None, mode="media"):
        def download():
            self.check()
            partial = first is not None
            offset = path.stat().st_size if path.exists() else 0
            if not partial and offset:
                self.job.advance(-offset)
                path.unlink()
                offset = 0
            if partial and offset == last - first + 1:
                return
            start = first + offset if partial else None
            with self.request(mode, (start, last) if partial else None) as res:
                size = self.verify_headers(res, start, last, total)
                if not total and size:
                    self.job.update(total_size=size)
                if not size and mode != "export":
                    raise Problem("Không xác định được dung lượng để đối chiếu.")
                count = 0
                with path.open("ab" if offset else "wb") as f:
                    while True:
                        self.check()
                        data = read(res, CHUNK)
                        if not data:
                            break
                        count += len(data)
                        if (size and count > size) or (mode == "export" and count > 10 * 1024 * 1024):
                            raise Problem("Dữ liệu vượt kích thước cho phép.")
                        f.write(data)
                        self.job.advance(len(data))
                if not count or size and count != size:
                    raise Temporary("Dữ liệu tải bị thiếu")

        self.retry(download)

    def parallel(self, dest, total, n):
        parts = []
        with ThreadPoolExecutor(max_workers=n) as pool:
            work = []
            for i in range(n):
                a, b = i * total // n, (i + 1) * total // n - 1
                path = dest.parent / f"part-{i}"
                parts.append((path, b - a + 1))
                work.append(pool.submit(self.part, path, total, a, b))
            try:
                for task in as_completed(work):
                    task.result()
            finally:
                self.stop.set()
        with self.job.lock:
            self.job.net_end = time.monotonic()
        self.job.stage("Ghép và đối chiếu từng phân đoạn", 61)
        with dest.open("xb") as output:
            for path, length in parts:
                self.job.check()
                if not path.exists() or path.stat().st_size != length:
                    raise Problem("Thiếu phân đoạn hoặc sai kích thước. Không xuất video.")
                with path.open("rb") as segment:
                    while chunk := segment.read(CHUNK):
                        self.job.check()
                        output.write(chunk)
                path.unlink()
        self.stop.clear()

    def download(self, meta, dest, threads=1, export=False):
        j = self.job
        size = 0 if export else int(meta.get("size") or 0)
        checks = {} if export else hashes(meta)
        if not export and size <= 0:
            raise Problem("Thiếu dung lượng gốc hoặc tệp rỗng. Không thể kiểm tra tính toàn vẹn.")
        j.stage("Đọc dữ liệu nguồn", 5, status="downloading")
        n = 1 if export else min(threads, size)
        if n > 1 and (not checks or not self.retry(lambda: self.probe(size))):
            j.log("Máy chủ không hỗ trợ Range hoặc thiếu checksum. Dùng một luồng, giữ nguyên dữ liệu.")
            n = 1
        j.update(actual_threads=n)
        j.network(size)
        if n == 1:
            self.part(dest, size, mode="export" if export else "media")
        else:
            self.parallel(dest, size, n)
        with j.lock:
            if not j.net_end:
                j.net_end = time.monotonic()
        j.stage("Kiểm tra dung lượng và checksum", 62)
        if not dest.stat().st_size or size and dest.stat().st_size != size:
            raise Problem("Dung lượng cuối không khớp với tệp nguồn.")
        if checks:
            digests = {k: hashlib.new(k, usedforsecurity=False) for k in checks}
            with dest.open("rb") as f:
                while chunk := f.read(CHUNK):
                    j.check()
                    for h in digests.values():
                        h.update(chunk)
            if any(h.hexdigest() != checks[k] for k, h in digests.items()):
                raise Problem("Checksum không khớp. Tệp bị hỏng hoặc đã thay đổi khi tải.")
            j.log("Đã đối chiếu " + ", ".join(checks).upper() + ".")
        elif meta.get("version"):
            if self.metadata().get("version") != meta["version"]:
                raise Problem("Phiên bản tài liệu thay đổi trong lúc tải.")
            j.log("Nguồn không có checksum. Đã đối chiếu phiên bản.")
        else:
            j.log("Nguồn không có checksum hoặc phiên bản để đối chiếu.")
