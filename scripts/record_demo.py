"""Record docs/demo.gif: the example, from upload to result, in the browser interface.

Starts `dqp gui --hosted` on a free port, steps through it with a headless Chrome
(Playwright), takes a screenshot at each moment worth showing and joins them into
a GIF. Run it again after changing the interface:

    pip install playwright pillow
    python scripts/record_demo.py              # uses Playwright's Chromium, or Chrome if installed
"""

from __future__ import annotations

import os
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path

from PIL import Image
from playwright.sync_api import Page, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "docs" / "demo.gif"
WIDTH, HEIGHT = 1100, 760
FRAMES: list[tuple[Image.Image, int]] = []          # (picture, milliseconds shown)


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def settle(page: Page, extra: float = 0.6) -> None:
    """Wait until Streamlit has finished running the script."""
    page.wait_for_timeout(300)
    page.wait_for_function("!document.querySelector('[data-testid=\"stStatusWidget\"]')", timeout=120_000)
    page.wait_for_timeout(int(extra * 1000))


def top(page: Page) -> None:
    """Streamlit keeps the scroll position between steps: back to the step's heading."""
    page.locator("h2").first.evaluate("e => e.scrollIntoView({block: 'end'})")
    page.evaluate("window.scrollTo(0, 0)")
    page.wait_for_timeout(400)


def shot(page: Page, ms: int, scroll_to: str | None = None) -> None:
    if scroll_to:
        target = page.locator("h2, h3", has_text=scroll_to).first
        if not target.count():
            target = page.get_by_text(scroll_to, exact=False).first
        target.evaluate("e => e.scrollIntoView({block: 'start'})")
        page.wait_for_timeout(400)
    else:
        top(page)
    path = ROOT / "docs" / f".frame{len(FRAMES):02d}.png"
    page.screenshot(path=str(path))
    FRAMES.append((Image.open(path).convert("RGB"), ms))
    path.unlink()


def click(page: Page, text: str) -> None:
    page.get_by_text(text, exact=True).last.click()
    settle(page)


def record(url: str) -> None:
    with sync_playwright() as p:
        chrome = shutil.which("google-chrome") or shutil.which("chromium")
        browser = p.chromium.launch(executable_path=chrome) if chrome else p.chromium.launch()
        page = browser.new_page(viewport={"width": WIDTH, "height": HEIGHT}, device_scale_factor=1)
        page.goto(url)
        page.get_by_text("Your data").wait_for(timeout=60_000)
        settle(page, 1)
        shot(page, 1800)                                              # 1 the start: public demo, 50 MB

        click(page, "Try the example")
        shot(page, 1600)
        click(page, "Analyse")
        shot(page, 2200)                                              # 2 layout: what stands out
        shot(page, 2200, scroll_to="What we noticed")

        click(page, "Next")                                           # 3 cleaning: reasons are required
        boxes = page.get_by_label("Why? (kept with the results; change it if your reason is different)")
        shot(page, 2000)
        for i, why in enumerate(["the till adds an export note under the data",
                                 "the till records a double scan twice"]):
            boxes.nth(i).fill(why)
            boxes.nth(i).press("Enter")
            settle(page)
        shot(page, 2200, scroll_to="Steps")

        click(page, "Next")                                           # 4 rules, tried before they are added
        shot(page, 2200)
        click(page, "Next")                                           # 5 run and results
        click(page, "Check my file")
        page.get_by_text("Summary", exact=True).wait_for(timeout=120_000)
        settle(page, 1)
        shot(page, 3000, scroll_to="Looks good")
        shot(page, 3500, scroll_to="Summary")
        shot(page, 3000, scroll_to="What cleaning changed")
        browser.close()


def write_gif() -> None:
    pictures = [f.resize((WIDTH * 3 // 4, HEIGHT * 3 // 4), Image.LANCZOS) for f, _ in FRAMES]
    palette = pictures[0].quantize(colors=128, method=Image.Quantize.MEDIANCUT)
    frames = [p.quantize(palette=palette, dither=Image.Dither.NONE) for p in pictures]
    frames[0].save(OUT, save_all=True, append_images=frames[1:], duration=[ms for _, ms in FRAMES],
                   loop=0, optimize=True)
    print(f"wrote {OUT.relative_to(ROOT)}: {len(frames)} frames, {OUT.stat().st_size / 1e6:.1f} MB")


def main() -> int:
    port = free_port()
    env = {**os.environ, "DQP_HOSTED": "1"}
    server = subprocess.Popen([sys.executable, "-m", "dqp.cli", "gui", "--hosted", "--port", str(port)],
                              env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(60):
            try:
                socket.create_connection(("127.0.0.1", port), timeout=1).close()
                break
            except OSError:
                time.sleep(1)
        record(f"http://127.0.0.1:{port}")
    finally:
        server.terminate()
        server.wait(timeout=20)
    write_gif()
    return 0


if __name__ == "__main__":
    sys.exit(main())
