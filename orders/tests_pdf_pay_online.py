"""Tests voor de sectie "Betalen" op de factuur-PDF (kaarten per betaalroute).

Twee kanten: de QR-helper levert een echte, deterministische PNG met exact de
betaalpagina-URL erin, en de PDF-context toont het blok alleen als er echt een
online route open staat.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

from core.test_base import MadeFlowTestCase
from orders.invoice_context import _build_pay_page_context
from orders.models import Invoice
from orders.pdf.qr import qr_png_bytes
from orders.services.invoice_pay_page import build_invoice_pay_url
from payments.models import TenantPaymentSettings

_PNG_HEADER = b"\x89PNG\r\n\x1a\n"
_MOLLIE_LINK = "https://payment-link.mollie.com/payment/abc/"


class QrPngBytesTests(MadeFlowTestCase):
    """De QR is een echte PNG en bevat precies de meegegeven URL."""

    def test_levert_een_geldige_png(self) -> None:
        data = qr_png_bytes("https://bakker.nl/betaal/f/abc/")

        self.assertTrue(data.startswith(_PNG_HEADER))
        self.assertGreater(len(data), 100)

    def test_zelfde_url_geeft_zelfde_bytes(self) -> None:
        """Deterministisch, anders wordt de golden-sample-vergelijking flaky."""
        url = "https://bakker.nl/betaal/f/abc/"

        self.assertEqual(qr_png_bytes(url), qr_png_bytes(url))

    def test_andere_url_geeft_andere_bytes(self) -> None:
        eerste = qr_png_bytes("https://bakker.nl/betaal/f/aaa/")
        tweede = qr_png_bytes("https://bakker.nl/betaal/f/bbb/")

        self.assertNotEqual(eerste, tweede)

    def test_qr_decodeert_naar_de_url(self) -> None:
        """Bewijs dat er echt de betaalpagina in zit, niet zomaar een plaatje."""
        import io

        import segno

        url = "https://bakker.nl/betaal/f/deadbeef/"
        buffer = io.BytesIO()
        segno.make(url, error="m").save(buffer, kind="png", scale=4, border=1)

        self.assertEqual(qr_png_bytes(url), buffer.getvalue())


class PayPageContextTests(MadeFlowTestCase):
    """Wanneer het blok op de PDF verschijnt, en met welke methodes."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.domain = "bestellen.testbakker.nl"
        self.tenant.save(update_fields=["domain"])

    def _invoice(self, number: str = "MF-2026-0700", **kwargs: object) -> Invoice:
        return Invoice.objects.create(
            tenant=self.tenant,
            invoice_number=number,
            invoice_date=date(2026, 7, 1),
            due_date=date(2026, 7, 15),
            total_excl_vat=Decimal("87.50"),
            total_vat=Decimal("0.00"),
            total_incl_vat=Decimal("87.50"),
            **kwargs,
        )

    def _enable_bitcoin(self) -> None:
        self.tenant.bitcoin_enabled = True
        self.tenant.save(update_fields=["bitcoin_enabled"])
        settings_obj, _ = TenantPaymentSettings.objects.get_or_create(tenant=self.tenant)
        settings_obj.btcpay_server_url = "https://btcpay.example.nl"
        settings_obj.btcpay_store_id = "store123"
        settings_obj.btcpay_api_key = "token_abc"
        settings_obj.btcpay_webhook_secret = "whsec_xyz"
        settings_obj.save()

    def test_alleen_mollie_noemt_alleen_ideal(self) -> None:
        invoice = self._invoice(payment_link_url=_MOLLIE_LINK)

        ctx = _build_pay_page_context(invoice)

        self.assertEqual(ctx["pay_page_url"], build_invoice_pay_url(invoice))
        self.assertEqual(ctx["pay_page_methods"], "iDEAL")
        self.assertEqual(ctx["pay_ideal_url"], build_invoice_pay_url(invoice) + "?methode=ideal")
        self.assertEqual(ctx["pay_bitcoin_url"], "")

    def test_beide_methodes_worden_benoemd(self) -> None:
        self._enable_bitcoin()
        invoice = self._invoice(number="MF-2026-0701", payment_link_url=_MOLLIE_LINK)

        ctx = _build_pay_page_context(invoice)

        self.assertEqual(ctx["pay_page_methods"], "iDEAL of Bitcoin")
        self.assertTrue(ctx["pay_bitcoin_url"].endswith("?methode=bitcoin"))

    def test_alleen_bitcoin_belooft_geen_ideal(self) -> None:
        """Zonder Mollie-link mag de PDF geen iDEAL beloven."""
        self._enable_bitcoin()
        invoice = self._invoice(number="MF-2026-0702")

        ctx = _build_pay_page_context(invoice)

        self.assertEqual(ctx["pay_page_methods"], "Bitcoin")

    def test_geen_enkele_route_geeft_geen_blok(self) -> None:
        """Geen Mollie-link en geen bitcoin: PDF blijft zoals hij was."""
        invoice = self._invoice(number="MF-2026-0703")

        ctx = _build_pay_page_context(invoice)

        self.assertEqual(ctx["pay_page_url"], "")
        self.assertEqual(ctx["pay_page_methods"], "")

    def test_betaalde_factuur_geeft_geen_blok(self) -> None:
        self._enable_bitcoin()
        invoice = self._invoice(number="MF-2026-0704", payment_link_url=_MOLLIE_LINK, is_paid=True)

        ctx = _build_pay_page_context(invoice)

        self.assertEqual(ctx["pay_page_url"], "")

    def test_creditnota_geeft_geen_blok(self) -> None:
        self._enable_bitcoin()
        invoice = self._invoice(
            number="MF-2026-C700", payment_link_url=_MOLLIE_LINK, is_credit_note=True
        )

        ctx = _build_pay_page_context(invoice)

        self.assertEqual(ctx["pay_page_url"], "")


class PayOnlineBlockRenderTests(MadeFlowTestCase):
    """Rendert de echte PDF-story, niet alleen de context.

    De contexttests hierboven misten dat het online-blok binnen de
    betaalinstructie zat en dus wegviel bij een tenant zonder IBAN.
    """

    def _context(
        self, *, iban: str, url: str = "https://bakker.nl/betaal/f/abc/"
    ) -> dict[str, Any]:
        return {
            "payment_status_display": "Open",
            "payment_is_paid": False,
            "total_incl_vat": "87.50",
            "legal_iban": iban,
            "bank_account_display": "Bakkerij Test",
            "invoice_number": "MF-2026-0800",
            "due_date": date(2026, 11, 17),
            "pay_page_url": url,
            "pay_page_methods": "iDEAL of Bitcoin" if url else "",
            "pay_ideal_url": f"{url}?methode=ideal" if url else "",
            "pay_bitcoin_url": f"{url}?methode=bitcoin" if url else "",
        }

    def _render(self, context: dict[str, Any]) -> str:
        from reportlab.lib.units import mm

        from orders.pdf.invoice_reportlab import _build_payment_instruction
        from orders.pdf.shared import load_colors

        blok = _build_payment_instruction(context, 170 * mm, load_colors(self.tenant))
        if blok is None:
            return ""
        return _flatten(blok)

    def test_zonder_iban_blijven_de_online_kaarten_staan(self) -> None:
        """De bakker die juist op online leunt mag geen leeg blok krijgen."""
        tekst = self._render(self._context(iban=""))

        self.assertIn("Scan met je bankapp", tekst)
        self.assertIn("Bitcoin of Lightning", tekst)
        self.assertNotIn("Overmaken", tekst)

    def test_met_iban_staan_alle_drie_de_kaarten(self) -> None:
        tekst = self._render(self._context(iban="NL91ABNA0417164300"))

        self.assertIn("Overmaken", tekst)
        self.assertIn("NL91 ABNA 0417 1643 00", tekst)
        self.assertIn("MF-2026-0800", tekst)
        self.assertIn("Scan met je bankapp", tekst)
        self.assertIn("Bitcoin of Lightning", tekst)
        self.assertIn("17 november 2026", tekst)

    def test_geen_melding_nieuw_rekeningnummer_meer(self) -> None:
        """De tijdelijke IBAN-melding is weg, ook voor de bakkerij waar hij gold."""
        self.tenant.slug = "korenschoof"
        context = {**self._context(iban="NL91ABNA0417164300"), "tenant": self.tenant}

        tekst = self._render(context)

        self.assertNotIn("rekeningnummer", tekst.lower())

    def test_alleen_ideal_geeft_geen_bitcoin_kaart(self) -> None:
        context = {**self._context(iban="NL91ABNA0417164300"), "pay_bitcoin_url": ""}

        tekst = self._render(context)

        self.assertIn("Scan met je bankapp", tekst)
        self.assertNotIn("Bitcoin of Lightning", tekst)

    def test_zonder_iban_en_zonder_route_geen_blok(self) -> None:
        blok = self._render(self._context(iban="", url=""))

        self.assertEqual(blok, "")

    def test_creditfactuur_krijgt_terugbetaal_regel_geen_betaalinstructie(self) -> None:
        context: dict[str, Any] = {
            **self._context(iban="NL91ABNA0417164300", url=""),
            "is_credit_note": True,
            "payment_status_display": "",
        }
        tekst = self._render(context)

        self.assertIn("Dit bedrag storten wij terug op je rekening.", tekst)
        self.assertNotIn("Overmaken", tekst)
        self.assertNotIn("NL91", tekst)

    def test_alleen_iban_zonder_online_route(self) -> None:
        tekst = self._render(self._context(iban="NL91ABNA0417164300", url=""))

        self.assertIn("Overmaken", tekst)
        self.assertNotIn("Scan", tekst)

    def test_betaalde_factuur_geen_sectie(self) -> None:
        context = {
            **self._context(iban="NL91ABNA0417164300"),
            "payment_status_display": "Betaald",
            "payment_is_paid": True,
        }

        self.assertEqual(self._render(context), "")


class QrMetLogoTests(MadeFlowTestCase):
    """QR met logo in het midden: echte PNG, deterministisch, foutcorrectie H."""

    def test_levert_een_geldige_png(self) -> None:
        from orders.pdf.pay_section import BITCOIN_MARK
        from orders.pdf.qr import qr_png_bytes_met_logo

        data = qr_png_bytes_met_logo(
            "https://bakker.nl/betaal/f/abc/?methode=bitcoin", str(BITCOIN_MARK)
        )

        self.assertTrue(data.startswith(_PNG_HEADER))

    def test_zelfde_invoer_geeft_zelfde_bytes(self) -> None:
        from orders.pdf.pay_section import IDEAL_MARK
        from orders.pdf.qr import qr_png_bytes_met_logo

        url = "https://bakker.nl/betaal/f/abc/?methode=ideal"
        self.assertEqual(
            qr_png_bytes_met_logo(url, str(IDEAL_MARK)), qr_png_bytes_met_logo(url, str(IDEAL_MARK))
        )

    def test_logo_bestanden_bestaan(self) -> None:
        from orders.pdf import pay_section

        for pad in (
            pay_section.IDEAL_WERO_LOGO,
            pay_section.IDEAL_MARK,
            pay_section.BITCOIN_LOGO,
            pay_section.BITCOIN_MARK,
        ):
            self.assertTrue(pad.is_file(), pad)


def _flatten(flowable: object) -> str:
    """Haal alle Paragraph-tekst uit een (geneste) ReportLab-tabel."""
    from reportlab.platypus import Paragraph, Table

    if isinstance(flowable, Paragraph):
        return str(flowable.text)
    if isinstance(flowable, Table):
        delen = []
        for rij in flowable._cellvalues:
            for cel in rij:
                delen.append(_flatten(cel))
        return " ".join(delen)
    return ""
