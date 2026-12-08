#!/usr/bin/env python3
"""Extrait automatiquement la date du week-end depuis les affiches du planning."""

from __future__ import annotations

import json
import re
from pathlib import Path
from PIL import Image, ImageFilter
import pytesseract

PLANNING_DIR = Path("images/planning-weekend")
OUTPUT_JSON = Path("planning_date.json")
INDEX_HTML = Path("index.html")
VALID_EXTS = {".jpg", ".jpeg", ".png", ".webp"}


def preprocess_crop(img: Image.Image, rx: float, ry: float, rw: float, rh: float) -> Image.Image:
    """Recadre la zone cible, passe en noir/blanc et dilate les traits sombres."""
    w, h = img.size
    crop = img.crop((
        int(w * rx),
        int(h * ry),
        int(w * (rx + rw)),
        int(h * (ry + rh)),
    )).convert("L")
    crop = crop.resize((crop.width * 2, crop.height * 2), Image.Resampling.BICUBIC)
    crop = crop.point(lambda p: 0 if p < 150 else 255, mode="L")
    return crop.filter(ImageFilter.MinFilter(3))


def extract_dates(text: str) -> list[str]:
    """Extrait les dates au format JJ/MM depuis un texte OCR."""
    found: list[str] = []

    def push_valid(d: str, m: str) -> None:
        day, month = int(d), int(m)
        if 1 <= day <= 31 and 1 <= month <= 12:
            found.append(f"{day:02d}/{month:02d}")

    for d1, d2, m in re.findall(r"(\d{1,2})\s*[-–]\s*(\d{1,2})\s*/\s*(\d{1,2})", text):
        push_valid(d1, m)
        push_valid(d2, m)

    for d, m in re.findall(r"(\d{1,2})\s*/\s*(\d{1,2})", text):
        push_valid(d, m)

    return found


def format_period(dates: list[str]) -> str | None:
    """Formate une liste de dates JJ/MM en libelle 'Week-end du ...'."""
    unique = list(dict.fromkeys(dates))
    if not unique:
        return None

    has_dec = any(d.endswith("/12") for d in unique)
    has_jan = any(d.endswith("/01") for d in unique)

    def sort_key(d: str) -> tuple[int, int]:
        dd, mm = map(int, d.split("/"))
        adj_month = 13 if (has_dec and has_jan and mm == 1) else mm
        return (adj_month, dd)

    unique.sort(key=sort_key)
    if len(unique) == 1:
        return f"Week-end du {unique[0]}"

    first, last = unique[0], unique[-1]
    d1, m1 = first.split("/")
    d2, m2 = last.split("/")
    if m1 == m2:
        return f"Week-end du {d1}–{d2}/{m1}"
    return f"Week-end du {first}–{last}"


def scan_image_dates(path: Path) -> list[str]:
    """Lit les dates d'une affiche planning via OCR sur l'entete puis les matchs."""
    cfg = "--psm 6 -c tessedit_char_whitelist=0123456789/-"
    with Image.open(path) as img:
        header = preprocess_crop(img, 0.20, 0.16, 0.60, 0.18)
        dates = extract_dates(pytesseract.image_to_string(header, lang="eng", config=cfg))
        if not dates:
            matches_col = preprocess_crop(img, 0.68, 0.30, 0.30, 0.62)
            dates = extract_dates(pytesseract.image_to_string(matches_col, lang="eng", config=cfg))
    return list(dict.fromkeys(dates))


def main() -> None:
    if not PLANNING_DIR.exists():
        return

    files = sorted(
        p for p in PLANNING_DIR.iterdir()
        if p.is_file() and p.suffix.lower() in VALID_EXTS
    )
    if not files:
        return

    entries = []
    all_dates: list[str] = []
    for f in files:
        dates = scan_image_dates(f)
        all_dates.extend(dates)
        entries.append({
            "src": f.as_posix(),
            "bytes": f.stat().st_size,
            "dates": dates,
        })

    periode = format_period(all_dates)
    if not periode and OUTPUT_JSON.exists():
        periode = json.loads(OUTPUT_JSON.read_text(encoding="utf-8")).get("periode")

    if not periode:
        return

    payload = {"periode": periode, "images": entries}
    OUTPUT_JSON.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    if INDEX_HTML.exists():
        html = INDEX_HTML.read_text(encoding="utf-8")
        updated = re.sub(
            r'(<span class="section-kicker" id="planning-kicker">)([^<]*)(</span>)',
            rf"\g<1>{periode}\3",
            html,
            count=1,
        )
        updated = re.sub(
            r'(planning:\s*\{\s*periode:\s*")([^"]*)(")',
            rf"\g<1>{periode}\3",
            updated,
            count=1,
        )
        if updated != html:
            INDEX_HTML.write_text(updated, encoding="utf-8")


if __name__ == "__main__":
    main()
