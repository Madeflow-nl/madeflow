"""Tests for invoice email templates (factuur, credit note, herinnering)."""

from __future__ import annotations

from typing import Any

from django.template.loader import render_to_string
from django.test import TestCase


def _base_context() -> dict[str, Any]:
    """Minimal context with K5 tokens for email templates."""
    return {
        "subject": "Test",
        "preheader": "",
        "accent": "#c9a961",
        "accent_light": "#e8d9a8",
        "bg": "#f5f0e8",
        "bg_light": "#faf8f4",
        "bg_dark": "#e8e0d0",
        "text": "#2d2a26",
        "text_light": "#6b6560",
        "text_accent": "#1a1816",
        "button": "#c9a961",
        "button_hover": "#b89850",
        "button_text": "#ffffff",
        "border": "#d4cdc0",
        "border_light": "#e8e2d8",
        "success": "#6b8e5a",
        "warning": "#d4a574",
        "danger": "#c17a6b",
        "success_tint": "#eef3eb",
        "warning_tint": "#faf3ec",
        "danger_tint": "#f8efed",
        "font_heading": "Georgia, serif",
        "font_heading_style": "normal",
        "font_body": "sans-serif",
        "bakkerij_naam": "Test Bakkerij",
        "tenant_address": "",
        "tenant_city": "",
        "contact_phone": "",
        "contact_email": "",
        "logo_url": "",
    }


def _invoice_context(**overrides: Any) -> dict[str, Any]:
    """Context for invoice email."""
    ctx = _base_context()
    ctx.update(
        {
            "klantnaam": "Jan Bakker",
            "invoice_number": "MF-2026-0001",
            "total_incl_vat": "109.00",
            "due_date": "15 april 2026",
            "payment_link_url": "",
            "pay_button_url": "",
            "bank_iban": "",
            "bank_account_name": "",
        }
    )
    ctx.update(overrides)
    return ctx


def _credit_context(**overrides: Any) -> dict[str, Any]:
    """Context for credit note email."""
    ctx = _base_context()
    ctx.update(
        {
            "klantnaam": "Jan Bakker",
            "original_number": "MF-2026-0001",
            "credit_note_number": "CN-2026-0001",
            "correction_lines": [],
        }
    )
    ctx.update(overrides)
    return ctx


def _reminder_context(**overrides: Any) -> dict[str, Any]:
    """Context for invoice reminder email."""
    ctx = _base_context()
    ctx.update(
        {
            "klantnaam": "Jan Bakker",
            "invoice_number": "MF-2026-0001",
            "invoice_date": "16 maart 2026",
            "total_incl_vat": "109.00",
            "due_date": "15 april 2026",
            "days_overdue": "10",
            "reminder_count": 1,
            "reminder_stage": 1,
            "payment_link_url": "",
            "pay_button_url": "",
            "bank_iban": "",
            "bank_account_name": "",
        }
    )
    ctx.update(overrides)
    return ctx


class InvoiceEmailTemplateTests(TestCase):
    """Tests voor templates/emails/invoice_email.html."""

    def test_renders_basic(self) -> None:
        ctx = _invoice_context()
        html = render_to_string("emails/invoice_email.html", ctx)
        self.assertIn("MF-2026-0001", html)
        self.assertIn("Jan Bakker", html)
        self.assertIn("EUR 109,00", html)  # NL met komma (76T024, besluit 2a)

    def test_payment_link_shown_when_present(self) -> None:
        ctx = _invoice_context(pay_button_url="https://pay.example.com/123")
        html = render_to_string("emails/invoice_email.html", ctx)
        self.assertIn("Betaal direct", html)
        self.assertIn("https://pay.example.com/123", html)

    def test_payment_link_hidden_when_empty(self) -> None:
        ctx = _invoice_context(pay_button_url="")
        html = render_to_string("emails/invoice_email.html", ctx)
        self.assertNotIn("Betaal direct", html)

    def test_iban_shown_when_present(self) -> None:
        ctx = _invoice_context(bank_iban="NL91ABNA0417164300", bank_account_name="Bakkerij BV")
        html = render_to_string("emails/invoice_email.html", ctx)
        self.assertIn("NL91ABNA0417164300", html)
        self.assertIn("Bakkerij BV", html)
        self.assertIn("Betaalgegevens", html)

    def test_iban_hidden_when_empty(self) -> None:
        ctx = _invoice_context(bank_iban="")
        html = render_to_string("emails/invoice_email.html", ctx)
        self.assertNotIn("Betaalgegevens", html)

    def test_or_transfer_shown_when_both(self) -> None:
        ctx = _invoice_context(
            pay_button_url="https://pay.example.com/123",
            bank_iban="NL91ABNA0417164300",
        )
        html = render_to_string("emails/invoice_email.html", ctx)
        self.assertIn("Of maak het bedrag over", html)

    def test_plain_text_renders(self) -> None:
        ctx = _invoice_context(bank_iban="NL91ABNA0417164300")
        txt = render_to_string("emails/invoice_email.txt", ctx)
        self.assertIn("MF-2026-0001", txt)
        self.assertIn("NL91ABNA0417164300", txt)
        self.assertNotIn("<", txt)


class CreditNoteEmailTemplateTests(TestCase):
    """Tests voor templates/emails/credit_note_email.html."""

    def test_renders_basic(self) -> None:
        ctx = _credit_context()
        html = render_to_string("emails/credit_note_email.html", ctx)
        self.assertIn("MF-2026-0001", html)
        self.assertIn("CN-2026-0001", html)
        self.assertIn("correctie", html.lower())

    def test_correction_lines_shown(self) -> None:
        ctx = _credit_context(
            correction_lines=[
                {"description": "Brood retour", "amount": "-5.00"},
                {"description": "Taart aangepast", "amount": "-10.00"},
            ]
        )
        html = render_to_string("emails/credit_note_email.html", ctx)
        self.assertIn("Brood retour", html)
        self.assertIn("EUR -5,00", html)  # NL met komma (76T025, besluit 1a)
        self.assertIn("Gecrediteerde regels", html)

    def test_no_payment_button(self) -> None:
        ctx = _credit_context()
        html = render_to_string("emails/credit_note_email.html", ctx)
        self.assertNotIn("Betaal direct", html)

    def test_plain_text_renders(self) -> None:
        ctx = _credit_context(correction_lines=[{"description": "Retour", "amount": "-5.00"}])
        txt = render_to_string("emails/credit_note_email.txt", ctx)
        self.assertIn("MF-2026-0001", txt)
        self.assertIn("Retour", txt)
        self.assertNotIn("<", txt)


class CreditNoteRefundTextTests(TestCase):
    """De creditmail belooft terugstorten, nooit verrekenen (mockup creditfactuur_terugstorten)."""

    MOLLIE = (
        "Wij storten € 4,50 terug op de rekening waarmee je betaald hebt. "
        "Je hoeft hiervoor niets te doen."
    )
    MANUAL = "Wij maken € 22,00 binnenkort naar je over."
    OPEN = "Factuur MF-2026-0001 betaal je gewoon volledig."

    def _render(self, template: str, **ctx: Any) -> str:
        text = render_to_string(f"emails/credit_note_email.{template}", _credit_context(**ctx))
        return " ".join(text.replace("&euro;", "€").split())

    def test_mollie_variant(self) -> None:
        for template in ("html", "txt"):
            with self.subTest(template=template):
                text = self._render(
                    template,
                    refund_via_mollie=True,
                    credit_amount_display="4,50",
                    original_open=True,
                )
                self.assertIn(self.MOLLIE, text)
                self.assertNotIn(self.OPEN, text)

    def test_handmatig_met_open_origineel(self) -> None:
        for template in ("html", "txt"):
            with self.subTest(template=template):
                text = self._render(
                    template,
                    refund_via_mollie=False,
                    credit_amount_display="22,00",
                    original_open=True,
                )
                self.assertIn(self.MANUAL, text)
                self.assertIn(self.OPEN, text)

    def test_handmatig_met_betaald_origineel(self) -> None:
        text = self._render(
            "txt", refund_via_mollie=False, credit_amount_display="22,00", original_open=False
        )
        self.assertIn(self.MANUAL, text)
        self.assertNotIn(self.OPEN, text)

    def test_nooit_verrekenen_en_je_vorm(self) -> None:
        for template in ("html", "txt"):
            for mollie in (True, False):
                with self.subTest(template=template, mollie=mollie):
                    text = self._render(
                        template, refund_via_mollie=mollie, credit_amount_display="22,00"
                    )
                    self.assertNotIn("verreken", text.lower())
                    self.assertIn("Beste Jan Bakker,", text)
                    self.assertIn("Hierbij ontvang je creditfactuur CN-2026-0001", text)
                    # Alleen de eigen tekst; de gedeelde mail-footer is buiten scope.
                    body = text[text.index("Beste") : text.index("De creditfactuur zit als PDF")]
                    # Aanspreekvorm klantkant is "je" (besluit productowner 2026-11-17, 90C002).
                    for u_vorm in (" u ", " uw ", " U "):
                        self.assertNotIn(u_vorm, f" {body} ")


class InvoiceReminderEmailTemplateTests(TestCase):
    """Tests voor templates/emails/invoice_reminder.html."""

    def test_renders_basic(self) -> None:
        ctx = _reminder_context()
        html = render_to_string("emails/invoice_reminder.html", ctx)
        self.assertIn("MF-2026-0001", html)
        self.assertIn("10 dagen geleden verstreken", html)
        self.assertIn("Betalingsherinnering", html)

    def test_payment_link_shown_when_present(self) -> None:
        ctx = _reminder_context(pay_button_url="https://pay.example.com/456")
        html = render_to_string("emails/invoice_reminder.html", ctx)
        self.assertIn("Betaal direct", html)
        self.assertIn("https://pay.example.com/456", html)

    def test_iban_shown_when_present(self) -> None:
        ctx = _reminder_context(bank_iban="NL91ABNA0417164300")
        html = render_to_string("emails/invoice_reminder.html", ctx)
        self.assertIn("NL91ABNA0417164300", html)
        self.assertIn("Betaalgegevens", html)

    def test_iban_hidden_when_empty(self) -> None:
        ctx = _reminder_context(bank_iban="")
        html = render_to_string("emails/invoice_reminder.html", ctx)
        self.assertNotIn("Betaalgegevens", html)

    def test_crossing_payment_clause(self) -> None:
        """Elke herinnering erkent dat betaling en mail elkaar gekruist kunnen zijn."""
        ctx = _reminder_context()
        html = render_to_string("emails/invoice_reminder.html", ctx)
        self.assertIn("gekruist", html)

    def test_plain_text_renders(self) -> None:
        ctx = _reminder_context(bank_iban="NL91ABNA0417164300")
        txt = render_to_string("emails/invoice_reminder.txt", ctx)
        self.assertIn("MF-2026-0001", txt)
        self.assertIn("10 dagen geleden verstreken", txt)
        self.assertIn("gekruist", txt)
        self.assertNotIn("<", txt)

    def test_second_stage_is_more_urgent(self) -> None:
        ctx = _reminder_context(reminder_stage=2)
        html = render_to_string("emails/invoice_reminder.html", ctx)
        self.assertIn("Tweede betalingsherinnering", html)
        self.assertIn("al een herinnering", html)

    def test_dunning_stage_has_own_banner_and_term(self) -> None:
        ctx = _reminder_context(reminder_stage=3)
        html = render_to_string("emails/invoice_reminder.html", ctx)
        self.assertIn("Aanmaning", html)
        self.assertIn("binnen 14 dagen", html)
        self.assertIn("betalingsregeling", html)
        self.assertIn("deze aanmaning gekruist", html)

    def test_dunning_makes_no_legal_claims(self) -> None:
        """Geen incassokosten of vervolgstappen die niet waargemaakt worden."""
        ctx = _reminder_context(reminder_stage=3)
        html = render_to_string("emails/invoice_reminder.html", ctx)
        for phrase in ("incasso", "gerechtelijke", "rente", "uit handen"):
            self.assertNotIn(phrase, html.lower())
