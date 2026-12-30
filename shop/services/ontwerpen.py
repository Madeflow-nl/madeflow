"""Welk sjabloon een website toont: maatwerk, dan ontwerp, dan het thema.

docs/features/website-stekkerdoos.md, "Ontwerpen en maatwerk". Een ontwerp is een map
``webshop/ontwerpen/<ontwerp>/``; maatwerk voor één klant is ``maatwerk/<slug>/`` in de privé-
map ``settings.MAATWERK_DIR`` (buiten de openbare code). Ontbreekt een bestand, dan geldt het
volgende niveau; zo werkt alles ook zonder maatwerk en zonder ontwerpmap.
"""

from __future__ import annotations

import re

from django.template.loader import select_template

from core.models import Tenant

THEMA = "webshop/thema"
_VEILIG = re.compile(r"^[a-z0-9][a-z0-9-]*$")


def kandidaten(tenant: Tenant, ontwerp: str, naam: str) -> list[str]:
    """De zoekvolgorde; een slug of ontwerp met andere tekens dan ``a-z0-9-`` doet niet mee."""
    uit = []
    if _VEILIG.match(tenant.slug or ""):
        uit.append(f"maatwerk/{tenant.slug}/{naam}")
    if _VEILIG.match(ontwerp or ""):
        uit.append(f"webshop/ontwerpen/{ontwerp}/{naam}")
    uit.append(f"{THEMA}/{naam}")
    return uit


def kies_sjabloon(tenant: Tenant, ontwerp: str, naam: str) -> str:
    """De naam van het eerste sjabloon dat bestaat."""
    return str(select_template(kandidaten(tenant, ontwerp, naam)).template.name)


def heeft_eigen_homepage(tenant: Tenant, ontwerp: str) -> bool:
    """True als maatwerk of een ontwerp een eigen ``homepage.html`` heeft (thema aan).

    Dan is die voorpagina de voordeur, ook als de bakkerij menupagina's heeft maar geen
    startpagina aanwees (``pages.views.landing``).
    """
    if not tenant.website_theme_enabled:
        return False
    return kies_sjabloon(tenant, ontwerp, "homepage.html") != f"{THEMA}/homepage.html"
