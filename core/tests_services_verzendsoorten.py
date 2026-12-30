"""update_verzendsoorten: prijzen incl naar excl, brievenbuspakje aan/uit, fail-closed (COMMIT_14a)."""

from __future__ import annotations

from decimal import Decimal

from core.models import ActivityLog, Tenant
from core.services.bestelproces import update_verzendsoorten
from core.test_base import MadeFlowTestCase, TwoTenantTestCase
from pricing.utils import incl_to_excl
from products.models import ProductPrice
from products.services.verzendproduct import verzendproduct_voor
from products.utils import ensure_shipping_product


def _bewaar(tenant: Tenant, actor: object, **velden: object) -> None:
    kwargs: dict[str, object] = {
        "pakket_prijs": None,
        "brievenbuspakje_aan": False,
        "brievenbus_prijs": None,
        "max_gram": None,
        "actor": actor,
    }
    kwargs.update(velden)
    update_verzendsoorten(tenant, **kwargs)  # type: ignore[arg-type]


def _retail(tenant: Tenant, soort: str) -> Decimal:
    product = verzendproduct_voor(tenant, soort)
    assert product is not None
    return ProductPrice.objects.get(product=product, category__slug="retail").price


class VerzendsoortenServiceTests(MadeFlowTestCase):
    def test_opslaan_pakket_prijs_incl_wordt_excl(self) -> None:
        _bewaar(self.tenant, self.user, pakket_prijs=Decimal("7.95"))
        self.assertEqual(
            _retail(self.tenant, "pakket"), incl_to_excl(Decimal("7.95"), Decimal("0.09"))
        )

    def test_brievenbuspakje_aan_met_prijs(self) -> None:
        _bewaar(
            self.tenant,
            self.user,
            brievenbuspakje_aan=True,
            brievenbus_prijs=Decimal("3.95"),
            max_gram=1500,
        )
        self.tenant.refresh_from_db()
        self.assertTrue(self.tenant.brievenbuspakje_aan)
        self.assertEqual(self.tenant.brievenbus_max_gram, 1500)
        self.assertEqual(
            _retail(self.tenant, "brievenbuspakje"), incl_to_excl(Decimal("3.95"), Decimal("0.09"))
        )

    def test_brievenbuspakje_aan_zonder_prijs_faalt(self) -> None:
        with self.assertRaises(ValueError):
            _bewaar(self.tenant, self.user, brievenbuspakje_aan=True, pakket_prijs=Decimal("7.95"))
        self.tenant.refresh_from_db()
        self.assertFalse(self.tenant.brievenbuspakje_aan)
        self.assertIsNone(verzendproduct_voor(self.tenant, "pakket"))

    def test_brievenbuspakje_uit_laat_product_staan(self) -> None:
        _bewaar(self.tenant, self.user, brievenbuspakje_aan=True, brievenbus_prijs=Decimal("3.95"))
        _bewaar(self.tenant, self.user, brievenbuspakje_aan=False)
        self.tenant.refresh_from_db()
        self.assertFalse(self.tenant.brievenbuspakje_aan)
        self.assertIsNotNone(verzendproduct_voor(self.tenant, "brievenbuspakje"))

    def test_max_gram_buiten_bereik_faalt(self) -> None:
        for gram in (99, 30001):
            with self.subTest(gram=gram), self.assertRaises(ValueError):
                _bewaar(self.tenant, self.user, max_gram=gram)

    def test_bezorgprijs_blijft_ongewijzigd(self) -> None:
        bezorgen = ensure_shipping_product(self.tenant)
        ProductPrice.objects.filter(product=bezorgen).update(price=Decimal("2.06"))
        _bewaar(self.tenant, self.user, pakket_prijs=Decimal("7.95"))
        self.assertEqual(ProductPrice.objects.get(product=bezorgen).price, Decimal("2.06"))

    def test_log_activity_bij_opslaan(self) -> None:
        _bewaar(self.tenant, self.user, brievenbuspakje_aan=True, brievenbus_prijs=Decimal("3.95"))
        log = ActivityLog.objects.filter(
            tenant=self.tenant, action="tenant_verzendsoorten_updated"
        ).latest("pk")
        self.assertEqual(log.changes["brievenbuspakje_aan"], {"old": False, "new": True})


class VerzendsoortenTenantTests(TwoTenantTestCase):
    def test_tenant_isolatie(self) -> None:
        _bewaar(self.tenant, self.user, pakket_prijs=Decimal("7.95"))
        self.assertIsNone(verzendproduct_voor(self.other_tenant, "pakket"))


class PakketMaxGramServiceTests(MadeFlowTestCase):
    """Maximaal gewicht per pakket: leeg = één pakket per bestelling (oud gedrag)."""

    def test_default_leeg(self) -> None:
        self.assertIsNone(Tenant.objects.get(pk=self.tenant.pk).pakket_max_gram)

    def test_opslaan_en_weer_leeg(self) -> None:
        _bewaar(self.tenant, self.user, pakket_max_gram=20000)
        self.tenant.refresh_from_db()
        self.assertEqual(self.tenant.pakket_max_gram, 20000)
        log = ActivityLog.objects.filter(action="tenant_verzendsoorten_updated").latest("pk")
        self.assertEqual(log.changes["pakket_max_gram"], {"old": None, "new": 20000})
        _bewaar(self.tenant, self.user, pakket_max_gram=None)
        self.tenant.refresh_from_db()
        self.assertIsNone(self.tenant.pakket_max_gram)

    def test_buiten_grenzen_faalt_zonder_opslaan(self) -> None:
        for waarde in (999, 31501):
            with self.subTest(waarde=waarde), self.assertRaises(ValueError):
                _bewaar(self.tenant, self.user, pakket_max_gram=waarde)
        self.tenant.refresh_from_db()
        self.assertIsNone(self.tenant.pakket_max_gram)
