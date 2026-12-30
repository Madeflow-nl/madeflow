"""Tests: "bitcoin" als prijscategorie-betaalwijze achter de feature gate (COMMIT_3).

Het opslaan van de betaalwijzes per klantgroep (sinds PLAN_BACKOFFICE_OPRUIMEN COMMIT_16b
``payments.services_betaalwijzes``, op de tab Betalingen) mag "bitcoin" alleen accepteren
als de tenant de feature gate ``bitcoin_enabled`` heeft; een gespoofde checkbox zonder
gate wordt genegeerd (fail-closed).
"""

from __future__ import annotations

from core.test_base import TwoTenantTestCase
from payments.services_betaalwijzes import sla_betaalwijzes_op
from products.models import PriceCategory


class PriceCategoryBitcoinChoiceTests(TwoTenantTestCase):
    """ "bitcoin" is een web-keuze en de bestelproces-sync respecteert de gate."""

    def test_bitcoin_in_web_choices(self) -> None:
        codes = {code for code, _ in PriceCategory.PAYMENT_METHOD_CHOICES_WEB}
        self.assertIn("bitcoin", codes)

    def _sync_bitcoin_checkbox(self) -> None:
        """Draai de checkbox-sync met een aangevinkte bitcoin-checkbox."""
        cat = PriceCategory.objects.for_tenant(self.tenant).first()
        assert cat is not None
        sla_betaalwijzes_op(self.tenant, {cat.pk: {"mollie", "bitcoin"}})

    def test_sync_accepts_bitcoin_with_feature_gate(self) -> None:
        self.tenant.bitcoin_enabled = True
        self.tenant.save(update_fields=["bitcoin_enabled"])
        self._sync_bitcoin_checkbox()
        cat = PriceCategory.objects.for_tenant(self.tenant).first()
        assert cat is not None
        self.assertIn("bitcoin", cat.allowed_payment_methods)

    def test_sync_ignores_bitcoin_without_feature_gate(self) -> None:
        """Zonder gate wordt een gespoofde bitcoin-checkbox genegeerd (fail-closed)."""
        self._sync_bitcoin_checkbox()
        cat = PriceCategory.objects.for_tenant(self.tenant).first()
        assert cat is not None
        self.assertNotIn("bitcoin", cat.allowed_payment_methods)
