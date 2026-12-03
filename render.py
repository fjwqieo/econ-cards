"""Render cards/*.html to 1080x1350 JPEGs in out/.

Setup (once):  pip install playwright  &&  python -m playwright install chromium
Run:           python render.py            (or: python render.py path/to/cards path/to/out)
Needs internet for Google Fonts (Noto Sans KR, Inter).
"""
import asyncio
import pathlib
import sys

from playwright.async_api import async_playwright

HERE = pathlib.Path(__file__).resolve().parent
SRC = pathlib.Path(sys.argv[1]) if len(sys.argv) > 1 else HERE / "cards"
OUT = pathlib.Path(sys.argv[2]) if len(sys.argv) > 2 else HERE / "out"
W, H = 1080, 1350


async def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    files = sorted(SRC.glob("*.html"))
    if not files:
        raise SystemExit(f"no .html cards in {SRC}")
    async with async_playwright() as p:
        browser = await p.chromium.launch()
        page = await browser.new_page(viewport={"width": W, "height": H}, device_scale_factor=1)
        for f in files:
            await page.goto(f.resolve().as_uri(), wait_until="networkidle")
            await page.evaluate("document.fonts.ready.then(() => true)")
            await page.wait_for_timeout(300)
            target = OUT / f"{f.stem}.jpg"
            await page.screenshot(
                path=str(target), type="jpeg", quality=92,
                clip={"x": 0, "y": 0, "width": W, "height": H},
            )
            print("rendered", target.name)
        await browser.close()


asyncio.run(main())
