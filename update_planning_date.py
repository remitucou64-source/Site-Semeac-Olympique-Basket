#!/usr/bin/env python3
"""Extrait automatiquement la date du week-end depuis les affiches du planning."""

from __future__ import annotations

import argparse
import json
import re
import subprocess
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


def deposited_planning_files(before: str, after: str) -> set[Path]:
    """Retourne les fichiers images ajoutes ou modifies dans images/planning-weekend/ lors d'un push."""
    if not after:
        return set()
    zero_sha = "0" * 40
    if not before or before == zero_sha:
        cmd = [
            "git", "-c", "core.quotepath=false", "show", "--pretty=", "-z",
            "--name-only", "--diff-filter=AM", after, "--", PLANNING_DIR.as_posix(),
        ]
    else:
        cmd = [
            "git", "-c", "core.quotepath=false", "diff", "-z",
            "--name-only", "--diff-filter=AM", before, after, "--", PLANNING_DIR.as_posix(),
        ]
    res = subprocess.run(cmd, capture_output=True, check=False)
    if res.returncode != 0:
        return set()
    kept: set[Path] = set()
    for raw in res.stdout.split(b"\x00"):
        if not raw:
            continue
        p = Path(raw.decode("utf-8", errors="surrogateescape"))
        if p.is_file() and p.suffix.lower() in VALID_EXTS:
            kept.add(p.resolve())
    return kept


def clean_old_planning_files(before: str, after: str) -> None:
    """Supprime les anciennes affiches de images/planning-weekend/ qui ne viennent pas de ce depot."""
    if not PLANNING_DIR.exists():
        return
    kept = deposited_planning_files(before, after)
    if not kept:
        return
    for p in PLANNING_DIR.iterdir():
        if p.is_file() and p.resolve() not in kept:
            p.unlink()


def format_affiches_js(files: list[Path]) -> str:
    """Formate le tableau JS synchronisationWeekend.planning.affiches."""
    if not files:
        return "affiches: []"
    items = [
        f'          {{ src: {json.dumps(f.as_posix(), ensure_ascii=False)}, '
        f'alt: "Planning du weekend — Partie {idx}" }}'
        for idx, f in enumerate(files, 1)
    ]
    return "affiches: [\n" + ",\n".join(items) + "\n        ]"


def update_index_html(periode: str | None, files: list[Path]) -> None:
    """Met a jour la periode et la liste exacte des affiches dans index.html."""
    if not INDEX_HTML.exists():
        return
    html = INDEX_HTML.read_text(encoding="utf-8")
    updated = html
    if periode:
        updated = re.sub(
            r'(<span class="section-kicker" id="planning-kicker">)([^<]*)(</span>)',
            lambda m: f"{m.group(1)}{periode}{m.group(3)}",
            updated,
            count=1,
        )
        updated = re.sub(
            r'(planning:\s*\{\s*periode:\s*")([^"]*)(")',
            lambda m: f"{m.group(1)}{periode}{m.group(3)}",
            updated,
            count=1,
        )
    affiches_block = format_affiches_js(files)
    updated = re.sub(
        r'(planning:\s*\{\s*periode:\s*"[^"]*",\s*)affiches:\s*\[.*?\](?=\s*\},)',
        lambda m: f"{m.group(1)}{affiches_block}",
        updated,
        count=1,
        flags=re.DOTALL,
    )
    if updated != html:
        INDEX_HTML.write_text(updated, encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--clean-push",
        nargs=2,
        metavar=("BEFORE", "AFTER"),
        help="Ne conserve dans images/planning-weekend/ que les images deposees entre BEFORE et AFTER.",
    )
    args = parser.parse_args()

    if args.clean_push:
        clean_old_planning_files(args.clean_push[0], args.clean_push[1])

    files = sorted(
        p for p in PLANNING_DIR.iterdir()
        if p.is_file() and p.suffix.lower() in VALID_EXTS
    ) if PLANNING_DIR.exists() else []

    if not files:
        payload = {"periode": "", "images": []}
        OUTPUT_JSON.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        update_index_html(None, [])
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

    payload = {"periode": periode or "", "images": entries}
    OUTPUT_JSON.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    update_index_html(periode, files)


if __name__ == "__main__":
    main()
