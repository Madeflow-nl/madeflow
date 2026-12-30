"""Verplaatsen binnen dezelfde bak, en bewust doorzetten bij een datumwijziging.

Aanleiding (26 nov 2026): een bestelling van donderdag naar vrijdag zetten
strandde op "niet genoeg deeg (nog 0.0 kg)", terwijl dezelfde bak beide dagen
bedient. De bak was al overboekt door winkeldeeg uit de productiematrix, dus
ook na het teruggeven van het eigen deeg paste de order niet. Een wijziging die
geen extra deeg uit de bak vraagt, mag niet op de pot stranden; en de bakker
kan bij een datumwijziging nu bewust doorzetten.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import TYPE_CHECKING
from unittest.mock import patch

from django.core.cache import cache
from django.urls import reverse
from django.utils import timezone

from core.models import ActorType
from core.models.audit_log import AuditLog
from core.test_base import FrozenTimeMixin, MadeFlowTestCase, TwoTenantTestCase
from orders.models import Order, OrderLine, PickupLocation
from orders.services.capacity import validate_capacity_delta
from orders.services.capacity_error import CapacityError
from orders.services.order_detail_edit import OrderDetailChanges, apply_order_detail_changes
from products.models import DoughPool, DoughPoolMember, Product

if TYPE_CHECKING:
    from core.models import Tenant
    from customers.models import Customer
    from products.models import VatCategory

# Na de bevroren woensdag van FrozenTimeMixin (2026-05-06): het bewerk-pad toetst
# alleen toekomstige dagen.
WOENSDAG = date(2026, 5, 13)
DONDERDAG = date(2026, 5, 14)
VRIJDAG = date(2026, 5, 15)


def _schema() -> dict[str, object]:
    """Woensdag bakt 10 kg voor wo en do; vrijdag bakt 10 kg voor zichzelf."""
    schema: dict[str, object] = {
        str(i): {"bakes": False, "kilos": "0", "serves": []} for i in range(1, 8)
    }
    schema["3"] = {"bakes": True, "kilos": "10.000", "serves": [3, 4]}
    schema["5"] = {"bakes": True, "kilos": "10.000", "serves": [5]}
    return schema


class _PotOpzet:
    """Pot, product en orders; gedeeld door de service- en de view-tests."""

    tenant: Tenant
    customer: Customer
    vat_laag: VatCategory

    def _pot_opzetten(self) -> None:
        cache.clear()
        self.tenant.dough_pool_enabled = True
        self.tenant.save(update_fields=["dough_pool_enabled"])
        self.pool = DoughPool.objects.create(
            name="Zondagsbrood-deeg", tenant=self.tenant, bake_schedule=_schema()
        )
        self.brood = Product.objects.create(
            tenant=self.tenant, name="Rozijnenbrood", is_active=True, vat_category=self.vat_laag
        )
        DoughPoolMember.objects.create(
            pool=self.pool,
            product=self.brood,
            tenant=self.tenant,
            manual_dough_grams=Decimal("1000.00"),
        )

    def _order(self, dag: date, aantal: int) -> Order:
        """Een order buiten de toets om, zoals overboeking in het echt ontstaat."""
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_date=dag,
            fulfilment_type="pickup",
            status="processing",
            order_date=timezone.now(),
            total=Decimal("0.00"),
        )
        OrderLine.objects.create(
            order=order,
            product=self.brood,
            quantity=aantal,
            unit_price=Decimal("1.00"),
            total_price=Decimal(aantal),
        )
        return order

    def _overboek_woensdagbak(self) -> Order:
        """11 kg op een bak van 10, plus de order die we gaan verplaatsen."""
        self._order(WOENSDAG, 11)
        return self._order(WOENSDAG, 2)


class VerplaatsenBinnenDeBakTests(_PotOpzet, FrozenTimeMixin, MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self._pot_opzetten()

    def test_verplaatsen_binnen_een_overboekte_bak_mag(self) -> None:
        order = self._overboek_woensdagbak()
        validate_capacity_delta(order, [(self.brood.pk, 2)], new_pickup_date=DONDERDAG)

    def test_verlagen_op_een_overboekte_dag_mag(self) -> None:
        order = self._overboek_woensdagbak()
        validate_capacity_delta(order, [(self.brood.pk, 1)])

    def test_ophogen_op_een_overboekte_dag_blijft_geweigerd(self) -> None:
        order = self._overboek_woensdagbak()
        with self.assertRaises(CapacityError):
            validate_capacity_delta(order, [(self.brood.pk, 3)])

    def test_naar_een_andere_volle_bak_blijft_geweigerd(self) -> None:
        """Het eigen deeg gaat terug naar de woensdagbak; vrijdag heeft daar niets aan."""
        self._order(VRIJDAG, 10)
        order = self._order(WOENSDAG, 2)
        with self.assertRaises(CapacityError):
            validate_capacity_delta(order, [(self.brood.pk, 2)], new_pickup_date=VRIJDAG)

    def test_balie_krijgt_doorzetdatum_en_kan_bewust_doorzetten(self) -> None:
        self._order(VRIJDAG, 10)
        order = self._order(WOENSDAG, 2)

        geweigerd = apply_order_detail_changes(
            order,
            OrderDetailChanges(pickup_date=VRIJDAG, notify_customer=False),
            tenant=self.tenant,
            actor_user=None,
        )
        self.assertIsNotNone(geweigerd.error)
        self.assertEqual(geweigerd.capacity_date, VRIJDAG)
        order.refresh_from_db()
        self.assertEqual(order.pickup_date, WOENSDAG)

        gelukt = apply_order_detail_changes(
            order,
            OrderDetailChanges(
                pickup_date=VRIJDAG, force_date_capacity=True, notify_customer=False
            ),
            tenant=self.tenant,
            actor_user=None,
        )
        self.assertIsNone(gelukt.error)
        order.refresh_from_db()
        self.assertEqual(order.pickup_date, VRIJDAG)
        log = AuditLog.objects.filter(action="pickup_date_changed").latest("pk")
        self.assertTrue(log.field_changes.get("forced"))
        self.assertEqual(log.actor_type, ActorType.STAFF)

    def test_akkoord_op_vol_tijdsblok_zet_de_deegpot_niet_opzij(self) -> None:
        """De tijdsblok-override (force_capacity_override) is geen deegpot-override."""
        self._order(VRIJDAG, 10)
        order = self._order(WOENSDAG, 2)
        result = apply_order_detail_changes(
            order,
            OrderDetailChanges(
                pickup_date=VRIJDAG, force_capacity_override=True, notify_customer=False
            ),
            tenant=self.tenant,
            actor_user=None,
        )
        self.assertIsNotNone(result.error)
        order.refresh_from_db()
        self.assertEqual(order.pickup_date, WOENSDAG)


class TochVerplaatsenViewTests(_PotOpzet, FrozenTimeMixin, TwoTenantTestCase):
    """De orderdetail: weigering, doorzetknop buiten het gewone formulier, doorzetten."""

    def setUp(self) -> None:
        super().setUp()
        klok = patch("orders.views.order_detail.date", wraps=date)
        klok.start().today.return_value = date(2026, 5, 6)
        self.addCleanup(klok.stop)
        self._pot_opzetten()
        self.locatie = PickupLocation.objects.create(tenant=self.tenant, name="Winkel")
        self._order(VRIJDAG, 10)
        self.order = self._order(WOENSDAG, 2)
        self.order.pickup_location = self.locatie
        self.order.save(update_fields=["pickup_location"])
        self.url = reverse("orders:detail", args=[self.order.pk])
        self.host = f"backoffice.{self.TENANT_DOMAIN}"
        mail = patch("notifications.services.send_pickup_date_changed")
        mail.start()
        self.addCleanup(mail.stop)

    def test_weigering_geeft_doorzetknop_met_dezelfde_poging(self) -> None:
        response = self.client.post(
            self.url,
            {"pickup_date": VRIJDAG.isoformat(), "pickup_location": self.locatie.pk},
            HTTP_HOST=self.host,
        )
        self.assertEqual(response.status_code, 302)
        self.assertIn("toch_datum=2026-05-15", response["Location"])
        self.assertIn(f"toch_locatie={self.locatie.pk}", response["Location"])
        self.order.refresh_from_db()
        self.assertEqual(self.order.pickup_date, WOENSDAG)

        pagina = self.client.get(response["Location"], HTTP_HOST=self.host).content.decode()
        knop = pagina.index('class="order-detail-toch-datum"')
        component = pagina.index('x-data="pickupSlotEdit(')
        # Buiten de component: anders nemen de verborgen velden het gewone Opslaan over.
        self.assertLess(knop, component)
        self.assertIn('name="force_date_capacity" value="true"', pagina)
        self.assertNotIn('name="force_date_capacity"', pagina[component:])

    def test_zonder_weigering_geen_doorzetknop(self) -> None:
        pagina = self.client.get(self.url, HTTP_HOST=self.host).content.decode()
        self.assertNotIn('class="order-detail-toch-datum"', pagina)

    def test_doorzetten_verplaatst_en_houdt_de_locatie(self) -> None:
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(
                self.url,
                {
                    "pickup_date": VRIJDAG.isoformat(),
                    "pickup_location": self.locatie.pk,
                    "force_date_capacity": "true",
                    "notify_customer": "false",
                },
                HTTP_HOST=self.host,
            )
        self.order.refresh_from_db()
        self.assertEqual(self.order.pickup_date, VRIJDAG)
        self.assertEqual(self.order.pickup_location, self.locatie)

    def test_doorzetten_met_nieuwe_locatie_lukt_ook(self) -> None:
        """Locatie plus datum: de locatiestap toetst al op de nieuwe datum."""
        markt = PickupLocation.objects.create(tenant=self.tenant, name="Markt")
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(
                self.url,
                {
                    "pickup_date": VRIJDAG.isoformat(),
                    "pickup_location": markt.pk,
                    "force_date_capacity": "true",
                    "notify_customer": "false",
                },
                HTTP_HOST=self.host,
            )
        self.order.refresh_from_db()
        self.assertEqual(self.order.pickup_date, VRIJDAG)
        self.assertEqual(self.order.pickup_location, markt)

    def test_bevestigd_vol_blok_gaat_mee_in_de_doorzetknop(self) -> None:
        response = self.client.post(
            self.url,
            {
                "pickup_date": VRIJDAG.isoformat(),
                "force_capacity_override": "true",
            },
            HTTP_HOST=self.host,
        )
        self.assertIn("toch_blok_vol=1", response["Location"])
        pagina = self.client.get(response["Location"], HTTP_HOST=self.host).content.decode()
        knop = pagina[pagina.index('class="order-detail-toch-datum"') :]
        knop = knop[: knop.index("</form>")]
        self.assertIn('name="force_capacity_override" value="true"', knop)
