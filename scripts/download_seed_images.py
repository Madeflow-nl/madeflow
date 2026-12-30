"""Download curated seed images from Pexels CDN for demo product photos.

Standalone script — no Django required. Run with:
    python scripts/download_seed_images.py
"""

from __future__ import annotations

import logging
import sys
import urllib.error
import urllib.request
from pathlib import Path

logger = logging.getLogger(__name__)

# Mapping of {filename_slug: pexels_photo_id}.
# Each photo is hand-picked for an artisanal, unwrapped look.
SEED_IMAGES: dict[str, int] = {
    # ── Brood (12) ───────────────────────────────────────────────
    "desembrood": 1079020,
    "volkorenbrood": 7541727,
    "speltbrood": 4441931,
    "baguette": 14653316,
    "focaccia-rozemarijn": 12335533,
    "ciabatta": 15388879,
    "roggebrood": 349610,
    "tijgerbrood": 8207393,
    "olijvenbrood": 1630923,
    "waldkornbrood": 1586947,
    "mais-zonnebloembrood": 5419308,
    "pain-de-campagne": 4267969,
    # ── Gebak en taart (9) ───────────────────────────────────────
    "appeltaart": 5863603,
    "kwarktaart": 9820,
    "vlaai-kersen": 1126359,
    "tompouce": 2144112,
    "slagroomtaart": 3913295,
    "eclair": 3992134,
    "boerenjongenstaart": 9632879,
    "citroentaart": 6606003,
    "aardbeientaart": 6638357,
    # ── Zoet en koek (10) ────────────────────────────────────────
    "brownie": 2067396,
    "kaneelrol": 302544,
    "scone-natuur": 7686487,
    "blueberry-muffin": 1343505,
    "chocolate-chip-cookie": 6044053,
    "havermoutkoek": 28857430,
    "frangipane": 1098592,
    "bananenbrood": 6829488,
    "carrot-cake": 5741969,
    "boterkoek": 236792,
    # ── Broodjes en viennoiserie (10) ────────────────────────────
    "roomboter-croissant": 8105045,
    "pain-au-chocolat": 3892469,
    "pistolet-wit": 4828333,
    "pistolet-bruin": 5419309,
    "kaiserbroodje": 351962,
    "rozijnenbol": 1483768,
    "croissant-amandel": 2245295,
    "roombroodje": 19296861,
    "worstenbroodje": 6535195,
    "kaasbroodje": 6660052,
    # ── Seizoen en specials (8) ──────────────────────────────────
    "kerstbrood": 1303098,
    "paasbrood": 263168,
    "speculaas": 5791769,
    "gevulde-speculaas": 19594934,
    "kerststol": 10568601,
    "paasstol": 10516807,
    "sinterklaasstaaf": 1013420,
    "paaseitjes": 4226893,
    # ── Showcase / sfeer (3) ─────────────────────────────────────
    "showcase-bakkerij": 10438814,
    "showcase-brood": 20140442,
    "showcase-gebak": 30542822,
}

DEST_DIR = Path(__file__).resolve().parent.parent / "fixtures" / "seed_images"

PEXELS_CDN_TEMPLATE = (
    "https://images.pexels.com/photos/{id}/pexels-photo-{id}.jpeg"
    "?auto=compress&cs=tinysrgb&w=800"
)


def download_image(slug: str, photo_id: int, dest_dir: Path, prefix: str = "") -> bool:
    """Download a single image from Pexels CDN. Return *True* on success."""
    dest_path = dest_dir / f"{slug}.jpg"
    if dest_path.exists():
        logger.info("%s  %s.jpg (exists, skipped)", prefix, slug)
        return True

    url = PEXELS_CDN_TEMPLATE.format(id=photo_id)
    request = urllib.request.Request(  # noqa: S310
        url,
        headers={"User-Agent": "BakeryBackoffice-SeedScript/1.0"},
    )

    try:
        with urllib.request.urlopen(request, timeout=30) as response:  # noqa: S310
            data = response.read()
        dest_path.write_bytes(data)
        size_kb = len(data) / 1024
        logger.info("%s  %s.jpg (%.0f KB)", prefix, slug, size_kb)
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError) as exc:
        logger.warning("%s  %s.jpg — FAILED (%s)", prefix, slug, exc)
        return False
    return True


def main() -> None:
    """Download all seed images."""
    dest_dir = DEST_DIR
    dest_dir.mkdir(parents=True, exist_ok=True)

    total = len(SEED_IMAGES)
    success = 0
    failed: list[str] = []

    logger.info("Downloading %d seed images to %s/", total, dest_dir)

    for i, (slug, photo_id) in enumerate(SEED_IMAGES.items(), start=1):
        prefix = f"[{i}/{total}]"
        if download_image(slug, photo_id, dest_dir, prefix=prefix):
            success += 1
        else:
            failed.append(slug)

    logger.info("Done: %d/%d downloaded.", success, total)
    if failed:
        logger.warning("Failed: %s", ", ".join(failed))
        sys.exit(1)


if __name__ == "__main__":
    main()
