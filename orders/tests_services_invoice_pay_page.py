"""Tests voor orders.services.invoice_pay_page (URL naar de betaalpagina).

De URL moet zonder request-context en zonder externe call te bouwen zijn: de
mail-queue-renderer mag geen netwerk op, en de PDF wordt in een cron gemaakt.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from django.test import override_settings

from core.test_base import MadeFlowTestCase
from orders.models import Invoice
from orders.services.invoice_pay_page import (
    build_invoice_pay_url,
    invoice_pay_page_available,
    invoice_pay_path,
)


class InvoicePayUrlTests(MadeFlowTestCase):
    """De URL staat op de shop-host van de eigen tenant."""

    def _invoice(self, number: str = "MF-2026-0500", **kwargs: object) -> Invoice:
        return Invoice.objects.create(
            tenant=self.tenant,
            invoice_number=number,
            invoice_date=date(2026, 7, 1),
            due_date=date(2026, 7, 15),
            total_excl_vat=Decimal("50.00"),
            total_vat=Decimal("0.00"),
            total_incl_vat=Decimal("50.00"),
            **kwargs,
        )

    def test_pad_bevat_token(self) -> None:
        invoice = self._invoice()
        self.assertEqual(invoice_pay_path(invoice), f"/betaal/f/{invoice.pay_token}/")

    def test_url_gebruikt_eigen_shop_domein(self) -> None:
        """Nooit de platform-URL als de tenant een eigen domein heeft."""
        self.tenant.domain = "bestellen.testbakker.nl"
        self.tenant.save(update_fields=["domain"])
        invoice = self._invoice(number="MF-2026-0501")

        url = build_invoice_pay_url(invoice)

        self.assertEqual(
            url, f"https://{self.tenant.get_shop_domain()}/betaal/f/{invoice.pay_token}/"
        )

    @override_settings(SITE_URL="https://backoffice.madeflow.nl/")
    def test_zonder_eigen_domein_de_shop_host_niet_de_backoffice(self) -> None:
        """Regressie: SITE_URL is de BACKOFFICE-host, daar bestaat de route niet.

        Gevonden op de feature-server: de link in de mail gaf 404 omdat een
        tenant zonder eigen domein op settings.SITE_URL terugviel in plaats van
        op de staging-shop-host.
        """
        self.tenant.domain = ""
        self.tenant.save(update_fields=["domain"])
        invoice = self._invoice(number="MF-2026-0502")

        url = build_invoice_pay_url(invoice)

        self.assertEqual(
            url, f"https://{self.tenant.get_staging_shop_domain()}/betaal/f/{invoice.pay_token}/"
        )
        self.assertNotIn("backoffice", url)


class InvoicePayPageAvailableTests(MadeFlowTestCase):
    """Wanneer heeft een factuur een zinvolle betaalpagina?"""

    def _invoice(self, number: str, **kwargs: object) -> Invoice:
        return Invoice.objects.create(
            tenant=self.tenant,
            invoice_number=number,
            invoice_date=date(2026, 7, 1),
            due_date=date(2026, 7, 15),
            total_excl_vat=Decimal("50.00"),
            total_vat=Decimal("0.00"),
            total_incl_vat=Decimal("50.00"),
            **kwargs,
        )

    def test_open_factuur_heeft_betaalpagina(self) -> None:
        self.assertTrue(invoice_pay_page_available(self._invoice("MF-2026-0510")))

    def test_betaalde_factuur_niet(self) -> None:
        self.assertFalse(invoice_pay_page_available(self._invoice("MF-2026-0511", is_paid=True)))

    def test_creditnota_niet(self) -> None:
        credit = self._invoice("MF-2026-C510", is_credit_note=True)
        self.assertFalse(invoice_pay_page_available(credit))

    def test_zonder_token_niet(self) -> None:
        """Data van vóór de token-migratie levert geen URL op (fail-closed)."""
        invoice = self._invoice("MF-2026-0512")
        Invoice.objects.filter(pk=invoice.pk).update(pay_token="")
        invoice.refresh_from_db()

        self.assertFalse(invoice_pay_page_available(invoice))
