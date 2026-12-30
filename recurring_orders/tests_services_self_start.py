"""Mag de klant zelf een vaste bestelling starten (COMMIT_10).

Wat hier vastligt: dezelfde voorwaarde op elke plek waar de knop staat. Een
klant zonder rekening-vinkje mag het ook, zolang incasso open staat: die weg
draagt zijn eigen beveiliging.

Zie ``docs/features/herhaling-incasso.md``.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.contrib.auth.models import User
from django.core.cache import cache
from django.utils import timezone, translation

from accounts.models import CustomerAccount
from core.test_base import MadeFlowTestCase
from customers.models import Address
from orders.models import Order
from products.models import Product
from recurring_orders.services.self_start import (
    REASON_COUNTER,
    REASON_DELIVERY_DISABLED,
    REASON_NO_DELIVERY_ADDRESS,
    REASON_NO_SHIPPING_PRODUCT,
    RecurringStart,
    can_start_recurring,
    evaluate_recurring_start,
    fulfilment_refusal_reason,
    reden_in_taal,
)

_CLIENT = "payments.services_direct_debit.MollieClient"
_TEST_KEY = "test_aBcD1234567890aBcD1234567890xy"


class CanStartRecurringTests(MadeFlowTestCase):
    """De voorwaarde achter de knop 'Herhaal automatisch'."""

    def setUp(self) -> None:
        super().setUp()
        cache.clear()
        self.customer.email = "marieke@example.com"
        self.customer.save(update_fields=["email"])
        klant_user = User.objects.create_user(username="marieke", password="pw")
        self.account = CustomerAccount.objects.create(
            user=klant_user,
            customer=self.customer,
            tenant=self.tenant,
            allows_on_account=False,
        )

    def _incasso_open(self) -> None:
        self.tenant.direct_debit_enabled = True
        self.tenant.mollie_api_key = _TEST_KEY
        self.tenant.save(update_fields=["direct_debit_enabled", "mollie_api_key"])
        patcher = patch(_CLIENT)
        mock_client = patcher.start()
        client = MagicMock()
        client.methods.list.return_value = [MagicMock(id="ideal"), MagicMock(id="directdebit")]
        mock_client.return_value = client
        self.addCleanup(patcher.stop)

    def test_zonder_account_mag_het_niet(self) -> None:
        self.assertFalse(can_start_recurring(self.tenant, self.customer, None))

    def test_op_rekening_mag_het_altijd(self) -> None:
        self.account.allows_on_account = True
        self.account.save(update_fields=["allows_on_account"])

        self.assertTrue(can_start_recurring(self.tenant, self.customer, self.account))

    def test_zonder_rekening_maar_met_incasso_mag_het_ook(self) -> None:
        """Het rekening-vinkje gaat pas aan nadat er betaald is."""
        self._incasso_open()

        self.assertTrue(can_start_recurring(self.tenant, self.customer, self.account))

    def test_zonder_rekening_en_met_de_poort_dicht_mag_het_niet(self) -> None:
        """Geen schijnkeuze: de knop staat er niet als de aanvraag zou stuklopen."""
        self.tenant.direct_debit_enabled = False
        self.tenant.save(update_fields=["direct_debit_enabled"])

        self.assertFalse(can_start_recurring(self.tenant, self.customer, self.account))


class BezorgpoortTests(MadeFlowTestCase):
    """De fulfilment-helft van de poort: mag déze vorm terugkomen?"""

    def setUp(self) -> None:
        super().setUp()
        cache.clear()
        klant_user = User.objects.create_user(username="horeca", password="pw")
        self.account = CustomerAccount.objects.create(
            user=klant_user,
            customer=self.customer,
            tenant=self.tenant,
            allows_on_account=True,
        )
        self.verzendproduct = Product.objects.create(
            tenant=self.tenant,
            name="Bezorgkosten",
            vat_category=self.vat_laag,
            is_active=True,
            is_shipping_fee=True,
        )
        self.adres = Address.objects.create(
            customer=self.customer,
            kind=Address.KIND_SHIPPING,
            address_1="Keukenstraat 4",
            postcode="1234 AB",
            city="Teststad",
        )

    def _poort(self, **kwargs: object) -> RecurringStart:
        return evaluate_recurring_start(self.tenant, self.customer, self.account, **kwargs)  # type: ignore[arg-type]

    def test_bezorgklant_met_adres_en_verzendproduct_mag_het(self) -> None:
        self.price_category.fulfilment_mode = "delivery_only"
        self.price_category.save(update_fields=["fulfilment_mode"])

        poort = self._poort(fulfilment_type="delivery")

        self.assertTrue(poort.allowed)
        self.assertEqual(poort.reason, "")

    def test_zonder_verzendkostenproduct_mag_het_niet(self) -> None:
        self.verzendproduct.is_active = False
        self.verzendproduct.save(update_fields=["is_active"])

        poort = self._poort(fulfilment_type="delivery")

        self.assertFalse(poort.allowed)
        self.assertEqual(poort.reason, REASON_NO_SHIPPING_PRODUCT)

    def test_zonder_bezorgadres_mag_het_niet(self) -> None:
        self.adres.delete()

        poort = self._poort(fulfilment_type="delivery")

        self.assertFalse(poort.allowed)
        self.assertEqual(poort.reason, REASON_NO_DELIVERY_ADDRESS)

    def test_bakkerij_die_niet_bezorgt_mag_het_niet(self) -> None:
        self.tenant.fulfilment_mode = "pickup_only"
        self.tenant.save(update_fields=["fulfilment_mode"])

        poort = self._poort(fulfilment_type="delivery")

        self.assertFalse(poort.allowed)
        self.assertEqual(poort.reason, REASON_DELIVERY_DISABLED)

    def test_toonbankverkoop_mag_het_niet(self) -> None:
        poort = self._poort(fulfilment_type="counter")

        self.assertFalse(poort.allowed)
        self.assertEqual(poort.reason, REASON_COUNTER)

    def test_afhalen_verandert_in_geen_enkel_scenario(self) -> None:
        """Regressie: de bezorgvragen raken het afhaalantwoord niet."""
        self.adres.delete()
        self.verzendproduct.delete()

        self.assertTrue(self._poort(fulfilment_type="pickup").allowed)
        self.assertTrue(self._poort().allowed)

    def test_adres_op_de_bestelling_zelf_telt_ook(self) -> None:
        """Een afwijkend adres op de bronbestelling is een geldig bezorgadres."""
        self.adres.delete()
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("10.00"),
            fulfilment_type="delivery",
            delivery_date=date(2026, 6, 1),
            shipping_address_1="Afwijkendeweg 12",
            shipping_city="Andersstad",
        )

        self.assertTrue(self._poort(order=order).allowed)

    def test_backoffice_stelt_de_accountvraag_niet(self) -> None:
        """De bakker mag dit ook voor een klant zonder webshop-account."""
        self.account.delete()

        self.assertEqual(
            fulfilment_refusal_reason(self.tenant, self.customer, None, fulfilment_type="delivery"),
            "",
        )


class RedenInTaalTests(MadeFlowTestCase):
    """De constante blijft Nederlands; alleen de weergave volgt de taal."""

    def test_vertaalt_alleen_bij_tonen_en_laat_leeg_leeg(self) -> None:
        with translation.override("en"):
            self.assertEqual(
                reden_in_taal(REASON_COUNTER), "A sale at the counter cannot repeat automatically."
            )
            self.assertEqual(reden_in_taal(""), "")
            self.assertEqual(reden_in_taal(None), "")
        with translation.override("nl"):
            self.assertEqual(reden_in_taal(REASON_COUNTER), REASON_COUNTER)
        self.assertEqual(
            REASON_COUNTER, "Een verkoop aan de toonbank kan niet automatisch terugkomen."
        )
