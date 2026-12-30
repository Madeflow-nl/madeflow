"""Eén Mollie-betaallink per factuur in de factuurrun (21 dec 2026, KRS-2026-0189).

``_plan_betaallink`` maakt de link na de commit op een vers object; de run stuurde daarna
het oude object (zonder link) naar de mail, en ``create_invoice_payment_link`` maakte een
tweede link die de eerste overschreef.
"""

from __future__ import annotations

from unittest.mock import patch

from orders.models import Invoice
from orders.tests_services_factuurrun_bewaking import FactuurrunTestBase, _mollie_client


class EenBetaallinkTest(FactuurrunTestBase):
    def test_run_maakt_per_factuur_een_mollie_link(self) -> None:
        self._run(kill_bij_versturen=False)

        # Twee facturen, twee links; op 21 dec waren het er twee voor één factuur.
        self.assertEqual(len(self.links), 2)
        ids = set(Invoice.objects.values_list("mollie_payment_link_id", flat=True))
        self.assertEqual(ids, set(self.links))

    def test_verouderd_object_hergebruikt_de_link_uit_de_database(self) -> None:
        from orders.services.invoice_email import create_invoice_payment_link

        self._run(kill_bij_versturen=False)
        factuur = Invoice.objects.first()
        assert factuur is not None
        oud = Invoice.objects.get(pk=factuur.pk)
        oud.payment_link_url = ""  # zoals het object dat de run vasthield
        with patch("mollie.api.client.Client", _mollie_client(self.links)):
            url = create_invoice_payment_link(oud)
        self.assertEqual(url, factuur.payment_link_url)
        self.assertEqual(len(self.links), 2)
