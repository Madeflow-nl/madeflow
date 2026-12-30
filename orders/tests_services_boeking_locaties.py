"""Boekmodus: alleen afhaallocaties waar de boeking kan (docs/features/boeking-product.md).

Een locatie valt weg als geen van haar open dagen samenvalt met de weekdagen van
de boeking. Gewone mandjes houden alle locaties.
"""

from __future__ import annotations

from django.test import override_settings
from rest_framework.test import APIClient

from core.models import Tenant
from core.test_base import MadeFlowTestCase
from orders.models import PickupLocation
from orders.services.available_dates import locaties_voor_boeking
from products.models import Product

SHOP_DOMAIN = "testbakkerij.nl"
ZATERDAG, ZONDAG = 6, 7


class _Fixture(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.winkel = PickupLocation.objects.create(
            tenant=self.tenant, name="Winkel", is_active=True, open_days=[4, 5, 6, 7]
        )
        self.hoeve = PickupLocation.objects.create(
            tenant=self.tenant, name="Hoeve", is_active=True, open_days=[ZATERDAG]
        )
        self.workshop = Product.objects.create(
            tenant=self.tenant,
            name="Workshop",
            is_active=True,
            is_boeking=True,
            vat_category=self.vat_laag,
            available_days=[ZONDAG],
        )
        self.brood = Product.objects.create(
            tenant=self.tenant, name="Brood", is_active=True, vat_category=self.vat_laag
        )


class LocatiesVoorBoekingServiceTests(_Fixture):
    def test_boeking_houdt_alleen_overlappende_locatie(self) -> None:
        result = locaties_voor_boeking([self.winkel, self.hoeve], [self.workshop])
        self.assertEqual(result, [self.winkel])

    def test_gewoon_mandje_houdt_alles(self) -> None:
        result = locaties_voor_boeking([self.winkel, self.hoeve], [self.brood])
        self.assertEqual(result, [self.winkel, self.hoeve])

    def test_gemengd_mandje_houdt_alles(self) -> None:
        result = locaties_voor_boeking([self.winkel, self.hoeve], [self.workshop, self.brood])
        self.assertEqual(result, [self.winkel, self.hoeve])

    def test_leeg_mandje_houdt_alles(self) -> None:
        self.assertEqual(locaties_voor_boeking([self.hoeve], []), [self.hoeve])

    def test_locatie_zonder_open_dagen_is_elke_dag_open(self) -> None:
        altijd = PickupLocation.objects.create(
            tenant=self.tenant, name="Altijd", is_active=True, open_days=[]
        )
        self.assertEqual(locaties_voor_boeking([altijd, self.hoeve], [self.workshop]), [altijd])

    def test_boeking_zonder_weekdagen_kan_overal(self) -> None:
        self.workshop.available_days = []
        self.assertEqual(
            locaties_voor_boeking([self.winkel, self.hoeve], [self.workshop]),
            [self.winkel, self.hoeve],
        )

    def test_variant_erft_dagen_van_parent(self) -> None:
        variant = Product.objects.create(
            tenant=self.tenant, name="Workshop duo", is_active=True, parent=self.workshop
        )
        self.assertEqual(locaties_voor_boeking([self.winkel, self.hoeve], [variant]), [self.winkel])

    def test_nergens_overlap_geeft_lege_lijst(self) -> None:
        self.assertEqual(locaties_voor_boeking([self.hoeve], [self.workshop]), [])


@override_settings(ALLOWED_HOSTS=["*"])
class PickupLocationsEndpointBoekingTests(_Fixture):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.domain = SHOP_DOMAIN
        self.tenant.save(update_fields=["domain"])
        self.api = APIClient()

    def _names(self, **params: str) -> list[str]:
        resp = self.api.get("/api/pickup-locations/", params, HTTP_HOST=SHOP_DOMAIN)
        self.assertEqual(resp.status_code, 200)
        return sorted(loc["name"] for loc in resp.json())

    def test_boeking_in_mandje_filtert(self) -> None:
        self.assertEqual(self._names(products=str(self.workshop.pk)), ["Winkel"])

    def test_brood_in_mandje_filtert_niet(self) -> None:
        self.assertEqual(self._names(products=str(self.brood.pk)), ["Hoeve", "Winkel"])

    def test_zonder_mandje_ongewijzigd(self) -> None:
        self.assertEqual(self._names(), ["Hoeve", "Winkel"])

    def test_ongeldige_products_param_is_geen_500(self) -> None:
        self.assertEqual(self._names(products="abc,,999999"), ["Hoeve", "Winkel"])

    def test_boeking_van_andere_tenant_filtert_niet(self) -> None:
        other = Tenant.objects.create(name="Andere", slug="andere-locaties")
        vreemd = Product.objects.create(
            tenant=other, name="Vreemd", is_active=True, is_boeking=True, available_days=[1]
        )
        self.assertEqual(self._names(products=str(vreemd.pk)), ["Hoeve", "Winkel"])
