"""Zijbalk van de backoffice in vier talen (BO01T008, BO01T009)."""

from __future__ import annotations

from django.contrib.auth.models import User
from django.test import Client, override_settings
from django.urls import reverse

from core.models import TenantStaff
from core.test_base import AgendaEnBioAanMixin, TwoTenantTestCase, WinkelvoorraadAanMixin

# Indeling sinds PLAN_BACKOFFICE_OPRUIMEN COMMIT_6 (29 nov 2026): knop Nieuwe bestelling,
# Vandaag, Assortiment, Klanten & geld, voet met Webshop openen, Kassa openen, Instellingen.
MIJN_DAG = {
    "nl": (
        'aria-label="Vandaag"',
        ">Vandaag<",
        "+ Nieuwe bestelling",
        "Winkelvoorraad",
        ">Uitloggen<",
    ),
    "en": (
        'aria-label="Today"',
        ">Today<",
        "+ New order",
        "Orders",
        "Production",
        "Shop stock",
        ">Log out<",
    ),
    "de": (
        'aria-label="Heute"',
        ">Heute<",
        "+ Neue Bestellung",
        "Bestellungen",
        "Produktion",
        "Ladenbestand",
        ">Abmelden<",
    ),
    "fr": (
        'aria-label="Aujourd’hui"',
        ">Aujourd’hui<",
        "+ Nouvelle commande",
        "Commandes",
        "Stock du magasin",
        ">Se déconnecter<",
    ),
}
ALLEEN_NL = (
    ">Vandaag<",
    "Winkelvoorraad",
    "Nieuwe bestelling",
    "Uitloggen",
)
MIJN_BAKKERIJ = {
    "nl": (
        'aria-label="Assortiment"',
        ">Assortiment<",
        "Leveringen",
        "Rapportage",
        ">Klanten &amp; geld<",
    ),
    "en": (
        'aria-label="Range"',
        ">Range<",
        "Products",
        "Recipes",
        "Ingredients",
        "Incoming deliveries",
        ">Open online shop<",
        ">Open till<",
        "Settings",
        'aria-label="Customers &amp; money"',
        "Invoices",
        "Reports",
    ),
    "de": (
        'aria-label="Sortiment"',
        ">Sortiment<",
        "Rezepte",
        "Wareneingang",
        ">Onlineshop öffnen<",
        ">Kasse öffnen<",
        'aria-label="Kunden &amp; Geld"',
        "Rechnungen",
        "Berichte",
    ),
    "fr": (
        'aria-label="Gamme"',
        ">Gamme<",
        "Recettes",
        "Réceptions",
        ">Ouvrir la boutique en ligne<",
        ">Ouvrir la caisse<",
        'aria-label="Clients et argent"',
        "Factures",
        "Rapports",
    ),
}
ALLEEN_NL_BAKKERIJ = (
    "Assortiment",
    "Recepten",
    "Leveringen",
    ">Webshop openen<",
    ">Kassa openen<",
    "Klanten &amp; geld",
    "Facturen",
    "Rapportage",
    "Instellingen",
)


# Bewust uit de zijbalk gehaald (24 nov 2026); de pagina's blijven via de URL bereikbaar.
NIET_IN_ZIJBALK = (
    "/orders/mislukte-pogingen/",
    "/orders/pin-niet-bevestigd/",
    "/kassatelling/",
    "/leveringen/massabalans/",
    "/leveringen/trace/",
)


@override_settings(ALLOWED_HOSTS=["*"])
class ZijbalkLanguageTests(WinkelvoorraadAanMixin, AgendaEnBioAanMixin, TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.save()

    def _zijbalk(self, taal: str) -> str:
        user = User.objects.create_user(
            username=f"eigenaar_{taal}", password="testpass"
        )  # noqa: S106
        TenantStaff.objects.create(
            user=user,
            tenant=self.tenant,
            role=TenantStaff.ROLE_OWNER,
            language_preference=taal,
        )
        client = Client()
        client.force_login(user)
        response = client.get(reverse("kastelling:tellen"))
        self.assertEqual(response.status_code, 200)
        html = " ".join(response.content.decode().split())
        start = html.index('<aside class="sidebar"')
        return html[start : html.index("</aside>", start)]

    def test_mijn_dag(self) -> None:
        for taal, regels in MIJN_DAG.items():
            zijbalk = self._zijbalk(taal)
            for regel in regels:
                with self.subTest(taal=taal, regel=regel):
                    self.assertIn(regel, zijbalk)
            if taal != "nl":
                for tekst in ALLEEN_NL:
                    with self.subTest(taal=taal, nl=tekst):
                        self.assertNotIn(tekst, zijbalk)

    def test_mijn_bakkerij_en_klanten(self) -> None:
        for taal, regels in MIJN_BAKKERIJ.items():
            zijbalk = self._zijbalk(taal)
            for regel in regels:
                with self.subTest(taal=taal, regel=regel):
                    self.assertIn(regel, zijbalk)
            if taal != "nl":
                for tekst in ALLEEN_NL_BAKKERIJ:
                    with self.subTest(taal=taal, nl=tekst):
                        self.assertNotIn(tekst, zijbalk)

    def test_weggehaalde_links_staan_er_niet_meer(self) -> None:
        zijbalk = self._zijbalk("nl")
        for pad in NIET_IN_ZIJBALK:
            with self.subTest(pad=pad):
                self.assertNotIn(f'href="{pad}', zijbalk)

    def test_links_staan_op_hun_nieuwe_plek(self) -> None:
        self.tenant.organic_admin_enabled = True
        self.tenant.save()
        self._zijbalk("nl")  # maakt en logt de eigenaar in
        client = Client()
        client.force_login(User.objects.get(username="eigenaar_nl"))
        bestellingen = client.get(reverse("orders:list")).content.decode()
        self.assertIn('href="/orders/mislukte-pogingen/"', bestellingen)
        self.assertIn('href="/orders/pin-niet-bevestigd/"', bestellingen)
        leveringen = client.get(reverse("sourcing:pakbon_wachtrij_page")).content.decode()
        self.assertIn('href="/leveringen/massabalans/"', leveringen)
        self.assertIn('href="/leveringen/trace/"', leveringen)
