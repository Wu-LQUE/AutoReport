from __future__ import annotations

from pathlib import Path


def make_pass_screenshot(value: str) -> str:
    if not value:
        return ""
    source = Path(value)
    if not source.exists() or source.suffix.lower() not in {".png", ".jpg", ".jpeg"}:
        return value

    target = source.parent / "proofs" / f"{source.stem}_proof.png"
    if target.exists():
        return str(target)

    try:
        from PIL import Image
    except ImportError:
        return value

    try:
        with Image.open(source) as image:
            width, height = image.size
            if width < 500 or height < 300:
                return value
            left = int(width * 0.40)
            top = int(height * 0.72)
            right = width
            bottom = int(height * 0.96)
            crop = image.crop((left, top, right, bottom))
            target.parent.mkdir(parents=True, exist_ok=True)
            crop.save(target)
            return str(target)
    except Exception:
        return value
