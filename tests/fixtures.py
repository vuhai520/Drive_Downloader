import json
from pathlib import Path

import pymupdf as pdf
from PIL import Image, ImageDraw, ImageFont

from text_layer import FONT

SAMPLE = Path(__file__).with_name("sample.json")
TEXT = "1.1. Giới thiệu khóa học\nLập trình Back-end là gì?"


def slide(path):
    image = Image.new("RGB", (1440, 810), "white")
    draw = ImageDraw.Draw(image)
    draw.rectangle((0, 0, 1439, 809), outline="#263457", width=3)
    for block in json.loads(SAMPLE.read_text("utf8"))[3]:
        for (y, x, h, w), word in block[1][0][1]:
            font = ImageFont.truetype(str(FONT), h * 2)
            bounds = font.getbbox(word)
            tile = Image.new("L", (bounds[2] - bounds[0], bounds[3] - bounds[1]))
            ImageDraw.Draw(tile).text((-bounds[0], -bounds[1]), word, fill=255, font=font)
            image.paste(
                "#152543",
                (2 * x, 2 * y, 2 * (x + w), 2 * (y + h)),
                tile.resize((2 * w, 2 * h), Image.Resampling.LANCZOS),
            )
    draw.line((90, 188, 1350, 188), fill="#1636ab", width=3)
    draw.rectangle((90, 415, 1350, 714), outline="#36486a", width=2)
    for i, label in enumerate(
        ("Học phần", "Dữ liệu tiếng Việt", "English · α + β = 42", "Ký tự nhỏ · 1234567890")
    ):
        x = 90 + i * 315
        draw.line((x, 415, x, 714), fill="#36486a", width=2)
        draw.text((x + 20, 446), label, font=ImageFont.truetype(str(FONT), 16), fill="#152543")
        draw.rectangle((x + 22, 508, x + 285, 666), fill=("#e4ecff", "#c1d1ff", "#2940ba", "#162140")[i])
    image.save(path)
    return image


def original(path):
    with pdf.open() as doc:
        page = doc.new_page(width=612, height=792)
        page.insert_text(
            (36, 50), "Bảng • English – Tiếng Việt ∑ x² = 42", fontfile=str(FONT), fontname="DV"
        )
        page.insert_text((36, 76), "Small text", fontsize=5)
        page.draw_rect(pdf.Rect(30, 90, 350, 148), color=(0.1, 0.1, 0.7))
        page.draw_line((135, 90), (135, 148))
        page.insert_link(
            dict(kind=pdf.LINK_URI, uri="https://example.org", **{"from": pdf.Rect(20, 80, 90, 90)})
        )
        page.add_text_annot((90, 150), "Ghi chú")
        doc.new_page(width=720, height=405)
        doc.set_toc([[1, "Mở đầu", 1]])
        doc.set_metadata({"title": "Tài liệu kiểm thử"})
        doc.save(path)
