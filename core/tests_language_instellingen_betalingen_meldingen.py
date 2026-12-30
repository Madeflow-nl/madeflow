"""Instellingen, tabblad Betalingen: meldingen en foutteksten in vier talen (BO08T117, BO08T118).

Alleen weergavetekst van pinterminal, BTCPay en de formulieren; niets wat naar Mollie of BTCPay gaat.
"""

from __future__ import annotations

import re
from html import unescape
from unittest.mock import patch

from django.core.exceptions import ImproperlyConfigured
from django.test import override_settings
from django.urls import reverse

from orders.models import PickupLocation
from orders.tests_language_hulp import BestellingTaalTestCase
from payments.outbound_url import OutboundUrlError
from payments.services_terminal import DiscoveredTerminal, TerminalDiscoveryError

MELDINGEN_TERMINAL: dict[str, dict[str, str]] = {
    "nl": {
        "geen_sleutel": "Koppel eerst je eigen Mollie-sleutel om je terminals te kunnen zoeken.",
        "mislukt": "De Mollie-terminals konden niet worden opgehaald. Probeer het later opnieuw.",
        "niet_gevonden": "Koppeling niet gevonden.",
        "geen_sleutel_koppel": "Koppel eerst je eigen Mollie-sleutel voordat je een terminal koppelt.",
        "onbekend": "Deze terminal staat niet op je Mollie-account.",
    },
    "en": {
        "geen_sleutel": "First connect your own Mollie key so you can search for your terminals.",
        "mislukt": "The Mollie terminals could not be retrieved. Please try again later.",
        "niet_gevonden": "Link not found.",
        "geen_sleutel_koppel": "First connect your own Mollie key before you link a terminal.",
        "onbekend": "This terminal is not on your Mollie account.",
    },
    "de": {
        "geen_sleutel": "Verbinde zuerst deinen eigenen Mollie-Schlüssel, um deine Terminals suchen zu können.",
        "mislukt": "Die Mollie-Terminals konnten nicht abgerufen werden. Versuche es später erneut.",
        "niet_gevonden": "Verknüpfung nicht gefunden.",
        "geen_sleutel_koppel": "Verbinde zuerst deinen eigenen Mollie-Schlüssel, bevor du ein Terminal verknüpfst.",
        "onbekend": "Dieses Terminal befindet sich nicht in deinem Mollie-Konto.",
    },
    "fr": {
        "geen_sleutel": "Connectez d’abord votre propre clé Mollie pour pouvoir rechercher vos terminaux.",
        "mislukt": "Les terminaux Mollie n’ont pas pu être récupérés. Réessayez plus tard.",
        "niet_gevonden": "Association introuvable.",
        "geen_sleutel_koppel": "Connectez d’abord votre propre clé Mollie avant d’associer un terminal.",
        "onbekend": "Ce terminal ne figure pas sur votre compte Mollie.",
    },
}

MELDINGEN_BTCPAY: dict[str, dict[str, str]] = {
    "nl": {
        "node_gewist": "Node-sleutel verwijderd.",
        "node_gezet": "Node-sleutel opgeslagen.",
        "verwijderd": "BTCPay-koppeling verwijderd.",
    },
    "en": {
        "node_gewist": "Node key removed.",
        "node_gezet": "Node key saved.",
        "verwijderd": "BTCPay connection removed.",
    },
    "de": {
        "node_gewist": "Node-Schlüssel entfernt.",
        "node_gezet": "Node-Schlüssel gespeichert.",
        "verwijderd": "BTCPay-Verbindung entfernt.",
    },
    "fr": {
        "node_gewist": "Clé de nœud supprimée.",
        "node_gezet": "Clé de nœud enregistrée.",
        "verwijderd": "Connexion BTCPay supprimée.",
    },
}

MELDINGEN_FORMULIER: dict[str, tuple[str, ...]] = {
    "nl": (
        "Voer een geldig bedrag in.",
        "Server-URL is verplicht.",
        "Store-ID is verplicht.",
        "API-key is verplicht.",
        "Webhook-secret is verplicht.",
        "Voer een geldige URL in (bijv. https://btcpay.voorbeeld.nl).",
        "Gebruik een publiek bereikbare HTTPS-server zonder credentials.",
        "Store-ID mag alleen letters en cijfers bevatten.",
        "De BTCPay-koppeling werkt niet: controleer de server-URL, store-ID en API-key.",
        "Voer een bedrag van 0 of hoger in.",
        "Bedrag is verplicht.",
    ),
    "en": (
        "Enter a valid amount.",
        "Server URL is required.",
        "Store ID is required.",
        "API key is required.",
        "Webhook secret is required.",
        "Enter a valid URL (e.g. https://btcpay.voorbeeld.nl).",
        "Use a publicly reachable HTTPS server without credentials.",
        "Store ID may only contain letters and digits.",
        "The BTCPay connection does not work: check the server URL, store ID and API key.",
        "Enter an amount of 0 or higher.",
        "Amount is required.",
    ),
    "de": (
        "Gib einen gültigen Betrag ein.",
        "Server-URL ist erforderlich.",
        "Store-ID ist erforderlich.",
        "API-Key ist erforderlich.",
        "Webhook-Secret ist erforderlich.",
        "Gib eine gültige URL ein (z. B. https://btcpay.voorbeeld.nl).",
        "Verwende einen öffentlich erreichbaren HTTPS-Server ohne Zugangsdaten.",
        "Die Store-ID darf nur Buchstaben und Ziffern enthalten.",
        "Die BTCPay-Verbindung funktioniert nicht: Prüfe Server-URL, Store-ID und API-Key.",
        "Gib einen Betrag von 0 oder mehr ein.",
        "Betrag ist erforderlich.",
    ),
    "fr": (
        "Saisissez un montant valide.",
        "L’URL du serveur est obligatoire.",
        "L’ID du store est obligatoire.",
        "La clé API est obligatoire.",
        "Le secret du webhook est obligatoire.",
        "Saisissez une URL valide (p. ex. https://btcpay.voorbeeld.nl).",
        "Utilisez un serveur HTTPS accessible publiquement, sans identifiants.",
        "L’ID du store ne peut contenir que des lettres et des chiffres.",
        "La connexion BTCPay ne fonctionne pas : vérifiez l’URL du serveur, l’ID du store et la clé API.",
        "Saisissez un montant supérieur ou égal à 0.",
        "Le montant est obligatoire.",
    ),
}


@override_settings(ALLOWED_HOSTS=["*"])
class InstellingenBetalingenMeldingenTests(BestellingTaalTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.url = reverse("core:settings_tab", kwargs={"tab": "betalingen"})

    @staticmethod
    def _toast(html: str) -> str:
        return re.sub(r"\\u([0-9A-Fa-f]{4})", lambda m: chr(int(m.group(1), 16)), html)

    def _mollie_sleutel(self) -> None:
        self.tenant.mollie_api_key = "test_abcdefghijklmnopqrstuvwxyz123456"
        self.tenant.save()

    def test_terminal_meldingen(self) -> None:
        self._mollie_sleutel()
        winkel = PickupLocation.objects.create(tenant=self.tenant, name="Winkel")
        discover = "core.views_settings_pinterminal.discover_terminals"
        formulier = "core.forms_pinterminal.discover_terminals"
        for taal in ("nl", "en", "de", "fr"):
            tekst = MELDINGEN_TERMINAL[taal]
            client = self.client_voor(taal)
            with patch(discover, side_effect=ImproperlyConfigured):
                fout = client.get(reverse("core:pinterminal_discover")).json()["error"]
            self.assertEqual(fout, tekst["geen_sleutel"], taal)
            with patch(discover, side_effect=TerminalDiscoveryError):
                fout = client.get(reverse("core:pinterminal_discover")).json()["error"]
            self.assertEqual(fout, tekst["mislukt"], taal)
            fout = client.post(reverse("core:pinterminal_ontkoppel", kwargs={"pk": 99999})).json()[
                "error"
            ]
            self.assertEqual(fout, tekst["niet_gevonden"], taal)
            invoer = {"terminal_id": "term_x", "location": winkel.pk}
            with patch(formulier, side_effect=ImproperlyConfigured):
                fout = client.post(reverse("core:pinterminal_koppel"), invoer).json()["error"]
            self.assertEqual(fout, tekst["geen_sleutel_koppel"], taal)
            with patch(formulier, side_effect=TerminalDiscoveryError):
                fout = client.post(reverse("core:pinterminal_koppel"), invoer).json()["error"]
            self.assertEqual(fout, tekst["mislukt"], taal)
            andere = DiscoveredTerminal("term_y", "Toonbank", "PAX", "A920", "active", "live")
            with patch(formulier, return_value=[andere]):
                fout = client.post(reverse("core:pinterminal_koppel"), invoer).json()["error"]
            self.assertEqual(fout, tekst["onbekend"], taal)

    def test_btcpay_meldingen_na_opslaan(self) -> None:
        self.tenant.bitcoin_enabled = True
        self.tenant.save()
        for taal in ("nl", "en", "de", "fr"):
            tekst = MELDINGEN_BTCPAY[taal]
            client = self.client_voor(taal)
            for veld, sleutel in (
                ({"btcpay_node_key_form": "1", "btcpay_lightning_api_key": "node"}, "node_gezet"),
                ({"btcpay_node_key_form": "1", "btcpay_lightning_api_key": ""}, "node_gewist"),
                ({"btcpay_disconnect": "1"}, "verwijderd"),
            ):
                antwoord = client.post(self.url, veld, follow=True)
                html = unescape(self._toast(antwoord.content.decode()))
                self.assertIn(tekst[sleutel], html, (taal, sleutel))

    def test_formulierfouten(self) -> None:
        self.tenant.bitcoin_enabled = True
        self.tenant.save()
        for taal in ("nl", "en", "de", "fr"):
            fouten = MELDINGEN_FORMULIER[taal]
            client = self.client_voor(taal)
            ongeldig = [
                {"min_online_payment_amount": "abc"},
                {"min_online_payment_amount": "-5"},
                {"min_online_payment_amount": ""},
                {"btcpay_form": "1"},
                {"btcpay_form": "1", "btcpay_server_url": "nee"},
            ]
            html = ""
            for invoer in ongeldig:
                html += unescape(
                    self._toast(client.post(self.url, invoer, follow=True).content.decode())
                )
            volledig = {
                "btcpay_form": "1",
                "btcpay_server_url": "https://btcpay.voorbeeld.nl",
                "btcpay_store_id": "store!",
                "btcpay_api_key": "k",
                "btcpay_webhook_secret": "s",
            }
            with patch("payments.forms.validate_outbound_url", side_effect=OutboundUrlError):
                html += unescape(
                    self._toast(client.post(self.url, volledig, follow=True).content.decode())
                )
            volledig["btcpay_store_id"] = "store1"
            with (
                patch("payments.forms.validate_outbound_url"),
                patch("payments.forms.verify_btcpay_credentials", return_value=False),
            ):
                html += unescape(
                    self._toast(client.post(self.url, volledig, follow=True).content.decode())
                )
            for tekst in fouten:
                self.assertIn(tekst, html, (taal, tekst))
            if taal != "nl":
                for nl in MELDINGEN_FORMULIER["nl"]:
                    self.assertNotIn(nl, html, (taal, nl))
