"""Zoekindex over alle instellingen (PLAN_BACKOFFICE_OPRUIMEN COMMIT_18).

Haalt per tab de kaarttitels uit de templates (``templates/settings/_tab_<slug>.html`` en de
kaarten die die tab includeert), zodat er geen lijst met de hand bijgehouden hoeft te worden:
een nieuwe kaart is meteen vindbaar. De tabs en hun zichtbaarheid komen uit
``SettingsTabView.sidebar_for`` (een tab van een uitgeschakelde module staat er niet in).
"""

from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path
from typing import Any
from urllib.parse import quote

from django.conf import settings
from django.urls import reverse
from django.utils.translation import gettext

from core.views_settings_base import SettingsTabView

_KOP = re.compile(r'class="card-title"[^>]*>\s*\{%\s*translate\s+"([^"]+)"')
_INCLUDE = re.compile(r'\{%\s*include\s+"(settings/[^"]+\.html)"')


def _template_map() -> Path:
    return Path(settings.BASE_DIR) / "templates"


@lru_cache(maxsize=64)
def kaarten_van_tab(slug: str) -> tuple[str, ...]:
    """De (Nederlandse) kaarttitels op een tab, in volgorde, zonder dubbele."""
    gezien: list[str] = []
    bezocht: set[str] = set()

    def lees(naam: str, diepte: int) -> None:
        if naam in bezocht or diepte > 3:
            return
        bezocht.add(naam)
        pad = _template_map() / naam
        if not pad.exists():
            return
        tekst = pad.read_text(encoding="utf-8")
        for titel in _KOP.findall(tekst):
            if titel not in gezien:
                gezien.append(titel)
        for sub in _INCLUDE.findall(tekst):
            lees(sub, diepte + 1)

    lees(f"settings/_tab_{slug}.html", 0)
    return tuple(gezien)


#: Kaarten die alleen MadeFlow zelf ziet (zie core/views_settings_bedrijf.py).
ALLEEN_PLATFORM = frozenset({"Platform instellingen"})


def index_voor(tenant: Any, *, superuser: bool = False) -> list[dict[str, str]]:
    """Alles wat je op het overzicht kunt zoeken: per tab de tab zelf en zijn kaarten."""
    rijen: list[dict[str, str]] = []
    for groep in SettingsTabView.sidebar_for(tenant):
        for tab in groep["tabs"]:
            href = reverse("core:settings_tab", kwargs={"tab": tab["slug"]})
            rijen.append({"titel": tab["name"], "pad": groep["label"], "href": href})
            for kop in kaarten_van_tab(tab["slug"]):
                if kop in ALLEEN_PLATFORM and not superuser:
                    continue
                titel = gettext(kop)
                rijen.append(
                    {
                        "titel": titel,
                        "pad": f"{groep['label']} › {tab['name']}",
                        # Tekstanker: de browser scrollt naar de kaart met deze titel.
                        "href": f"{href}#:~:text={quote(titel)}",
                    }
                )
    return rijen
