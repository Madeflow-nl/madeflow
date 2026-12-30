"""Het deeg-hold-endpoint: claimen vanuit de checkout, en wat het niet mag.

Het endpoint is publiek (een klant in de checkout heeft geen account), dus de
grenzen zijn hier de test: de server rekent de grammen zelf uit, een mandje van
een andere bakkerij levert niets op, en de eigen sessie blokkeert zichzelf niet.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import override_settings
from rest_framework.response import Response
from rest_framework.test import APIClient

from core.models import Tenant
from core.test_base import MadeFlowTestCase, TwoTenantTestCase
from products.models import DoughPool, DoughPoolMember, Product
from products.services.availability import check_and_reserve
from products.services.dough_hold import HOLDER_SESSION_KEY, held_per_dag

WOENSDAG = date(2026, 4, 15)
URL = "/api/checkout-config/dough-hold/"


def _schema(kilos: str = "10.000") -> dict[str, object]:
    schema: dict[str, object] = {
        str(i): {"bakes": False, "kilos": "0", "serves": []} for i in range(1, 8)
    }
    schema["3"] = {"bakes": True, "kilos": kilos, "serves": [3]}
    return schema


@override_settings(ROOT_URLCONF="shop.urls")
def _held(tenant: Tenant, pool_id: int, dag: date, exclude_session: str | None = None) -> Decimal:
    """Alles wat er op die afhaaldag vastgehouden wordt, als een getal."""
    return sum(held_per_dag(tenant, pool_id, [dag], exclude_session).values(), Decimal(0))


class DoughHoldEndpointTests(MadeFlowTestCase):
    """Pot van 10 kg, broden van 1000 gram deeg."""

    def setUp(self) -> None:
        super().setUp()
        cache.clear()
        self.tenant.dough_pool_enabled = True
        self.tenant.save(update_fields=["dough_pool_enabled"])
        self.pool = DoughPool.objects.create(
            name="Wit", tenant=self.tenant, bake_schedule=_schema("100.000")
        )
        self.brood = self._lid("Desembrood")
        self.pistolet = self._lid("Pistolet")
        self.api = APIClient()

    def _lid(self, naam: str) -> Product:
        product = Product.objects.create(
            tenant=self.tenant, name=naam, is_active=True, vat_category=self.vat_laag
        )
        DoughPoolMember.objects.create(
            pool=self.pool,
            product=product,
            tenant=self.tenant,
            manual_dough_grams=Decimal("1000.00"),
        )
        return product

    def _claim(self, **aantallen: int) -> Response:
        items = [
            {"product_id": getattr(self, naam).pk, "quantity": aantal}
            for naam, aantal in aantallen.items()
        ]
        return self.api.post(
            URL, data={"date": WOENSDAG.isoformat(), "items": items}, format="json"
        )

    def test_claimen_houdt_het_deeg_vast(self) -> None:
        resp = self._claim(brood=3)
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertEqual(resp.data["pools"], 1)
        self.assertEqual(_held(self.tenant, self.pool.pk, WOENSDAG), Decimal("3000.00"))

    def test_twee_producten_uit_dezelfde_bak_tellen_op(self) -> None:
        self._claim(brood=3, pistolet=2)
        self.assertEqual(_held(self.tenant, self.pool.pk, WOENSDAG), Decimal("5000.00"))

    def test_opnieuw_claimen_volgt_het_gewijzigde_mandje(self) -> None:
        """De klant haalt er iets uit; de hold moet mee omlaag, niet stapelen."""
        self._claim(brood=6)
        self._claim(brood=2)
        self.assertEqual(_held(self.tenant, self.pool.pk, WOENSDAG), Decimal("2000.00"))

    def test_de_eigen_sessie_ziet_zijn_eigen_hold_niet_als_blokkade(self) -> None:
        self._claim(brood=6)
        # De identiteit staat in de sessie-DATA, niet in de sessie-sleutel: die
        # wisselt zodra de klant onderweg inlogt.
        eigen = self.api.session[HOLDER_SESSION_KEY]
        self.assertEqual(
            _held(self.tenant, self.pool.pk, WOENSDAG, exclude_session=eigen), Decimal(0)
        )

    def test_de_identiteit_overleeft_het_inloggen(self) -> None:
        """Logt de klant midden in de checkout in, dan blijft zijn claim van hem.

        Django vernieuwt bij het inloggen de sessie-sleutel maar behoudt de data;
        hing de hold aan de sleutel, dan stond zijn eigen teller daarna tien
        minuten te laag door zijn eigen mandje.
        """
        self._claim(brood=6)
        voor = self.api.session[HOLDER_SESSION_KEY]
        sleutel_voor = self.api.session.session_key

        klant = User.objects.create_user(username="klant", password="testpass123")
        self.api.force_login(klant)

        self.assertNotEqual(self.api.session.session_key, sleutel_voor)
        self.assertEqual(self.api.session[HOLDER_SESSION_KEY], voor)
        self.assertEqual(
            _held(self.tenant, self.pool.pk, WOENSDAG, exclude_session=voor), Decimal(0)
        )

    def test_de_teller_van_een_andere_klant_zakt_wel(self) -> None:
        self._claim(brood=6)
        self.assertEqual(_held(self.tenant, self.pool.pk, WOENSDAG), Decimal("6000.00"))

    def test_leeg_mandje_houdt_niets_vast(self) -> None:
        resp = self.api.post(URL, data={"date": WOENSDAG.isoformat(), "items": []}, format="json")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data["pools"], 0)

    def test_product_buiten_een_pot_houdt_niets_vast(self) -> None:
        los = Product.objects.create(tenant=self.tenant, name="Taart", is_active=True)
        resp = self.api.post(
            URL,
            data={"date": WOENSDAG.isoformat(), "items": [{"product_id": los.pk, "quantity": 2}]},
            format="json",
        )
        self.assertEqual(resp.data["pools"], 0)

    def test_dag_zonder_bak_houdt_niets_vast(self) -> None:
        resp = self.api.post(
            URL,
            data={
                "date": date(2026, 4, 18).isoformat(),  # zaterdag; de pot bakt woensdag
                "items": [{"product_id": self.brood.pk, "quantity": 2}],
            },
            format="json",
        )
        self.assertEqual(resp.data["pools"], 0)

    def test_vlag_uit_houdt_niets_vast(self) -> None:
        self.tenant.dough_pool_enabled = False
        self.tenant.save(update_fields=["dough_pool_enabled"])
        self.assertEqual(self._claim(brood=6).data["pools"], 0)

    def test_negatief_aantal_wordt_geweigerd(self) -> None:
        resp = self.api.post(
            URL,
            data={
                "date": WOENSDAG.isoformat(),
                "items": [{"product_id": self.brood.pk, "quantity": -5}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400)

    def test_datum_is_verplicht(self) -> None:
        resp = self.api.post(URL, data={"items": []}, format="json")
        self.assertEqual(resp.status_code, 400)

    def test_de_klant_kan_zijn_eigen_gewicht_niet_meesturen(self) -> None:
        """Een meegestuurd gewicht wordt genegeerd; de server weegt zelf."""
        resp = self.api.post(
            URL,
            data={
                "date": WOENSDAG.isoformat(),
                "items": [{"product_id": self.brood.pk, "quantity": 3, "grams": "1"}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(_held(self.tenant, self.pool.pk, WOENSDAG), Decimal("3000.00"))


@override_settings(ROOT_URLCONF="shop.urls")
class DoughHoldTenantTests(TwoTenantTestCase):
    """Een product van een andere bakkerij houdt hier niets vast."""

    def test_product_van_een_andere_bakkerij_telt_niet(self) -> None:
        cache.clear()
        for tenant in (self.tenant, self.other_tenant):
            tenant.dough_pool_enabled = True
            tenant.save(update_fields=["dough_pool_enabled"])
        andere_pool = DoughPool.objects.create(
            name="Wit", tenant=self.other_tenant, bake_schedule=_schema()
        )
        vreemd = Product.objects.create(tenant=self.other_tenant, name="Brood", is_active=True)
        DoughPoolMember.objects.create(
            pool=andere_pool,
            product=vreemd,
            tenant=self.other_tenant,
            manual_dough_grams=Decimal("1000.00"),
        )
        api = APIClient()
        resp = api.post(
            URL,
            data={
                "date": WOENSDAG.isoformat(),
                "items": [{"product_id": vreemd.pk, "quantity": 5}],
            },
            format="json",
        )
        self.assertEqual(resp.data["pools"], 0)
        self.assertEqual(_held(self.other_tenant, andere_pool.pk, WOENSDAG), Decimal(0))


@override_settings(ROOT_URLCONF="shop.urls")
class DoughHoldMisbruikTests(MadeFlowTestCase):
    """Wat een publiek endpoint moet weerstaan.

    Drie gaten die de koude blik vlak voor de merge vond: een claim die groter
    is dan de bak, een hold die de harde muur dichtzet, en een ingelogde klant
    die stil een 403 kreeg.
    """

    def setUp(self) -> None:
        super().setUp()
        cache.clear()
        self.tenant.dough_pool_enabled = True
        self.tenant.save(update_fields=["dough_pool_enabled"])
        self.pool = DoughPool.objects.create(
            name="Wit", tenant=self.tenant, bake_schedule=_schema()
        )
        self.brood = Product.objects.create(
            tenant=self.tenant, name="Desembrood", is_active=True, vat_category=self.vat_laag
        )
        DoughPoolMember.objects.create(
            pool=self.pool,
            product=self.brood,
            tenant=self.tenant,
            manual_dough_grams=Decimal("1000.00"),
        )
        self.api = APIClient()

    def test_er_wordt_nooit_meer_vastgehouden_dan_er_in_de_bak_zit(self) -> None:
        """Honderd regels maal negenhonderd stuks is geen tienduizenden kilo's."""
        items = [{"product_id": self.brood.pk, "quantity": 999} for _ in range(100)]
        resp = self.api.post(
            URL, data={"date": WOENSDAG.isoformat(), "items": items}, format="json"
        )
        self.assertEqual(resp.status_code, 200)
        # Hooguit een kwart van de pot van 10 kg (B7), niet de hele bak.
        self.assertEqual(_held(self.tenant, self.pool.pk, WOENSDAG), Decimal("2500"))

    def test_een_ip_houdt_samen_hooguit_de_helft_vast(self) -> None:
        """B7: elk anoniem verzoek is een nieuwe vasthouder; per IP samen max 50%."""
        items = [{"product_id": self.brood.pk, "quantity": 999}]
        for _ in range(4):
            APIClient().post(
                URL,
                data={"date": WOENSDAG.isoformat(), "items": items},
                format="json",
                HTTP_CF_CONNECTING_IP="203.0.113.7",
            )
        self.assertEqual(_held(self.tenant, self.pool.pk, WOENSDAG), Decimal("5000"))
        # Een ander IP heeft zijn eigen ruimte.
        APIClient().post(
            URL,
            data={"date": WOENSDAG.isoformat(), "items": items},
            format="json",
            HTTP_CF_CONNECTING_IP="198.51.100.9",
        )
        self.assertEqual(_held(self.tenant, self.pool.pk, WOENSDAG), Decimal("7500"))

    def test_een_hold_zet_de_muur_niet_dicht(self) -> None:
        """Een hold is advies. Wie niets koopt mag de verkoop niet stilleggen."""
        items = [{"product_id": self.brood.pk, "quantity": 999} for _ in range(100)]
        self.api.post(URL, data={"date": WOENSDAG.isoformat(), "items": items}, format="json")
        ok, available = check_and_reserve(self.brood, WOENSDAG, self.tenant, 1, "andere-sessie")
        self.assertTrue(ok, "een vreemde hold blokkeert een echte bestelling")
        self.assertEqual(available, 10)

    def test_een_ingelogde_klant_kan_ook_claimen(self) -> None:
        """Zonder csrf-uitzondering kreeg juist de vaste klant een stille 403."""
        klant = User.objects.create_user(username="vaste-klant", password="testpass123")
        api = APIClient(enforce_csrf_checks=True)
        api.force_login(klant)
        resp = api.post(
            URL,
            data={
                "date": WOENSDAG.isoformat(),
                "items": [{"product_id": self.brood.pk, "quantity": 2}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertEqual(_held(self.tenant, self.pool.pk, WOENSDAG), Decimal("2000.00"))
