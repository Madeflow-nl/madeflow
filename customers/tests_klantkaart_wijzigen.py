"""Klantkaart: knop Wijzigen bij een lopende vaste bestelling (COMMIT_10).

Opent dezelfde wijzig-modal als /herhalingen/ (`_wijzig_schil.html`,
`recurringWijzigSchil()`); een aanvraag die nog op bevestiging wacht heeft geen knop.
"""

from __future__ import annotations

from django.urls import reverse

from payments.models import DirectDebitMandate
from recurring_orders.models import OrderSchedule
from recurring_orders.tests_template_edit import _BaseTemplateEditTestCase


class KlantkaartWijzigenTests(_BaseTemplateEditTestCase):
    def _html(self) -> str:
        response = self.client.get(reverse("customers:detail", args=[self.customer.pk]))
        self.assertEqual(response.status_code, 200)
        return response.content.decode()

    def test_lopende_afspraak_heeft_wijzigen(self) -> None:
        html = self._html()

        self.assertIn(f'@click="openWijzig({self.schedule.pk})"', html)
        self.assertIn("recurringWijzigSchil()", html)
        self.assertIn("rec-wijzig-overlay", html)
        # Telefoonweergave (de desktop-tabel verbergt zich onder 768px): zelfde knop.
        self.assertIn('class="rec-klant-mobiel"', html)
        self.assertEqual(html.count(f'@click="openWijzig({self.schedule.pk})"'), 2)

    def test_wachtende_aanvraag_heeft_geen_wijzigen(self) -> None:
        OrderSchedule.objects.filter(pk=self.schedule.pk).update(
            is_active=False, awaiting_confirmation=True
        )

        html = self._html()

        self.assertNotIn(f'@click="openWijzig({self.schedule.pk})"', html)

    def test_telefoonlijst_toont_ingetrokken_machtiging(self) -> None:
        """Koude blik 3 okt: de telefoonlijst liet incasso en machtiging weg."""
        DirectDebitMandate.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status=DirectDebitMandate.STATUS_REVOKED,
            mollie_mandate_id="mdt_ingetrokken",
        )

        html = self._html()

        # Eén keer in de tabel, één keer in de telefoonlijst.
        self.assertEqual(html.count("Machtiging ingetrokken</span>"), 2)
