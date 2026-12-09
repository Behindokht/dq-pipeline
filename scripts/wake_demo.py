"""Open the public demo like a visitor and make sure it is awake and working.

Streamlit Community Cloud puts an app to sleep when nobody visits for a while; the
next visitor then sees "Zzzz, this app has gone to sleep". The keep-demo-awake
workflow runs this every few hours: it opens the demo, wakes it if needed, and fails
(so GitHub shows a red run) if the app does not come up.

    pip install playwright && playwright install chromium
    python scripts/wake_demo.py [URL]
"""

from __future__ import annotations

import sys

from playwright.sync_api import sync_playwright

URL = "https://dq-pipeline.streamlit.app/"
READY = "Check a file"        # the first step's heading
WAKE = "Yes, get this app back up!"


def main(url: str = URL) -> int:
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page()
        page.goto(url, wait_until="domcontentloaded", timeout=120_000)
        page.wait_for_timeout(5_000)
        wake = page.get_by_role("button", name=WAKE)
        if wake.count():
            print("asleep: waking it")
            wake.click()
        # the app itself runs in a frame on the main address
        for _ in range(36):                     # up to 6 minutes for a cold start
            for frame in page.frames:
                try:
                    if frame.get_by_text(READY, exact=True).count():
                        print("awake: the first step is showing")
                        browser.close()
                        return 0
                except Exception:
                    pass
            page.wait_for_timeout(10_000)
        page.screenshot(path="demo-not-ready.png")
        print("the demo did not come up within 6 minutes", file=sys.stderr)
        browser.close()
        return 1


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:]))
