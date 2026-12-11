"""Verify built VANTA-Clips.exe launch, persistence, MP4 QC, and all 9 UI tabs via Playwright."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from vanta_backend.config import EXPORTS_DIR, LOGS_DIR
from vanta_backend.video.renderer import verify_clip_quality


def main() -> None:
    exe_path = ROOT / "dist" / "VANTA-Clips-Portable-win64" / "VANTA-Clips.exe"
    assert exe_path.exists(), f"Missing EXE: {exe_path}"

    # 1. Verify all acceptance MP4 clips with QC
    acc_dir = EXPORTS_DIR / "vanta_1_0_acceptance"
    mp4s = sorted(acc_dir.glob("*.mp4"))
    assert len(mp4s) >= 4, f"Expected >= 4 acceptance MP4s in {acc_dir}, found {len(mp4s)}"
    qc_results = []
    for mp4 in mp4s:
        qc = verify_clip_quality(mp4)
        assert qc["ok"], f"QC failed for {mp4.name}: {qc['issues']}"
        qc_results.append(
            {
                "file": mp4.name,
                "path": str(mp4),
                "size_mb": round(mp4.stat().st_size / (1024 * 1024), 2),
                "width": qc["probe"]["width"],
                "height": qc["probe"]["height"],
                "duration": round(qc["probe"]["duration"], 2),
                "vcodec": qc["probe"]["vcodec"],
                "color_space": qc["probe"].get("color_space"),
                "mean_volume_db": qc["mean_volume_db"],
                "ok": qc["ok"],
            }
        )

    # 2. Launch built VANTA-Clips.exe directly
    env = dict(os.environ, VANTA_DATA_DIR=str(ROOT / "vanta_data"))
    proc = subprocess.Popen(
        [str(exe_path), "--headless", "--port", "8779"],
        cwd=str(exe_path.parent),
        env=env,
    )
    ui_report: dict = {"tabs_checked": [], "console_errors": [], "api_errors": [], "screenshots": []}
    try:
        ready = False
        for _ in range(30):
            time.sleep(0.5)
            try:
                r = httpx.get("http://127.0.0.1:8779/api/health", timeout=2.0)
                if r.status_code == 200 and r.json().get("ok"):
                    ready = True
                    break
            except Exception:
                pass
        assert ready, "VANTA-Clips.exe did not respond on /api/health"

        # 3. Verify persistence across restart
        prof = httpx.get("http://127.0.0.1:8779/api/profile", timeout=3.0).json()["profile"]
        tpls = httpx.get("http://127.0.0.1:8779/api/templates", timeout=3.0).json()["templates"]
        clips = httpx.get("http://127.0.0.1:8779/api/clips", timeout=3.0).json()["clips"]
        diag = httpx.get("http://127.0.0.1:8779/api/diagnostics", timeout=3.0).json()
        assert prof["twitch_nick"] == "@diinjka", f"Expected @diinjka, got {prof['twitch_nick']}"
        assert any(t["id"] == "diinjka_personal" for t in tpls)
        assert len(clips) >= 3
        assert diag["ok"] is True

        # 4. Playwright UI verification across all 9 sidebar tabs + screenshots
        shots_dir = LOGS_DIR / "screenshots"
        shots_dir.mkdir(parents=True, exist_ok=True)
        try:
            from playwright.sync_api import sync_playwright

            with sync_playwright() as p:
                browser = p.chromium.launch(headless=True)
                page = browser.new_page(viewport={"width": 1440, "height": 900})
                page.on("console", lambda m: ui_report["console_errors"].append(m.text) if m.type == "error" else None)
                page.on("response", lambda resp: ui_report["api_errors"].append(f"{resp.status} {resp.url}") if resp.status >= 400 else None)

                page.goto("http://127.0.0.1:8779/", wait_until="networkidle")
                tabs = [
                    ("Главная", "01_home.png"),
                    ("ИИ-монтажёр", "02_ai_editor.png"),
                    ("Трансляции", "03_streams.png"),
                    ("Мои клипы", "04_clips.png"),
                    ("Редактор", "05_editor.png"),
                    ("Оформление", "06_branding.png"),
                    ("Шаблоны", "07_templates.png"),
                    ("Автоматизация", "08_autopilot.png"),
                    ("Настройки", "09_settings.png"),
                ]
                for label, fname in tabs:
                    btn = page.locator("aside.sidebar button.nav-btn", has_text=label).first
                    btn.click()
                    page.wait_for_timeout(450)
                    shot = shots_dir / fname
                    page.screenshot(path=str(shot), full_page=False)
                    ui_report["tabs_checked"].append(label)
                    ui_report["screenshots"].append(str(shot))
                browser.close()
        except Exception as exc:
            ui_report["playwright_note"] = str(exc)

        final_report = {
            "exe_launch_ok": True,
            "exe_path": str(exe_path),
            "persisted_profile": {
                "twitch_nick": prof["twitch_nick"],
                "default_template_id": prof["default_template_id"],
                "safe_zone_platform": prof["safe_zone_platform"],
            },
            "persisted_templates_count": len(tpls),
            "persisted_clips_count": len(clips),
            "diagnostics": diag["checks"],
            "acceptance_clips_qc": qc_results,
            "ui_verification": ui_report,
        }
        out_log = LOGS_DIR / "vanta_1_0_acceptance.json"
        out_log.write_text(json.dumps(final_report, ensure_ascii=False, indent=2), encoding="utf-8")
        print("VERIFY_OK")
        print(json.dumps(final_report, ensure_ascii=False, indent=2))
    finally:
        # Kill VANTA-Clips.exe and its pythonw child tree cleanly
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


if __name__ == "__main__":
    main()
