"""Factuurrun die halverwege sterft (21 dec 2026) en de dubbele Mollie-betaallink.

Nagebootst scenario: twee klanten op rekening met automatisch versturen staan vandaag aan
de beurt. De run maakt de eerste factuur, krijgt de betaallink en wordt dan door de kernel
afgeschoten (OOM, SIGKILL). In-proces is een SIGKILL niet na te doen; een BaseException die
geen enkel ``except Exception`` vangt, laat de database in dezelfde staat achter (factuur
gecommit, geen pdf, niet verstuurd, tweede klant niet gefactureerd, datums niet
doorgeschoven). De echte kill van het proces en de rc 137 staan in
``tests/test_cron_stapeling.py``.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, time
from io import StringIO
from typing import Any
from unittest.mock import MagicMock, patch

from django.core.management import call_command

from accounts.models import CustomerAccount
from alerts.models import Alert
from customers.models import Customer
from orders.models import Invoice
from orders.services.factuurrun_bewaking import ALERT_TYPE
from orders.tests_generate_invoices import GenerateInvoicesTestBase


class _Kill(BaseException):
    """Staat in voor de SIGKILL: geen ``except Exception`` in de run vangt hem."""


def _mollie_client(teller: list[str]) -> MagicMock:
    def maak(_payload: dict[str, Any]) -> dict[str, Any]:
        teller.append(f"pl_{len(teller) + 1}")
        return {
            "id": teller[-1],
            "_links": {"paymentLink": {"href": f"https://paymentlink.mollie.com/{teller[-1]}"}},
        }

    client = MagicMock()
    client.payment_links.create.side_effect = maak
    return MagicMock(return_value=client)


def _direct_na_commit(fn: Any, *args: Any, **kwargs: Any) -> None:
    # Productie draait in autocommit: on_commit vuurt direct na het atomic-blok van de
    # factuur, dus vóór het versturen. In TestCase zou hij pas aan het eind vuren.
    fn()


class FactuurrunTestBase(GenerateInvoicesTestBase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.auto_send_invoices = True
        self.tenant.mollie_api_key = "test_dummy"
        self.tenant.save()
        self.account.auto_send_invoice = True
        self.account.save(update_fields=["auto_send_invoice"])
        self.klant2 = Customer.objects.create(
            tenant=self.tenant, name="Boer Wout", email="wout@example.com"
        )
        self.account2 = CustomerAccount.objects.create(
            user=self._create_user("sil"),
            customer=self.klant2,
            tenant=self.tenant,
            is_active=True,
            allows_on_account=True,
            invoice_frequency="biweekly",
            next_invoice_date=date.today(),
            auto_send_invoice=True,
        )
        self._create_completed_order()
        self._create_completed_order(customer=self.klant2)
        self.links: list[str] = []

    def _run(self, *, kill_bij_versturen: bool) -> None:
        def versturen(invoice: Invoice, countdown: int = 0) -> bool:
            # Het echte cronpad tot en met de betaallink; daarna de kill (zoals om 07:00:26).
            from orders.services.invoice_email import create_invoice_payment_link

            create_invoice_payment_link(invoice)
            if kill_bij_versturen:
                raise _Kill
            Invoice.objects.filter(pk=invoice.pk).update(pdf_file="invoices/pdf/x.pdf")
            return True

        with (
            patch("mollie.api.client.Client", _mollie_client(self.links)),
            patch("django.db.transaction.on_commit", side_effect=_direct_na_commit),
            patch("orders.services.invoice_email.enqueue_invoice_email", side_effect=versturen),
        ):
            call_command("generate_invoices", stdout=StringIO(), stderr=StringIO())

    def _zet_in_run_uur(self) -> None:
        # De factuur ontstond om 06:00 UTC, zoals in de echte run.
        moment = datetime.combine(date.today(), time(6, 0, 24), tzinfo=UTC)
        Invoice.objects.filter(tenant=self.tenant).update(created_at=moment)


class AfgebrokenRunTest(FactuurrunTestBase):
    def test_kill_laat_halve_run_achter_en_melding_vangt_hem(self) -> None:
        with self.assertRaises(_Kill):
            self._run(kill_bij_versturen=True)

        # De staat van 21 dec: één factuur zonder pdf en niet verstuurd, de rest blijft liggen.
        factuur = Invoice.objects.get(tenant=self.tenant)
        self.assertFalse(factuur.pdf_file)
        self.assertIsNone(factuur.sent_at)
        achtergebleven = CustomerAccount.objects.filter(
            tenant=self.tenant, next_invoice_date__lte=date.today()
        ).count()
        self.assertEqual(achtergebleven, 2)
        self._zet_in_run_uur()

        with (
            patch("orders.services.factuurrun_bewaking.sentry_sdk") as sentry,
            patch("core.services.planning.sentry_sdk"),
            patch("notifications.services.send_email") as mail,
            self.settings(PLATFORM_DIGEST_EMAIL="platform@example.com"),
        ):
            out = StringIO()
            call_command("meld_cron_afgebroken", "--rc", "137", "generate_invoices", stdout=out)

        alert = Alert.objects.get(tenant=self.tenant, alert_type=ALERT_TYPE)
        self.assertIn(factuur.invoice_number, alert.message)
        self.assertIn("Boer Wout", alert.message)
        self.assertIn("signaal 9", alert.message)
        sentry.capture_message.assert_called_once()
        mail.assert_called_once()
        self.assertEqual(mail.call_args.kwargs["email_type"], "platform_cron_alert")
        self.assertIn("achterstand=1", out.getvalue())

    def test_controle_na_de_run_meldt_ook_zonder_wrapper_en_maar_een_keer(self) -> None:
        with self.assertRaises(_Kill):
            self._run(kill_bij_versturen=True)
        self._zet_in_run_uur()

        with patch("orders.services.factuurrun_bewaking.sentry_sdk"):
            call_command("controleer_factuurrun", stdout=StringIO())
            call_command("controleer_factuurrun", stdout=StringIO())

        self.assertEqual(Alert.objects.filter(tenant=self.tenant, alert_type=ALERT_TYPE).count(), 1)

    def test_afgemaakte_run_geeft_geen_melding(self) -> None:
        self._run(kill_bij_versturen=False)
        self._zet_in_run_uur()

        out = StringIO()
        with patch("orders.services.factuurrun_bewaking.sentry_sdk") as sentry:
            call_command("controleer_factuurrun", stdout=out)

        self.assertIn("tenants_met_achterstand=0", out.getvalue())
        self.assertFalse(Alert.objects.filter(alert_type=ALERT_TYPE).exists())
        sentry.capture_message.assert_not_called()

    def test_concept_later_op_de_dag_is_geen_achterstand(self) -> None:
        self._run(kill_bij_versturen=False)
        # Handmatig concept om 14:00 UTC, nog zonder pdf: hoort niet bij de run.
        Invoice.objects.filter(tenant=self.tenant).update(
            created_at=datetime.combine(date.today(), time(14), tzinfo=UTC),
            pdf_file="",
            sent_at=None,
        )
        with patch("orders.services.factuurrun_bewaking.sentry_sdk"):
            call_command("controleer_factuurrun", stdout=StringIO())
        self.assertFalse(Alert.objects.filter(alert_type=ALERT_TYPE).exists())

    def test_andere_taak_alleen_platformmelding(self) -> None:
        with (
            patch("core.services.planning.sentry_sdk") as sentry,
            patch("notifications.services.send_email") as mail,
            self.settings(PLATFORM_DIGEST_EMAIL="platform@example.com"),
        ):
            call_command(
                "meld_cron_afgebroken", "--rc", "124", "send_order_reminders", stdout=StringIO()
            )
        sentry.capture_message.assert_called_once()
        self.assertIn("tijdslimiet", sentry.capture_message.call_args.args[0])
        mail.assert_called_once()
        self.assertFalse(Alert.objects.filter(alert_type=ALERT_TYPE).exists())


class ServiceTest(FactuurrunTestBase):
    """De servicefuncties los: achterstand, meld_achterstand en stuur_platformmail."""

    def test_achterstand_noemt_klanten_en_halve_facturen(self) -> None:
        from orders.services.factuurrun_bewaking import achterstand

        with self.assertRaises(_Kill):
            self._run(kill_bij_versturen=True)
        self._zet_in_run_uur()
        a = achterstand(self.tenant, date.today())
        self.assertEqual(sorted(a.klanten), ["Boer Wout", "Hotel de Zon"])
        self.assertEqual(len(a.facturen), 1)
        self.assertFalse(a.leeg)

    def test_meld_achterstand_leeg_bij_afgemaakte_run(self) -> None:
        from orders.services.factuurrun_bewaking import meld_achterstand

        self._run(kill_bij_versturen=False)
        with patch("orders.services.factuurrun_bewaking.sentry_sdk"):
            self.assertEqual(meld_achterstand("test"), [])

    def test_stuur_platformmail_zonder_ontvanger_stuurt_niets(self) -> None:
        from orders.services.factuurrun_bewaking import stuur_platformmail

        with (
            patch("notifications.services.send_email") as mail,
            self.settings(PLATFORM_DIGEST_EMAIL=""),
        ):
            stuur_platformmail("onderwerp", ["regel"])
        mail.assert_not_called()

    def test_stuur_platformmail_mailfout_crasht_niet(self) -> None:
        from orders.services.factuurrun_bewaking import stuur_platformmail

        with (
            patch("notifications.services.send_email", side_effect=RuntimeError) as mail,
            self.settings(PLATFORM_DIGEST_EMAIL="platform@example.com"),
        ):
            stuur_platformmail("onderwerp", ["regel"])
        mail.assert_called_once()
