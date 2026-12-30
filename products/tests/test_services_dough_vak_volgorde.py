"""Het vak is voor een retailklant een volgorde, geen plafond (productowner, 10 dec 2026, keuze 1a).

Aanleiding: pot 6 "Kerststol-deeg" bij Korenschoof. Een bestelling van 40 medium kreeg
"nog 10" (het restvak), terwijl dezelfde klant eerst 10 en daarna 28 wel kon
bestellen, en via "wijzigen" zelfs 38. Teller, muur en bewerk-pad rekenden elk
anders. Nu rekenen ze alle drie op de vrije pot: een enkele bestelling mag
meteen lenen. Daarmee rekent elke pot "zonder vakken" (keuze 2a voor de
Kerststol-pot) zonder apart mechanisme.

Scenario met de cijfers van pot 6 (onderzoek 10 dec): een bak van 42,5 kg,
groot 850 g en medium 550 g deeg. De historie geeft medium een vak van zo'n
9 kg (16 stuks); er staan al 6 medium en 2 groot besteld. Vrij: 37,5 kg, dus
68 medium.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

from django.core.cache import cache
from django.utils import timezone

from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from orders.models import Order, OrderLine
from orders.services.capacity import validate_capacity_delta
from orders.services.capacity_error import CapacityError
from products.models import DoughPool, DoughPoolMember, Product
from products.services.availability import check_and_reserve, get_bulk_availability
from products.services.dough_layer import dough_pool_layer, vak_als_plafond_for

# Een week na de bevroren woensdag van FrozenTimeMixin: het bewerk-pad toetst
# alleen orders in de toekomst.
WOENSDAG = date(2026, 5, 13)
VRIJ_MEDIUM = 68  # (42.500 - 6 x 550 - 2 x 850) / 550


def _schema(kilos: str) -> dict[str, object]:
    """Woensdag bakt voor woensdag zelf."""
    schema: dict[str, object] = {
        str(i): {"bakes": False, "kilos": "0", "serves": []} for i in range(1, 8)
    }
    schema["3"] = {"bakes": True, "kilos": kilos, "serves": [3]}
    return schema


class VakAlsVolgordeTests(FrozenTimeMixin, MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        cache.clear()
        self.tenant.dough_pool_enabled = True
        self.tenant.save(update_fields=["dough_pool_enabled"])
        self.pool = DoughPool.objects.create(
            name="Kerststol-deeg", tenant=self.tenant, bake_schedule=_schema("42.500")
        )
        self.groot = self._lid("Kerststol groot", "850.00")
        self.medium = self._lid("Kerststol medium", "550.00")
        # Historie: groot verkoopt ruim twee keer zoveel deeg; medium krijgt een
        # vak van ~8,9 kg (16 stuks).
        self._order(WOENSDAG - timedelta(weeks=1), "completed", groot=39, medium=16)
        self.bestaand = self._order(WOENSDAG, "processing", groot=2, medium=6)
        self.assertTrue(vak_als_plafond_for(self.customer), "scenario hoort retail te zijn")

    def _lid(self, naam: str, grams: str) -> Product:
        product = Product.objects.create(
            tenant=self.tenant, name=naam, is_active=True, vat_category=self.vat_laag
        )
        DoughPoolMember.objects.create(
            pool=self.pool, product=product, tenant=self.tenant, manual_dough_grams=Decimal(grams)
        )
        return product

    def _order(self, dag: date, status: str, **regels: int) -> Order:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_date=dag,
            fulfilment_type="pickup",
            status=status,
            order_date=timezone.now(),
            total=Decimal("0.00"),
        )
        for naam, aantal in regels.items():
            OrderLine.objects.create(
                order=order,
                product=getattr(self, naam),
                quantity=aantal,
                unit_price=Decimal("1.00"),
                total_price=Decimal(aantal),
            )
        return order

    def _teller(self, product: Product) -> int | None:
        info = get_bulk_availability([product.pk], WOENSDAG, self.tenant)[product.pk]
        assert info is not None
        return info.available

    # (a) een enkele grote bestelling mag meteen lenen

    def test_veertig_medium_in_een_bestelling_mag(self) -> None:
        """Vak 16, al 6 besteld: vroeger "nog 10", nu leent de bestelling uit de pot."""
        ok, beschikbaar = check_and_reserve(self.medium, WOENSDAG, self.tenant, 40)
        self.assertTrue(ok)
        self.assertEqual(beschikbaar, VRIJ_MEDIUM)

    # (b) teller, muur en wijzigen geven hetzelfde getal

    def test_teller_en_muur_geven_hetzelfde_getal(self) -> None:
        self.assertEqual(self._teller(self.medium), VRIJ_MEDIUM)
        self.assertEqual(
            check_and_reserve(self.medium, WOENSDAG, self.tenant, VRIJ_MEDIUM),
            (True, VRIJ_MEDIUM),
        )
        self.assertEqual(
            check_and_reserve(self.medium, WOENSDAG, self.tenant, VRIJ_MEDIUM + 1),
            (False, VRIJ_MEDIUM),
        )

    def test_wijzigen_mag_precies_tot_hetzelfde_getal(self) -> None:
        """De bestaande order van 6 medium mag naar 6 + 68, niet verder."""
        validate_capacity_delta(
            self.bestaand,
            [(self.groot.pk, 2), (self.medium.pk, 6 + VRIJ_MEDIUM)],
        )
        with self.assertRaises(CapacityError):
            validate_capacity_delta(
                self.bestaand,
                [(self.groot.pk, 2), (self.medium.pk, 6 + VRIJ_MEDIUM + 1)],
            )

    def test_retail_en_b2b_zien_hetzelfde(self) -> None:
        """Het vak is voor niemand meer een plafond; de pot is dat voor iedereen."""
        retail = dough_pool_layer(self.medium, WOENSDAG, self.tenant, vak_als_plafond=True)
        b2b = dough_pool_layer(self.medium, WOENSDAG, self.tenant, vak_als_plafond=False)
        self.assertEqual(retail, b2b)

    # (c) een pot rekent alleen op de pot

    def test_product_met_klein_vak_ziet_de_hele_vrije_pot(self) -> None:
        """Groot heeft het grootste vak, maar ook medium (vak ~9 kg) ziet de hele 37,5 kg."""
        self.assertEqual(self._teller(self.groot), int(Decimal(37500) / Decimal(850)))
        self.assertEqual(self._teller(self.medium), VRIJ_MEDIUM)
