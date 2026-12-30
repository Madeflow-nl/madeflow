"""Domeinvalidatie volgt het ingestelde platformdomein (open-sourcevoorbereiding D5)."""

from __future__ import annotations

from django.core.exceptions import ValidationError
from django.test import SimpleTestCase, override_settings

from core.models.tenant import validate_domain_hostname


class ValidateDomainHostnameTests(SimpleTestCase):
    @override_settings(MADEFLOW_DOMAIN="platform.example")
    def test_subdomein_van_het_platform_geweigerd(self) -> None:
        with self.assertRaisesMessage(ValidationError, "platform.example-adres"):
            validate_domain_hostname("bakker.platform.example")
        with self.assertRaises(ValidationError):
            validate_domain_hostname("platform.example")

    @override_settings(MADEFLOW_DOMAIN="platform.example")
    def test_ander_domein_toegestaan(self) -> None:
        validate_domain_hostname("korenschoof.example")
        validate_domain_hostname("bakker.madeflow.nl")
