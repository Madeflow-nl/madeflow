"""Verzend- en retourbeleid van de winkelpagina's (docs/features/winkelpaginas.md, "Markup").

Zelfde tarieven en rekenregel als de checkout; gratis boven de drempel; zonder retourlabel
"voor rekening van de klant"; niet per post = geen bedrag.
"""

from __future__ import annotations

from decimal import Decimal

from core.models import Tenant
from products.models import Product
from shop.services.winkelverzending import (
    geen_retour_jsonld,
    laad_verzendbeleid,
    niet_verzonden_jsonld,
    retour_jsonld,
    verzend_jsonld,
)
from shop.tests_winkelpagina import WinkelpaginaBasis


class WinkelverzendingTests(WinkelpaginaBasis):
    def _zakken(self) -> tuple[Product, Product]:
        een, vijf = self.lennox.variants.order_by("weight_grams")
        return een, vijf

    def test_tarieven_zoals_de_checkout(self) -> None:
        self._verzending(brievenbus=True)
        with self.assertNumQueries(2):
            beleid = laad_verzendbeleid(self.tenant)
        self.assertEqual(
            beleid.tarief, {"pakket": Decimal("8.95"), "brievenbuspakje": Decimal("4.25")}
        )
        self.assertEqual(beleid.retour_incl, Decimal("8.95"))
        self.lennox.refresh_from_db()
        een, vijf = self._zakken()
        self.assertEqual(beleid.kosten(self.lennox, een, Decimal("3.75")), Decimal("4.25"))
        self.assertEqual(beleid.kosten(self.lennox, vijf, Decimal("13.25")), Decimal("8.95"))

    def test_gratis_boven_de_drempel_en_niet_per_post(self) -> None:
        self._verzending()
        Tenant.objects.filter(pk=self.tenant.pk).update(free_shipping_threshold=Decimal("10"))
        self.tenant.refresh_from_db()
        beleid = laad_verzendbeleid(self.tenant)
        een, vijf = self._zakken()
        self.assertEqual(beleid.kosten(self.lennox, vijf, Decimal("13.25")), Decimal("0.00"))
        self.assertEqual(beleid.kosten(self.lennox, een, Decimal("3.75")), Decimal("8.95"))
        self.lennox.niet_per_post = True
        self.assertIsNone(beleid.kosten(self.lennox, een, Decimal("3.75")))

    def test_zonder_verzendproducten_geen_bedrag(self) -> None:
        beleid = laad_verzendbeleid(self.tenant)
        self.assertIsNone(beleid.kosten(self.lennox, self._zakken()[0], Decimal("3.75")))

    def test_jsonld(self) -> None:
        self.assertEqual(verzend_jsonld(Decimal("4.25"))["shippingRate"]["value"], "4.25")
        beleid = laad_verzendbeleid(self.tenant)
        retour = retour_jsonld(beleid)
        self.assertEqual(retour["merchantReturnDays"], 14)
        self.assertEqual(
            retour["returnFees"], "https://schema.org/ReturnFeesCustomerResponsibility"
        )

    def test_levertijd_volgt_bestelgrens_en_verzenddagen(self) -> None:
        """Google "Missing field deliveryTime" (9 nov): tijd tot verzending zoals de checkout,
        onderweg 1 tot 2 werkdagen, werkdagen = de verzenddagen van de bakkerij."""
        Tenant.objects.filter(pk=self.tenant.pk).update(
            order_cutoff_days=2, verzenddagen=[1, 2, 3, 4, 5]
        )
        self.tenant.refresh_from_db()
        beleid = laad_verzendbeleid(self.tenant)
        een, _ = self._zakken()
        tijd = beleid.levertijd(self.lennox, een)
        assert tijd is not None
        self.assertEqual(
            (tijd["handlingTime"]["minValue"], tijd["handlingTime"]["maxValue"]), (2, 3)
        )
        self.assertEqual((tijd["transitTime"]["minValue"], tijd["transitTime"]["maxValue"]), (1, 2))
        self.assertEqual(len(tijd["businessDays"]["dayOfWeek"]), 5)
        self.assertEqual(tijd["businessDays"]["dayOfWeek"][0], "https://schema.org/Monday")
        details = verzend_jsonld(Decimal("4.25"), tijd)
        self.assertEqual(details["deliveryTime"], tijd)
        self.assertNotIn("deliveryTime", verzend_jsonld(Decimal("4.25")))

    def test_levertijd_langere_termijn_van_het_product(self) -> None:
        """Koffie op bestelling (7 dagen) wint van de algemene besteltermijn."""
        Tenant.objects.filter(pk=self.tenant.pk).update(order_cutoff_days=2)
        self.tenant.refresh_from_db()
        self.lennox.min_order_cutoff_days = 7
        beleid = laad_verzendbeleid(self.tenant)
        tijd = beleid.levertijd(self.lennox, self._zakken()[0])
        assert tijd is not None
        self.assertEqual(tijd["handlingTime"]["minValue"], 7)

    def test_zonder_verzenddagen_geen_levertijd(self) -> None:
        Tenant.objects.filter(pk=self.tenant.pk).update(verzenddagen=[])
        self.tenant.refresh_from_db()
        beleid = laad_verzendbeleid(self.tenant)
        self.assertIsNone(beleid.levertijd(self.lennox, self._zakken()[0]))


class WinkelverzendingPakketPerGewichtTests(WinkelpaginaBasis):
    """Verzendkosten per pakket (docs/features/verzenden-per-post.md): de feed rekent per zak."""

    def test_zware_zak_meer_pakketten(self) -> None:
        self._verzending()
        Tenant.objects.filter(pk=self.tenant.pk).update(pakket_max_gram=2000)
        self.tenant.refresh_from_db()
        beleid = laad_verzendbeleid(self.tenant)
        een, vijf = self.lennox.variants.order_by("weight_grams")
        self.assertEqual(vijf.weight_grams, 5000)
        # 5000 g bij max 2000 g = 3 pakketten van 8,95.
        self.assertEqual(beleid.kosten(self.lennox, vijf, Decimal("13.25")), Decimal("26.85"))
        self.assertEqual(beleid.kosten(self.lennox, een, Decimal("3.75")), Decimal("8.95"))

    def test_leeg_maximum_een_pakket(self) -> None:
        self._verzending()
        beleid = laad_verzendbeleid(self.tenant)
        _een, vijf = self.lennox.variants.order_by("weight_grams")
        self.assertEqual(beleid.kosten(self.lennox, vijf, Decimal("13.25")), Decimal("8.95"))

    def test_excl_categorie_zoals_de_orderregel(self) -> None:
        """Toont de standaardcategorie excl btw, dan rekent de feed N pakketten als de order."""
        from orders.services.order_line_pricing import _calculate_line_prices
        from products.models import PriceCategory, ProductPrice

        self._verzending()
        PriceCategory.objects.filter(tenant=self.tenant, is_default=True).update(
            display_incl_vat=False
        )
        ProductPrice.objects.filter(
            product__tenant=self.tenant, product__shipping_kind="pakket"
        ).update(price=Decimal("6.376147"))
        Tenant.objects.filter(pk=self.tenant.pk).update(pakket_max_gram=2000)
        self.tenant.refresh_from_db()
        beleid = laad_verzendbeleid(self.tenant)
        _een, vijf = self.lennox.variants.order_by("weight_grams")
        _stuk, excl, _btw = _calculate_line_prices(
            price=Decimal("6.376147"), quantity=3, vat_rate=Decimal("0.09"), display_incl_vat=False
        )
        self.assertEqual(excl, Decimal("19.13"))  # afgeronde stukprijs 6,38 x 3 zou 19,14 zijn
        self.assertEqual(beleid.kosten(self.lennox, vijf, Decimal("13.25")), excl)

    def test_vers_brood_gaat_niet_per_post_en_retour_niet_mogelijk(self) -> None:
        """Search Console (13 nov): shippingDetails en hasMerchantReturnPolicy bij vers brood."""
        verzending = niet_verzonden_jsonld()
        self.assertIs(verzending["doesNotShip"], True)
        self.assertEqual(verzending["shippingDestination"]["addressCountry"], "NL")
        self.assertNotIn("shippingRate", verzending)
        retour = geen_retour_jsonld()
        self.assertEqual(
            retour["returnPolicyCategory"], "https://schema.org/MerchantReturnNotPermitted"
        )
        self.assertNotIn("merchantReturnDays", retour)
