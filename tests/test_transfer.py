import hashlib
import io
import json
import re
import subprocess
import tempfile
import time
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import patch

from imageio_ffmpeg import get_ffmpeg_exe

from auth import Auth, NoRedirect
from core import FINISHED, Cancelled, Options, Problem, QueueItem, Source
from drive import API, Drive, parse_link
from queue_manager import Queue, execute, parse_order
from tests.fixtures import original
from video import inspect_video, prepare_video


class Response(io.BytesIO):
    def __init__(self, body, status=200, span="", size=None):
        super().__init__(body)
        self.status = status
        self.headers = {"Content-Length": str(len(body) if size is None else size)}
        if span:
            self.headers["Content-Range"] = span


def fake_auth():
    auth = Auth()
    auth.key = "x" * 32
    return auth


def metadata(data, mime="video/mp4"):
    return dict(
        id="D" * 24,
        name="Ví dụ",
        mimeType=mime,
        size=str(len(data)),
        capabilities={"canDownload": True},
        md5Checksum=hashlib.md5(data, usedforsecurity=False).hexdigest(),
        sha256Checksum=hashlib.sha256(data).hexdigest(),
    )


class MockDrive:
    def __init__(self, data, mime="video/mp4"):
        self.body = data
        self.meta = metadata(data, mime)
        self.requests = []
        self.behavior = "normal"

    def __call__(self, r):
        assert r.full_url.startswith(API)
        self.requests.append(r)
        if "fields=" in r.full_url:
            return Response(json.dumps(self.meta).encode())
        value = r.get_header("Range")
        if not value or self.behavior == "ignore":
            return Response(self.body)
        a, b = map(int, re.fullmatch(r"bytes=(\d+)-(\d+)", value).groups())
        chunk = self.body[a : b + 1]
        span = f"bytes {a}-{b}/{len(self.body)}"
        if b and self.behavior == "bad":
            span = "bytes 0-9/10"
        if b and self.behavior == "short":
            chunk = chunk[:-1]
        if b and self.behavior == "ignored-part":
            return Response(self.body)
        if b and self.behavior == "resume" and a == 0:
            return Response(chunk[:5], 206, span, size=len(chunk))
        return Response(chunk, 206, span)


class Transfer(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.dir = Path(t.name)
        self.out = self.dir / "result"
        self.job = QueueItem(Source("D" * 24), Options(folder=self.dir))
        self.drive = Drive(self.job, fake_auth())
        self.data = bytes(range(251)) * 1200
        self.mock = MockDrive(self.data)

    def download(self, threads):
        with patch("drive.send", self.mock):
            self.drive.download(self.mock.meta, self.out, threads)

    def test_multi(self):
        self.download(7)
        self.assertEqual(self.out.read_bytes(), self.data)
        self.assertEqual(self.job.data["downloaded_bytes"], len(self.data))
        self.assertEqual(self.job.data["actual_threads"], 7)
        self.assertNotIn("x" * 32, str(self.job.to_dict()))

    def test_single(self):
        self.download(1)
        self.assertEqual(self.out.read_bytes(), self.data)
        self.assertEqual(len(self.mock.requests), 1)

    def test_ignored_range(self):
        self.mock.behavior = "ignore"
        self.download(4)
        self.assertEqual(self.out.read_bytes(), self.data)
        self.assertEqual(self.job.data["actual_threads"], 1)

    def test_resume(self):
        self.mock.behavior = "resume"
        self.download(3)
        self.assertEqual(self.out.read_bytes(), self.data)
        self.assertIn("bytes=5-100399", [r.get_header("Range") for r in self.mock.requests])
        self.assertEqual(self.job.data["downloaded_bytes"], len(self.data))

    def test_invalid_content_range(self):
        self.mock.behavior = "bad"
        with self.assertRaisesRegex(Problem, "Content-Range"):
            self.download(4)
        self.assertFalse(self.out.exists())

    def test_partial_200(self):
        self.mock.behavior = "ignored-part"
        with self.assertRaises(Problem):
            self.download(3)
        self.assertFalse(self.out.exists())

    def test_short_segment(self):
        self.mock.behavior = "short"
        with self.assertRaises(Problem):
            self.download(3)
        self.assertFalse(self.out.exists())

    def test_checksum_mismatch(self):
        self.mock.meta["sha256Checksum"] = "0" * 64
        with self.assertRaisesRegex(Problem, "Checksum"):
            self.download(4)

    def test_network_timeout_then_ok(self):
        with patch("drive.send", side_effect=[TimeoutError(), Response(self.data)]) as send:
            self.drive.download(self.mock.meta, self.out)
            self.assertEqual(send.call_count, 2)
            self.assertEqual(self.out.read_bytes(), self.data)

    def test_http_errors_and_rate_limit(self):
        for code in (401, 403, 404, 429, 503):
            with self.subTest(code=code):
                error = urllib.error.HTTPError("invalid", code, "", {"Retry-After": "120"}, io.BytesIO())
                with patch("drive.send", side_effect=error) as send:
                    with self.assertRaisesRegex(Problem, str(code)):
                        self.drive.metadata()
                    self.assertEqual(send.call_count, 1)

    def test_cancel_video(self):
        def cancel(r):
            self.job.cancel()
            return self.mock(r)

        with patch("drive.send", cancel):
            with self.assertRaises(Cancelled):
                self.drive.download(self.mock.meta, self.out, 4)
        self.assertFalse(self.out.exists())

    def test_consent(self):
        self.mock.meta["capabilities"]["canDownload"] = False
        with patch("drive.send", self.mock):
            execute(self.job, fake_auth())
        self.assertEqual(len(self.mock.requests), 1)
        self.assertEqual(self.job.status, "failed")
        self.assertIn("canDownload", self.job.data["error_message"])

    def test_video_failure_no_document_fallback(self):
        with patch("drive.send", self.mock):
            execute(self.job, fake_auth())
        self.assertEqual(self.job.status, "failed")
        self.assertNotIn("PDF", self.job.data["error_message"])
        self.assertFalse(list(self.dir.iterdir()))

    def test_drive_pdf(self):
        original(self.out)
        mock = MockDrive(self.out.read_bytes(), "application/pdf")
        with patch("drive.send", mock):
            execute(self.job, fake_auth())
        self.assertEqual(self.job.status, "completed", self.job.data)
        self.assertEqual(self.job.output.read_bytes(), self.out.read_bytes())
        self.assertIn("alt=media", mock.requests[-1].full_url)

    def test_drive_export(self):
        original(self.out)
        mock = MockDrive(self.out.read_bytes(), "application/vnd.google-apps.presentation")
        with patch("drive.send", mock):
            execute(self.job, fake_auth())
        self.assertEqual(self.job.status, "completed", self.job.data)
        self.assertEqual(self.job.data["kind"], "Reconstructed PDF")
        self.assertIn("/export?", mock.requests[-1].full_url)

    def test_order_and_invalid_links(self):
        ident = "D" * 24
        order = parse_order({"urls": f"{ident}, https://drive.google.com/file/d/{ident}/view\n" + "E" * 22})
        self.assertEqual(len(order), 2)
        for url in (
            "abc",
            "https://example.org/d/" + ident,
            "javascript:bad",
            "https://drive.google.com.example/open?id=" + ident,
        ):
            with self.assertRaises(Problem):
                parse_link(url)
        for invalid in (
            {"threads": 17},
            {"pdf": "abc"},
            {"ocr": "bad"},
            {"expected": -1},
            {"threads": True},
        ):
            with self.assertRaises(Problem):
                parse_order({"urls": ident, **invalid})

    def test_redirect_and_pkce(self):
        self.assertIsNone(NoRedirect().redirect_request(None, None, 302, "", {}, "https://example.org"))
        auth = Auth()
        auth.client = {"client_id": "demo", "client_secret": "test"}
        url = auth.begin("http://127.0.0.1:5000")
        self.assertIn("code_challenge_method=S256", url)
        self.assertNotIn("client_secret", url)
        with self.assertRaises(Problem):
            auth.callback({"state": ["wrong"]})
        state = auth.pending[0]
        with patch(
            "auth.send", return_value=Response(b'{"access_token":"sample","expires_in":3600}')
        ) as send:
            auth.callback({"state": [state], "code": ["testing"]})
            self.assertEqual(send.call_args.args[0].full_url, "https://oauth2.googleapis.com/token")
        self.assertTrue(auth.info()["connected"])
        auth.clear()
        self.assertFalse(auth.info()["connected"])


def sample_video(path, height=450):
    subprocess.run(
        [
            get_ffmpeg_exe(),
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            f"testsrc2=size=800x{height}:duration=1",
            "-f",
            "lavfi",
            "-i",
            "sine=duration=1",
            "-c:v",
            "libx264",
            "-c:a",
            "aac",
            str(path),
        ],
        check=True,
    )


class Video(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.tmp = Path(t.name)
        self.src = self.tmp / "src.mp4"
        sample_video(self.src)
        self.data = self.src.read_bytes()

    def test_resolution_and_audio(self):
        for pref in ("best", "1080p", "720p", "360p"):
            j = QueueItem(Source(), Options(video=pref))
            dest, ext = prepare_video(self.src, metadata(self.data), j)
            info = inspect_video(dest, j)
            self.assertEqual(ext, "mp4")
            self.assertEqual(info.height, 360 if pref == "360p" else 450)
            self.assertEqual(info.audio, 1)
            if pref != "360p":
                self.assertEqual(dest.read_bytes(), self.data)

    def test_queue_three_videos(self):
        mock = MockDrive(self.data)
        queue = Queue(fake_auth())
        jobs = [QueueItem(Source("D" * 24), Options(folder=self.tmp, threads=n)) for n in (1, 3, 5)]
        with patch("drive.send", mock):
            queue.worker.start()
            try:
                queue.add(jobs)
                deadline = time.monotonic() + 15
                while any(j.status not in FINISHED for j in jobs) and time.monotonic() < deadline:
                    time.sleep(0.05)
                self.assertEqual(len({j.output for j in jobs}), 3, [j.data for j in jobs])
                for j in jobs:
                    self.assertEqual(j.output.read_bytes(), self.data)
                queue.action("clear", None)
                self.assertFalse(queue.items)
            finally:
                queue.shutdown()


class Office(unittest.TestCase):
    def test_office_conversion_adapter(self):
        from zipfile import ZipFile

        from office import convert

        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "office.docx"
            with ZipFile(source, "w") as doc:
                doc.writestr("[Content_Types].xml", "<Types/>")

            def export(cmd, job, timeout):
                self.assertIn("--headless", cmd)
                self.assertEqual(cmd[-1], str(source))
                original(source.with_suffix(".pdf"))
                return 0

            with (
                patch("office.executable", return_value="soffice"),
                patch("office.run_process", side_effect=export),
            ):
                self.assertTrue(convert(source, QueueItem(Source(), Options())).exists())

    def test_macro_rejected(self):
        from zipfile import ZipFile

        from office import convert

        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "office.docx"
            with ZipFile(source, "w") as doc:
                doc.writestr("word/vbaProject.bin", b"")
            with patch("office.executable", return_value="soffice"), patch("office.run_process") as proc:
                with self.assertRaises(Problem):
                    convert(source, QueueItem(Source(), Options()))
                self.assertFalse(proc.called)

    def test_multi_page_progress_and_cancel_all(self):
        account = fake_auth()
        q = Queue(account)
        j = QueueItem(Source(), Options())
        q.add([j])
        j.update(status="downloading")
        j.network(100)
        j.advance(50)
        d = j.to_dict()
        self.assertTrue(0 < d["progress"] < 100 and d["eta"] is not None)
        q.action("cancel", None)
        self.assertTrue(j.cancel_event.is_set())
        self.assertIsNone(QueueItem(Source(), Options()).to_dict()["eta"])
