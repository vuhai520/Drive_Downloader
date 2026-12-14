"""Tọa độ chữ theo đơn vị của nguồn, gốc trên trái. Không suy ra DPI từ phần tử đầu."""

from __future__ import annotations

import json
import math
import os
import re
import shutil
import unicodedata
from dataclasses import dataclass
from pathlib import Path

import pymupdf as pdf

from core import ROOT, Problem, run_process

FONT = ROOT / "fonts" / "DejaVuSans.ttf"


@dataclass(frozen=True)
class Word:
    x: float
    y: float
    w: float
    h: float
    text: str


def number(x):
    return type(x) in (int, float) and abs(x) < 1e8 and math.isfinite(x)


def read_json(path, limit=8 * 1024 * 1024):
    with path.open("rb") as f:
        data = f.read(limit + 1)
    if len(data) > limit:
        raise Problem("JSON vượt giới hạn kích thước.")
    try:
        data = data.decode("utf-8-sig").lstrip()
        if data.startswith(")]}'"):
            data = data[4:].lstrip(", \r\n\t")
        return json.loads(data)
    except (ValueError, RecursionError) as exc:
        raise Problem("Dữ liệu JSON không hợp lệ.") from exc


def parse_text(obj, ratio, layout="auto"):
    if not isinstance(obj, list) or len(obj) < 4:
        raise Problem("Thiếu khung trang trong dữ liệu chữ.")
    width, height = obj[1:3]
    if not all(number(v) and v > 0 for v in (width, height)) or abs(width / height / ratio - 1) > 0.012:
        raise Problem("Tỷ lệ khung chữ khác tỷ lệ trang.")
    if layout not in ("auto", "yxhw", "xywh"):
        raise Problem("Thứ tự tọa độ không hợp lệ.")
    stack = [obj[3]]
    raw = []
    visited = 0
    while stack:
        item = stack.pop()
        visited += 1
        if visited > 200000 or len(raw) > 30000:
            raise Problem("Quá nhiều phần tử trong lớp chữ.")
        if isinstance(item, dict):
            stack.extend(reversed(list(item.values())))
        elif isinstance(item, list):
            if len(item) >= 2 and isinstance(item[0], list) and isinstance(item[1], str):
                bounds = item[0]
                text = unicodedata.normalize("NFC", re.sub(r"[\x00-\x1f\x7f]+", " ", item[1])).strip()
                if not text:
                    continue
                if len(text) > 4096 or len(bounds) != 4 or not all(number(x) for x in bounds):
                    raise Problem("Tọa độ hoặc độ dài từ không hợp lệ.")
                raw.append((*bounds, text))
            else:
                stack.extend(reversed(item))
    if not raw:
        return [], "Không có từ phù hợp."

    def candidate(order):
        words = {}
        for a, b, c, d, text in raw:
            x, y, w, h = (b, a, d, c) if order == "yxhw" else (a, b, c, d)
            if min(x, y) < 0 or min(w, h) <= 0 or x + w > width + 0.01 or y + h > height + 0.01:
                return None
            words[Word(x / width, y / height, w / width, h / height, text)] = None
        return list(words)

    if layout != "auto":
        result = candidate(layout)
        if not result:
            raise Problem("Tọa độ chữ vượt khung trang.")
        return result, ""
    yx, xy = candidate("yxhw"), candidate("xywh")
    if not (yx or xy):
        raise Problem("Không có cách ánh xạ tọa độ nằm trong trang.")
    if yx and xy and yx != xy:

        def score(words):
            return sum(
                abs(p.y - q.y) < min(p.h, q.h) * 0.35 and q.x > p.x for p, q in zip(words, words[1:])
            )

        sy, sx = score(yx), score(xy)
        if sy == sx:
            raise Problem("Tọa độ chưa rõ. Hãy đặt layout là yxhw hoặc xywh trong manifest.")
        return (
            yx if sy > sx else xy
        ), "Đã suy ra thứ tự tọa độ theo các từ cùng dòng. Hãy kiểm tra vị trí."
    return yx or xy, ""


def tesseract():
    exe = shutil.which("tesseract")
    if not exe and os.name == "nt":
        for var in ("ProgramFiles", "LOCALAPPDATA"):
            base = os.getenv(var)
            if base:
                path = Path(base) / "Tesseract-OCR" / "tesseract.exe"
                if path.is_file():
                    return str(path)
    return exe


def ocr_image(image, w, h, folder, job):
    exe = tesseract()
    if not exe:
        raise Problem("Chưa có Tesseract OCR. Cài Tesseract và gói ngôn ngữ hoặc tắt OCR.")
    base = folder / "recognition"
    tsv = base.with_suffix(".tsv")
    tsv.unlink(missing_ok=True)
    code = run_process(
        [exe, str(image), str(base), "-l", job.options.ocr, "-c", "tessedit_create_tsv=1"], job, 180
    )
    if code or not tsv.is_file():
        raise Problem("Tesseract không đọc được ảnh. Kiểm tra gói ngôn ngữ " + job.options.ocr + ".")
    result = []
    with tsv.open(encoding="utf-8-sig") as f:
        for line in f:
            row = line.rstrip().split("\t", 11)
            if len(row) == 12 and row[0] == "5" and row[11].strip():
                x, y, bw, bh = map(int, row[6:10])
                if min(x, y) >= 0 and min(bw, bh) > 0 and x + bw <= w and y + bh <= h:
                    result.append(
                        Word(x / w, y / h, bw / w, bh / h, unicodedata.normalize("NFC", row[11].strip()))
                    )
    job.update(ocr_pages=job.to_dict(False)["ocr_pages"] + 1)
    return result


def overlay(page, words, job):
    """Khớp chiều cao theo ascent/descent và chiều rộng theo advance của từng từ."""
    if not words:
        return False
    font = pdf.Font(fontfile=str(FONT))
    cjk = None
    rotation = page.rotation
    if rotation:
        page.set_rotation(0)
    rect = page.rect
    shape = page.new_shape()
    inserted = missing = 0
    for i, word in enumerate(words):
        if i % 50 == 0:
            job.check()
        active = font
        name = "DMDDejaVu"
        if not all(font.has_glyph(ord(ch)) for ch in word.text):
            if cjk is None:
                cjk = pdf.Font("cjk")
            if not all(cjk.has_glyph(ord(ch)) for ch in word.text):
                missing += 1
                continue
            active = cjk
            name = "DMDCJK"
        size = word.h * rect.height / (active.ascender - active.descender)
        advance = active.text_length(word.text, fontsize=size)
        if size <= 0 or advance <= 0:
            missing += 1
            continue
        scale = word.w * rect.width / advance
        baseline = pdf.Point(word.x * rect.width, word.y * rect.height + size * active.ascender)
        text = word.text
        if i + 1 < len(words):
            nxt = words[i + 1]
            if (
                abs(nxt.y - word.y) < 0.45 * word.h
                and nxt.x > word.x + word.w
                and nxt.text[0] not in ",.;:!?)]}"
            ):
                text += " "
        if active is cjk:
            page.insert_font(fontname=name, fontbuffer=active.buffer)
        lines = shape.insert_text(
            baseline,
            text,
            fontsize=size,
            fontname=name,
            fontfile=str(FONT) if active is font else None,
            render_mode=3,
            morph=(baseline, pdf.Matrix(scale, 1)),
        )
        if lines < 1:
            raise Problem("Không đặt được chữ bên trong trang. Kiểm tra khung tọa độ.")
        inserted += 1
    if inserted:
        shape.commit()
    if missing:
        job.log(f"Cảnh báo · Bỏ qua {missing} từ thiếu glyph trong font, giữ nguyên hình ảnh.")
    if rotation:
        page.set_rotation(rotation)
    return bool(inserted)
