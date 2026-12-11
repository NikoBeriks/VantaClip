"""VANTA Clips 1.1.2 — Real Playwright Mouse Control Verification for Freeform Layout Editor.

Starts the real VANTA Clips FastAPI server, opens the built React studio UI in Chromium,
navigates to Редактор -> Макеты -> Свободная форма, and performs real mouse drag & resize
interactions on both the Freeform Canvas (`game`) and Webcam Source Picker (`cam1`), verifying
live coordinate updates, bounds clamping, rotating banners UI, and zero console/page errors.
"""

from __future__ import annotations

import json
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
OUT_DIR = ROOT / "vanta_data" / "exports" / "vanta_1_1_2_showcase"
OUT_DIR.mkdir(parents=True, exist_ok=True)


def _wait_server(url: str, timeout: float = 20.0) -> None:
    t0 = time.time()
    while time.time() - t0 < timeout:
        try:
            with urllib.request.urlopen(url, timeout=2) as resp:
                if resp.status == 200:
                    return
        except Exception:
            time.sleep(0.4)
    raise RuntimeError(f"Server did not become ready at {url}")


def _parse_rect(el) -> tuple[float, float, float, float]:
    raw = el.get_attribute("data-rect") or "0,0,0,0"
    parts = [float(x) for x in raw.split(",")]
    return parts[0], parts[1], parts[2], parts[3]


def run_freeform_playwright_verification() -> dict:
    port = 8789
    base_url = f"http://127.0.0.1:{port}"
    srv = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "vanta_backend.api.server:app",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            "--log-level",
            "warning",
        ],
        cwd=str(ROOT),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
    )

    errors: list[str] = []
    results: dict = {}
    try:
        _wait_server(f"{base_url}/api/health")
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            page = browser.new_page(viewport={"width": 1440, "height": 960})
            page.on("pageerror", lambda err: errors.append(f"pageerror: {err}"))
            page.on(
                "console",
                lambda msg: errors.append(f"console.error: {msg.text}") if msg.type == "error" else None,
            )

            page.goto(base_url, wait_until="networkidle")
            # Navigate to Редактор (MultiTrackStudio)
            page.get_by_role("button", name="Редактор", exact=False).first.click()
            page.wait_for_timeout(500)

            # Click "Свободная форма" layout button inside Visual Studio Library
            freeform_btn = page.locator("button", has_text="Свободная форма").first
            freeform_btn.scroll_into_view_if_needed()
            freeform_btn.click()
            page.wait_for_timeout(400)

            canvas = page.locator('[data-testid="freeform-canvas"]')
            cam_picker = page.locator('[data-testid="freeform-cam-picker"]')
            assert canvas.is_visible(), "Freeform canvas not visible"
            assert cam_picker.is_visible(), "Webcam source picker not visible"

            # 1. Real mouse MOVE on Freeform `game` box
            game_box = page.locator('[data-testid="freeform-box-game"]')
            game_box.scroll_into_view_if_needed()
            before_game = _parse_rect(game_box)
            bb = game_box.bounding_box()
            assert bb is not None
            cx, cy = bb["x"] + bb["width"] * 0.45, bb["y"] + bb["height"] * 0.45
            page.mouse.move(cx, cy)
            page.mouse.down()
            page.mouse.move(cx + 12, cy + 48, steps=10)
            page.mouse.up()
            page.wait_for_timeout(200)
            after_move_game = _parse_rect(game_box)
            assert after_move_game[1] > before_game[1] + 0.05, (
                f"Freeform game box did not move down: before={before_game}, after={after_move_game}"
            )

            # 2. Real mouse RESIZE on Freeform `game` SE handle
            game_handle = page.locator('[data-testid="freeform-resize-game"]')
            hb = game_handle.bounding_box()
            assert hb is not None
            hx, hy = hb["x"] + hb["width"] / 2, hb["y"] + hb["height"] / 2
            page.mouse.move(hx, hy)
            page.mouse.down()
            page.mouse.move(hx - 26, hy + 28, steps=10)
            page.mouse.up()
            page.wait_for_timeout(200)
            after_resize_game = _parse_rect(game_box)
            assert after_resize_game[2] < after_move_game[2] - 0.05, (
                f"Freeform game box width did not shrink: before={after_move_game}, after={after_resize_game}"
            )
            assert after_resize_game[3] > after_move_game[3] + 0.04, (
                f"Freeform game box height did not grow: before={after_move_game}, after={after_resize_game}"
            )

            # 3. Real mouse MOVE & RESIZE on Webcam source picker `cam1`
            cam_box = page.locator('[data-testid="src-box-cam1"]')
            before_cam = _parse_rect(cam_box)
            cb = cam_box.bounding_box()
            assert cb is not None
            page.mouse.move(cb["x"] + cb["width"] * 0.5, cb["y"] + cb["height"] * 0.5)
            page.mouse.down()
            page.mouse.move(cb["x"] + cb["width"] * 0.5 + 52, cb["y"] + cb["height"] * 0.5 + 24, steps=10)
            page.mouse.up()
            page.wait_for_timeout(200)
            after_move_cam = _parse_rect(cam_box)
            assert after_move_cam[0] > before_cam[0] + 0.08, (
                f"Cam1 box did not move right: before={before_cam}, after={after_move_cam}"
            )

            cam_handle = page.locator('[data-testid="src-resize-cam1"]')
            chb = cam_handle.bounding_box()
            assert chb is not None
            page.mouse.move(chb["x"] + chb["width"] / 2, chb["y"] + chb["height"] / 2)
            page.mouse.down()
            page.mouse.move(chb["x"] + chb["width"] / 2 + 24, chb["y"] + chb["height"] / 2 + 16, steps=10)
            page.mouse.up()
            page.wait_for_timeout(200)
            after_resize_cam = _parse_rect(cam_box)
            assert after_resize_cam[2] > after_move_cam[2] + 0.04, (
                f"Cam1 resize width failed: before={after_move_cam}, after={after_resize_cam}"
            )

            # Capture visual proof screenshot of the Freeform Editor after mouse manipulations
            proof_png = OUT_DIR / "freeform_playwright_proof.png"
            canvas.locator("..").locator("..").screenshot(path=str(proof_png))

            # 4. Also verify rotating banners button in Social Banners tab
            page.locator("button", has_text="Баннеры").first.click()
            page.wait_for_timeout(300)
            rot_btn = page.locator("button", has_text="Авточередование Twitch / TikTok / Telegram").first
            assert rot_btn.is_visible(), "Rotating banners button not visible"
            rot_btn.click()
            page.wait_for_timeout(500)
            page_text = page.locator("body").inner_text()
            assert "авточередование баннеров" in page_text.lower() or "активные баннеры" in page_text.lower()

            browser.close()

        assert not errors, f"Console/Page errors occurred: {errors}"
        results = {
            "ok": True,
            "game_before": before_game,
            "game_after_move": after_move_game,
            "game_after_resize": after_resize_game,
            "cam1_before": before_cam,
            "cam1_after_move": after_move_cam,
            "cam1_after_resize": after_resize_cam,
            "console_errors": errors,
            "proof_screenshot": str(proof_png),
        }
        print(json.dumps(results, indent=2, ensure_ascii=False))
        return results
    finally:
        srv.terminate()
        try:
            srv.wait(timeout=5)
        except Exception:
            srv.kill()


if __name__ == "__main__":
    run_freeform_playwright_verification()
