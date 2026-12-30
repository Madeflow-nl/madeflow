"""Houd i18n/dekking_rijen.json gelijk met de dekkingskaart DEKKING.md (pre-commit).

release_languages leest de rij-ID's uit de JSON, want docs/ zit niet in de Docker-image.
Daarom draait deze controle zonder Django en zonder image, bij elke commit: een rij die
alleen in de kaart staat, zou anders bij de vrijgave nooit als gat meetellen.
"""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

DEKKING = "docs/commitplan/meertaligheid_nl_en_de_fr/DEKKING.md"
RIJEN = "i18n/dekking_rijen.json"
_ROW = re.compile(r"^\|\s*([KMCDG]\d{2})\s*\|", re.MULTILINE)


def rows_from_markdown(text: str) -> list[str]:
    """Alle rij-ID's uit de tekst van DEKKING.md, in volgorde."""
    return _ROW.findall(text)


def check(root: Path) -> list[str]:
    """Lege lijst als de JSON precies de rijen van de kaart noemt; anders de verschillen."""
    expected = rows_from_markdown((root / DEKKING).read_text(encoding="utf-8"))
    data = json.loads((root / RIJEN).read_text(encoding="utf-8"))
    actual = data.get("rijen") if isinstance(data, dict) else None
    if actual == expected:
        return []
    actual = actual if isinstance(actual, list) else []
    missing = [row for row in expected if row not in actual]
    extra = [row for row in actual if row not in expected]
    return [
        f"ontbreekt in {RIJEN}: {', '.join(missing) or '-'}",
        f"te veel: {', '.join(extra) or '-'}",
    ]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    args = parser.parse_args()
    try:
        errors = check(args.root)
    except (OSError, ValueError) as error:
        print(f"FAIL: dekking niet leesbaar: {error}")
        return 1
    if errors:
        print("FAIL: dekking_rijen.json wijkt af van DEKKING.md (volgorde telt ook)")
        print("\n".join(errors))
        return 1
    print("PASS: dekking_rijen.json gelijk aan DEKKING.md")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
