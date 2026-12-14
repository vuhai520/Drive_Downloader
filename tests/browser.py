"""Chạy riêng bằng python -m tests.browser sau khi cài Playwright và Chromium."""

import json
import shutil
import tempfile
import threading
from pathlib import Path
from unittest.mock import patch

from playwright.sync_api import expect, sync_playwright

from app import Dashboard
from tests.fixtures import SAMPLE, slide


def check_width(page, tag):
    for w in (320, 375, 540, 768, 910, 1024, 1366, 1920):
        page.set_viewport_size({"width": w, "height": 960})
        bad = page.evaluate("""() => [...document.querySelectorAll('main,body,section,.row,.actions,.item,.checks,button,dl,dd,details')]
          .filter(e=>e.clientWidth>0 && e.scrollWidth>e.clientWidth+2 && !e.classList.contains('pick')).map(e=>e.id||e.className)""")
        assert not bad, (tag, w, bad)
    print(tag, "· 8 widths OK")


def suite(s, folder, p):
    browser = p.chromium.launch(executable_path=shutil.which("chromium") or shutil.which("google-chrome"))
    page = browser.new_page()
    errors = []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.on("dialog", lambda dialog: dialog.accept())
    page.set_default_timeout(12000)
    page.goto(s.base)
    expect(page.locator("#online")).to_have_class("ok")
    page.click("#access summary")
    check_width(page, "Drive")
    page.fill("#key", "k" * 30)
    page.click("#useKey")
    expect(page.locator("#auth")).to_have_text("Tệp công khai")
    page.fill("#folder", str(folder))
    page.fill("#urls", "A" * 22 + ", " + "B" * 22)
    page.select_option("#video", "720p")
    page.focus("#threads")
    page.keyboard.press("ArrowRight")
    page.click("#add")
    expect(page.locator(".item")).to_have_count(2)
    assert s.jobs.items[0].options.video == "720p" and s.jobs.items[0].options.threads == 5
    assert "k" * 30 not in page.evaluate("JSON.stringify(localStorage)")
    page.locator(".item .danger").first.click()
    page.get_by_text("Thử lại", exact=True).first.click()
    page.click("#stop")
    expect(page.get_by_text("Thử lại", exact=True)).to_have_count(2)
    page.click("#clear")
    expect(page.locator(".item")).to_have_count(0)
    page.click("#access summary")
    page.click("#disconnect")
    page.click("#localTab")
    page.select_option("#pdf", "original")
    expect(page.locator("#search")).to_be_hidden()
    for selected in ["high", "balanced", "compact", "lossless"]:
        page.select_option("#pdf", selected)
        expect(page.locator("#modeHint")).not_to_be_empty()
    page.check("#useOcr")
    page.select_option("#ocr", "vie")
    page.uncheck("#text")
    expect(page.locator("#useOcr")).to_be_disabled()
    page.check("#text")
    page.click("#extra summary")
    page.fill("#expected", "1")
    (folder / "sample.json").write_bytes(SAMPLE.read_bytes())
    slide(folder / "test.png")
    target = folder / "Tiếng Việt.json"
    target.write_text(
        json.dumps(
            {
                "count": 1,
                "pages": [{"index": 1, "image": "test.png", "text": "sample.json", "size_pt": [720, 405]}],
            }
        )
    )
    page.fill("#source", str(target))
    s.jobs.worker.start()
    page.click("#add")
    expect(page.locator("#stage")).to_have_text("Hoàn thành")
    expect(page.locator("#metrics")).to_contain_text("1/1 trang có chữ")
    expect(page.locator("#bar")).to_have_attribute("value", "100")
    assert s.jobs.items[0].output.exists()
    check_width(page, "Result")
    s.jobs.items[0].update(title='<img src=x onerror="window.unwanted=1">' + "W" * 200)
    page.reload()
    expect(page.locator("#name")).to_contain_text("<img")
    assert page.locator("#name img").count() == 0 and not page.evaluate("window.unwanted")
    check_width(page, "Long title")
    assert not errors, errors
    print("Queue, modes, cancellation, retry, persistence, PDF, XSS and JS OK")
    browser.close()


if __name__ == "__main__":
    with (
        tempfile.TemporaryDirectory() as path,
        patch.dict("os.environ", {"DRIVE_CLIENT_JSON": "", "DRIVE_API_KEY": ""}),
        Dashboard(0) as server,
        sync_playwright() as p,
    ):
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            suite(server, Path(path), p)
        finally:
            server.shutdown()
            server.jobs.shutdown()
