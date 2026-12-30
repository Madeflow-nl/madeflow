"""Certificaten (BO16T033 e.v.) in vier talen."""

from __future__ import annotations

from datetime import date, timedelta

from django.core.exceptions import ValidationError
from django.urls import reverse
from django.utils import timezone, translation

from core.models import TenantStaff
from core.test_base import AgendaEnBioAanMixin, FrozenTimeMixin
from orders.tests_language_hulp import TALEN, BestellingTaalTestCase
from sourcing.models import Supplier
from sourcing.models_certificaat import BioCertificaat
from sourcing.tests_language_hulp import controleer, strak

LABELS: dict[str, tuple[str, ...]] = {
    "nl": (
        ">Van wie</label>",
        ">Certificaatnummer</label>",
        ">Controleorgaan</label>",
        ">Geldig van</label>",
        ">Geldig tot en met</label>",
        ">Link naar TRACES</label>",
        ">Wat het dekt</label>",
        ">Laatste goedgekeurde inspectie</label>",
        ">Mijn eigen bakkerij</option>",
    ),
    "en": (
        ">Holder</label>",
        ">Certificate number</label>",
        ">Inspection body</label>",
        ">Valid from</label>",
        ">Valid through</label>",
        ">Link to TRACES</label>",
        ">What it covers</label>",
        ">Last approved inspection</label>",
        ">My own bakery</option>",
    ),
    "de": (
        ">Inhaber</label>",
        ">Zertifikatsnummer</label>",
        ">Kontrollstelle</label>",
        ">Gültig ab</label>",
        ">Gültig bis einschließlich</label>",
        ">Link zu TRACES</label>",
        ">Was es abdeckt</label>",
        ">Letzte bestandene Inspektion</label>",
        ">Meine eigene Bäckerei</option>",
    ),
    "fr": (
        ">Titulaire</label>",
        ">Numéro de certificat</label>",
        ">Organisme de contrôle</label>",
        ">Valable à partir du</label>",
        ">Valable jusqu’au (inclus)</label>",
        ">Lien vers TRACES</label>",
        ">Ce qu’il couvre</label>",
        ">Dernière inspection approuvée</label>",
        ">Ma propre boulangerie</option>",
    ),
}
DUBBEL: dict[str, str] = {
    "nl": "Dit certificaatnummer staat er al in.",
    "en": "This certificate number is already in the list.",
    "de": "Diese Zertifikatsnummer ist bereits vorhanden.",
    "fr": "Ce numéro de certificat figure déjà dans la liste.",
}
OPGESLAGEN: dict[str, str] = {
    "nl": "Certificaat NL-BIO-9 is opgeslagen.",
    "en": "Certificate NL-BIO-9 has been saved.",
    "de": "Zertifikat NL-BIO-9 wurde gespeichert.",
    "fr": "Le certificat NL-BIO-9 a été enregistré.",
}
BIJGEWERKT: dict[str, str] = {
    "nl": "Certificaat NL-BIO-1 is bijgewerkt.",
    "en": "Certificate NL-BIO-1 has been updated.",
    "de": "Zertifikat NL-BIO-1 wurde aktualisiert.",
    "fr": "Le certificat NL-BIO-1 a été mis à jour.",
}

STATUS: dict[str, tuple[str, ...]] = {
    "nl": (
        ">Geldig</span>",
        ">Verlopen</span>",
        ">Nog niet geldig</span>",
        ">Verloopt over 30 dagen</span>",
        ">Verloopt over 1 dag</span>",
    ),
    "en": (
        ">Valid</span>",
        ">Expired</span>",
        ">Not yet valid</span>",
        ">Expires in 30 days</span>",
        ">Expires in 1 day</span>",
    ),
    "de": (
        ">Gültig</span>",
        ">Abgelaufen</span>",
        ">Noch nicht gültig</span>",
        ">Läuft in 30 Tagen ab</span>",
        ">Läuft in 1 Tag ab</span>",
    ),
    "fr": (
        ">Valable</span>",
        ">Expiré</span>",
        ">Pas encore valable</span>",
        ">Expire dans 30 jours</span>",
        ">Expire dans 1 jour</span>",
    ),
}
TRACES_FOUT: dict[str, str] = {
    "nl": "Alleen een https-link naar webgate.ec.europa.eu (TRACES, het EU-bioregister).",
    "en": "Only an https link to webgate.ec.europa.eu (TRACES, the EU organic register).",
    "de": "Nur ein https-Link zu webgate.ec.europa.eu (TRACES, das EU-Bioregister).",
    "fr": "Uniquement un lien https vers webgate.ec.europa.eu (TRACES, le registre bio de l’UE).",
}
EINDDATUM: dict[str, str] = {
    "nl": "De einddatum ligt voor de begindatum.",
    "en": "The end date is before the start date.",
    "de": "Das Enddatum liegt vor dem Anfangsdatum.",
    "fr": "La date de fin est antérieure à la date de début.",
}
VREEMDE_LEVERANCIER: dict[str, str] = {
    "nl": "Deze leverancier hoort niet bij deze bakkerij.",
    "en": "This supplier does not belong to this bakery.",
    "de": "Dieser Lieferant gehört nicht zu dieser Bäckerei.",
    "fr": "Ce fournisseur n’appartient pas à cette boulangerie.",
}

LIJST = reverse("sourcing:certificaten_page")

LIJST_TEKST: dict[str, tuple[str, ...]] = {
    "nl": (
        "<h1>Certificaten</h1>",
        "De bio-certificaten van je leveranciers en van je eigen bakkerij.",
        ">Leveranciers en hun profiel</a>",
        'Een product toont alleen "biologisch" als de leverancier en jij allebei een geldig certificaat hebben.'
        " Je krijgt een melding 60 dagen voordat een certificaat afloopt.",
        '<th scope="col">Van wie</th>',
        '<th scope="col">Nummer</th>',
        '<th scope="col">Geldig tot</th>',
        '<th scope="col">Status</th>',
        '<span class="sr-only">Wijzigen</span>',
        "<td>Mijn eigen bakkerij</td>",
        ">Wijzigen</a>",
        '<h2 id="cert-nieuw">Certificaat toevoegen</h2>',
        ">Opslaan</button>",
    ),
    "en": (
        "<h1>Certificates</h1>",
        "The organic certificates of your suppliers and of your own bakery.",
        ">Suppliers and their profile</a>",
        'A product only shows "organic" if both the supplier and you have a valid certificate.'
        " You get a notification 60 days before a certificate expires.",
        '<th scope="col">Holder</th>',
        '<th scope="col">Number</th>',
        '<th scope="col">Valid until</th>',
        '<th scope="col">Status</th>',
        '<span class="sr-only">Edit</span>',
        "<td>My own bakery</td>",
        ">Edit</a>",
        '<h2 id="cert-nieuw">Add certificate</h2>',
        ">Save</button>",
    ),
    "de": (
        "<h1>Zertifikate</h1>",
        "Die Bio-Zertifikate deiner Lieferanten und deiner eigenen Bäckerei.",
        ">Lieferanten und ihr Profil</a>",
        "Ein Produkt zeigt nur dann „Bio“, wenn sowohl der Lieferant als auch du ein gültiges Zertifikat habt."
        " Du erhältst 60 Tage, bevor ein Zertifikat abläuft, eine Meldung.",
        '<th scope="col">Inhaber</th>',
        '<th scope="col">Nummer</th>',
        '<th scope="col">Gültig bis</th>',
        '<th scope="col">Status</th>',
        '<span class="sr-only">Bearbeiten</span>',
        "<td>Meine eigene Bäckerei</td>",
        ">Bearbeiten</a>",
        '<h2 id="cert-nieuw">Zertifikat hinzufügen</h2>',
        ">Speichern</button>",
    ),
    "fr": (
        "<h1>Certificats</h1>",
        "Les certificats bio de vos fournisseurs et de votre propre boulangerie.",
        ">Fournisseurs et leur profil</a>",
        "Un produit n’affiche « biologique » que si le fournisseur et vous avez tous deux un certificat valide."
        " Vous recevez une notification 60 jours avant l’expiration d’un certificat.",
        '<th scope="col">Titulaire</th>',
        '<th scope="col">Numéro</th>',
        '<th scope="col">Valable jusqu’au</th>',
        '<th scope="col">Statut</th>',
        '<span class="sr-only">Modifier</span>',
        "<td>Ma propre boulangerie</td>",
        ">Modifier</a>",
        '<h2 id="cert-nieuw">Ajouter un certificat</h2>',
        ">Enregistrer</button>",
    ),
}
LEEG: dict[str, str] = {
    "nl": "Er staan nog geen certificaten in. Voeg hieronder je eerste toe.",
    "en": "No certificates have been entered yet. Add your first one below.",
    "de": "Es sind noch keine Zertifikate eingetragen. Füge unten dein erstes hinzu.",
    "fr": "Aucun certificat n’est encore enregistré. Ajoutez le premier ci-dessous.",
}
BEWERKEN_TEKST: dict[str, tuple[str, ...]] = {
    "nl": (
        ">Terug naar certificaten</a>",
        "<h1>Certificaat NL-BIO-1</h1>",
        ">Wijzigingen opslaan</button>",
    ),
    "en": (
        ">Back to certificates</a>",
        "<h1>Certificate NL-BIO-1</h1>",
        ">Save changes</button>",
    ),
    "de": (
        ">Zurück zu den Zertifikaten</a>",
        "<h1>Zertifikat NL-BIO-1</h1>",
        ">Änderungen speichern</button>",
    ),
    "fr": (
        ">Retour aux certificats</a>",
        "<h1>Certificat NL-BIO-1</h1>",
        ">Enregistrer les modifications</button>",
    ),
}


class CertificatenTaalTests(FrozenTimeMixin, AgendaEnBioAanMixin, BestellingTaalTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.vandaag = timezone.localdate()
        self.supplier = Supplier.objects.create(tenant=self.tenant, name="Landgoud")
        self.cert = self._certificaat("NL-BIO-1", self.supplier, 400)
        self._certificaat("NL-BIO-2", None, -10)

    def _certificaat(self, nummer: str, supplier: Supplier | None, dagen: int) -> BioCertificaat:
        return BioCertificaat.objects.create(
            tenant=self.tenant,
            supplier=supplier,
            nummer=nummer,
            geldig_van=date(2020, 1, 1),
            geldig_tot=self.vandaag + timedelta(days=dagen),
        )

    def test_lijst_in_vier_talen(self) -> None:
        for taal in TALEN:
            with self.subTest(taal=taal):
                html = self.pagina(taal, LIJST, rol=TenantStaff.ROLE_BAKER)
                controleer(self, taal, html, LIJST_TEKST)
                controleer(self, taal, html, LABELS)

    def test_lege_lijst_in_vier_talen(self) -> None:
        BioCertificaat.objects.all().delete()
        for taal in TALEN:
            with self.subTest(taal=taal):
                html = self.pagina(taal, LIJST, rol=TenantStaff.ROLE_BAKER)
                self.assertTrue(LEEG[taal] in html, taal)
                if taal != "nl":
                    self.assertFalse(LEEG["nl"] in html, taal)

    def test_bewerken_in_vier_talen(self) -> None:
        url = reverse("sourcing:certificaat_bewerken", args=[self.cert.pk])
        for taal in TALEN:
            with self.subTest(taal=taal):
                html = self.pagina(taal, url, rol=TenantStaff.ROLE_BAKER)
                controleer(self, taal, html, BEWERKEN_TEKST)

    def _gegevens(self, nummer: str) -> dict[str, str]:
        return {
            "nummer": nummer,
            "controleorgaan": "Skal Biocontrole",
            "geldig_van": "2026-01-01",
            "geldig_tot": "2027-01-01",
        }

    def test_meldingen_en_dubbel_nummer_in_vier_talen(self) -> None:
        bewerken = reverse("sourcing:certificaat_bewerken", args=[self.cert.pk])
        for taal in TALEN:
            with self.subTest(taal=taal):
                client = self.client_voor(taal, TenantStaff.ROLE_BAKER)
                dubbel = client.post(LIJST, self._gegevens("NL-BIO-2"), follow=True)
                self.assertTrue(DUBBEL[taal] in dubbel.content.decode(), f"dubbel {taal}")
                nieuw = client.post(LIJST, self._gegevens("NL-BIO-9"), follow=True)
                self.assertEqual([str(m) for m in nieuw.context["messages"]], [OPGESLAGEN[taal]])
                BioCertificaat.objects.filter(nummer="NL-BIO-9").delete()
                gewijzigd = client.post(bewerken, self._gegevens("NL-BIO-1"), follow=True)
                self.assertEqual(
                    [str(m) for m in gewijzigd.context["messages"]], [BIJGEWERKT[taal]]
                )

    def test_statuslabels_in_vier_talen(self) -> None:
        BioCertificaat.objects.all().delete()
        for nummer, dagen, van in (
            ("A", 400, date(2020, 1, 1)),
            ("B", -10, date(2020, 1, 1)),
            ("C", 500, self.vandaag + timedelta(days=5)),
            ("D", 30, date(2020, 1, 1)),
            ("E", 1, date(2020, 1, 1)),
        ):
            BioCertificaat.objects.create(
                tenant=self.tenant,
                supplier=Supplier.objects.create(tenant=self.tenant, name=f"Leverancier {nummer}"),
                nummer=nummer,
                geldig_van=van,
                geldig_tot=self.vandaag + timedelta(days=dagen),
            )
        for taal in TALEN:
            with self.subTest(taal=taal):
                html = self.pagina(taal, LIJST, rol=TenantStaff.ROLE_BAKER)
                for gevraagd in STATUS[taal]:
                    self.assertTrue(strak(gevraagd) in strak(html), f"{taal}: {gevraagd}")

    def test_fouten_in_vier_talen(self) -> None:
        gegevens = self._gegevens("NL-BIO-9")
        gegevens["traces_url"] = "http://voorbeeld.nl/x"
        gegevens["geldig_tot"] = "2019-01-01"
        for taal in TALEN:
            with self.subTest(taal=taal):
                response = self.client_voor(taal, TenantStaff.ROLE_BAKER).post(LIJST, gegevens)
                fouten = response.context["form"].errors
                self.assertEqual(fouten["traces_url"], [TRACES_FOUT[taal]])
                self.assertEqual(fouten["geldig_tot"], [EINDDATUM[taal]])

    def test_leverancier_van_een_andere_bakkerij_in_vier_talen(self) -> None:
        vreemd = Supplier.objects.create(tenant=self.other_tenant, name="Elders")
        cert = self._certificaat("NL-BIO-8", vreemd, 100)
        for taal in TALEN:
            with self.subTest(taal=taal), translation.override(taal):
                with self.assertRaisesMessage(ValidationError, VREEMDE_LEVERANCIER[taal]):
                    cert.clean()
