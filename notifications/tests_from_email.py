"""Tests for _get_from_email derivation from mailgun_domain."""

from __future__ import annotations

from django.core.exceptions import ValidationError
from django.test import override_settings

from core.test_base import MadeFlowTestCase
from notifications.services import _get_from_email


class GetFromEmailTests(MadeFlowTestCase):
    def test_from_mailgun_domain(self) -> None:
        """mailgun_domain mg.korenschoof.example -> bestelling@korenschoof.example"""
        self.tenant.mailgun_domain = "mg.korenschoof.example"
        self.assertEqual(_get_from_email(self.tenant), "bestelling@korenschoof.example")

    def test_from_mailgun_domain_no_mg_prefix(self) -> None:
        """mailgun_domain without mg. prefix uses as-is."""
        self.tenant.mailgun_domain = "mail.bakkerij.nl"
        self.assertEqual(_get_from_email(self.tenant), "bestelling@mail.bakkerij.nl")

    def test_fallback_to_domain(self) -> None:
        """No mailgun_domain, falls back to tenant.domain."""
        self.tenant.mailgun_domain = ""
        self.tenant.domain = "bakkerij.nl"
        self.assertEqual(_get_from_email(self.tenant), "bestelling@bakkerij.nl")

    @override_settings(DEFAULT_FROM_EMAIL="noreply@example.com")
    def test_fallback_to_default(self) -> None:
        """No mailgun_domain, no domain -> DEFAULT_FROM_EMAIL."""
        self.tenant.mailgun_domain = ""
        self.tenant.domain = ""
        self.assertEqual(_get_from_email(self.tenant), "noreply@example.com")

    def test_sender_domain_takes_precedence(self) -> None:
        """sender_domain wint van mailgun_domain in de From-derivatie."""
        self.tenant.mailgun_domain = "mg.oud.nl"
        self.tenant.sender_domain = "mg.nieuw.nl"
        self.assertEqual(_get_from_email(self.tenant), "bestelling@nieuw.nl")

    def test_backfill_keeps_from_identical(self) -> None:
        """Na A1-backfill (sender_domain == mailgun_domain) blijft de From identiek."""
        self.tenant.mailgun_domain = "mg.korenschoof.example"
        before = _get_from_email(self.tenant)
        # simuleer de backfill: sender_domain overgenomen van mailgun_domain
        self.tenant.sender_domain = self.tenant.mailgun_domain
        self.assertEqual(_get_from_email(self.tenant), before)
        self.assertEqual(_get_from_email(self.tenant), "bestelling@korenschoof.example")

    def test_from_sender_domain_only(self) -> None:
        """sender_domain gezet, mailgun_domain leeg -> bestelling@<domein>."""
        self.tenant.sender_domain = "mg.x.nl"
        self.tenant.mailgun_domain = ""
        self.assertEqual(_get_from_email(self.tenant), "bestelling@x.nl")


class AfzenderPerTenantTests(MadeFlowTestCase):
    """Afzendernaam en lokaal deel per tenant; zonder instelling exact het oude From."""

    def test_snapshot_bestaande_tenants_ongewijzigd(self) -> None:
        """Lege afzendervelden: From is per domeinsoort precies het oude adres."""
        gevallen = [
            ({"sender_domain": "mg.korenschoof.example"}, "bestelling@korenschoof.example"),
            ({"mailgun_domain": "mg.koekenhuis.example"}, "bestelling@koekenhuis.example"),
            ({"domain": "bakkerij.nl"}, "bestelling@bakkerij.nl"),
        ]
        for velden, verwacht in gevallen:
            with self.subTest(velden=velden):
                self.tenant.sender_domain = ""
                self.tenant.mailgun_domain = ""
                self.tenant.domain = ""
                for naam, waarde in velden.items():
                    setattr(self.tenant, naam, waarde)
                self.assertEqual(self.tenant.afzender_naam, "")
                self.assertEqual(self.tenant.afzender_lokaal, "")
                self.assertEqual(_get_from_email(self.tenant), verwacht)

    @override_settings(DEFAULT_FROM_EMAIL="noreply@example.com")
    def test_snapshot_zonder_domein(self) -> None:
        self.tenant.sender_domain = ""
        self.tenant.mailgun_domain = ""
        self.tenant.domain = ""
        self.assertEqual(_get_from_email(self.tenant), "noreply@example.com")

    def test_afzender_met_naam_en_lokaal_deel(self) -> None:
        self.tenant.sender_domain = "winkelhoekje.example"
        self.tenant.afzender_naam = "Jan van Winkel Hoekje"
        self.tenant.afzender_lokaal = "jan"
        self.assertEqual(
            _get_from_email(self.tenant), "Jan van Winkel Hoekje <jan@winkelhoekje.example>"
        )

    def test_alleen_lokaal_deel(self) -> None:
        self.tenant.sender_domain = "mg.winkelhoekje.example"
        self.tenant.afzender_lokaal = "jan"
        self.assertEqual(_get_from_email(self.tenant), "jan@winkelhoekje.example")

    def test_alleen_naam(self) -> None:
        self.tenant.sender_domain = "winkelhoekje.example"
        self.tenant.afzender_naam = "Jan van Winkel Hoekje"
        self.assertEqual(
            _get_from_email(self.tenant), "Jan van Winkel Hoekje <bestelling@winkelhoekje.example>"
        )

    def test_afzender_zonder_sender_domain_genegeerd(self) -> None:
        """Geen eigen verzenddomein: nooit jan@ op een gedeeld of afgeleid domein."""
        self.tenant.sender_domain = ""
        self.tenant.mailgun_domain = "mg.madeflow.nl"
        self.tenant.afzender_naam = "Jan van Winkel Hoekje"
        self.tenant.afzender_lokaal = "jan"
        self.assertEqual(_get_from_email(self.tenant), "bestelling@madeflow.nl")

    @override_settings(SHARED_SENDER_DOMAIN="madeflow.nl")
    def test_afzender_op_gedeeld_verzenddomein_genegeerd(self) -> None:
        """provision_tenant zet sender_domain op het gedeelde domein: nooit jan@madeflow.nl."""
        for gedeeld in ["madeflow.nl", "mg.madeflow.nl", "MadeFlow.nl"]:
            with self.subTest(sender_domain=gedeeld):
                self.tenant.sender_domain = gedeeld
                self.tenant.afzender_naam = "Jan van Winkel Hoekje"
                self.tenant.afzender_lokaal = "jan"
                self.assertEqual(_get_from_email(self.tenant).lower(), "bestelling@madeflow.nl")

    def test_regeleinde_aan_het_eind_valt_ook_terug(self) -> None:
        self.tenant.sender_domain = "winkelhoekje.example"
        for naam, lokaal in [("Jan\n", "jan"), ("Jan", "jan\n")]:
            with self.subTest(naam=repr(naam), lokaal=repr(lokaal)):
                self.tenant.afzender_naam = naam
                self.tenant.afzender_lokaal = lokaal
                self.assertEqual(_get_from_email(self.tenant), "bestelling@winkelhoekje.example")

    def test_ongeldige_waarden_in_db_vallen_terug(self) -> None:
        """Buiten de admin om opgeslagen rommel: fail-closed naar bestelling@ zonder naam."""
        self.tenant.sender_domain = "winkelhoekje.example"
        self.tenant.afzender_naam = "Jan\r\nBcc: x@evil.nl"
        self.tenant.afzender_lokaal = "Jan@evil"
        self.assertEqual(_get_from_email(self.tenant), "bestelling@winkelhoekje.example")

    def test_model_validatie_weigert_ongeldig_lokaal_deel(self) -> None:
        for fout in ["jan@x", "jan de", "Jan", "jan!", "jan\n"]:
            with self.subTest(lokaal=fout):
                self.tenant.afzender_lokaal = fout
                with self.assertRaises(ValidationError) as ctx:
                    self.tenant.full_clean()
                self.assertIn("afzender_lokaal", ctx.exception.message_dict)

    def test_model_validatie_weigert_regeleinde_in_naam(self) -> None:
        for fout in ["Jan\nBcc: x@evil.nl", "Jan\r", "Jan\x00", "Jan\n"]:
            with self.subTest(naam=repr(fout)):
                self.tenant.afzender_naam = fout
                with self.assertRaises(ValidationError) as ctx:
                    self.tenant.full_clean()
                self.assertIn("afzender_naam", ctx.exception.message_dict)

    def test_model_validatie_accepteert_geldige_afzender(self) -> None:
        self.tenant.afzender_naam = "Jan van Winkel Hoekje"
        self.tenant.afzender_lokaal = "jan.hoekje_1-a"
        self.tenant.full_clean()
