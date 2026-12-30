"""Genereer CSS custom properties uit K5 tokens JSON.

Leest een JSON-bestand dat het schema in static/tokens/k5.schema.json
volgt en print een :root {} block met --category-key: value; regels.
Bedoeld voor toekomstige consumers buiten Django (email-templates die
geen runtime hebben, mobile-app build-steps, marketing-site CI).

Gebruik:
    python scripts/generate_tokens.py [pad/naar/tokens.json]

Default-input: static/tokens/k5.example.json.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_INPUT = PROJECT_ROOT / "static" / "tokens" / "k5.example.json"


def tokens_to_css(tokens_data: dict[str, Any]) -> str:
    """Bouw een :root {} block met CSS custom properties uit het tokens-object.

    Output-pattern: `--<category>-<key>: <value>;`. Categorieën worden in de
    JSON-volgorde uitgevoerd; binnen elke categorie geldt de JSON-volgorde
    van keys. Geen sortering omdat een tenant de volgorde inhoudelijk kan
    bedoelen (color eerst voor visuele review).
    """
    lines = [":root {"]
    tokens = tokens_data.get("tokens", {})
    for category, values in tokens.items():
        if not isinstance(values, dict):
            continue
        lines.append(f"    /* {category} */")
        for key, value in values.items():
            lines.append(f"    --{category}-{key}: {value};")
        lines.append("")
    if lines[-1] == "":
        lines.pop()
    lines.append("}")
    return "\n".join(lines)


def main() -> int:
    """Lees JSON-input, print CSS naar stdout. Return exit-code."""
    if len(sys.argv) > 1:
        config_path = Path(sys.argv[1]).resolve()
    else:
        config_path = DEFAULT_INPUT
    if not config_path.exists():
        print(f"Tokens-bestand niet gevonden: {config_path}", file=sys.stderr)
        return 1
    try:
        data = json.loads(config_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        print(f"Ongeldige JSON in {config_path}: {exc}", file=sys.stderr)
        return 1
    print(tokens_to_css(data))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
