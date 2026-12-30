"""Instellingen, restronde in vier talen (BO08T134 e.v.).

Uitlegteksten in invoervelden (placeholders) en kaartkoppen die nog Nederlands waren. Alleen
weergave: de opgeslagen waarden en de voorbeeldinhoud (namen, adressen, IBAN) blijven gelijk.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from html import unescape
from typing import Any

from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase, override_settings
from django.urls import reverse
from django.utils import timezone, translation

from announcements.forms import AnnouncementForm
from branding.forms import UitstralingForm
from branding.logo_processing import process_verzendmail_fotos, validate_logo_file_type
from branding.models import BrandKit
from core.models import Tenant
from core.services.totp_policy_service import set_role_policy, set_totp_master
from core.test_base import AgendaEnBioAanMixin
from core.validators import validate_uploaded_image, validate_uploaded_thanks_video
from orders.models.location import validate_extra_open_days, validate_opening_schedule
from orders.tests_language_hulp import BestellingTaalTestCase
from orders.validators import validate_payment_method_codes
from pages.models import Page, PageSection
from promotions.models import PromoCode

# tab -> taal -> teksten die in de pagina moeten staan
PLACEHOLDERS: dict[str, dict[str, tuple[str, ...]]] = {
    "paginas": {
        "nl": (
            'placeholder="<p>Pagina inhoud...</p>"',
            'placeholder="Korte beschrijving voor zoekmachines (max 160 tekens)"',
        ),
        "en": (
            'placeholder="<p>Page content...</p>"',
            'placeholder="Short description for search engines (max. 160 characters)"',
        ),
        "de": (
            'placeholder="<p>Seiteninhalt...</p>"',
            'placeholder="Kurze Beschreibung für Suchmaschinen (max. 160 Zeichen)"',
        ),
        "fr": (
            'placeholder="<p>Contenu de la page...</p>"',
            'placeholder="Brève description pour les moteurs de recherche (160 caractères max.)"',
        ),
    },
    "prijscategorieen": {
        "nl": (
            'placeholder="Wordt automatisch gegenereerd"',
            'placeholder="Leeg = standaard van de bakkerij"',
            'placeholder="Bijv. 15"',
        ),
        "en": (
            'placeholder="Generated automatically"',
            'placeholder="Empty = bakery default"',
            'placeholder="E.g. 15"',
        ),
        "de": (
            'placeholder="Wird automatisch erzeugt"',
            'placeholder="Leer = Standard der Bäckerei"',
            'placeholder="z. B. 15"',
        ),
        "fr": (
            'placeholder="Généré automatiquement"',
            'placeholder="Vide = valeur par défaut de la boulangerie"',
            'placeholder="Ex. : 15"',
        ),
    },
    "facturatie": {
        "nl": ('placeholder="Naam zoals op bankrekening"',),
        "en": ('placeholder="Name as on the bank account"',),
        "de": ('placeholder="Name wie auf dem Bankkonto"',),
        "fr": ('placeholder="Nom tel qu’il figure sur le compte bancaire"',),
    },
    "agenda": {
        "nl": (
            'placeholder="Eén of twee zinnen voor het overzicht."',
            'placeholder="Een lege regel begint een nieuwe alinea."',
            'placeholder="€ 50 p.p. (leeg = gratis)"',
            'placeholder="https://bakkerij.example/lunch/ of mailto:info@bakkerij.example"',
        ),
        "en": (
            'placeholder="One or two sentences for the overview."',
            'placeholder="A blank line starts a new paragraph."',
            'placeholder="€ 50 per person (empty = free)"',
            'placeholder="https://bakkerij.example/lunch/ or mailto:info@bakkerij.example"',
        ),
        "de": (
            'placeholder="Ein oder zwei Sätze für die Übersicht."',
            'placeholder="Eine Leerzeile beginnt einen neuen Absatz."',
            'placeholder="€ 50 pro Person (leer = kostenlos)"',
            'placeholder="https://bakkerij.example/lunch/ oder mailto:info@bakkerij.example"',
        ),
        "fr": (
            'placeholder="Une ou deux phrases pour l’aperçu."',
            'placeholder="Une ligne vide commence un nouveau paragraphe."',
            'placeholder="50 € par personne (vide = gratuit)"',
            'placeholder="https://bakkerij.example/lunch/ ou mailto:info@bakkerij.example"',
        ),
    },
    "deegpotten": {
        "nl": ('placeholder="Bijvoorbeeld: Zondagsbrood-deeg"',),
        "en": ('placeholder="For example: Zondagsbrood-deeg"',),
        "de": ('placeholder="Zum Beispiel: Zondagsbrood-deeg"',),
        "fr": ('placeholder="Par exemple : Zondagsbrood-deeg"',),
    },
    "teksten": {
        "nl": (">De bakker<",),
        "en": (">The baker<",),
        "de": (">Der Bäcker<",),
        "fr": (">Le boulanger<",),
    },
}


@override_settings(ALLOWED_HOSTS=["*"])
class InstellingenRestpostenTaalTests(AgendaEnBioAanMixin, BestellingTaalTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.promo_codes_enabled = True
        self.tenant.dough_pool_enabled = True
        self.tenant.save()

    def _html(self, taal: str, tab: str) -> str:
        url = reverse("core:settings_tab", kwargs={"tab": tab})
        html = re.sub(r"<!--.*?-->", "", self.pagina(taal, url), flags=re.S)
        return unescape(re.sub(r"\s*<", "<", re.sub(r">\s+", ">", html)))

    def test_placeholders(self) -> None:
        for tab, per_taal in PLACEHOLDERS.items():
            alle_nl = set(per_taal["nl"])
            for taal, teksten in per_taal.items():
                html = self._html(taal, tab)
                for tekst in teksten:
                    self.assertIn(tekst, html, (tab, taal, tekst))
                if taal != "nl":
                    for nl in alle_nl - set(teksten):
                        self.assertNotIn(nl, html, (tab, taal, nl))

    def test_uploadfout_in_de_melding_van_pakbon(self) -> None:
        url = reverse("core:settings_tab", kwargs={"tab": "pakbon"})
        for taal, (type_fout, _alleen, _maximaal) in UPLOADFOUTEN.items():
            invoer = {
                "packbon_paper_size": "A5",
                "packbon_sort_strategy": "sku",
                "packbon_sort_direction": "asc",
                "packbon_logo": SimpleUploadedFile("kapot.png", b"geen afbeelding", "image/png"),
            }
            html = unescape(self.client_voor(taal).post(url, invoer, follow=True).content.decode())
            self.assertIn(type_fout, html, taal)

    def test_vervoerder_placeholder(self) -> None:
        # De MyParcel-kaart staat op het tabblad Koppelingen.
        verwacht = {
            "nl": "Plak hier je MyParcel API-key",
            "en": "Paste your MyParcel API key here",
            "de": "Füge hier deinen MyParcel-API-Key ein",
            "fr": "Collez ici votre clé API MyParcel",
        }
        for taal, tekst in verwacht.items():
            html = self._html(taal, "koppelingen")
            self.assertIn(f'placeholder="{tekst}"', html, taal)


UPLOADFOUTEN = {
    "nl": ("Bestandstype niet toegestaan.", "Alleen mp4, webm of gif.", "Maximaal 10 MB."),
    "en": ("File type not allowed.", "Only mp4, webm or gif.", "Maximum 10 MB."),
    "de": ("Dateityp nicht erlaubt.", "Nur mp4, webm oder gif.", "Maximal 10 MB."),
    "fr": ("Type de fichier non autorisé.", "Uniquement mp4, webm ou gif.", "10 Mo maximum."),
}


class ModelmeldingenTaalTests(SimpleTestCase):
    def test_uploadvalidators_volgen_de_taal(self) -> None:
        for taal, (type_fout, alleen, maximaal) in UPLOADFOUTEN.items():
            with translation.override(taal):
                with self.assertRaises(ValidationError) as ctx:
                    validate_uploaded_image(SimpleUploadedFile("a.png", b"geen afbeelding"))
                self.assertEqual(ctx.exception.messages, [type_fout], taal)
                with self.assertRaises(ValidationError) as ctx:
                    validate_uploaded_thanks_video(SimpleUploadedFile("a.txt", b"x"))
                self.assertEqual(ctx.exception.messages, [alleen], taal)
                with self.assertRaises(ValidationError) as ctx:
                    validate_uploaded_thanks_video(SimpleUploadedFile("a.gif", b"x" * 10_500_000))
                self.assertEqual(ctx.exception.messages, [maximaal], taal)

    def test_tenantmeldingen_volgen_de_taal(self) -> None:
        verwacht = {
            "nl": "Maximaal 7 dagen van tevoren bestellen.",
            "en": "Orders can be placed at most 7 days ahead.",
            "de": "Bestellungen sind höchstens 7 Tage im Voraus möglich.",
            "fr": "Les commandes peuvent être passées 7 jours à l’avance au maximum.",
        }
        for taal, tekst in verwacht.items():
            with translation.override(taal):
                tenant = Tenant(order_cutoff_days=99)
                with self.assertRaises(ValidationError) as ctx:
                    tenant.clean()
                self.assertEqual(ctx.exception.message_dict["order_cutoff_days"], [tekst], taal)

    def test_keurmerk_en_afzender_volgen_de_taal(self) -> None:
        for taal, https in {
            "nl": "Alleen een https-link.",
            "en": "Only an https link.",
            "de": "Nur ein https-Link.",
            "fr": "Uniquement un lien https.",
        }.items():
            with translation.override(taal):
                with self.assertRaises(ValidationError) as ctx:
                    BrandKit._meta.get_field("keurmerk_link").run_validators("http://x.nl")
                self.assertEqual(ctx.exception.messages, [https], taal)
        with translation.override("de"):
            veld = Tenant._meta.get_field("invoice_prefix")
            with self.assertRaises(ValidationError) as ctx:
                veld.run_validators("a b")
            self.assertEqual(
                ctx.exception.messages,
                ["Das Präfix darf nur Buchstaben und Ziffern enthalten (max. 10 Zeichen)."],
            )


class LocatieMeldingenTaalTests(SimpleTestCase):
    def _fout(self, taal: str, functie: Callable[[Any], None], waarde: Any) -> str:
        with translation.override(taal):
            with self.assertRaises(ValidationError) as ctx:
                functie(waarde)
            return ctx.exception.messages[0]

    def test_openingstijden_en_extra_dagen(self) -> None:
        dag = {"open": True, "from": "9:00", "until": "17:00"}
        rooster = {str(i): dict(dag) for i in range(1, 8)}
        verwacht_rooster = {
            "nl": "Dag 1: tijden moeten HH:MM formaat zijn.",
            "en": "Day 1: times must be in HH:MM format.",
            "de": "Tag 1: Zeiten müssen im Format HH:MM angegeben werden.",
            "fr": "Jour 1 : les heures doivent être au format HH:MM.",
        }
        verwacht_dag = {
            "nl": "Extra open dag '2026-13-40': datum moet JJJJ-MM-DD zijn.",
            "en": "Extra opening day '2026-13-40': the date must be YYYY-MM-DD.",
            "de": "Zusätzlicher Öffnungstag '2026-13-40': Das Datum muss JJJJ-MM-TT lauten.",
            "fr": "Ouverture exceptionnelle '2026-13-40' : la date doit être au format AAAA-MM-JJ.",
        }
        for taal in ("nl", "en", "de", "fr"):
            self.assertEqual(
                self._fout(taal, validate_opening_schedule, rooster), verwacht_rooster[taal]
            )
            self.assertEqual(
                self._fout(taal, validate_extra_open_days, {"2026-13-40": {}}), verwacht_dag[taal]
            )

    def test_betaalmethodecodes(self) -> None:
        verwacht = {
            "nl": "Betaalmethodes moeten een lijst zijn.",
            "en": "Payment methods must be a list.",
            "de": "Zahlungsarten müssen eine Liste sein.",
            "fr": "Les modes de paiement doivent être une liste.",
        }
        for taal, tekst in verwacht.items():
            self.assertEqual(self._fout(taal, validate_payment_method_codes, "ideal"), tekst)
        self.assertTrue(
            self._fout("de", validate_payment_method_codes, ["xx"]).startswith(
                "Ungültige Zahlungsart-Codes: xx. Gültige Codes: "
            )
        )


class OverigeModelmeldingenTaalTests(BestellingTaalTestCase):
    def test_logo_en_verzendmailfoto(self) -> None:
        svg = {
            "nl": "SVG-bestanden worden niet ondersteund. Gebruik een PNG of JPG bestand.",
            "en": "SVG files are not supported. Use a PNG or JPG file.",
            "de": "SVG-Dateien werden nicht unterstützt. Verwende eine PNG- oder JPG-Datei.",
            "fr": "Les fichiers SVG ne sont pas pris en charge. Utilisez un fichier PNG ou JPG.",
        }
        kapot = {
            "nl": "Bestand kon niet worden geopend als afbeelding. Gebruik een PNG of JPG bestand.",
            "en": "The file could not be opened as an image. Use a PNG or JPG file.",
            "de": "Die Datei konnte nicht als Bild geöffnet werden. Verwende eine PNG- oder JPG-Datei.",
            "fr": "Le fichier n’a pas pu être ouvert comme image. Utilisez un fichier PNG ou JPG.",
        }
        for taal in svg:
            with translation.override(taal):
                with self.assertRaises(ValidationError) as ctx:
                    validate_logo_file_type(SimpleUploadedFile("a.svg", b"<svg/>"))
                self.assertEqual(ctx.exception.messages, [svg[taal]], taal)
                with self.assertRaises(ValidationError) as ctx:
                    process_verzendmail_fotos(SimpleUploadedFile("a.png", b"geen afbeelding"))
                self.assertEqual(ctx.exception.messages, [kapot[taal]], taal)

    def test_paginameldingen(self) -> None:
        verwacht = {
            "nl": "De assortimentspagina kan niet gedeactiveerd worden.",
            "en": "The assortment page cannot be deactivated.",
            "de": "Die Sortimentsseite kann nicht deaktiviert werden.",
            "fr": "La page assortiment ne peut pas être désactivée.",
        }
        for taal, tekst in verwacht.items():
            with translation.override(taal):
                pagina = Page(
                    tenant=self.tenant, slug="assortiment", is_system=True, is_active=False
                )
                with self.assertRaises(ValidationError) as ctx:
                    pagina.clean()
                self.assertEqual(ctx.exception.message_dict["is_active"], [tekst], taal)

    def test_actiecode_einddatum(self) -> None:
        verwacht = {
            "nl": "De einddatum moet na de startdatum liggen.",
            "en": "The end date must be after the start date.",
            "de": "Das Enddatum muss nach dem Startdatum liegen.",
            "fr": "La date de fin doit être postérieure à la date de début.",
        }
        nu = timezone.now()
        for taal, tekst in verwacht.items():
            with translation.override(taal):
                code = PromoCode(tenant=self.tenant, code="ABC", starts_at=nu, ends_at=nu)
                with self.assertRaises(ValidationError) as ctx:
                    code.clean()
                self.assertEqual(ctx.exception.message_dict["ends_at"], [tekst], taal)

    def test_tweestapsverificatie_uitzetten_zonder_bevestiging(self) -> None:
        verwacht = {
            "nl": "Bevestig dat je tweestapsverificatie voor het hele team uitzet.",
            "en": "Confirm that you are turning off two-step verification for the whole team.",
            "de": "Bestätige, dass du die zweistufige Verifizierung für das ganze Team ausschaltest.",
            "fr": "Confirmez que vous désactivez la vérification en deux étapes pour toute l’équipe.",
        }
        self.tenant.totp_active = True
        self.tenant.save()
        user = User.objects.create_user(username="totp_proef", password="x")  # noqa: S106
        for taal, begin in verwacht.items():
            with translation.override(taal):
                with self.assertRaises(ValidationError) as ctx:
                    set_totp_master(tenant=self.tenant, active=False, actor=user)
                self.assertTrue(ctx.exception.messages[0].startswith(begin), taal)
                with self.assertRaises(ValidationError) as rol:
                    set_role_policy(tenant=self.tenant, role="owner", required=True, actor=user)
                self.assertIn("'owner'", rol.exception.messages[0], taal)


class KoppelingMeldingenTaalTests(BestellingTaalTestCase):
    def _melding(self, taal: str, url: str) -> str:
        reactie = self.client_voor(taal).get(url, follow=True)
        html = re.sub(
            r"\\u([0-9A-Fa-f]{4})", lambda m: chr(int(m.group(1), 16)), reactie.content.decode()
        )
        return unescape(html)

    @override_settings(ALLOWED_HOSTS=["*"], GOOGLE_BUSINESS_CLIENT_ID="")
    def test_google_niet_geconfigureerd(self) -> None:
        verwacht = {
            "nl": "Google-koppeling is nog niet geconfigureerd. Neem contact op met support.",
            "en": "The Google connection has not been configured yet. Contact support.",
            "de": "Die Google-Verbindung ist noch nicht eingerichtet. Wende dich an den Support.",
            "fr": "La connexion Google n’est pas encore configurée. Contactez le support.",
        }
        for taal, tekst in verwacht.items():
            self.assertIn(tekst, self._melding(taal, reverse("core:google_oauth_start")), taal)

    @override_settings(ALLOWED_HOSTS=["*"], MONEYBIRD_CLIENT_ID="", MONEYBIRD_REDIRECT_URI="")
    def test_moneybird_niet_ingesteld(self) -> None:
        verwacht = {
            "nl": "De koppeling met Moneybird is op deze server nog niet ingesteld.",
            "en": "The connection with Moneybird has not been set up on this server yet.",
            "de": "Die Verbindung mit Moneybird ist auf diesem Server noch nicht eingerichtet.",
            "fr": "La connexion avec Moneybird n’est pas encore configurée sur ce serveur.",
        }
        for taal, tekst in verwacht.items():
            self.assertIn(tekst, self._melding(taal, reverse("orders:moneybird_oauth_start")), taal)


class BoekhoudEnFaqApiTaalTests(BestellingTaalTestCase):
    def test_boekhoud_api_zonder_koppeling(self) -> None:
        verwacht = {
            "nl": ("Geen koppeling geconfigureerd", "Geen koppeling"),
            "en": ("No connection configured", "No connection"),
            "de": ("Keine Verbindung eingerichtet", "Keine Verbindung"),
            "fr": ("Aucune connexion configurée", "Aucune connexion"),
        }
        for taal, (test, sync) in verwacht.items():
            client = self.client_voor(taal)
            antwoord = client.post(reverse("orders:accounting_test")).json()
            self.assertEqual(antwoord["error"], test, taal)
            antwoord = client.post(
                reverse("orders:accounting_save_sync_frequency"),
                data="{}",
                content_type="application/json",
            ).json()
            self.assertEqual(antwoord["error"], sync, taal)

    def test_faq_api_fouten(self) -> None:
        verwacht = {
            "nl": ("Ongeldige JSON.", "Vraag is verplicht."),
            "en": ("Invalid JSON.", "A question is required."),
            "de": ("Ungültiges JSON.", "Eine Frage ist erforderlich."),
            "fr": ("JSON invalide.", "Une question est obligatoire."),
        }
        for taal, (json_fout, vraag) in verwacht.items():
            client = self.client_voor(taal)
            url = reverse("core:faq_create")
            kapot = client.post(url, data="geen json", content_type="application/json")
            self.assertEqual(kapot.json()["error"], json_fout, taal)
            leeg = client.post(url, data={"question": ""}, content_type="application/json")
            self.assertEqual(leeg.json()["error"], vraag, taal)


class DeegpotApiTaalTests(BestellingTaalTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.dough_pool_enabled = True
        self.tenant.save()

    def _schema(self, kilos: str) -> dict[str, object]:
        schema: dict[str, object] = {
            str(i): {"bakes": False, "kilos": "0", "serves": []} for i in range(1, 8)
        }
        schema["3"] = {"bakes": True, "kilos": kilos, "serves": [4, 5]}
        return schema

    def test_weekschemafout_in_de_taal(self) -> None:
        verwacht = {
            "nl": "Dag 3: 'kilos' mag niet negatief zijn.",
            "en": "Day 3: 'kilos' must not be negative.",
            "de": "Tag 3: 'kilos' darf nicht negativ sein.",
            "fr": "Jour 3 : 'kilos' ne doit pas être négatif.",
        }
        for taal, tekst in verwacht.items():
            antwoord = self.client_voor(taal).post(
                "/api/dough-pools/",
                data={"name": "Wit", "bake_schedule": self._schema("-5.000")},
                content_type="application/json",
            )
            self.assertEqual(antwoord.status_code, 400, taal)
            self.assertIn(tekst, antwoord.json()["bake_schedule"], taal)

    def test_onbekend_recept_in_de_taal(self) -> None:
        verwacht = {
            "nl": "Onbekend recept.",
            "en": "Unknown recipe.",
            "de": "Unbekanntes Rezept.",
            "fr": "Recette inconnue.",
        }
        for taal, tekst in verwacht.items():
            antwoord = self.client_voor(taal).post(
                "/api/dough-pools/",
                data={"name": "Wit", "bake_schedule": {}, "recipe_id": 999999},
                content_type="application/json",
            )
            self.assertEqual(antwoord.json()["recipe_id"], [tekst], taal)

    def test_weekdagnamen_in_de_samenhangmelding(self) -> None:
        # Vrijdag bakt voor za+zo, zaterdag voor zo+ma: half overlappend, dus geweigerd.
        schema = self._schema("0")
        schema["3"] = {"bakes": False, "kilos": "0", "serves": []}
        schema["5"] = {"bakes": True, "kilos": "10.000", "serves": [6, 7]}
        schema["6"] = {"bakes": True, "kilos": "10.000", "serves": [7, 1]}
        verwacht = {
            "nl": "Je bakt op vrijdag en op zaterdag allebei voor zondag",
            "de": "Du backst am Freitag und am Samstag, beide für Sonntag",
            "fr": "Vous cuisez le vendredi et le samedi, tous deux pour dimanche",
        }
        for taal, begin in verwacht.items():
            antwoord = self.client_voor(taal).post(
                "/api/dough-pools/",
                data={"name": "Wit", "bake_schedule": schema},
                content_type="application/json",
            )
            self.assertIn(begin, antwoord.json()["bake_schedule"][0], taal)


class FormulierfoutenTaalTests(BestellingTaalTestCase):
    def test_uitstralingsformulier(self) -> None:
        verwacht = {
            "nl": ("Onbekende hero-stand.", "Onbekende lettertype-preset."),
            "en": ("Unknown hero layout.", "Unknown font preset."),
            "de": ("Unbekanntes Hero-Layout.", "Unbekannte Schriftart-Vorlage."),
            "fr": ("Disposition de l’image principale inconnue.", "Préréglage de police inconnu."),
        }
        for taal, (hero, lettertype) in verwacht.items():
            with translation.override(taal):
                form = UitstralingForm(
                    {"hero_layout": "onbestaand", "font_preset": "onbestaand"}, tenant=self.tenant
                )
                self.assertFalse(form.is_valid())
                self.assertEqual(form.errors["hero_layout"], [hero], taal)
                self.assertEqual(form.errors["font_preset"], [lettertype], taal)

    def test_mededelingformulier_zonder_kanaal(self) -> None:
        verwacht = {
            "nl": "Selecteer minimaal een kanaal.",
            "en": "Select at least one channel.",
            "de": "Wähle mindestens einen Kanal aus.",
            "fr": "Sélectionnez au moins un canal.",
        }
        vandaag = timezone.localdate()
        for taal, tekst in verwacht.items():
            with translation.override(taal):
                form = AnnouncementForm(
                    {
                        "title": "Proef",
                        "body": "x",
                        "start_date": vandaag.isoformat(),
                        "end_date": vandaag.isoformat(),
                    },
                    tenant=self.tenant,
                )
                self.assertFalse(form.is_valid())
                self.assertIn(tekst, form.non_field_errors(), taal)


class BetalingenEnGoogleApiTaalTests(BestellingTaalTestCase):
    @override_settings(ALLOWED_HOSTS=["*"])
    def test_btcpay_en_mollie_zonder_koppeling(self) -> None:
        verwacht = {
            "nl": ("Geen BTCPay-koppeling ingesteld.", "Geen Mollie-koppeling actief."),
            "en": ("No BTCPay connection set up.", "No active Mollie connection."),
            "de": ("Keine BTCPay-Verbindung eingerichtet.", "Keine aktive Mollie-Verbindung."),
            "fr": ("Aucune connexion BTCPay configurée.", "Aucune connexion Mollie active."),
        }
        for taal, (btcpay, mollie) in verwacht.items():
            client = self.client_voor(taal)
            self.assertEqual(client.post(reverse("payments:btcpay_test")).json()["error"], btcpay)
            self.assertEqual(client.post(reverse("payments:mollie_test")).json()["error"], mollie)

    @override_settings(ALLOWED_HOSTS=["*"], GOOGLE_PLACES_API_KEY="")
    def test_google_plaatsen_zonder_sleutel(self) -> None:
        verwacht = {
            "nl": "Google koppeling is niet actief. Neem contact op met MadeFlow.",
            "en": "The Google connection is not active. Contact MadeFlow.",
            "de": "Die Google-Verbindung ist nicht aktiv. Wende dich an MadeFlow.",
            "fr": "La connexion Google n’est pas active. Contactez MadeFlow.",
        }
        for taal, tekst in verwacht.items():
            antwoord = self.client_voor(taal).get(reverse("core:google_place_search"), {"q": "x"})
            self.assertEqual(antwoord.json()["message"], tekst, taal)


class PaginaBlokTaalTests(BestellingTaalTestCase):
    def test_uitgeschakeld_blok_heeft_een_label_in_de_taal(self) -> None:
        pagina = Page.objects.create(tenant=self.tenant, title="Proefpagina", slug="proef")
        PageSection.objects.create(
            tenant=self.tenant, page=pagina, section_type="vragen", order=1, is_active=False
        )
        url = reverse("core:settings_tab", kwargs={"tab": "paginas"})
        verwacht = {"nl": "uit", "en": "off", "de": "aus", "fr": "désactivé"}
        for taal, tekst in verwacht.items():
            html = re.sub(r">\s+", ">", self.pagina(taal, url))
            self.assertIn(f'pagina-blok__uit-label">{tekst}<', html, taal)
