"""PDF gốc chỉ được đọc. PDF tái tạo dùng ảnh nguyên cỡ và lớp chữ riêng."""

from __future__ import annotations

import gc
import hashlib
import json
import logging
import math
from dataclasses import dataclass
from pathlib import Path

import img2pdf
import pikepdf
import pymupdf as pdf
from PIL import Image, UnidentifiedImageError

from core import Cancelled, Problem, QueueItem, describe
from text_layer import Word, number, ocr_image, overlay, parse_text, read_json

PAPER = {
    "a4": (210 * 72 / 25.4, 297 * 72 / 25.4),
    "a3": (297 * 72 / 25.4, 420 * 72 / 25.4),
    "letter": (612, 792),
    "16:9": (720, 405),
    "4:3": (720, 540),
}
MAX_PAGES = 20000
logging.getLogger("img2pdf").setLevel(logging.ERROR)
pdf.TOOLS.mupdf_display_errors(False)
pdf.TOOLS.mupdf_display_warnings(False)


@dataclass
class PageInput:
    image: Path
    text: Path | None = None
    points: tuple | None = None
    layout: str = "auto"
    sha256: str = ""


def relative(root, value):
    if (
        not isinstance(value, str)
        or not value
        or ":" in value
        or value.startswith(("/", "\\"))
        or ".." in Path(value).parts
    ):
        raise Problem("Tên tệp trong manifest phải là đường dẫn tương đối an toàn.")
    path = (root / value).resolve()
    if not path.is_relative_to(root):
        raise Problem("Tệp nằm ngoài thư mục manifest.")
    return path


def manifest(path, job):
    data = read_json(path)
    if (
        not isinstance(data, dict)
        or type(data.get("count")) is not int
        or not 0 < data["count"] <= MAX_PAGES
    ):
        raise Problem("Không có tổng số trang tin cậy (count). Không xuất bản thiếu trang.")
    count = data["count"]
    job.update(total_pages=count)
    pages = data.get("pages")
    if not isinstance(pages, list) or len(pages) != count:
        missing = max(1, count - len(pages)) if isinstance(pages, list) else count
        job.update(failed=missing)
        raise Problem("Danh sách trang không khớp count.")
    inputs = []
    for i, p in enumerate(pages, 1):
        job.check()
        if not isinstance(p, dict) or type(p.get("index")) is not int or p["index"] != i:
            job.update(failed=1)
            raise Problem(
                f"Sai chỉ số tại trang {i}. Phải đánh số liên tục từ 1, không trùng, không đảo thứ tự."
            )
        dim = p.get("size_pt")
        if dim is not None and (
            not isinstance(dim, list)
            or len(dim) != 2
            or not all(number(x) and 1 <= x <= 14400 for x in dim)
        ):
            raise Problem(f"Kích thước size_pt sai ở trang {i}.")
        text = relative(path.parent, p["text"]) if p.get("text") and job.options.text else None
        inputs.append(
            PageInput(
                relative(path.parent, p.get("image")),
                text,
                dim,
                p.get("layout", data.get("layout", "auto")),
                p.get("sha256", ""),
            )
        )
    return inputs


def dimensions(image, entry, job):
    w, h = image.size
    chosen = job.options.paper
    size = entry.points or PAPER.get(chosen)
    known = True
    if size:
        width, height = size
        if not entry.points and (w > h) != (width > height):
            width, height = height, width
        if abs((width / height) / (w / h) - 1) > 0.012:
            raise Problem("Tỷ lệ ảnh khác khổ giấy. Chọn Tự động hoặc sửa size_pt để tránh méo và cắt ảnh.")
        # Giữ chính xác tỷ lệ ảnh, kể cả sai số làm tròn ở biên trang quét.
        if abs(height * w / width - h) > 0.51:
            height = width * h / w
            job.log(f"Giữ tỷ lệ ảnh, điều chỉnh chiều cao trang thành {height:.2f} pt.")
    else:
        dpi = image.info.get("dpi")
        if (
            not dpi
            or len(dpi) != 2
            or not all(number(x) and 10 <= x <= 4800 for x in dpi)
            or abs(dpi[0] - dpi[1]) > 1
        ):
            known = False
            dpi = (150, 150)
            job.log("Thiếu kích thước vật lý. Tạm dùng 150 DPI để bố trí, DPI nguồn chưa biết.")
        width, height = w * 72 / dpi[0], h * 72 / dpi[0]
    if not (1 <= width <= 14400 and 1 <= height <= 14400):
        raise Problem("Khổ trang ngoài khoảng 1–14.400 pt. Cung cấp size_pt thích hợp.")
    effective = w * 72 / width
    if (known and effective < 150) or (not known and max(w, h) < 1000):
        job.log("Cảnh báo · Ảnh nguồn có độ phân giải thấp. Chữ có thể mờ khi phóng to.")
    job.update(
        pixels=f"{image.format} · {w} × {h} px",
        paper=f"{width:.2f} × {height:.2f} pt",
        dpi=f"{effective:.1f}" if known else "Chưa biết (giả định 150)",
    )
    return width, height


def collect_words(entry, job, image, folder):
    if not job.options.text:
        return []
    words = []
    if entry.text:
        try:
            words, note = parse_text(read_json(entry.text), image.width / image.height, entry.layout)
            if note:
                job.log(note)
        except (Problem, OSError) as e:
            job.log("Cảnh báo · Lớp chữ không dùng được. " + describe(e))
    if not words and job.options.ocr:
        job.stage("Nhận dạng chữ bằng OCR", record=False)
        words = ocr_image(entry.image, image.width, image.height, folder, job)
    return words


def process_image(entry, idx, job, folder):
    path = entry.image
    if not path.is_file():
        raise Problem("Không tìm thấy ảnh nguồn.")
    if entry.sha256:
        digest = hashlib.sha256()
        with path.open("rb") as f:
            while block := f.read(262144):
                job.check()
                digest.update(block)
        if digest.hexdigest() != entry.sha256:
            raise Problem("Checksum ảnh nguồn không khớp.")
    with Image.open(path) as im:
        if im.format not in {"PNG", "JPEG"} or getattr(im, "n_frames", 1) != 1:
            raise Problem("Cần PNG hoặc JPEG đơn ảnh.")
        if im.width * im.height > 85000000:
            raise Problem("Ảnh vượt giới hạn an toàn 85 triệu điểm ảnh/trang.")
        im.verify()
    with Image.open(path) as im:
        if im.getexif().get(274, 1) not in (0, 1):
            raise Problem("Ảnh có hướng EXIF khác hướng chuẩn. Hãy chuẩn hóa hướng trước khi ghép.")
        im.load()
        width, height = dimensions(im, entry, job)
        stats = job.to_dict(False)
        job.log(f"Trang {idx} · {stats['pixels']} · {stats['paper']} · DPI {stats['dpi']}")
        job.stage(f"Xử lý Text Layer · trang {idx}", record=False)
        words = collect_words(entry, job, im, folder)
        if (
            job.options.pdf == "compact"
            and im.mode in ("RGB", "L")
            and "transparency" not in im.info
            and not im.info.get("icc_profile")
        ):
            small = folder / "compact.jpg"
            im.save(small, "JPEG", quality=88, subsampling=0, optimize=True)
            if small.stat().st_size < path.stat().st_size:
                path = small
                job.log("Compact · Đã nén JPEG 88, giữ số pixel, có thể giảm chất lượng.")
    job.check()
    single = folder / "page.pdf"
    with single.open("wb") as out:
        img2pdf.convert(
            str(path),
            outputstream=out,
            engine=img2pdf.Engine.internal,
            rotation=img2pdf.Rotation.none,
            layout_fun=lambda *_: (width, height, width, height),
        )
    return single, words


def check_count(total, job):
    if total <= 0 or total > MAX_PAGES:
        raise Problem(f"Số trang phải từ 1 đến {MAX_PAGES}.")
    expected = job.options.expected
    job.update(total_pages=total)
    if expected and total != expected:
        job.update(failed=abs(expected - total))
        raise Problem(f"Số trang không khớp. Yêu cầu {expected}, nhận {total}.")


def inspect_scan(page, job):
    images = page.get_image_info()
    if len(images) != 1:
        return
    info = images[0]
    a, b, c, d, _, _ = info["transform"]
    w, h = math.hypot(a, b), math.hypot(c, d)
    if not w or not h or w * h < page.rect.get_area() * 0.9:
        return
    x, y = info["width"], info["height"]
    dpi_x, dpi_y = 72 * x / w, 72 * y / h
    job.update(pixels=f"{x} × {y} px", dpi=f"{dpi_x:.1f} × {dpi_y:.1f}")
    if min(dpi_x, dpi_y) < 150:
        job.log(f"Trang {page.number + 1} · Ảnh phủ trang có DPI thấp ({dpi_x:.0f} × {dpi_y:.0f}).")


def validate(path: Path, job: QueueItem, count=0, required=(), inspect_images=True):
    job.stage("Kiểm tra tính toàn vẹn PDF", 90)
    with path.open("rb") as f:
        if not f.read(8).startswith(b"%PDF-"):
            raise Problem("Dữ liệu tải về không phải PDF.")
        f.seek(max(0, path.stat().st_size - 4096))
        if b"%%EOF" not in f.read():
            raise Problem("Thiếu dấu kết thúc PDF. Tệp có thể bị cắt.")
    try:
        with pikepdf.Pdf.open(path, attempt_recovery=False) as doc:
            n = len(doc.pages)
            check_count(n, job)
            if count and n != count:
                job.update(failed=abs(count - n))
                raise Problem(f"Sai số trang sau khi tạo PDF ({n}/{count}).")
            issues = doc.check_pdf_syntax(progress=lambda _: job.check())
            if issues:
                raise Problem(
                    f"Kiểm tra cấu trúc PDF phát hiện {len(issues)} lỗi hoặc cảnh báo. Đã dừng để bảo toàn dữ liệu."
                )
            can_copy = doc.allow.extract
        searchable = 0
        with pdf.open(path) as output:
            if output.needs_pass or output.is_repaired or output.page_count != n:
                raise Problem("Không mở được PDF nguyên vẹn hoặc tài liệu yêu cầu mật khẩu.")
            processed = job.to_dict(False)["processed"]
            for i, page in enumerate(output, 1):
                job.check()
                if page.rect.is_empty or page.rect.is_infinite:
                    raise Problem(f"Khổ trang {i} không hợp lệ.")
                if inspect_images and can_copy:
                    inspect_scan(page, job)
                has_text = can_copy and bool(page.get_text().strip())
                if i in required and not has_text:
                    raise Problem(f"Không xác minh được lớp chữ tại trang {i}.")
                searchable += int(has_text)
                job.stage(
                    f"Kiểm tra trang {i}/{n}",
                    92 + 7 * i / n,
                    record=False,
                    processed=max(processed, i),
                    good=max(processed, i),
                    searchable=searchable,
                    paper=f"{page.rect.width:.2f} × {page.rect.height:.2f} pt",
                )
                if i % 4 == 0:
                    pdf.TOOLS.store_shrink(100)
        state = f"{searchable}/{n} trang có chữ" if can_copy else "Tài liệu hạn chế trích xuất"
        job.update(text_status=state)
        job.log(f"Đã mở lại đủ {n} trang. {state}.")
    except pikepdf.PasswordError as e:
        raise Problem("PDF có mật khẩu. Không giải mã hoặc thay đổi quyền tài liệu.") from e
    except (pikepdf.PdfError, pdf.FileDataError) as e:
        raise Problem("Cấu trúc PDF không hợp lệ hoặc thiếu dữ liệu.") from e


def optimize(source, out, job):
    job.stage("Tạo PDF · tối ưu luồng dữ liệu", 86)
    with pikepdf.Pdf.open(source, attempt_recovery=False) as doc:
        doc.save(
            out,
            object_stream_mode=pikepdf.ObjectStreamMode.generate,
            recompress_flate=True,
            progress=lambda _: job.check(),
        )
    return out if out.stat().st_size < source.stat().st_size else source


def build_pdf(entries, folder, job):
    count = len(entries)
    check_count(count, job)
    job.update(kind="Reconstructed PDF")
    required = set()
    start = job.to_dict(False)["progress"]
    base = folder / "assembled.pdf"
    side = folder / "layers"
    side.mkdir()
    # Đặt thêm ngưỡng byte cho các trang lớn, lưu rồi nhả lô ảnh nén.
    begin = 0
    while begin < count:
        job.check()
        batch_size = 0
        with pdf.open(base) if begin else pdf.open() as doc:
            for k in range(begin, min(begin + 12, count)):
                idx = k + 1
                job.stage(f"Xử lý trang {idx}/{count}", start + (79 - start) * k / count, record=False)
                try:
                    single, words = process_image(entries[k], idx, job, folder)
                    with pdf.open(single) as part:
                        if part.page_count != 1:
                            raise Problem("Số trang từ ảnh không hợp lệ.")
                        doc.insert_pdf(part)
                    if words:
                        with (side / str(idx)).open("w", encoding="utf-8") as out:
                            json.dump([vars(word) for word in words], out, ensure_ascii=False)
                        required.add(idx)
                    job.update(processed=idx, good=idx)
                    batch_size += single.stat().st_size
                    if batch_size > 4 * 1024**2:
                        gc.collect(0)
                    if batch_size >= 18 * 1024**2:
                        break
                except Cancelled:
                    raise
                except Exception as exc:
                    job.check()
                    job.update(processed=idx, failed=1)
                    msg = (
                        "Dữ liệu ảnh không hợp lệ hoặc bị hỏng."
                        if isinstance(exc, (UnidentifiedImageError, Image.DecompressionBombError))
                        else describe(exc)
                    )
                    raise Problem(f"Trang {idx}/{count} · {msg} Không xuất PDF thiếu trang.") from exc
            job.stage("Tạo PDF · lưu các trang đã xử lý", record=False)
            if begin:
                doc.saveIncr()
            else:
                doc.save(base, deflate=True)
            begin = idx
        if batch_size > 4 * 1024**2:
            gc.collect()
        pdf.TOOLS.store_shrink(100)
    job.stage("Tạo PDF · nhúng lớp chữ", 80)
    result = base
    if required:
        with pdf.open(base) as doc:
            for k, idx in enumerate(sorted(required)):
                job.stage(f"Đặt lớp chữ · trang {idx}", 80 + 4 * k / len(required), record=False)
                words = [Word(**row) for row in read_json(side / str(idx), 32 * 1024 * 1024)]
                if not overlay(doc[idx - 1], words, job):
                    required.remove(idx)
            job.check()
            doc.subset_fonts()
            result = folder / "text.pdf"
            job.check()
            doc.save(result, deflate=True, garbage=1)
    if job.options.pdf in ("balanced", "compact"):
        result = optimize(result, folder / "optimized.pdf", job)
    validate(result, job, count, required, inspect_images=False)
    return result


def existing_pdf(source, folder, job, original=True):
    job.update(kind="Original PDF" if original else "Reconstructed PDF")
    if not job.options.expected:
        job.log("Thiếu số trang đối chiếu độc lập. Kiểm tra theo cây trang và cấu trúc PDF.")
    if job.options.pdf == "original" and not original:
        raise Problem("Tài liệu này không có PDF gốc.")
    if job.options.pdf == "original" or not (job.options.text and job.options.ocr):
        if job.options.pdf in ("balanced", "compact") and not original:
            job.log("Tối ưu không mất dữ liệu trên bản xuất PDF.")
            with pikepdf.Pdf.open(source, attempt_recovery=False) as doc:
                count = len(doc.pages)
                check_count(count, job)
                if doc.check_pdf_syntax(progress=lambda _: job.check()):
                    raise Problem("Bản xuất PDF nguồn có lỗi.")
            result = optimize(source, folder / "export-optimized.pdf", job)
            validate(result, job, count)
            return result
        job.log("Giữ nguyên toàn bộ byte của PDF nguồn, bao gồm lớp chữ sẵn có.")
        job.update(quality="Original PDF" if original else "Bản xuất PDF")
        validate(source, job)
        return source
    job.stage("Kiểm tra quyền và lớp chữ trước OCR", 65)
    try:
        opened = pikepdf.Pdf.open(source, attempt_recovery=False)
    except pikepdf.PasswordError as exc:
        raise Problem("PDF yêu cầu mật khẩu. Không thể tự động OCR.") from exc
    except pikepdf.PdfError as exc:
        raise Problem("Tệp PDF nguồn bị hỏng hoặc thiếu dữ liệu.") from exc
    with opened as check:
        if check.is_encrypted or not check.allow.extract or not check.allow.modify_other:
            raise Problem("PDF hạn chế xử lý. Hãy chọn Original PDF nếu được phép tải.")
        check_count(len(check.pages), job)
        if check.check_pdf_syntax(progress=lambda _: job.check()):
            raise Problem("Nguồn PDF không nguyên vẹn. Không tiến hành OCR.")
    required = set()
    result = source
    with pdf.open(source) as doc:
        n = doc.page_count
        check_count(n, job)
        if doc.is_repaired or doc.needs_pass or doc.get_sigflags() > 0:
            raise Problem("Không tự chỉnh PDF có chữ ký, mật khẩu hoặc lỗi. Hãy tải bản gốc.")
        for idx, page in enumerate(doc, 1):
            job.stage(
                f"Kiểm tra lớp chữ · trang {idx}/{n}",
                65 + 18 * (idx - 1) / n,
                processed=idx - 1,
                good=idx - 1,
                record=False,
            )
            if page.get_text().strip():
                continue
            job.stage(f"OCR · trang {idx}/{n}", record=False)
            angle = page.rotation
            if angle:
                page.set_rotation(0)
            scale = min(300 / 72, 4800 / max(page.rect.width, page.rect.height))
            pix = page.get_pixmap(matrix=pdf.Matrix(scale, scale), alpha=False, annots=False)
            image = folder / "scan.png"
            pix.save(image)
            w, h = pix.width, pix.height
            del pix
            words = ocr_image(image, w, h, folder, job)
            if overlay(page, words, job):
                required.add(idx)
            if angle:
                page.set_rotation(angle)
            pdf.TOOLS.store_shrink(80)
        if required:
            job.update(kind="Reconstructed PDF")
            job.stage("Tạo bản PDF có OCR, giữ nguyên lớp hình", 84)
            result = folder / "recognized.pdf"
            job.check()
            doc.save(result, deflate=True, garbage=1)
        else:
            job.update(quality="Original PDF" if original else "Bản xuất PDF")
            job.log("Không cần thêm lớp chữ hoặc OCR không nhận ra chữ. Giữ nguyên PDF nguồn.")
    if job.options.pdf in ("balanced", "compact") and result != source:
        result = optimize(result, folder / "smaller.pdf", job)
    validate(result, job, n, required)
    return result
