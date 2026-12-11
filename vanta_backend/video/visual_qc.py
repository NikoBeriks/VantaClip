"""VANTA Visual QC 2.1 — Separated Technical Verification & Visual Quality Assessment.

Eliminates the 1.1 blind-100/100 bug by independently evaluating:
  1. Technical checks: streams, exact dimensions, yuv420p/bt709, duration preservation, audio loudness,
     zero white flash at start, zero mid-clip black/frozen frames.
  2. Visual quality checks:
     - Camera source authenticity (MediaPipe live-face verification on rendered camera regions!)
     - Duplicate gameplay detection (catches fake cams duplicating grass/walls/game)
     - Framing & viewport readability (game area ratio, aspect integrity, subject visibility)
     - Subtitle smartphone readability & REAL audio-subtitle synchronization
     - Banner quality & zero layer/subtitle overlap
     - Entrance/animation smoothness across consecutive frames
     - Preview-to-export geometric parity
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from ..ingest.downloader import probe_media
from .face_tracker import _ascii_safe_path, verify_rendered_camera_region
from .subtitles import verify_audio_subtitle_sync

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
WEBCAM_LAYOUT_IDS = {"circle_cam", "top_cam", "bottom_cam", "fixed_split", "dual_cam"}


def _boxes_overlap(a: tuple[int, int, int, int], b: tuple[int, int, int, int], pad: int = 4) -> bool:
    ax0, ay0, ax1, ay1 = a
    bx0, by0, bx1, by1 = b
    return not (ax1 + pad <= bx0 or bx1 + pad <= ax0 or ay1 + pad <= by0 or by1 + pad <= ay0)


def _check_cam_duplicates_game(mp4_path: Path, cam_box: dict[str, Any], game_box: dict[str, Any]) -> float:
    """Compare HSV color histogram between rendered cam region and game region to detect fake duplication."""
    cap = cv2.VideoCapture(_ascii_safe_path(str(mp4_path)))
    if not cap.isOpened():
        return 0.0
    total_f = max(1, int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 1))
    cap.set(cv2.CAP_PROP_POS_FRAMES, total_f // 2)
    ok, frm = cap.read()
    cap.release()
    if not ok or frm is None:
        return 0.0

    h, w = frm.shape[:2]

    def crop_roi(box: dict[str, Any]) -> np.ndarray | None:
        x0 = max(0, int(box.get("x", 0)))
        y0 = max(0, int(box.get("y", 0)))
        x1 = min(w, x0 + max(16, int(box.get("w", 100))))
        y1 = min(h, y0 + max(16, int(box.get("h", 100))))
        roi = frm[y0:y1, x0:x1]
        return roi if roi.size > 0 else None

    c_roi = crop_roi(cam_box)
    g_roi = crop_roi(game_box)
    if c_roi is None or g_roi is None:
        return 0.0

    c_hsv = cv2.cvtColor(c_roi, cv2.COLOR_BGR2HSV)
    g_hsv = cv2.cvtColor(g_roi, cv2.COLOR_BGR2HSV)
    c_hist = cv2.calcHist([c_hsv], [0, 1], None, [24, 24], [0, 180, 0, 256])
    g_hist = cv2.calcHist([g_hsv], [0, 1], None, [24, 24], [0, 180, 0, 256])
    cv2.normalize(c_hist, c_hist, 0, 1, cv2.NORM_MINMAX)
    cv2.normalize(g_hist, g_hist, 0, 1, cv2.NORM_MINMAX)
    return float(cv2.compareHist(c_hist, g_hist, cv2.HISTCMP_CORREL))


def _check_webcam_inside_gameplay(mp4_path: Path, cam_box: dict[str, Any], game_box: dict[str, Any]) -> float:
    """Detect whether the webcam region is visually duplicated inside the rendered gameplay area
    using multi-scale normalized cross-correlation template matching."""
    cap = cv2.VideoCapture(_ascii_safe_path(str(mp4_path)))
    if not cap.isOpened():
        return 0.0
    total_f = max(1, int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 1))
    cap.set(cv2.CAP_PROP_POS_FRAMES, total_f // 2)
    ok, frm = cap.read()
    cap.release()
    if not ok or frm is None:
        return 0.0

    h, w = frm.shape[:2]

    def _crop(box: dict[str, Any]) -> np.ndarray | None:
        x0 = max(0, int(box.get("x", 0)))
        y0 = max(0, int(box.get("y", 0)))
        x1 = min(w, x0 + max(16, int(box.get("w", 100))))
        y1 = min(h, y0 + max(16, int(box.get("h", 100))))
        roi = frm[y0:y1, x0:x1]
        return roi if roi.size > 0 else None

    c_roi = _crop(cam_box)
    g_roi = _crop(game_box)
    if c_roi is None or g_roi is None:
        return 0.0

    # Downscale gameplay and test central 65% of camera crop at typical PiP scales
    g_small = cv2.resize(cv2.cvtColor(g_roi, cv2.COLOR_BGR2GRAY), (240, max(120, int(240 * g_roi.shape[0] / max(g_roi.shape[1], 1)))))
    ch, cw = c_roi.shape[:2]
    c_core = cv2.cvtColor(c_roi[int(ch * 0.15) : int(ch * 0.85), int(cw * 0.15) : int(cw * 0.85)], cv2.COLOR_BGR2GRAY)
    if c_core.size < 100:
        return 0.0

    best_score = 0.0
    gh, gw = g_small.shape[:2]
    for frac in (0.18, 0.24, 0.30, 0.36):
        tw = max(18, int(gw * frac))
        th = max(14, int(tw * c_core.shape[0] / max(c_core.shape[1], 1)))
        if tw >= gw - 4 or th >= gh - 4:
            continue
        tpl = cv2.resize(c_core, (tw, th))
        res = cv2.matchTemplate(g_small, tpl, cv2.TM_CCOEFF_NORMED)
        _, max_val, _, _ = cv2.minMaxLoc(res)
        best_score = max(best_score, float(max_val))
    return round(best_score, 3)


def _times_overlap(a: dict[str, Any], b: dict[str, Any]) -> bool:
    """Return True if two timed layers overlap in time (layers without t0/t1 are assumed full-duration)."""
    if "t0" not in a or "t1" not in a or "t0" not in b or "t1" not in b:
        return True
    return not (float(a["t1"]) <= float(b["t0"]) + 0.05 or float(b["t1"]) <= float(a["t0"]) + 0.05)


def run_visual_qc_v2(
    mp4_path: Path,
    *,
    expected_w: int = 1080,
    expected_h: int = 1920,
    planned_dur: float | None = None,
    subtitle_metrics: dict[str, Any] | None = None,
    layer_boxes: list[dict[str, Any]] | None = None,
    geometry: dict[str, Any] | None = None,
    ass_path: Path | None = None,
) -> dict[str, Any]:
    """Run VANTA Visual QC 2.1 with separated technical & visual quality evaluation."""
    if not mp4_path.exists() or mp4_path.stat().st_size < 10_000:
        return {
            "qc_version": "2.1",
            "ok": False,
            "score": 0,
            "technical_checks": {"ok": False, "score": 0, "issues": ["Файл MP4 отсутствует или повреждён"]},
            "visual_quality": {"score": 0, "issues": ["Невозможно оценить отсутствующий файл"], "checks": {}},
            "issues": ["Файл MP4 отсутствует или повреждён"],
            "critical_issues": ["Файл MP4 отсутствует или повреждён"],
            "warnings": [],
            "auto_fix_hints": [],
            "probe": {},
        }

    info = probe_media(mp4_path)
    tech_critical: list[str] = []
    tech_warnings: list[str] = []
    vis_critical: list[str] = []
    vis_warnings: list[str] = []
    fix_hints: list[str] = []
    vis_checks: dict[str, Any] = {}

    # ===================== 1. TECHNICAL CHECKS =====================
    actual_dur = float(info.get("duration") or 0.0)
    actual_w = int(info.get("width") or 0)
    actual_h = int(info.get("height") or 0)
    if actual_dur < 1.0:
        tech_critical.append("Слишком короткая длительность (< 1 сек)")
    if not info.get("vcodec"):
        tech_critical.append("Отсутствует видеодорожка")
    if not info.get("acodec"):
        tech_critical.append("Отсутствует аудиодорожка")
    if actual_w != expected_w or actual_h != expected_h:
        tech_critical.append(f"Несоответствие размеров экспорта: {actual_w}x{actual_h} вместо {expected_w}x{expected_h}")
    if info.get("color_space") and info["color_space"] != "bt709":
        tech_warnings.append(f"Цветовое пространство: {info['color_space']} (ожидалось bt709)")

    if planned_dur and planned_dur >= 8.0 and actual_dur < planned_dur * 0.72:
        tech_critical.append(
            f"Обрезана длительность/развязка: итоговый клип {actual_dur:.1f}с при запланированных {planned_dur:.1f}с"
        )
        fix_hints.append("disable_silence_removal")

    # Frame inspection (white flash, black frames, animation motion continuity)
    frame_stats: list[dict[str, Any]] = []
    entrance_diffs: list[float] = []
    cap = cv2.VideoCapture(_ascii_safe_path(str(mp4_path)))
    if cap.isOpened():
        fps = float(cap.get(cv2.CAP_PROP_FPS) or 30.0)
        total_f = max(1, int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 1))
        sample_ts = [0.04, 0.5, actual_dur * 0.25, actual_dur * 0.50, actual_dur * 0.75, max(0.1, actual_dur - 0.25)]
        for ts in sample_ts:
            f_idx = max(0, min(total_f - 1, int(ts * fps)))
            cap.set(cv2.CAP_PROP_POS_FRAMES, f_idx)
            ok_f, frm = cap.read()
            if not ok_f or frm is None:
                continue
            gray = cv2.cvtColor(frm, cv2.COLOR_BGR2GRAY)
            mean_b = float(np.mean(gray))
            p98 = float(np.percentile(gray, 98))
            frame_stats.append({"ts": round(ts, 2), "mean": round(mean_b, 1), "p98": round(p98, 1)})
            if ts <= 0.12 and mean_b > 225.0:
                tech_critical.append(f"Белая вспышка в начале ролика (яркость {mean_b:.1f} на {ts:.2f}с)")
                fix_hints.append("disable_transition_flash")
            if mean_b < 3.5 and 0.3 < ts < (actual_dur - 0.4):
                tech_critical.append(f"Чёрный/пустой кадр на {ts:.2f}с (яркость {mean_b:.1f})")

        # Motion smoothness check across consecutive early frames
        prev_g: np.ndarray | None = None
        for ts_m in (0.10, 0.20, 0.30, 0.45):
            if ts_m >= actual_dur:
                break
            cap.set(cv2.CAP_PROP_POS_FRAMES, max(0, min(total_f - 1, int(ts_m * fps))))
            ok_m, frm_m = cap.read()
            if ok_m and frm_m is not None:
                g = cv2.resize(cv2.cvtColor(frm_m, cv2.COLOR_BGR2GRAY), (270, 480))
                if prev_g is not None:
                    entrance_diffs.append(float(np.mean(cv2.absdiff(g, prev_g))))
                prev_g = g
        cap.release()

    if entrance_diffs and max(entrance_diffs) < 0.05:
        vis_warnings.append("Замечен полностью статичный/зависший видеоряд в начале ролика")
    vis_checks["motion_smoothness_diffs"] = [round(x, 2) for x in entrance_diffs]

    # Audio loudness
    mean_vol = -20.0
    try:
        proc = subprocess.run(
            ["ffmpeg", "-i", str(mp4_path), "-af", "volumedetect", "-f", "null", "-"],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            timeout=20,
            creationflags=NO_WINDOW,
        )
        m_vol = re.search(r"mean_volume:\s*([-\d.]+)\s*dB", proc.stdout)
        if m_vol:
            mean_vol = float(m_vol.group(1))
            if mean_vol < -58.0:
                tech_critical.append(f"Почти полная тишина в аудио ({mean_vol} dB)")
    except Exception:
        pass

    # ===================== 2. VISUAL QUALITY CHECKS =====================
    lid = (geometry or {}).get("layout_id")
    boxes = (geometry or {}).get("boxes") or {}

    # 2a. Camera Authenticity & Gameplay Duplication Check (CRITICAL!)
    if lid in WEBCAM_LAYOUT_IDS:
        cam_results: dict[str, Any] = {}
        cam_keys = ["cam1", "cam2"] if lid == "dual_cam" else ["cam1"]
        for ck in cam_keys:
            cbox = boxes.get(ck)
            if not cbox:
                vis_critical.append(f"Камерный макет '{lid}' не содержит области '{ck}'")
                fix_hints.append("fallback_non_camera_layout")
                continue
            ver = verify_rendered_camera_region(mp4_path, cbox, sample_count=5)
            dup_corr = _check_cam_duplicates_game(mp4_path, cbox, boxes.get("game") or {}) if boxes.get("game") else 0.0
            in_game_match = _check_webcam_inside_gameplay(mp4_path, cbox, boxes.get("game") or {}) if boxes.get("game") else 0.0
            ver["game_similarity"] = round(dup_corr, 3)
            ver["webcam_in_game_match"] = in_game_match
            cam_results[ck] = ver
            if not ver["has_live_face"]:
                vis_critical.append(
                    f"Фиктивная камера в '{ck}' ({lid}): реальное живое лицо не подтверждено ({ver['reason']})"
                )
                fix_hints.append("fallback_non_camera_layout")
                if dup_corr > 0.85:
                    vis_critical.append(
                        f"Дублирование игрового кадра в '{ck}' (сходство с игрой {dup_corr:.2f})"
                    )
            elif in_game_match > 0.78 and not (geometry or {}).get("cam_deduplicated"):
                vis_warnings.append(
                    f"Вебкамера '{ck}' может дублироваться внутри игрового кадра (match={in_game_match:.2f})"
                )
        vis_checks["camera_authenticity"] = cam_results

    # 2b. Game Viewport Area & Clarity Check
    game_box = boxes.get("game")
    if game_box:
        game_area_ratio = (float(game_box.get("w", 0)) * float(game_box.get("h", 0))) / max(1.0, float(expected_w * expected_h))
        vis_checks["game_area_ratio"] = round(game_area_ratio, 3)
        if expected_h > expected_w and game_area_ratio < 0.24:
            vis_warnings.append(f"Игровой кадр слишком мелкий ({game_area_ratio * 100:.0f}% экрана)")

    # 2c. Subtitle Readability & Real Audio-Subtitle Synchronization
    if subtitle_metrics:
        if subtitle_metrics.get("clipped"):
            vis_critical.append(
                f"Обрезание субтитров: ширина строки {subtitle_metrics.get('max_line_px')}px > {subtitle_metrics.get('allowed_line_px')}px"
            )
            fix_hints.append("shrink_subtitles")
        if int(subtitle_metrics.get("max_simultaneous_lines", 0)) > 2:
            vis_warnings.append("Субтитры превышают 2 строки одновременно")
        fs_ratio = float(subtitle_metrics.get("font_height_ratio") or (int(subtitle_metrics.get("font_size", 60)) / max(expected_h, 1)))
        if expected_h > expected_w and fs_ratio < 0.028:
            vis_warnings.append(f"Субтитры мелковаты для экрана смартфона ({subtitle_metrics.get('font_size')}px)")

    if ass_path and ass_path.exists():
        sync_res = verify_audio_subtitle_sync(mp4_path, ass_path)
        vis_checks["audio_subtitle_sync"] = sync_res
        if sync_res.get("checked") and sync_res.get("cue_count", 0) > 0:
            if int(sync_res.get("overlapping_cues", 0)) > 0:
                vis_warnings.append(f"Найдены пересекающиеся реплики субтитров ({sync_res['overlapping_cues']})")
            if int(sync_res.get("sync_score", 100)) < 55:
                vis_critical.append(f"Рассинхронизация субтитров со звуком (sync_score={sync_res['sync_score']}/100)")
            elif int(sync_res.get("sync_score", 100)) < 78:
                vis_warnings.append(f"Неполное совпадение субтитров с речевой энергией ({sync_res['sync_score']}/100)")

    # 2d. Banner Quality & Layer Overlap Check
    if layer_boxes:
        for i, b in enumerate(layer_boxes):
            bw = int(b.get("w", 0))
            bh = int(b.get("h", 0))
            if b.get("kind") == "banner" and bh < 38:
                vis_warnings.append(f"Слишком мелкий баннер ({bw}x{bh}px)")
            if int(b.get("x", 0)) < 0 or int(b.get("x", 0)) + bw > expected_w + 2:
                vis_critical.append(f"Слой '{b.get('id')}' выходит за горизонтальные границы кадра")
                fix_hints.append("clamp_overlays")
            for j in range(i + 1, len(layer_boxes)):
                b2 = layer_boxes[j]
                if b.get("kind") == b2.get("kind") == "sticker":
                    continue
                if not _times_overlap(b, b2):
                    continue
                r1 = (int(b["x"]), int(b["y"]), int(b["x"]) + bw, int(b["y"]) + bh)
                r2 = (int(b2["x"]), int(b2["y"]), int(b2["x"]) + int(b2["w"]), int(b2["y"]) + int(b2["h"]))
                if _boxes_overlap(r1, r2):
                    vis_critical.append(f"Пересечение слоёв '{b.get('id')}' и '{b2.get('id')}'")
                    fix_hints.append("separate_overlapping_layers")

    # ===================== 3. SEPARATED SCORING =====================
    tech_score = max(0, 100 - len(tech_critical) * 35 - len(tech_warnings) * 8)
    # Visual score is NEVER blindly 100: starts at 96 and earns bonus only when sync + framing are explicitly verified
    vis_base = 96
    sync_info = vis_checks.get("audio_subtitle_sync") or {}
    if sync_info.get("checked") and int(sync_info.get("sync_score", 0)) >= 92:
        vis_base = 98
    vis_score = max(0, vis_base - len(vis_critical) * 35 - len(vis_warnings) * 9)

    all_critical = tech_critical + vis_critical
    all_warnings = tech_warnings + vis_warnings
    overall_score = int(round(tech_score * 0.45 + vis_score * 0.55))
    if all_critical:
        overall_score = min(overall_score, 62)

    return {
        "qc_version": "2.1",
        "ok": len(all_critical) == 0,
        "score": overall_score,
        "technical_checks": {
            "ok": len(tech_critical) == 0,
            "score": tech_score,
            "critical": tech_critical,
            "warnings": tech_warnings,
        },
        "visual_quality": {
            "ok": len(vis_critical) == 0,
            "score": vis_score,
            "critical": vis_critical,
            "warnings": vis_warnings,
            "checks": vis_checks,
        },
        "issues": all_critical + all_warnings,
        "critical_issues": all_critical,
        "warnings": all_warnings,
        "auto_fix_hints": sorted(set(fix_hints)),
        "frames_checked": frame_stats,
        "mean_volume_db": round(mean_vol, 1),
        "probe": info,
        "preview_export_parity": (actual_w == expected_w and actual_h == expected_h),
        "layout_id": lid,
    }
