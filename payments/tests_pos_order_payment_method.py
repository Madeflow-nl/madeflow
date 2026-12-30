"""De betaalwijze van een pinbestelling volgt de aanbieder van de terminal (CCV_1c).

Bij Mollie blijft dat "mollie" (de pin settelt via de Mollie-uitbetaling). Een andere
aanbieder brengt zijn eigen betaalwijze mee, zodat zijn pin niet in de Mollie-boekhouding
landt. Wat de boekhouding met de nieuwe waarde doet is CCV_6.
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import patch

from django.core.exceptions import ImproperlyConfigured

from core.test_base import MadeFlowTestCase
from orders.models import Order
from orders.models.location import PickupLocation
from payments.models import MollieTerminal
from payments.terminal_provider_mollie import MollieTerminalProvider
from payments.terminal_providers import PROVIDERS, order_payment_method_for

_BETAALWIJZEN = {waarde for waarde, _label in Order.PAYMENT_METHOD_CHOICES}


class BetaalwijzeVolgtAanbiederTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.location = PickupLocation.objects.create(tenant=self.tenant, name="Winkel")

    def terminal(self, provider: str) -> MollieTerminal:
        return MollieTerminal.objects.create(
            tenant=self.tenant,
            location=self.location,
            mollie_terminal_id=f"term_{provider}",
            provider=provider,
        )

    def test_mollie_terminal_geeft_betaalwijze_mollie(self) -> None:
        self.assertEqual(order_payment_method_for(self.terminal("mollie")), "mollie")

    def test_andere_aanbieder_brengt_zijn_eigen_betaalwijze_mee(self) -> None:
        nep = SimpleNamespace(key="ccv", order_payment_method="ccv")
        with patch.dict(PROVIDERS, {"ccv": nep}):
            self.assertEqual(order_payment_method_for(self.terminal("ccv")), "ccv")

    def test_aanbieder_zonder_stekker_krijgt_geen_betaalwijze(self) -> None:
        """Fail-closed: geen stekker, dus ook geen bestelling op de gok als Mollie."""
        with self.assertRaises(ImproperlyConfigured):
            order_payment_method_for(self.terminal("onbekend"))

    def test_ccv_is_een_betaalwijze_op_de_bestelling(self) -> None:
        self.assertIn("ccv", _BETAALWIJZEN)

    def test_betaalwijze_van_mollie_bestaat_op_de_bestelling(self) -> None:
        self.assertIn(MollieTerminalProvider.order_payment_method, _BETAALWIJZEN)
