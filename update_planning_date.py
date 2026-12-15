#!/usr/bin/env python3
"""Met à jour la liste des affiches du planning week-end et nettoie les anciennes."""

from __future__ import annotations

import argparse
import json
import re
import subprocess
from pathlib import Path

PLANNING_DIR = Path("images/planning-weekend")
OUTPUT_JSON = Path("planning_date.json")
INDEX_HTML = Path("index.html")
LABEL_PLANNING = "Planning du week-end"
VALID_EXTS = {".jpg", ".jpeg", ".png", ".webp"}


def deposited_planning_files(before: str, after: str) -> set[Path]:
    """Retourne les fichiers images ajoutés ou modifiés dans images/planning-weekend/ lors d'un push."""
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
    """Supprime les anciennes affiches de images/planning-weekend/ qui ne viennent pas de ce dépôt."""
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


def update_index_html(files: list[Path]) -> None:
    """Met à jour la liste exacte des affiches du planning dans index.html."""
    if not INDEX_HTML.exists():
        return
    html = INDEX_HTML.read_text(encoding="utf-8")
    affiches_block = format_affiches_js(files)
    updated = re.sub(
        r'(planning:\s*\{\s*periode:\s*"[^"]*",\s*)affiches:\s*\[.*?\](?=\s*\},)',
        lambda m: f"{m.group(1)}{affiches_block}",
        html,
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
        help="Ne conserve dans images/planning-weekend/ que les images déposées entre BEFORE et AFTER.",
    )
    args = parser.parse_args()

    if args.clean_push:
        clean_old_planning_files(args.clean_push[0], args.clean_push[1])

    files = sorted(
        p for p in PLANNING_DIR.iterdir()
        if p.is_file() and p.suffix.lower() in VALID_EXTS
    ) if PLANNING_DIR.exists() else []

    entries = [{"src": f.as_posix(), "bytes": f.stat().st_size} for f in files]
    payload = {"periode": LABEL_PLANNING, "images": entries}
    OUTPUT_JSON.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    update_index_html(files)


if __name__ == "__main__":
    main()
