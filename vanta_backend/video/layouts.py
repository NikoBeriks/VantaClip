"""VANTA Layout Studio — 9 Exact Professional Video Layouts & 4 Export Formats.

Strictly separates output export aspect ratio (9:16, 16:9, 1:1, 4:5) from internal
gameplay/camera composition. NEVER stretches or distorts aspect ratios.

Required 9 layouts:
  1. fullscreen    — На весь экран
  2. fit_16_9      — Исходный кадр 16:9 внутри вертикального видео (exact 1080x608 on 9:16)
  3. blur_backdrop — С размытым фоном (exact 1080x608 gameplay over dark blurred backdrop)
  4. circle_cam    — Круговая камера (gameplay + circular PiP camera with crisp ring)
  5. top_cam       — Верхняя камера (top webcam + bottom gameplay)
  6. bottom_cam    — Нижняя камера (top gameplay + bottom webcam)
  7. fixed_split   — Фиксированное разделение (adjustable split ratio + crisp divider)
  8. dual_cam      — Две камеры (dual side-by-side cameras + gameplay)
  9. freeform      — Свободная форма (customizable movable/resizable regions)
"""

from __future__ import annotations

import json
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw

from ..config import DATA_DIR, ensure_dirs

CUSTOM_LAYOUTS_PATH = DATA_DIR / "user_layouts.json"
_LOCK = threading.Lock()

EXPORT_FORMATS: dict[str, dict[str, Any]] = {
    "9:16": {"id": "9:16", "label": "9:16 (TikTok / Shorts / Reels)", "width": 1080, "height": 1920},
    "16:9": {"id": "16:9", "label": "16:9 (YouTube / Горизонтальный)", "width": 1920, "height": 1080},
    "1:1": {"id": "1:1", "label": "1:1 (Квадрат)", "width": 1080, "height": 1080},
    "4:5": {"id": "4:5", "label": "4:5 (Instagram / Лента)", "width": 1080, "height": 1350},
}

LAYOUT_CATALOG: list[dict[str, Any]] = [
    {
        "id": "fullscreen",
        "name": "На весь экран",
        "description": "Полноэкранное заполнение без искажений с фокусом на центре действия",
        "requires_webcam": False,
        "supports_split": False,
        "regions": [{"id": "game", "label": "Игра", "x": 0.0, "y": 0.0, "w": 1.0, "h": 1.0, "fit": "cover"}],
    },
    {
        "id": "fit_16_9",
        "name": "Исходный 16:9",
        "description": "Полный кадр 16:9 (1080×608) без обрезки HUD на чистом тёмном фоне VANTA",
        "requires_webcam": False,
        "supports_split": False,
        "regions": [{"id": "game", "label": "Игра 16:9", "x": 0.0, "y": 0.3417, "w": 1.0, "h": 0.3167, "fit": "contain"}],
    },
    {
        "id": "blur_backdrop",
        "name": "С размытым фоном",
        "description": "Полный кадр 16:9 (1080×608) поверх атмосферного размытого фона без потери HUD",
        "requires_webcam": False,
        "supports_split": False,
        "regions": [
            {"id": "bg", "label": "Размытый фон", "x": 0.0, "y": 0.0, "w": 1.0, "h": 1.0, "fit": "blur"},
            {"id": "game", "label": "Игра 16:9", "x": 0.0, "y": 0.3417, "w": 1.0, "h": 0.3167, "fit": "contain"},
        ],
    },
    {
        "id": "circle_cam",
        "name": "Круговая камера",
        "description": "Игра на фоне + круглая вебкамера с аккуратной обводкой",
        "requires_webcam": True,
        "supports_split": False,
        "regions": [
            {"id": "game", "label": "Игра", "x": 0.0, "y": 0.0, "w": 1.0, "h": 1.0, "fit": "cover"},
            {"id": "cam1", "label": "Камера (круг)", "x": 0.62, "y": 0.13, "w": 0.32, "h": 0.18, "shape": "circle", "fit": "cover"},
        ],
    },
    {
        "id": "top_cam",
        "name": "Верхняя камера",
        "description": "Крупная вебкамера сверху (35%) и игровой экран снизу (65%)",
        "requires_webcam": True,
        "supports_split": True,
        "default_split": 0.35,
        "regions": [
            {"id": "cam1", "label": "Камера", "x": 0.0, "y": 0.0, "w": 1.0, "h": 0.35, "fit": "cover"},
            {"id": "game", "label": "Игра", "x": 0.0, "y": 0.35, "w": 1.0, "h": 0.65, "fit": "cover"},
        ],
    },
    {
        "id": "bottom_cam",
        "name": "Нижняя камера",
        "description": "Игровой экран сверху (65%) и вебкамера снизу (35%)",
        "requires_webcam": True,
        "supports_split": True,
        "default_split": 0.65,
        "regions": [
            {"id": "game", "label": "Игра", "x": 0.0, "y": 0.0, "w": 1.0, "h": 0.65, "fit": "cover"},
            {"id": "cam1", "label": "Камера", "x": 0.0, "y": 0.65, "w": 1.0, "h": 0.35, "fit": "cover"},
        ],
    },
    {
        "id": "fixed_split",
        "name": "Фиксированное разделение",
        "description": "Ровное разделение 50/50 (настраиваемое) с тонкой линией-разделителем",
        "requires_webcam": True,
        "supports_split": True,
        "default_split": 0.50,
        "regions": [
            {"id": "cam1", "label": "Верхняя зона", "x": 0.0, "y": 0.0, "w": 1.0, "h": 0.50, "fit": "cover"},
            {"id": "game", "label": "Нижняя зона", "x": 0.0, "y": 0.50, "w": 1.0, "h": 0.50, "fit": "cover"},
        ],
    },
    {
        "id": "dual_cam",
        "name": "Две камеры",
        "description": "Две камеры рядом сверху (кооп / дуэт) + игровой экран снизу",
        "requires_webcam": True,
        "supports_split": True,
        "default_split": 0.34,
        "regions": [
            {"id": "cam1", "label": "Камера 1", "x": 0.0, "y": 0.0, "w": 0.50, "h": 0.34, "fit": "cover"},
            {"id": "cam2", "label": "Камера 2", "x": 0.50, "y": 0.0, "w": 0.50, "h": 0.34, "fit": "cover"},
            {"id": "game", "label": "Игра", "x": 0.0, "y": 0.34, "w": 1.0, "h": 0.66, "fit": "cover"},
        ],
    },
    {
        "id": "freeform",
        "name": "Свободная форма",
        "description": "Свободное перемещение и масштабирование областей игры и камер с привязкой",
        "requires_webcam": False,
        "supports_split": False,
        "regions": [
            {"id": "game", "label": "Игра", "x": 0.04, "y": 0.28, "w": 0.92, "h": 0.34, "fit": "contain"},
        ],
    },
]

LAYOUT_BY_ID: dict[str, dict[str, Any]] = {item["id"]: item for item in LAYOUT_CATALOG}


def _even(n: int) -> int:
    return max(2, int(round(n)) // 2 * 2)


def _exclude_cam_crops_from_game(
    base_crop: dict[str, float] | None,
    cam_crops: list[dict[str, float] | None],
) -> dict[str, float] | None:
    """Exclude webcam source ROI(s) from the gameplay source crop so the webcam is NEVER duplicated
    inside the gameplay viewport when a separate camera region is used.

    Pure geometric crop exclusion — NEVER paints opaque rectangles over gameplay.
    Chooses the edge trim (left/right/top/bottom) that preserves the largest clean gameplay area.
    """
    cams = [c for c in cam_crops if c and float(c.get("w", 0)) > 0.04 and float(c.get("h", 0)) > 0.04]
    if not cams:
        return base_crop

    gx0 = float(base_crop["x"]) if base_crop else 0.0
    gy0 = float(base_crop["y"]) if base_crop else 0.0
    gx1 = gx0 + (float(base_crop["w"]) if base_crop else 1.0)
    gy1 = gy0 + (float(base_crop["h"]) if base_crop else 1.0)

    margin = 0.008  # small clean gap past webcam border

    def _overlaps(ax0: float, ay0: float, ax1: float, ay1: float, c: dict[str, float]) -> bool:
        cx0 = float(c["x"])
        cy0 = float(c["y"])
        cx1 = cx0 + float(c["w"])
        cy1 = cy0 + float(c["h"])
        return not (ax1 <= cx0 or cx1 <= ax0 or ay1 <= cy0 or cy1 <= ay0)

    # Iteratively trim the minimal-area edge for each overlapping camera
    for c in cams:
        if not _overlaps(gx0, gy0, gx1, gy1, c):
            continue
        cx0 = float(c["x"])
        cy0 = float(c["y"])
        cx1 = cx0 + float(c["w"])
        cy1 = cy0 + float(c["h"])

        candidates: list[tuple[float, float, float, float, float]] = []
        # Option 1: trim left past cam right edge
        if cx1 + margin < gx1 - 0.42:
            nx0 = max(gx0, cx1 + margin)
            candidates.append(((gx1 - nx0) * (gy1 - gy0), nx0, gy0, gx1, gy1))
        # Option 2: trim right before cam left edge
        if cx0 - margin > gx0 + 0.42:
            nx1 = min(gx1, cx0 - margin)
            candidates.append(((nx1 - gx0) * (gy1 - gy0), gx0, gy0, nx1, gy1))
        # Option 3: trim top past cam bottom edge
        if cy1 + margin < gy1 - 0.45:
            ny0 = max(gy0, cy1 + margin)
            candidates.append(((gx1 - gx0) * (gy1 - ny0), gx0, ny0, gx1, gy1))
        # Option 4: trim bottom before cam top edge
        if cy0 - margin > gy0 + 0.45:
            ny1 = min(gy1, cy0 - margin)
            candidates.append(((gx1 - gx0) * (ny1 - gy0), gx0, gy0, gx1, ny1))

        if candidates:
            # Prefer the option preserving maximum gameplay area
            candidates.sort(key=lambda item: item[0], reverse=True)
            _, gx0, gy0, gx1, gy1 = candidates[0]

    rw = max(0.40, gx1 - gx0)
    rh = max(0.40, gy1 - gy0)
    changed = gx0 > 0.004 or gy0 > 0.004 or rw < 0.995 or rh < 0.995
    if not changed:
        return base_crop
    return {
        "x": round(gx0, 4),
        "y": round(gy0, 4),
        "w": round(min(1.0 - gx0, rw), 4),
        "h": round(min(1.0 - gy0, rh), 4),
        "trimmed": True,
        "cam_excluded": True,
    }


def get_canvas_dimensions(aspect: str) -> tuple[int, int]:
    fmt = EXPORT_FORMATS.get(aspect, EXPORT_FORMATS["9:16"])
    return int(fmt["width"]), int(fmt["height"])


def compute_layout_geometry(
    layout_id: str,
    aspect: str = "9:16",
    src_w: int = 1920,
    src_h: int = 1080,
    split_ratio: float | None = None,
    cam1_crop: dict[str, float] | None = None,
    cam2_crop: dict[str, float] | None = None,
    custom_regions: list[dict[str, Any]] | None = None,
    face_info: dict[str, Any] | None = None,
    game_crop: dict[str, float] | None = None,
    game_zoom: float = 1.0,
) -> dict[str, Any]:
    """Compute exact, aspect-ratio-preserving pixel geometry for both WYSIWYG preview and FFmpeg render.

    Strictly separates output canvas size, gameplay source ROI, camera source ROI(s), adaptive zoom,
    and background styling. NEVER stretches gameplay or invents fake camera regions.
    """
    canvas_w, canvas_h = get_canvas_dimensions(aspect)
    # Effective source aspect ratio after optional border-trim game_crop
    gc = game_crop if (game_crop and game_crop.get("w", 1.0) > 0.2 and game_crop.get("h", 1.0) > 0.2) else None
    eff_src_w = float(src_w) * float(gc["w"]) if gc else float(src_w)
    eff_src_h = float(src_h) * float(gc["h"]) if gc else float(src_h)
    src_ar = max(0.5, eff_src_w / max(1.0, eff_src_h))

    # Verified camera source ROIs (only from explicit manual crop OR verified real MediaPipe webcam)
    fi = face_info or {}
    verified_c1 = fi.get("cam1_crop") if fi.get("is_real_webcam") else None
    verified_c2 = fi.get("cam2_crop") if (fi.get("is_real_webcam") and int(fi.get("webcam_count") or 0) >= 2) else None
    c1 = cam1_crop or verified_c1
    c2 = cam2_crop or verified_c2

    # Exact aspect-preserved fit height for 16:9 inside target width (e.g. 1080 / (16/9) = 607.5 -> 608px)
    # Adaptive zoom (1.0 .. 1.45) expands the gameplay viewport height while cropping symmetrically (ZERO stretch!)
    gz = max(1.0, min(1.50, float(game_zoom or 1.0)))
    fit_w = _even(min(canvas_w, canvas_h * src_ar))
    base_fit_h = _even(min(canvas_h, canvas_w / src_ar))
    if gz > 1.02 and canvas_h > canvas_w:
        # Adaptive zoom: taller viewport (e.g. 1080 x 804 at 1.32x) with aspect-preserved cover crop
        fit_w = canvas_w
        fit_h = _even(min(int(canvas_h * 0.54), base_fit_h * gz))
        game_fit_mode = "cover"
    else:
        fit_h = base_fit_h
        fit_w = _even(min(canvas_w, fit_h * src_ar))
        game_fit_mode = "contain"
    fit_x = _even((canvas_w - fit_w) // 2)
    fit_y = _even((canvas_h - fit_h) // 2)

    lid = layout_id if layout_id in LAYOUT_BY_ID else "blur_backdrop"
    boxes: dict[str, dict[str, Any]] = {}

    # Eliminate webcam duplication inside gameplay when a separate camera region is active
    gc_dedup = gc
    if lid == "dual_cam":
        gc_dedup = _exclude_cam_crops_from_game(gc, [c1, c2])
    elif lid in ("top_cam", "bottom_cam", "fixed_split", "circle_cam"):
        gc_dedup = _exclude_cam_crops_from_game(gc, [c1])

    if lid == "fit_16_9":
        boxes["game"] = {"x": fit_x, "y": fit_y, "w": fit_w, "h": fit_h, "fit": game_fit_mode, "src_crop": gc}
    elif lid == "blur_backdrop":
        boxes["bg"] = {"x": 0, "y": 0, "w": canvas_w, "h": canvas_h, "fit": "blur"}
        boxes["game"] = {"x": fit_x, "y": fit_y, "w": fit_w, "h": fit_h, "fit": game_fit_mode, "src_crop": gc}
    elif lid == "top_cam":
        sr = max(0.22, min(0.65, float(split_ratio if split_ratio is not None else 0.35)))
        th = _even(canvas_h * sr)
        bh = canvas_h - th
        boxes["cam1"] = {"x": 0, "y": 0, "w": canvas_w, "h": th, "fit": "cover", "src_crop": c1}
        boxes["game"] = {"x": 0, "y": th, "w": canvas_w, "h": bh, "fit": "cover", "src_crop": gc_dedup}
        boxes["cam1"]["fit"] = boxes["game"]["fit"] = "contain"
    elif lid == "bottom_cam":
        sr = max(0.35, min(0.78, float(split_ratio if split_ratio is not None else 0.65)))
        th = _even(canvas_h * sr)
        bh = canvas_h - th
        boxes["game"] = {"x": 0, "y": 0, "w": canvas_w, "h": th, "fit": "cover", "src_crop": gc_dedup}
        boxes["cam1"] = {"x": 0, "y": th, "w": canvas_w, "h": bh, "fit": "cover", "src_crop": c1}
    elif lid == "fixed_split":
        sr = max(0.25, min(0.75, float(split_ratio if split_ratio is not None else 0.50)))
        th = _even(canvas_h * sr)
        bh = canvas_h - th
        boxes["cam1"] = {"x": 0, "y": 0, "w": canvas_w, "h": th, "fit": "cover", "src_crop": c1}
        boxes["game"] = {"x": 0, "y": th, "w": canvas_w, "h": bh, "fit": "cover", "src_crop": gc_dedup}
    elif lid == "dual_cam":
        sr = max(0.22, min(0.55, float(split_ratio if split_ratio is not None else 0.34)))
        th = _even(canvas_h * sr)
        bh = canvas_h - th
        hw = _even(canvas_w // 2)
        boxes["cam1"] = {"x": 0, "y": 0, "w": hw, "h": th, "fit": "cover", "src_crop": c1}
        boxes["cam2"] = {"x": hw, "y": 0, "w": canvas_w - hw, "h": th, "fit": "cover", "src_crop": c2}
        boxes["game"] = {"x": 0, "y": th, "w": canvas_w, "h": bh, "fit": "cover", "src_crop": gc_dedup}
    elif lid == "circle_cam":
        diam = _even(min(canvas_w, canvas_h) * 0.28)
        cx_px = _even(canvas_w - diam - int(canvas_w * 0.055))
        cy_px = _even(int(canvas_h * 0.13))
        boxes["game"] = {"x": 0, "y": 0, "w": canvas_w, "h": canvas_h, "fit": "cover", "src_crop": gc_dedup}
        boxes["cam1"] = {"x": cx_px, "y": cy_px, "w": diam, "h": diam, "shape": "circle", "fit": "cover", "src_crop": c1}
    elif lid == "freeform" and custom_regions:
        for reg in custom_regions:
            rid = str(reg.get("id") or "game")
            rw = _even(max(64, float(reg.get("w", 0.9)) * canvas_w))
            rh = _even(max(64, float(reg.get("h", 0.35)) * canvas_h))
            rx = _even(max(0, min(canvas_w - rw, float(reg.get("x", 0.05)) * canvas_w)))
            ry = _even(max(0, min(canvas_h - rh, float(reg.get("y", 0.3)) * canvas_h)))
            boxes[rid] = {
                "x": rx,
                "y": ry,
                "w": rw,
                "h": rh,
                "fit": str(reg.get("fit", "contain")),
                "shape": str(reg.get("shape", "rect")),
                "src_crop": reg.get("src_crop") or (c1 if rid == "cam1" else (c2 if rid == "cam2" else gc)),
            }
    else:
        if lid == "freeform":
            gw = _even(canvas_w * 0.94)
            gh = _even(min(canvas_h * 0.6, gw / src_ar))
            boxes["game"] = {"x": _even((canvas_w - gw) // 2), "y": _even((canvas_h - gh) // 2), "w": gw, "h": gh, "fit": "contain", "src_crop": gc}
        else:
            boxes["game"] = {"x": 0, "y": 0, "w": canvas_w, "h": canvas_h, "fit": "cover", "src_crop": gc}

    return {
        "layout_id": lid,
        "aspect": aspect,
        "canvas_w": canvas_w,
        "canvas_h": canvas_h,
        "src_w": src_w,
        "src_h": src_h,
        "game_zoom": round(gz, 2),
        "has_verified_cam1": c1 is not None,
        "has_verified_cam2": c2 is not None,
        "cam_deduplicated": bool(gc_dedup and gc_dedup.get("cam_excluded")),
        "boxes": boxes,
    }


def _create_circle_mask_png(diameter: int, out_path: Path, ring_width: int = 6) -> tuple[Path, Path]:
    """Generate crisp supersampled circular alpha mask and platinum ring border PNG."""
    ss = 2
    d_ss = diameter * ss
    mask = Image.new("L", (d_ss, d_ss), 0)
    mdraw = ImageDraw.Draw(mask)
    mdraw.ellipse([2, 2, d_ss - 3, d_ss - 3], fill=255)
    mask = mask.resize((diameter, diameter), Image.Resampling.LANCZOS)
    mask_path = out_path / f"circle_mask_{diameter}.png"
    mask.save(mask_path, "PNG")

    ring = Image.new("RGBA", (d_ss, d_ss), (0, 0, 0, 0))
    rdraw = ImageDraw.Draw(ring)
    rw = max(2, ring_width * ss)
    rdraw.ellipse([rw // 2, rw // 2, d_ss - rw // 2 - 1, d_ss - rw // 2 - 1], outline=(232, 238, 248, 245), width=rw)
    ring = ring.resize((diameter, diameter), Image.Resampling.LANCZOS)
    ring_path = out_path / f"circle_ring_{diameter}.png"
    ring.save(ring_path, "PNG")
    return mask_path, ring_path


def _src_crop_expr(crop: dict[str, float]) -> str:
    cx = max(0.0, min(0.90, float(crop.get("x", 0.0))))
    cy = max(0.0, min(0.90, float(crop.get("y", 0.0))))
    cw = max(0.10, min(1.0 - cx, float(crop.get("w", 0.32))))
    ch = max(0.10, min(1.0 - cy, float(crop.get("h", 0.32))))
    return f"crop=iw*{cw:.4f}:ih*{ch:.4f}:iw*{cx:.4f}:ih*{cy:.4f}"


def build_layout_filtergraph(
    geometry: dict[str, Any],
    work_dir: Path,
    in_label: str = "0:v",
    out_label: str = "vlayout",
    extra_input_start_idx: int = 1,
    focus_cx_norm: float = 0.5,
    pan_start_cx: float | None = None,
    pan_end_cx: float | None = None,
    clip_dur: float = 10.0,
) -> tuple[list[str], str, int]:
    """Build an exact, aspect-ratio-preserving FFmpeg filtergraph for any of the 9 layouts.

    Supports Adaptive Smart Framing: optional clean border crop, moderate adaptive zoom,
    and smooth cosine-eased dynamic horizontal panning.
    """
    lid = geometry["layout_id"]
    cw = int(geometry["canvas_w"])
    ch = int(geometry["canvas_h"])
    boxes = geometry["boxes"]
    extra_inputs: list[str] = []
    next_idx = extra_input_start_idx

    def _game_pre_crop(box: dict[str, Any]) -> str:
        sc = box.get("src_crop")
        if sc and sc.get("trimmed", True) and (float(sc.get("w", 1.0)) < 0.995 or float(sc.get("h", 1.0)) < 0.995):
            return _src_crop_expr(sc) + ","
        return ""

    def _focus_x_expr(target_w: int) -> str:
        # Smooth cosine-eased pan when dynamic_pan is requested, else steady centered/focused crop
        if (
            pan_start_cx is not None
            and pan_end_cx is not None
            and abs(pan_end_cx - pan_start_cx) >= 0.08
            and clip_dur >= 2.0
        ):
            s_cx = max(0.32, min(0.68, float(pan_start_cx)))
            e_cx = max(0.32, min(0.68, float(pan_end_cx)))
            d_eff = max(2.0, float(clip_dur))
            cx_e = f"({s_cx:.4f}+({e_cx - s_cx:.4f})*(0.5-0.5*cos(PI*min(1\\,t/{d_eff:.2f}))))"
            return f"clip(iw*{cx_e}-{target_w}/2\\,0\\,iw-{target_w})"
        fcx = max(0.28, min(0.72, float(focus_cx_norm)))
        return f"clip(iw*{fcx:.4f}-{target_w}/2\\,0\\,iw-{target_w})"

    if lid == "fit_16_9":
        gb = boxes["game"]
        gpre = _game_pre_crop(gb)
        if gb.get("fit") == "cover":
            fg = (
                f"[{in_label}]{gpre}scale={gb['w']}:{gb['h']}:force_original_aspect_ratio=increase,"
                f"crop={gb['w']}:{gb['h']}:{_focus_x_expr(gb['w'])}:(ih-{gb['h']})/2,"
                f"pad={cw}:{ch}:{gb['x']}:{gb['y']}:color=#080A0F[{out_label}]"
            )
        else:
            fg = (
                f"[{in_label}]{gpre}scale={gb['w']}:{gb['h']}:force_original_aspect_ratio=decrease,"
                f"pad={cw}:{ch}:(ow-iw)/2:(oh-ih)/2:color=#080A0F[{out_label}]"
            )
        return extra_inputs, fg, next_idx

    if lid == "blur_backdrop":
        gb = boxes["game"]
        gpre = _game_pre_crop(gb)
        if gb.get("fit") == "cover":
            game_chain = (
                f"[lfg]{gpre}scale={gb['w']}:{gb['h']}:force_original_aspect_ratio=increase,"
                f"crop={gb['w']}:{gb['h']}:{_focus_x_expr(gb['w'])}:(ih-{gb['h']})/2[lfg2]"
            )
        else:
            game_chain = (
                f"[lfg]{gpre}scale={gb['w']}:{gb['h']}:force_original_aspect_ratio=decrease,"
                f"pad={gb['w']}:{gb['h']}:(ow-iw)/2:(oh-ih)/2:color=#080A0F[lfg2]"
            )
        fg = (
            f"[{in_label}]split=2[lbg][lfg];"
            f"[lbg]{gpre}scale={cw}:{ch}:force_original_aspect_ratio=increase,crop={cw}:{ch},"
            f"boxblur=28:8,eq=brightness=-0.18:saturation=0.85[lbg2];"
            f"{game_chain};"
            f"[lbg2][lfg2]overlay={gb['x']}:{gb['y']}[{out_label}]"
        )
        return extra_inputs, fg, next_idx

    if lid in ("top_cam", "bottom_cam", "fixed_split"):
        cb = boxes["cam1"]
        gb = boxes["game"]
        gpre = _game_pre_crop(gb)
        c_crop = _src_crop_expr(cb.get("src_crop") or {"x": 0.0, "y": 0.0, "w": 0.34, "h": 0.34})
        cam_chain = (
            f"[lcam]{c_crop},"
            f"scale={cb['w']}:{cb['h']}:force_original_aspect_ratio=increase,crop={cb['w']}:{cb['h']}[lcam_s]"
        )
        game_chain = (
            f"[lgame]{gpre}scale={gb['w']}:{gb['h']}:force_original_aspect_ratio=increase,"
            f"crop={gb['w']}:{gb['h']}:{_focus_x_expr(gb['w'])}:(ih-{gb['h']})/2[lgame_s]"
        )
        if lid == "top_cam":
            # Never crop a face to fill a wide box. Give HUD the full surviving game ROI.
            cam_chain = (f"[lcam]{c_crop},scale={cw}:{cb['h']}:force_original_aspect_ratio=decrease,"
                         f"pad={cw}:{cb['h']}:(ow-iw)/2:(oh-ih)/2:color=#080A0F,setsar=1[lcam_s]")
            game_chain = (
                f"[lgame]{gpre}split=2[plate][detail];"
                f"[plate]scale={cw}:{gb['h']}:force_original_aspect_ratio=increase,crop={cw}:{gb['h']},"
                "boxblur=12:2,eq=brightness=-0.16[bed];"
                f"[detail]scale={cw}:{gb['h']}:force_original_aspect_ratio=decrease[sharp];"
                "[bed][sharp]overlay=(W-w)/2:(H-h)/2,setsar=1[lgame_s]")
        stack = "[lcam_s][lgame_s]vstack=inputs=2" if lid in ("top_cam", "fixed_split") else "[lgame_s][lcam_s]vstack=inputs=2"
        divider_y = cb["h"] if lid in ("top_cam", "fixed_split") else gb["h"]
        fg = (
            f"[{in_label}]split=2[lcam][lgame];{cam_chain};{game_chain};"
            f"{stack},drawbox=x=0:y={max(0, divider_y - 2)}:w={cw}:h=4:color=#1F2430@0.95:t=fill[{out_label}]"
        )
        return extra_inputs, fg, next_idx

    if lid == "dual_cam":
        c1b = boxes["cam1"]
        c2b = boxes["cam2"]
        gb = boxes["game"]
        gpre = _game_pre_crop(gb)
        c1_crop = _src_crop_expr(c1b.get("src_crop") or {"x": 0.0, "y": 0.0, "w": 0.34, "h": 0.34})
        c2_crop = _src_crop_expr(c2b.get("src_crop") or {"x": 0.66, "y": 0.0, "w": 0.34, "h": 0.34})
        fg = (
            f"[{in_label}]split=3[lc1][lc2][lgame];"
            f"[lc1]{c1_crop},scale={c1b['w']}:{c1b['h']}:force_original_aspect_ratio=increase,crop={c1b['w']}:{c1b['h']}[lc1s];"
            f"[lc2]{c2_crop},scale={c2b['w']}:{c2b['h']}:force_original_aspect_ratio=increase,crop={c2b['w']}:{c2b['h']}[lc2s];"
            f"[lc1s][lc2s]hstack=inputs=2[ltop];"
            f"[lgame]{gpre}scale={gb['w']}:{gb['h']}:force_original_aspect_ratio=increase,crop={gb['w']}:{gb['h']}:{_focus_x_expr(gb['w'])}:(ih-{gb['h']})/2[lbot];"
            f"[ltop][lbot]vstack=inputs=2,"
            f"drawbox=x={c1b['w'] - 1}:y=0:w=2:h={c1b['h']}:color=#1F2430@0.95:t=fill,"
            f"drawbox=x=0:y={c1b['h'] - 2}:w={cw}:h=4:color=#1F2430@0.95:t=fill[{out_label}]"
        )
        return extra_inputs, fg, next_idx

    if lid == "circle_cam":
        cb = boxes["cam1"]
        gb = boxes["game"]
        gpre = _game_pre_crop(gb)
        diam = cb["w"]
        mask_p, ring_p = _create_circle_mask_png(diam, work_dir)
        mask_idx = next_idx
        ring_idx = next_idx + 1
        next_idx += 2
        extra_inputs.extend(["-loop", "1", "-i", str(mask_p), "-loop", "1", "-i", str(ring_p)])
        c_crop = _src_crop_expr(cb.get("src_crop") or {"x": 0.0, "y": 0.0, "w": 0.34, "h": 0.34})
        fg = (
            f"[{in_label}]split=2[lgame][lcam];"
            f"[lgame]{gpre}scale={cw}:{ch}:force_original_aspect_ratio=increase,"
            f"crop={cw}:{ch}:{_focus_x_expr(cw)}:(ih-{ch})/2[lgs];"
            f"[lcam]{c_crop},scale={diam}:{diam}:force_original_aspect_ratio=increase,crop={diam}:{diam},format=rgba[lcs];"
            f"[{mask_idx}:v]format=gray[lmask];"
            f"[lcs][lmask]alphamerge[lcircle];"
            f"[lgs][lcircle]overlay={cb['x']}:{cb['y']}:shortest=1[lwithc];"
            f"[lwithc][{ring_idx}:v]overlay={cb['x']}:{cb['y']}:shortest=1[{out_label}]"
        )
        return extra_inputs, fg, next_idx

    if lid == "freeform":
        parts = [
            f"[{in_label}]split={1 + len(boxes)}[lfbg]" + "".join(f"[lfr{i}]" for i in range(len(boxes))),
            f"[lfbg]scale={cw}:{ch}:force_original_aspect_ratio=increase,crop={cw}:{ch},boxblur=28:8,eq=brightness=-0.22[lcur0]",
        ]
        cur = "lcur0"
        for i, (rid, rb) in enumerate(boxes.items()):
            nxt = f"lcur{i + 1}" if i < len(boxes) - 1 else out_label
            src_c = f"{_src_crop_expr(rb['src_crop'])}," if rb.get("src_crop") else ""
            if rb.get("fit") == "contain":
                parts.append(
                    f"[lfr{i}]{src_c}scale={rb['w']}:{rb['h']}:force_original_aspect_ratio=decrease,"
                    f"pad={rb['w']}:{rb['h']}:(ow-iw)/2:(oh-ih)/2:color=#080A0F[lfs{i}]"
                )
            else:
                parts.append(
                    f"[lfr{i}]{src_c}scale={rb['w']}:{rb['h']}:force_original_aspect_ratio=increase,crop={rb['w']}:{rb['h']}[lfs{i}]"
                )
            parts.append(f"[{cur}][lfs{i}]overlay={rb['x']}:{rb['y']}[{nxt}]")
            cur = nxt
        return extra_inputs, ";".join(parts), next_idx

    # Default: fullscreen (aspect-preserved cover fill, centered on adaptive focus/pan, ZERO stretching)
    gb = boxes.get("game") or {}
    gpre = _game_pre_crop(gb)
    fg = (
        f"[{in_label}]{gpre}scale={cw}:{ch}:force_original_aspect_ratio=increase,"
        f"crop={cw}:{ch}:{_focus_x_expr(cw)}:(ih-{ch})/2[{out_label}]"
    )
    return extra_inputs, fg, next_idx


def build_dynamic_composition_filtergraph(
    segments: list[dict[str, Any]],
    *,
    aspect: str,
    src_w: int,
    src_h: int,
    work_dir: Path,
    clean_roi: dict[str, Any] | None = None,
    in_label: str = "0:v",
    out_label: str = "vlayout",
    extra_input_start_idx: int = 1,
) -> tuple[list[str], str, int]:
    """Build a multi-segment intra-clip composition filtergraph (e.g. wide blur_backdrop during
    dialogue -> fullscreen / adaptive_zoom during dynamic combat) using exact timestamp-preserving concat.
    """
    n = len(segments)
    if n < 2:
        raise ValueError("Dynamic composition requires at least 2 segments")

    split_outs = "".join(f"[dc_src_{i}]" for i in range(n))
    parts: list[str] = [f"[{in_label}]split={n}{split_outs}"]
    extra_inputs: list[str] = []
    next_idx = extra_input_start_idx
    seg_out_labels: list[str] = []

    for i, seg in enumerate(segments):
        s0 = max(0.0, float(seg["start"]))
        s1 = max(s0 + 0.1, float(seg["end"]))
        lid = str(seg.get("layout") or "blur_backdrop")
        gz = float(seg.get("game_zoom") or 1.0)
        fcx = float(seg.get("focus_cx_norm") or 0.5)

        trim_lbl = f"dc_tr_{i}"
        seg_out = f"dc_out_{i}"
        if i == n - 1:
            parts.append(f"[dc_src_{i}]trim=start={s0:.3f},setpts=PTS-STARTPTS[{trim_lbl}]")
        else:
            parts.append(f"[dc_src_{i}]trim=start={s0:.3f}:end={s1:.3f},setpts=PTS-STARTPTS[{trim_lbl}]")

        seg_geom = compute_layout_geometry(
            lid,
            aspect=aspect,
            src_w=src_w,
            src_h=src_h,
            game_crop=clean_roi,
            game_zoom=gz,
        )
        ex_in, seg_fg, next_idx = build_layout_filtergraph(
            seg_geom,
            work_dir=work_dir,
            in_label=trim_lbl,
            out_label=seg_out,
            extra_input_start_idx=next_idx,
            focus_cx_norm=fcx,
            clip_dur=s1 - s0,
        )
        # Ensure unique internal labels across segments (lbg/lfg/lfg2/lbg2)
        seg_fg = (
            seg_fg.replace("[lbg]", f"[lbg_{i}]")
            .replace("[lfg]", f"[lfg_{i}]")
            .replace("[lbg2]", f"[lbg2_{i}]")
            .replace("[lfg2]", f"[lfg2_{i}]")
        )
        extra_inputs.extend(ex_in)
        parts.append(seg_fg)
        seg_out_labels.append(f"[{seg_out}]")

    parts.append(f"{''.join(seg_out_labels)}concat=n={n}:v=1:a=0[{out_label}]")
    return extra_inputs, ";".join(parts), next_idx


# --- Saved user custom layouts CRUD ---
def load_custom_layouts() -> list[dict[str, Any]]:
    ensure_dirs()
    with _LOCK:
        if CUSTOM_LAYOUTS_PATH.exists():
            try:
                data = json.loads(CUSTOM_LAYOUTS_PATH.read_text(encoding="utf-8"))
                if isinstance(data, list):
                    return data
            except Exception:
                pass
        return []


def save_custom_layout(layout_data: dict[str, Any]) -> dict[str, Any]:
    ensure_dirs()
    layouts = load_custom_layouts()
    lid = str(layout_data.get("id") or f"custom_layout_{uuid.uuid4().hex[:8]}")
    entry = {
        "id": lid,
        "name": str(layout_data.get("name") or "Мой макет").strip()[:60],
        "base_layout": str(layout_data.get("base_layout") or "freeform"),
        "aspect": str(layout_data.get("aspect") or "9:16"),
        "split_ratio": float(layout_data.get("split_ratio", 0.35)),
        "cam1_crop": layout_data.get("cam1_crop"),
        "cam2_crop": layout_data.get("cam2_crop"),
        "regions": layout_data.get("regions") or [],
        "updated_at": time.time(),
    }
    with _LOCK:
        replaced = False
        for i, item in enumerate(layouts):
            if item.get("id") == lid:
                layouts[i] = entry
                replaced = True
                break
        if not replaced:
            layouts.append(entry)
        CUSTOM_LAYOUTS_PATH.write_text(json.dumps(layouts, indent=2, ensure_ascii=False), encoding="utf-8")
    return entry


def delete_custom_layout(layout_id: str) -> bool:
    ensure_dirs()
    with _LOCK:
        layouts = []
        if CUSTOM_LAYOUTS_PATH.exists():
            try:
                layouts = json.loads(CUSTOM_LAYOUTS_PATH.read_text(encoding="utf-8"))
            except Exception:
                layouts = []
        before = len(layouts)
        layouts = [x for x in layouts if x.get("id") != layout_id]
        CUSTOM_LAYOUTS_PATH.write_text(json.dumps(layouts, indent=2, ensure_ascii=False), encoding="utf-8")
        return len(layouts) < before
