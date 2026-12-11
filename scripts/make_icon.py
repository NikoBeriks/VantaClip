"""Generate VANTA Clips Obsidian & Platinum multi-resolution Windows .ico icon."""

from pathlib import Path
from PIL import Image, ImageDraw


def build_icon(out_ico: Path, out_png: Path) -> None:
    size = 256
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    # Rounded obsidian squircle
    draw.rounded_rectangle([10, 10, size - 10, size - 10], radius=56, fill=(10, 12, 18, 255), outline=(210, 218, 232, 200), width=5)
    # Inner graphite facet
    draw.rounded_rectangle([24, 24, size - 24, size - 24], radius=44, fill=(18, 22, 32, 255), outline=(140, 152, 174, 80), width=2)

    # Geometric Platinum "V" mark
    left_arm = [(58, 66), (98, 66), (132, 166), (112, 198)]
    right_arm = [(198, 66), (158, 66), (124, 166), (144, 198)]
    draw.polygon(left_arm, fill=(238, 242, 249, 255))
    draw.polygon(right_arm, fill=(185, 196, 214, 255))
    # Subtle platinum diamond highlight at apex
    draw.polygon([(128, 174), (144, 198), (128, 212), (112, 198)], fill=(255, 255, 255, 255))

    out_png.parent.mkdir(parents=True, exist_ok=True)
    img.save(out_png, "PNG")
    img.save(out_ico, format="ICO", sizes=[(16, 16), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    print(f"Generated {out_ico} and {out_png}")


if __name__ == "__main__":
    root = Path(__file__).resolve().parent.parent
    build_icon(root / "scripts" / "vanta_icon.ico", root / "scripts" / "vanta_icon.png")
