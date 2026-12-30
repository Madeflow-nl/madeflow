"""Tests voor orders.services.verzenddag.eerstvolgende_verzenddag.

Bevroren op woensdag 6 mei 2026 12:00 (FrozenTimeMixin); klassen met een andere
dag overschrijven FIXED_NOW.
"""

from __future__ import annotations

from datetime import date, datetime, time

from announcements.models import Announcement
from core.models import Tenant
from core.test_base import FrozenTimeMixin, MadeFlowTestCase, TwoTenantTestCase
from orders.models import OrderCreatedVia, PickupLocation
from orders.services.verzenddag import (
    GeenVerzenddagError,
    PostPlan,
    adres_met_delen,
    eerstvolgende_verzenddag,
    langste_levertijd,
    post_plan,
    verzend_config,
    webshop_klant_kiest_dag,
)
from products.models import Product

WOENSDAG = date(2026, 5, 6)
DONDERDAG = date(2026, 5, 7)
VRIJDAG = date(2026, 5, 8)
MAANDAG = date(2026, 5, 11)


def _zet_cutoff(tenant: Tenant, dagen: int, tijd: time = time(18, 0)) -> None:
    tenant.cutoff_time = tijd
    tenant.order_cutoff_days = dagen
    tenant.verzenddagen = [1, 2, 3, 4, 5]
    tenant.save(update_fields=["cutoff_time", "order_cutoff_days", "verzenddagen"])


def _sluiting(tenant: Tenant, start: date, eind: date) -> Announcement:
    return Announcement.objects.create(
        tenant=tenant,
        title="Dicht",
        body="Wij zijn gesloten.",
        start_date=start,
        end_date=eind,
        blocks_orders=True,
    )


class VerzenddagVoorCutoffTests(FrozenTimeMixin, MadeFlowTestCase):
    """Woensdag 12:00, vóór de cutoff van 18:00."""

    def test_voor_cutoff_volgende_dag(self) -> None:
        _zet_cutoff(self.tenant, 1)
        self.assertEqual(eerstvolgende_verzenddag(self.tenant), DONDERDAG)

    def test_cutoff_nul_dagen_vandaag(self) -> None:
        _zet_cutoff(self.tenant, 0)
        self.assertEqual(eerstvolgende_verzenddag(self.tenant), WOENSDAG)

    def test_tenant_sluiting_schuift_door(self) -> None:
        _zet_cutoff(self.tenant, 1)
        _sluiting(self.tenant, DONDERDAG, DONDERDAG)
        self.assertEqual(eerstvolgende_verzenddag(self.tenant), VRIJDAG)

    def test_locatie_sluiting_telt_niet(self) -> None:
        """Post gaat niet via een afhaalpunt: een sluiting van één locatie telt niet."""
        _zet_cutoff(self.tenant, 1)
        locatie = PickupLocation.objects.create(tenant=self.tenant, name="Markt")
        _sluiting(self.tenant, DONDERDAG, DONDERDAG).pickup_locations.add(locatie)
        self.assertEqual(eerstvolgende_verzenddag(self.tenant), DONDERDAG)

    def test_prijscategorie_cutoff_wint(self) -> None:
        _zet_cutoff(self.tenant, 1)
        self.price_category.order_cutoff_days = 2
        self.price_category.save(update_fields=["order_cutoff_days"])
        self.assertEqual(
            eerstvolgende_verzenddag(self.tenant, price_category=self.price_category),
            VRIJDAG,
        )

    def test_lege_verzenddagen_is_fout(self) -> None:
        """Leeg betekent geen verzenddag, niet 'elke dag'."""
        _zet_cutoff(self.tenant, 1)
        self.tenant.verzenddagen = []
        self.tenant.save(update_fields=["verzenddagen"])
        with self.assertRaises(GeenVerzenddagError) as ctx:
            eerstvolgende_verzenddag(self.tenant)
        self.assertEqual(str(ctx.exception), "Er is op dit moment geen verzenddag beschikbaar.")

    def test_alles_dicht_is_fout(self) -> None:
        _zet_cutoff(self.tenant, 1)
        _sluiting(self.tenant, WOENSDAG, date(2026, 12, 31))
        with self.assertRaises(GeenVerzenddagError):
            eerstvolgende_verzenddag(self.tenant)

    def test_fout_is_value_error(self) -> None:
        """De bestaande except ValueError-paden in de checkout vangen hem netjes."""
        self.assertTrue(issubclass(GeenVerzenddagError, ValueError))


class VerzenddagNaCutoffTests(FrozenTimeMixin, MadeFlowTestCase):
    """Woensdag 19:00, na de cutoff van 18:00."""

    FIXED_NOW = datetime(2026, 5, 6, 19, 0, 0)

    def test_na_cutoff_dag_later(self) -> None:
        _zet_cutoff(self.tenant, 1)
        self.assertEqual(eerstvolgende_verzenddag(self.tenant), VRIJDAG)


class VerzenddagVrijdagTests(FrozenTimeMixin, MadeFlowTestCase):
    """Vrijdag 19:00, na de cutoff: het weekend slaat over."""

    FIXED_NOW = datetime(2026, 5, 8, 19, 0, 0)

    def test_vrijdag_na_cutoff_wordt_maandag(self) -> None:
        _zet_cutoff(self.tenant, 1)
        self.assertEqual(eerstvolgende_verzenddag(self.tenant), MAANDAG)


class VerzenddagTenantIsolatieTests(FrozenTimeMixin, TwoTenantTestCase):
    """Een sluiting van een andere bakkerij verschuift niets."""

    def test_sluiting_andere_tenant_telt_niet(self) -> None:
        _zet_cutoff(self.tenant, 1)
        _sluiting(self.other_tenant, DONDERDAG, DONDERDAG)
        self.assertEqual(eerstvolgende_verzenddag(self.tenant), DONDERDAG)


class PostPlanTests(FrozenTimeMixin, MadeFlowTestCase):
    """Wanneer de server de dag kiest (besluiten 5 okt 2026: 1a en 2a)."""

    def setUp(self) -> None:
        super().setUp()
        _zet_cutoff(self.tenant, 1)
        self.tenant.bezorgdag_kiezen = False
        self.tenant.save(update_fields=["bezorgdag_kiezen"])

    def _product(self, dagen: int | None = None) -> Product:
        return Product.objects.create(
            tenant=self.tenant,
            name="Koffie",
            vat_category=self.vat_laag,
            min_order_cutoff_days=dagen,
        )

    def _plan(self, **extra: object) -> PostPlan | None:
        kwargs: dict[str, object] = {
            "fulfilment_type": "delivery",
            "created_via": OrderCreatedVia.WEBSHOP,
            "price_category": self.price_category,
            "account": None,
            "products": [self._product()],
        }
        kwargs.update(extra)
        return post_plan(self.tenant, **kwargs)  # type: ignore[arg-type]

    def test_webshop_post(self) -> None:
        self.assertEqual(self._plan(), PostPlan(verzenddag=DONDERDAG, shipping_method="pakket"))

    def test_afhalen_backoffice_of_dag_kiezen_geen_plan(self) -> None:
        self.assertIsNone(self._plan(fulfilment_type="pickup"))
        self.assertIsNone(self._plan(created_via=""))
        self.tenant.bezorgdag_kiezen = True
        self.assertIsNone(self._plan())

    def test_langste_levertijd(self) -> None:
        self.assertEqual(langste_levertijd([]), 0)
        self.assertEqual(langste_levertijd([self._product(), self._product(7)]), 7)
        plan = self._plan(products=[self._product(7)])
        assert plan is not None
        self.assertEqual(plan.verzenddag, date(2026, 5, 13))

    def test_webshop_klant_kiest_dag(self) -> None:
        self.assertFalse(webshop_klant_kiest_dag(self.tenant, None))
        self.price_category.bezorgdag_kiezen = True
        self.price_category.save(update_fields=["bezorgdag_kiezen"])
        self.assertTrue(webshop_klant_kiest_dag(self.tenant, None))


class VerzendConfigTests(FrozenTimeMixin, MadeFlowTestCase):
    def test_dag_kiezen_en_post(self) -> None:
        _zet_cutoff(self.tenant, 1)
        self.assertEqual(
            verzend_config(self.tenant, self.price_category, None, []),
            {"dag_kiezen": True, "ship_date": None},
        )
        self.tenant.bezorgdag_kiezen = False
        self.assertEqual(
            verzend_config(self.tenant, self.price_category, None, []),
            {"dag_kiezen": False, "post_vanaf": None, "ship_date": "2026-05-07"},
        )
        self.tenant.verzenddagen = []
        self.assertEqual(
            verzend_config(self.tenant, self.price_category, None, [])["ship_error"],
            "Er is op dit moment geen verzenddag beschikbaar.",
        )


class AdresMetDelenTests(MadeFlowTestCase):
    def test_vangnet(self) -> None:
        self.assertIsNone(adres_met_delen(None))
        al = {"shipping_address_1": "x", "shipping_house_number": "3"}
        self.assertIs(adres_met_delen(al), al)
        zeker = adres_met_delen({"shipping_address_1": "Dorpsstraat 12a"})
        assert zeker is not None
        self.assertEqual(zeker["shipping_house_number_suffix"], "a")
        with self.assertRaises(ValueError):
            adres_met_delen({"shipping_address_1": "Dorpsstraat"})
