"""Đo trên dữ liệu tổng hợp. Chạy python -m tests.benchmark THU_MUC_MOI."""

import random
import sys
import time
from pathlib import Path

import pymupdf as pdf
from PIL import Image, ImageChops, ImageStat

from core import Options, QueueItem, Source
from documents import PageInput, build_pdf
from tests.fixtures import SAMPLE, slide


def render(path, target_width):
    with pdf.open(path) as doc:
        page = doc[0]
        z = target_width / page.rect.width
        pix = page.get_pixmap(matrix=pdf.Matrix(z, z))
        return Image.frombytes("RGB", (pix.width, pix.height), pix.samples)


def metrics(a, b):
    diff = ImageChops.difference(a, b)

    def edges(im):
        gray = im.convert("L")
        return ImageChops.difference(
            gray.crop((1, 0, im.width, im.height)), gray.crop((0, 0, im.width - 1, im.height))
        )

    edge_delta = ImageChops.difference(edges(a), edges(b))
    return round(sum(ImageStat.Stat(diff).mean) / 3, 5), round(ImageStat.Stat(edge_delta).rms[0], 5)


def comparison(folder):
    path = folder / "source.png"
    im = slide(path)
    print("Source", path.stat().st_size)
    old = folder / "old.pdf"
    start = time.perf_counter()
    with Image.open(path) as img:
        img.save(old, "PDF", save_all=True, append_images=[])
    print("Pillow", old.stat().st_size, round(time.perf_counter() - start, 4))
    outputs = []
    for text in (False, True):
        f = folder / ("search" if text else "image")
        f.mkdir()
        job = QueueItem(Source(), Options(text=text, pdf="lossless"))
        start = time.perf_counter()
        out = build_pdf([PageInput(path, SAMPLE, (720, 405))], f, job)
        print("New", text, out.stat().st_size, round(time.perf_counter() - start, 4))
        outputs.append(out)
    for z in (1, 2, 4):
        old_render, plain, layer = [render(file, 720 * z) for file in (old, *outputs)]
        print(
            z,
            "x old vs new MAE / edge RMSE",
            metrics(old_render, layer),
            "text vs no text",
            metrics(plain, layer),
        )
        assert layer.tobytes() == plain.tobytes()
        if z == 2:
            print("Old and new vs source", metrics(im, old_render), metrics(im, layer))
            assert layer.tobytes() == im.tobytes()
        layer.save(folder / f"new-{z}.png")
        old_render.save(folder / f"old-{z}.png")


def large(folder):
    rng = random.Random(42)
    pages = []
    for i in range(16):
        path = folder / f"p{i}.png"
        Image.frombytes("RGB", (2000, 1500), rng.randbytes(9000000)).save(path, compress_level=1)
        pages.append(PageInput(path, points=(720, 540)))
    job = QueueItem(Source(), Options())
    start = time.perf_counter()
    if "--legacy" in sys.argv:
        out = folder / "legacy.pdf"
        images = [Image.open(p.image) for p in pages]
        try:
            images[0].save(out, format="PDF", save_all=True, append_images=images[1:])
        finally:
            for image in images:
                image.close()
    else:
        out = build_pdf(pages, folder, job)
    print("Large", out.stat().st_size, round(time.perf_counter() - start, 3))
    if sys.platform.startswith("linux"):
        import resource

        print("Peak RSS MiB", round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024, 2))


if __name__ == "__main__":
    folder = Path(sys.argv[1])
    folder.mkdir(parents=True, exist_ok=False)
    if "--large" in sys.argv:
        large(folder)
    else:
        comparison(folder)
