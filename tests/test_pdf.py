import errno
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import pymupdf as pdf
from PIL import Image, ImageDraw, ImageFont

from core import Options, Problem, QueueItem, Source, safe_stem
from documents import PAPER, PageInput, build_pdf, existing_pdf
from queue_manager import execute
from tests.fixtures import SAMPLE, TEXT, original, slide
from text_layer import FONT, parse_text, read_json, tesseract


class Cases(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.tmp = Path(temp.name)
        self.out = self.tmp / "Đích có dấu"
        self.image = self.tmp / "bài học.png"
        self.job = QueueItem(Source(), Options())

    def run_file(self, p, **kw):
        j = QueueItem(Source(path=p), Options(folder=self.out, **kw))
        execute(j, None)
        return j

    def test_original_bytes_bookmark_link_font_vector(self):
        path = self.tmp / "Bài.pdf"
        original(path)
        j = self.run_file(path, expected=2)
        self.assertEqual(j.status, "completed", j.to_dict())
        self.assertEqual(j.output.read_bytes(), path.read_bytes())
        self.assertEqual(j.data["kind"], "Original PDF")
        with pdf.open(j.output) as doc:
            self.assertTrue(doc[0].get_drawings())
            self.assertEqual(len(doc[0].get_links()), 1)
            self.assertTrue(list(doc[0].annots()))
            self.assertTrue(doc[0].get_fonts())
            self.assertEqual(doc.get_toc()[0][1], "Mở đầu")
            self.assertEqual(doc.metadata["title"], "Tài liệu kiểm thử")
            self.assertIn("Tiếng Việt", doc[0].get_text())
            self.assertFalse(doc[1].get_text())

    def test_original_reject_truncated_and_wrong_count(self):
        path = self.tmp / "file.pdf"
        original(path)
        self.assertEqual(self.run_file(path, expected=3).status, "failed")
        path.write_bytes(path.read_bytes()[:-23])
        self.assertEqual(self.run_file(path).status, "failed")
        path.write_bytes(b"<html>error</html>")
        self.assertEqual(self.run_file(path).status, "failed")
        self.assertFalse(list(self.out.iterdir()))

    def test_xssi_normalization_and_dedup(self):
        obj = read_json(SAMPLE)
        obj[3].append(obj[3][0])
        obj[3] = [[[[obj[3]]]]]
        txt = self.tmp / "text.json"
        txt.write_text(")]}'\n" + json.dumps(obj), "utf8")
        words, _ = parse_text(read_json(txt), 16 / 9)
        self.assertEqual(" ".join(w.text for w in words), TEXT.replace("\n", " "))
        self.assertEqual(len(words), 10)

    def test_invalid_and_ambiguous(self):
        for data in [
            None,
            [],
            [1, 2],
            {},
            [72, 720, 405, [[[1, 2, 3], "x"]]],
            [72, 720, 405, [[[-2, 0, 5, 6], "bad"]]],
            [72, 720, 405, [[[0, 0, 20, 30], "ambiguous"]]],
            [72, 720, 405, [[[405, 720, 20, 30], "bad"]]],
        ]:
            with self.assertRaises(Problem):
                parse_text(data, 16 / 9)
        self.assertEqual(parse_text([72, 720, 405, []], 16 / 9)[0], [])
        words, _ = parse_text([0, 720, 405, [[[480, 20, 35, 15], "• ế!"]]], 16 / 9)
        self.assertEqual(words[0].x, 480 / 720)

    def test_search_selection_and_invisible_pixels(self):
        im = slide(self.image)
        result = build_pdf([PageInput(self.image, SAMPLE, (720, 405))], self.tmp, self.job)
        with pdf.open(result) as doc:
            page = doc[0]
            self.assertEqual(page.get_text().strip(), TEXT)
            self.assertTrue(page.search_for("Giới thiệu khóa học"))
            r = page.search_for("Giới")[0]
            self.assertLess(max(abs(a - b) for a, b in zip(r, (293, 11, 326, 37))), 0.15)
            self.assertEqual(page.get_textbox(r).strip(), "Giới")
            self.assertEqual(page.get_pixmap(matrix=pdf.Matrix(2, 2)).samples, im.tobytes())
            self.assertTrue(all(s["type"] == 3 for s in page.get_texttrace()))

    def test_small_jpeg_png_alpha_and_order(self):
        tiny = self.tmp / "tiny.jpg"
        transparent = self.tmp / "misleading.jpg"
        jpeg = self.tmp / "photo.png"
        Image.new("RGB", (24, 18), "white").save(tiny, "PNG")
        Image.new("RGBA", (240, 180), (255, 0, 0, 128)).save(transparent, "PNG")
        Image.new("RGB", (1024, 768), (230, 21, 11)).save(jpeg, "JPEG")
        self.assertLess(tiny.stat().st_size, 1024)
        out = build_pdf(
            [PageInput(p, points=(240, 180)) for p in (tiny, transparent, jpeg)], self.tmp, self.job
        )
        with pdf.open(out) as doc:
            self.assertEqual([p.get_images()[0][2] for p in doc], [24, 240, 1024])
            self.assertEqual(doc.xref_stream_raw(doc[2].get_images()[0][0]), jpeg.read_bytes())
            self.assertTrue(doc[1].get_images()[0][1])
            rgb = doc[1].get_pixmap().pixel(40, 40)
            self.assertTrue(all(abs(a - b) <= 1 for a, b in zip(rgb, (255, 127, 127))))
            self.assertEqual(doc[0].get_pixmap().pixel(0, 0), (255, 255, 255))
        self.assertIn("độ phân giải thấp", " ".join(self.job.logs))

    def test_mixed_sizes(self):
        dims = [*PAPER.values(), (405, 720), (313, 507)]
        pages = []
        for i, (w, h) in enumerate(dims):
            p = self.tmp / f"{i}.png"
            Image.new("RGB", (round(w * 2), round(h * 2)), "white").save(p)
            pages.append(PageInput(p, points=(w, h)))
        out = build_pdf(pages, self.tmp, self.job)
        with pdf.open(out) as doc:
            self.assertEqual(len(doc), len(dims))
            for page, (w, h) in zip(doc, dims):
                self.assertAlmostEqual(page.rect.width, w, delta=0.55)
                self.assertAlmostEqual(page.rect.height, h, delta=0.55)

    def test_bad_ratio_or_non_pdf_original(self):
        slide(self.image)
        self.assertEqual(self.run_file(self.image, paper="letter").status, "failed")
        self.assertEqual(self.run_file(self.image, pdf="original").status, "failed")

    def test_modes_and_disabled_text(self):
        slide(self.image)
        for mode in ("auto", "lossless", "high", "balanced", "compact"):
            f = self.tmp / mode
            f.mkdir()
            with self.subTest(mode=mode):
                j = QueueItem(Source(), Options(pdf=mode, text=False))
                out = build_pdf([PageInput(self.image, SAMPLE)], f, j)
                self.assertEqual(j.data["searchable"], 0)
                with pdf.open(out) as doc:
                    self.assertEqual(doc[0].get_images()[0][2:4], (1440, 810))

    def test_missing_text_not_fatal(self):
        slide(self.image)
        out = build_pdf([PageInput(self.image, self.tmp / "missing.json")], self.tmp, self.job)
        self.assertTrue(out.is_file())
        self.assertIn("Cảnh báo", " ".join(self.job.logs))

    def test_manifest_missing_duplicate_reversed_corrupt(self):
        p = self.tmp / "set.json"
        Image.new("RGB", (32, 24)).save(self.image)
        first = {"index": 1, "image": self.image.name}
        second = {"index": 2, "image": "bad.png"}
        (self.tmp / "bad.png").write_bytes(b"not valid")
        for data in [
            {},
            {"count": 2, "pages": [first]},
            {"count": 2, "pages": [first, first]},
            {"count": 2, "pages": [second, first]},
            {"count": 2, "pages": [first, second]},
            {"count": 1, "pages": [{"index": 1, "image": "../bad.png"}]},
        ]:
            p.write_text(json.dumps(data))
            j = self.run_file(p)
            self.assertEqual(j.status, "failed", j.data)
            self.assertFalse(list(self.out.iterdir()))

    def test_manifest_complete_with_hash_and_spaces(self):
        import hashlib

        slide(self.image)
        (self.tmp / "words.json").write_bytes(SAMPLE.read_bytes())
        p = self.tmp / "Tiếng Việt.json"
        row = {
            "index": 1,
            "image": self.image.name,
            "text": "words.json",
            "size_pt": [720, 405],
            "sha256": hashlib.sha256(self.image.read_bytes()).hexdigest(),
        }
        p.write_text(json.dumps({"count": 1, "pages": [row]}))
        job = self.run_file(p)
        self.assertEqual(job.status, "completed", job.data)
        self.assertEqual(job.data["searchable"], 1)
        row["sha256"] = "bad"
        p.write_text(json.dumps({"count": 1, "pages": [row]}))
        self.assertEqual(self.run_file(p).status, "failed")

    def test_no_overwrite_windows(self):
        for title in ("NUL", "con.txt", "AUX.", "COM1.test", "LPT2"):
            self.assertTrue(safe_stem(title).startswith("_"))
        self.assertNotIn("/", safe_stem("../ x\\a?<>"))
        slide(self.image)
        a = self.run_file(self.image)
        b = self.run_file(self.image)
        self.assertNotEqual(a.output, b.output)
        self.assertTrue(a.output.is_file() and b.output.is_file() and self.image.exists())

    def test_disk_errors(self):
        slide(self.image)
        for err in (OSError(errno.ENOSPC, "full"), PermissionError()):
            with patch("queue_manager.publish", side_effect=err):
                j = self.run_file(self.image)
                self.assertEqual(j.status, "failed")
                self.assertFalse(list(self.out.iterdir()))

    def test_cancel_during_assembly(self):
        slide(self.image)
        j = QueueItem(Source(path=self.image), Options(folder=self.out))
        stage = j.stage

        def signal(msg, *args, **kwargs):
            if msg.startswith("Tạo PDF"):
                j.cancel()
            stage(msg, *args, **kwargs)

        j.stage = signal
        execute(j, None)
        self.assertEqual(j.status, "cancelled")
        self.assertFalse(list(self.out.iterdir()))

    def test_large_many_pages(self):
        Image.new("RGB", (3200, 2400), "white").save(self.image)
        tiny = self.tmp / "tiny.png"
        Image.new("RGB", (100, 120), "white").save(tiny)
        out = build_pdf([PageInput(self.image)] + [PageInput(tiny)] * 120, self.tmp, self.job)
        with pdf.open(out) as doc:
            self.assertEqual(len(doc), 121)
            self.assertEqual(doc[0].get_images()[0][2:4], (3200, 2400))

    def test_ocr_skips_existing(self):
        slide(self.image)
        job = QueueItem(Source(), Options(ocr="vie+eng"))
        with patch("documents.ocr_image", side_effect=AssertionError()) as mock:
            build_pdf([PageInput(self.image, SAMPLE, (720, 405))], self.tmp, job)
            self.assertFalse(mock.called)
        path = self.tmp / "one.pdf"
        with pdf.open() as d:
            p = d.new_page()
            p.insert_text((30, 30), "Existing")
            d.save(path)
        with patch("documents.ocr_image", side_effect=AssertionError()) as mock:
            self.assertEqual(existing_pdf(path, self.tmp, job), path)
            self.assertFalse(mock.called)

    def test_ocr_vi_en(self):
        if not tesseract() or not all(
            lang in subprocess.check_output([tesseract(), "--list-langs"], text=True)
            for lang in ("eng", "vie")
        ):
            self.skipTest("Cần Tesseract và vie + eng")
        im = Image.new("RGB", (1300, 300), "white")
        ImageDraw.Draw(im).text(
            (60, 85), "Tiếng Việt   English 2026", font=ImageFont.truetype(str(FONT), 70), fill="black"
        )
        im.save(self.image)
        a = self.run_file(self.image)
        b = self.run_file(a.output, ocr="vie+eng")
        self.assertEqual(b.status, "completed", b.data)
        self.assertEqual(b.data["ocr_pages"], 1)
        with pdf.open(a.output) as first, pdf.open(b.output) as second:
            self.assertIn("English", second[0].get_text())
            self.assertIn("Việt", second[0].get_text())
            self.assertEqual(first[0].get_pixmap().samples, second[0].get_pixmap().samples)

    def test_multilingual_and_formula(self):
        slide(self.image)
        txt = self.tmp / "text.json"
        txt.write_text(
            json.dumps(
                [
                    72,
                    720,
                    405,
                    [
                        [[55, 70, 24, 300], "• Đường phố – α + β = 42!"],
                        [[108, 120, 24, 200], "Привет мир"],
                        [[178, 120, 24, 200], "東京"],
                    ],
                ]
            )
        )
        out = build_pdf([PageInput(self.image, txt, (720, 405), "yxhw")], self.tmp, self.job)
        with pdf.open(out) as doc:
            text = doc[0].get_text()
            self.assertIn("• Đường phố – α + β = 42!", text)
            self.assertIn("Привет мир", text)
            self.assertIn("東京", text)

    def test_permissions_denied_directory(self):
        slide(self.image)
        with patch("pathlib.Path.mkdir", side_effect=PermissionError()):
            j = self.run_file(self.image)
        self.assertEqual(j.status, "failed")
        self.assertIn("quyền", j.data["error_message"])
