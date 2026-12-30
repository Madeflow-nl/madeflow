"""Rest van Leveringen (BO16T023 e.v.): overzicht, statuslabels en meldingen in vier talen."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from django.utils import translation

from core.models import TenantStaff
from orders.tests_language_hulp import TALEN, BestellingTaalTestCase
from recipes.models import Ingredient
from sourcing.models import (
    Levering,
    LeveringBron,
    Leveringsregel,
    LeveringStatus,
    Supplier,
)

OVERZICHT = reverse("sourcing:pakbon_leveringen_page")
ROL = TenantStaff.ROLE_BAKER

OVERZICHT_TEKST: dict[str, tuple[str, ...]] = {
    "nl": (
        ">Leveringen</h1>",
        ">Levering invoeren</a>",
        ">Review</a>",
        ">Bon</a>",
        "Opnieuw lezen </button>",
        "Annuleren </button>",
        ">2 regels</span>",
        ">1 regel</span>",
        ">1 open</span>",
        ">Concept</span>",
        ">Bevestigd</span>",
        ">Mislukt</span>",
        "> Onbekende leverancier </span>",
        "> pakbon gescand </span>",
        "> met de hand </span>",
        "> uit een factuur </span>",
    ),
    "en": (
        ">Incoming deliveries</h1>",
        ">Enter delivery</a>",
        ">Review</a>",
        ">Slip</a>",
        "Read again </button>",
        "Cancel </button>",
        ">2 lines</span>",
        ">1 line</span>",
        ">1 open</span>",
        ">Draft</span>",
        ">Confirmed</span>",
        ">Failed</span>",
        "> Unknown supplier </span>",
        "> scanned packing slip </span>",
        "> entered by hand </span>",
        "> from an invoice </span>",
    ),
    "de": (
        ">Wareneingang</h1>",
        ">Wareneingang erfassen</a>",
        ">Prüfen</a>",
        ">Beleg</a>",
        "Erneut lesen </button>",
        "Stornieren </button>",
        ">2 Positionen</span>",
        ">1 Position</span>",
        ">1 offen</span>",
        ">Entwurf</span>",
        ">Bestätigt</span>",
        ">Fehlgeschlagen</span>",
        "> Unbekannter Lieferant </span>",
        "> Lieferschein gescannt </span>",
        "> von Hand erfasst </span>",
        "> aus einer Rechnung </span>",
    ),
    "fr": (
        ">Réceptions</h1>",
        ">Saisir une réception</a>",
        ">Contrôler</a>",
        ">Bon</a>",
        "Relire </button>",
        "Annuler </button>",
        ">2 lignes</span>",
        ">1 ligne</span>",
        ">1 à traiter</span>",
        ">Brouillon</span>",
        ">Confirmée</span>",
        ">Échec</span>",
        "> Fournisseur inconnu </span>",
        "> bon de livraison numérisé </span>",
        "> saisie manuelle </span>",
        "> depuis une facture </span>",
    ),
}
# De kleine woorden die in meer dan één taal gelijk zijn, worden niet als "NL-rest" gemeld.
LEEG: dict[str, str] = {
    "nl": "Nog geen pakbonnen gescand.",
    "en": "No packing slips scanned yet.",
    "de": "Noch keine Lieferscheine gescannt.",
    "fr": "Aucun bon de livraison numérisé pour le moment.",
}
STATUS: dict[str, tuple[str, str, str, str]] = {
    "nl": ("Concept", "Bevestigd", "Mislukt", "Geannuleerd"),
    "en": ("Draft", "Confirmed", "Failed", "Cancelled"),
    "de": ("Entwurf", "Bestätigt", "Fehlgeschlagen", "Storniert"),
    "fr": ("Brouillon", "Confirmée", "Échec", "Annulée"),
}
FOUT_BEVESTIGD_ANNULEREN: dict[str, str] = {
    "nl": "Een bevestigde levering kan niet worden geannuleerd.",
    "en": "A confirmed delivery cannot be cancelled.",
    "de": "Ein bestätigter Wareneingang kann nicht storniert werden.",
    "fr": "Une réception confirmée ne peut pas être annulée.",
}
FOUT_BEVESTIGD_LEZEN: dict[str, str] = {
    "nl": "Een bevestigde levering kan niet opnieuw worden gelezen.",
    "en": "A confirmed delivery cannot be read again.",
    "de": "Ein bestätigter Wareneingang kann nicht erneut gelesen werden.",
    "fr": "Une réception confirmée ne peut pas être relue.",
}
FOUT_GEEN_FOTO: dict[str, str] = {
    "nl": "Deze levering heeft geen foto om opnieuw te lezen.",
    "en": "This delivery has no photo to read again.",
    "de": "Dieser Wareneingang hat kein Foto zum erneuten Lesen.",
    "fr": "Cette réception n’a pas de photo à relire.",
}


class LeveringenOverzichtTaalTests(BestellingTaalTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.bloem = Ingredient.objects.create(tenant=self.tenant, name="Zonnebloemmeel")
        self.concept = self._levering(
            Supplier.objects.create(tenant=self.tenant, name="Meneba"),
            LeveringStatus.CONCEPT,
            LeveringBron.PAKBON,
            regels=2,
            foto=True,
        )
        self.bevestigd = self._levering(
            None, LeveringStatus.BEVESTIGD, LeveringBron.HAND, regels=1, foto=False
        )
        self._levering(
            Supplier.objects.create(tenant=self.tenant, name="Landgoud"),
            LeveringStatus.MISLUKT,
            LeveringBron.FACTUUR,
            regels=0,
            foto=False,
        )

    def _levering(
        self,
        supplier: Supplier | None,
        status: str,
        bron: str,
        *,
        regels: int,
        foto: bool,
    ) -> Levering:
        levering = Levering.objects.create(
            tenant=self.tenant,
            supplier=supplier,
            leveringsdatum=date(2026, 5, 1),
            status=status,
            bron=bron,
        )
        if foto:
            levering.foto = SimpleUploadedFile("pakbon.jpg", b"x", content_type="image/jpeg")
            levering.save()
        for nummer in range(regels):
            Leveringsregel.objects.create(
                levering=levering,
                ingredient=self.bloem if nummer == 0 else None,
                ruwe_naam="Tarwebloem",
                hoeveelheid=Decimal("25"),
                eenheid="kg",
            )
        return levering

    def test_overzicht_in_vier_talen(self) -> None:
        for taal in TALEN:
            with self.subTest(taal=taal):
                html = self.pagina(taal, OVERZICHT, rol=ROL)
                for gevraagd in OVERZICHT_TEKST[taal]:
                    self.assertTrue(gevraagd in html, f"{taal}: {gevraagd}")
                if taal != "nl":
                    for nl in OVERZICHT_TEKST["nl"]:
                        if nl not in OVERZICHT_TEKST[taal]:
                            self.assertFalse(nl in html, f"{taal} toont nog NL: {nl}")

    def test_lege_stand_in_vier_talen(self) -> None:
        Levering.objects.all().delete()
        for taal in TALEN:
            with self.subTest(taal=taal):
                html = self.pagina(taal, OVERZICHT, rol=ROL)
                self.assertTrue(LEEG[taal] in html, taal)
                if taal != "nl":
                    self.assertFalse(LEEG["nl"] in html, taal)

    def test_meldingen_van_annuleren_en_opnieuw_lezen(self) -> None:
        zonder_foto = self._levering(
            None, LeveringStatus.CONCEPT, LeveringBron.HAND, regels=0, foto=False
        )
        for taal in TALEN:
            with self.subTest(taal=taal):
                client = self.client_voor(taal, ROL)
                annuleren = client.post(
                    reverse("sourcing:pakbon_annuleren", args=[self.bevestigd.pk])
                )
                self.assertEqual(annuleren.status_code, 400)
                self.assertEqual(annuleren.json()["error"], FOUT_BEVESTIGD_ANNULEREN[taal])
                lezen = client.post(reverse("sourcing:pakbon_herlezen", args=[self.bevestigd.pk]))
                self.assertEqual(lezen.json()["error"], FOUT_BEVESTIGD_LEZEN[taal])
                geen_foto = client.post(reverse("sourcing:pakbon_herlezen", args=[zonder_foto.pk]))
                self.assertEqual(geen_foto.json()["error"], FOUT_GEEN_FOTO[taal])

    def test_statuslabels_in_vier_talen(self) -> None:
        for taal in TALEN:
            with self.subTest(taal=taal), translation.override(taal):
                self.assertEqual(
                    tuple(str(status.label) for status in LeveringStatus), STATUS[taal]
                )
