"""Tests voor `kasgeld_betalingen` en `kasgeld_teruggaven`.

De kern van deze selectie is dat ze op de betaling leunt en niet op het
bestellabel. `test_cod_order_die_via_mollie_betaald_is_telt_niet_mee` is daarvan
het vangnet: precies dat geval werd op productie gemeten (43 orders, 1.259,25
euro, commit 2ef65014e) en zou op het orderveld als contant in de la boeken.
"""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from core.models import Tenant
from core.test_base import MadeFlowTestCase, TwoTenantTestCase
from customers.models import Customer
from kassa.services.kastelling_selectie import kasgeld_betalingen, kasgeld_teruggaven
from orders.models import Order
from payments.models import Payment, Refund

VORIG_TELMOMENT = datetime(2026, 7, 1, 18, 0, tzinfo=UTC)
TELMOMENT = datetime(2026, 7, 7, 18, 0, tzinfo=UTC)
IN_HET_TIJDVAK = datetime(2026, 7, 4, 12, 0, tzinfo=UTC)


class KasgeldFixture:
    """Gedeelde fixtures; geen TestCase, zodat de tests niet dubbel draaien."""

    # Aangeleverd door MadeFlowTestCase, dat er in elke gebruiker naast staat.
    tenant: Tenant
    customer: Customer

    def _order(self, **kwargs: Any) -> Order:
        defaults: dict[str, Any] = {
            "tenant": self.tenant,
            "customer": self.customer,
            "status": "completed",
            "fulfilment_type": "counter",
            "created_via": "kassa",
            "order_date": IN_HET_TIJDVAK,
            "completed_at": IN_HET_TIJDVAK,
            "payment_method": "contant",
            "total": Decimal("10.00"),
        }
        defaults.update(kwargs)
        return Order.objects.create(**defaults)

    def _betaling(self, order: Order, **kwargs: Any) -> Payment:
        defaults: dict[str, Any] = {
            "order": order,
            "method": "contant",
            "status": "paid",
            "amount": order.total,
            "paid_at": IN_HET_TIJDVAK,
        }
        defaults.update(kwargs)
        return Payment.objects.create(**defaults)

    def _selectie(self) -> list[Payment]:
        return list(kasgeld_betalingen(self.tenant, VORIG_TELMOMENT, TELMOMENT))


class KasgeldBetalingenTests(KasgeldFixture, MadeFlowTestCase):
    def test_contante_betaling_in_het_tijdvak_telt_mee(self) -> None:
        betaling = self._betaling(self._order())

        self.assertEqual(self._selectie(), [betaling])

    def test_cod_order_die_via_mollie_betaald_is_telt_niet_mee(self) -> None:
        """Op productie gemeten: 43 cod-orders, allemaal via Mollie voldaan."""
        order = self._order(payment_method="cod")
        self._betaling(order, method="ideal")

        self.assertEqual(self._selectie(), [])

    def test_mollie_order_met_een_contante_bijbetaling_telt_alleen_de_bijbetaling(self) -> None:
        """De upsell aan de balie: alleen het restant ging in de la."""
        order = self._order(payment_method="mollie", total=Decimal("40.00"))
        self._betaling(order, method="ideal", amount=Decimal("34.00"))
        bijbetaling = self._betaling(order, amount=Decimal("6.00"))

        self.assertEqual(self._selectie(), [bijbetaling])

    def test_gesplitste_rekening_telt_elk_deel_apart(self) -> None:
        order = self._order(total=Decimal("30.00"))
        eerste = self._betaling(order, amount=Decimal("12.00"))
        tweede = self._betaling(order, amount=Decimal("18.00"))

        self.assertEqual(set(self._selectie()), {eerste, tweede})

    def test_pin_betaling_telt_niet_mee(self) -> None:
        self._betaling(self._order(payment_method="pin"), method="pin")

        self.assertEqual(self._selectie(), [])

    def test_bitcoin_betaling_telt_niet_mee(self) -> None:
        self._betaling(self._order(payment_method="bitcoin"), method="bitcoin")

        self.assertEqual(self._selectie(), [])

    def test_nog_niet_betaalde_betaling_telt_niet_mee(self) -> None:
        self._betaling(self._order(), status="pending", paid_at=None)

        self.assertEqual(self._selectie(), [])

    def test_order_zonder_geregistreerde_betaling_telt_niet_mee(self) -> None:
        """Wat niet is vastgelegd, weet MadeFlow niet; dat hoort als overschot te blijken."""
        self._order(payment_method="cod")

        self.assertEqual(self._selectie(), [])

    def test_teruggedraaide_verkoop_telt_mee_want_het_geld_lag_wel_in_de_la(self) -> None:
        betaling = self._betaling(self._order(status="refunded"))

        self.assertEqual(self._selectie(), [betaling])

    def test_betaling_precies_op_het_vorige_telmoment_valt_in_de_vorige_telling(self) -> None:
        self._betaling(self._order(), paid_at=VORIG_TELMOMENT)

        self.assertEqual(self._selectie(), [])

    def test_betaling_precies_op_dit_telmoment_valt_in_deze_telling(self) -> None:
        betaling = self._betaling(self._order(), paid_at=TELMOMENT)

        self.assertEqual(self._selectie(), [betaling])

    def test_betaling_na_dit_telmoment_telt_niet_mee(self) -> None:
        self._betaling(self._order(), paid_at=datetime(2026, 7, 8, 9, 0, tzinfo=UTC))

        self.assertEqual(self._selectie(), [])

    def test_zonder_ondergrens_telt_alles_tot_het_telmoment(self) -> None:
        oud = self._betaling(self._order(), paid_at=datetime(2026, 2, 1, 10, 0, tzinfo=UTC))
        recent = self._betaling(self._order())

        gevonden = set(kasgeld_betalingen(self.tenant, None, TELMOMENT))

        self.assertEqual(gevonden, {oud, recent})


class KasgeldTeruggavenTests(KasgeldFixture, MadeFlowTestCase):
    def _teruggave(self, betaling: Payment, **kwargs: Any) -> Refund:
        defaults: dict[str, Any] = {
            "payment": betaling,
            "mollie_refund_id": None,
            "amount": Decimal("6.00"),
            "status": Refund.STATUS_REFUNDED,
            "metadata": {"idempotency_key": "abc", "method": "contant"},
        }
        defaults.update(kwargs)
        refund = Refund.objects.create(**defaults)
        Refund.objects.filter(pk=refund.pk).update(created_at=IN_HET_TIJDVAK)
        refund.refresh_from_db()
        return refund

    def _teruggaven(self) -> list[Refund]:
        return list(kasgeld_teruggaven(self.tenant, VORIG_TELMOMENT, TELMOMENT))

    def test_contante_teruggave_in_het_tijdvak_telt_mee(self) -> None:
        teruggave = self._teruggave(self._betaling(self._order()))

        self.assertEqual(self._teruggaven(), [teruggave])

    def test_mollie_terugstorting_raakt_de_la_niet(self) -> None:
        self._teruggave(
            self._betaling(self._order()),
            mollie_refund_id="re_test123",
            metadata={"method": "mollie"},
        )

        self.assertEqual(self._teruggaven(), [])

    def test_nog_niet_uitgevoerde_teruggave_telt_niet_mee(self) -> None:
        self._teruggave(self._betaling(self._order()), status=Refund.STATUS_QUEUED)

        self.assertEqual(self._teruggaven(), [])

    def test_teruggave_buiten_het_tijdvak_telt_niet_mee(self) -> None:
        teruggave = self._teruggave(self._betaling(self._order()))
        Refund.objects.filter(pk=teruggave.pk).update(
            created_at=datetime(2026, 7, 8, 9, 0, tzinfo=UTC)
        )

        self.assertEqual(self._teruggaven(), [])


class KasgeldIsolatieTests(TwoTenantTestCase):
    def _betaling_voor(self, tenant: Any, klant: Any) -> Payment:
        order = Order.objects.create(
            tenant=tenant,
            customer=klant,
            status="completed",
            fulfilment_type="counter",
            created_via="kassa",
            order_date=IN_HET_TIJDVAK,
            completed_at=IN_HET_TIJDVAK,
            payment_method="contant",
            total=Decimal("10.00"),
        )
        return Payment.objects.create(
            order=order,
            method="contant",
            status="paid",
            amount=order.total,
            paid_at=IN_HET_TIJDVAK,
        )

    def test_betaling_van_een_andere_tenant_telt_niet_mee(self) -> None:
        eigen = self._betaling_voor(self.tenant, self.customer)
        self._betaling_voor(self.other_tenant, self.other_customer)

        gevonden = list(kasgeld_betalingen(self.tenant, VORIG_TELMOMENT, TELMOMENT))

        self.assertEqual(gevonden, [eigen])
