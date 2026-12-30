"""Command ``aanvullende_factuur``: proefrun standaard, maken en mailen op verzoek (COMMIT_6)."""

from __future__ import annotations

from io import StringIO
from unittest.mock import MagicMock, patch

from django.core.management import CommandError, call_command

from orders.models import Invoice
from orders.services.aanvullende_factuur import maak_aanvullende_factuur, verstuur_en_boek
from orders.tests_services_aanvullende_factuur import AanvullendeFactuurBasis

LINK = "orders.services.invoice_email.create_invoice_payment_link"
MAIL = "orders.services.invoice_email.send_invoice_email"
SYNC = "orders.services.accounting_sync.sync_or_queue_invoice"


@patch(LINK)
class AanvullendeFactuurCommandTest(AanvullendeFactuurBasis):
    def _run(self, *extra: str) -> str:
        uit = StringIO()
        call_command(
            "aanvullende_factuur",
            self.order.order_number,
            "--tenant",
            self.tenant.slug,
            *extra,
            stdout=uit,
        )
        return uit.getvalue()

    def setUp(self) -> None:
        super().setUp()
        self.order.order_number = "TST-2026-0099"
        self.order.save(update_fields=["order_number"])
        self._regel(self.order, self.stol, 1, "10.09", "0.91")

    def test_proefrun_maakt_niets(self, _link: MagicMock) -> None:
        uit = self._run()
        self.assertIn("1 x Stol  11.00", uit)
        self.assertIn("Proefrun", uit)
        self.assertFalse(Invoice.objects.filter(aanvulling_op=self.factuur).exists())

    @patch(SYNC)
    @patch(MAIL)
    def test_uitvoeren_zonder_mail_boekt_wel(
        self, mail: MagicMock, sync: MagicMock, _link: MagicMock
    ) -> None:
        self._run("--uitvoeren")
        aanvulling = Invoice.objects.get(aanvulling_op=self.factuur)
        mail.assert_not_called()
        sync.assert_called_once_with(aanvulling)

    @patch(MAIL, return_value=True)
    def test_uitvoeren_met_mail(self, mail: MagicMock, _link: MagicMock) -> None:
        self._run("--uitvoeren", "--mail")
        mail.assert_called_once_with(Invoice.objects.get(aanvulling_op=self.factuur))

    def test_mail_zonder_uitvoeren_weigert(self, _link: MagicMock) -> None:
        with self.assertRaises(CommandError):
            self._run("--mail")

    def test_onbekende_bestelling_weigert(self, _link: MagicMock) -> None:
        with self.assertRaises(CommandError):
            call_command("aanvullende_factuur", "BESTAAT-NIET", "--tenant", self.tenant.slug)

    def test_tweede_keer_niets_meer(self, _link: MagicMock) -> None:
        with patch(SYNC):
            self._run("--uitvoeren")
        self.assertIn("niets bij besteld", self._run())

    @patch(SYNC)
    @patch(MAIL, return_value=False)
    def test_verstuur_en_boek_boekt_als_mail_mislukt(
        self, _mail: MagicMock, sync: MagicMock, _link: MagicMock
    ) -> None:
        aanvulling = maak_aanvullende_factuur(self.order)
        assert aanvulling is not None
        verstuur_en_boek(aanvulling)
        sync.assert_called_once_with(aanvulling)
