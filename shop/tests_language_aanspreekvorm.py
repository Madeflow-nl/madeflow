"""Aanspreekvorm en begrippen aan klantkant gelijk (90C001/90C002, besluit productowner 2026-11-17, 2a).

NL zegt overal "je" (ook in factuur-, credit- en herinneringsmails), FR "vous", en EN noemt
het winkelmandje "Basket" (begrippenlijst). De bewaking slaat backoffice- en kassabronnen
over: die zijn van de M-reeks. De Turnstile-privacyzin in legal.html is juridisch en blijft.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from django.conf import settings
from django.test import SimpleTestCase, override_settings

from production.tests.test_services_reserveer_vandaag import ReserveerOpzet

LOCALE = Path(settings.BASE_DIR) / "locale"
# Backofficeschermen buiten de mappen backoffice/kassa (reeks M): de bakker leest daar "u".
NIET_KLANT = (
    "backoffice",
    "kassa",
    "templates/admin",
    "templates/orders/",
    "templates/settings/",
    "static/js/invoices-list.js",
)
TU = re.compile(r"\b(tu|ton|ta|tes|toi|te)\b|\bt’", re.IGNORECASE)
# Gebiedende wijs in de tu-vorm aan het begin van een zin ("Réessaie.", "Choisis au moins ...").
TU_GEBIED = re.compile(
    r"(^|[.!?] )(Réessaie|Choisis|Indique|Passe|Patiente|Donne|Vérifie|Clique|Ajoute|Essaie|"
    r"Regarde)\b|\b(puis|et) réessaie\b"
)
CART = re.compile(r"\bcarts?\b", re.IGNORECASE)
U_VORM = re.compile(
    r"\b(uw|Uw)\b|\b(U|u) (hoeft|ontvangt|kunt|bent|heeft|betaalt|vindt)\b"
    r"|\b(Heeft|kunt|vindt|ontvangt|verzoeken|wij) u\b"
)
KLANTBRONNEN = ("templates/emails", "templates/webshop", "shop/templates")
JURIDISCH = ("templates/webshop/legal.html",)


def _klantberichten(taal: str) -> list[tuple[str, str]]:
    """(msgid, msgstr) van berichten met minstens één bron buiten backoffice en kassa."""
    uit: list[tuple[str, str]] = []
    for domein in ("django", "djangojs"):
        tekst = (LOCALE / taal / "LC_MESSAGES" / f"{domein}.po").read_text(encoding="utf-8")
        for blok in tekst.split("\n\n"):
            regels = re.sub(r'"\n"', "", blok).split("\n")
            bronnen = [r for r in regels if r.startswith("#:")]
            if bronnen and all(any(n in b for n in NIET_KLANT) for b in bronnen):
                continue
            msgid = next((r[7:-1] for r in regels if r.startswith('msgid "')), "")
            for regel in regels:
                if msgid and regel.startswith("msgstr") and '"' in regel:
                    uit.append((msgid, regel.split('"', 1)[1][:-1]))
    return uit


class CatalogusAanspreekvormTests(SimpleTestCase):
    def test_frans_zegt_vous_tegen_de_klant(self) -> None:
        tu = [(i, s) for i, s in _klantberichten("fr") if TU.search(s) or TU_GEBIED.search(s)]
        self.assertEqual(tu, [])

    def test_engels_mandje_is_basket(self) -> None:
        cart = [(i, s) for i, s in _klantberichten("en") if CART.search(s)]
        self.assertEqual(cart, [])


class NederlandsJeTests(SimpleTestCase):
    def test_klanttemplates_zeggen_je(self) -> None:
        basis = Path(settings.BASE_DIR)
        treffers = [
            f"{pad.relative_to(basis)}: {regel.strip()[:80]}"
            for map_ in KLANTBRONNEN
            for pad in sorted((basis / map_).rglob("*.*"))
            if pad.suffix in (".html", ".txt") and str(pad.relative_to(basis)) not in JURIDISCH
            for regel in pad.read_text(encoding="utf-8").splitlines()
            if U_VORM.search(regel)
        ]
        self.assertEqual(treffers, [])

    def test_nl_msgids_aan_klantkant_zeggen_je(self) -> None:
        u = [i for i, _s in _klantberichten("nl") if U_VORM.search(i)]
        self.assertEqual(u, [msgid for msgid in u if "Cloudflare Turnstile" in msgid])


@override_settings(ROOT_URLCONF="shop.urls")
class ReserverenInHetFransTests(ReserveerOpzet):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.save(update_fields=["language_pack"])

    def _get(self, url: str, taal: str) -> Any:
        self.client.cookies[settings.LANGUAGE_COOKIE_NAME] = taal
        return self.client.get(url, HTTP_HOST=self.TENANT_DOMAIN)

    def test_reserveerpagina_met_vous_en_nl_ongewijzigd(self) -> None:
        url = f"/vandaag/reserveer/?keuze={self.brood.pk}:1"
        self.assertContains(
            self._get(url, "fr"),
            "Votre commande n’est définitive qu’une fois le paiement effectué.",
        )
        self.assertContains(
            self._get(url, "nl"), "Je bestelling is pas definitief als de betaling voldaan is."
        )
