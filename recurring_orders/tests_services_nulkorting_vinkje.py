"""Kenmerk zonder_betaalweg_bedoeld alleen zonder rekening-vinkje (koude blik 4, B).

Met vinkje is er een betaalweg (de factuur), dus geen kenmerk; en het vinkje dat de
machtiging aanzet, wist het kenmerk net als het vinkje van de bakker.
"""

from __future__ import annotations

from recurring_orders.tests_services_nulkorting import _NulklantBron
from recurring_orders.tests_services_nulkorting_kenmerk import _kenmerk


class KenmerkEnVinkjeTests(_NulklantBron):
    def test_nulklant_met_rekening_vinkje_krijgt_geen_kenmerk(self) -> None:
        """Koude blik 4, B: met vinkje is er een betaalweg (de factuur)."""
        self.account.allows_on_account = True
        self.account.save(update_fields=["allows_on_account"])
        self.assertFalse(_kenmerk(self._maak()))

    def test_incasso_account_met_vinkje_wist_het_kenmerk(self) -> None:
        """Koude blik 4, B: ook het vinkje dat de machtiging aanzet, wist het kenmerk."""
        from payments.models import DirectDebitMandate
        from recurring_orders.services.mandate import ensure_customer_account_for_mandate

        schedule = self._maak()
        self.assertTrue(_kenmerk(schedule))
        mandate = DirectDebitMandate.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            schedule=schedule,
            status=DirectDebitMandate.STATUS_PENDING,
        )

        ensure_customer_account_for_mandate(mandate)

        self.assertFalse(_kenmerk(schedule))
