"""Weigerredenen van een vaste bestelling in de webshop in vier talen (BO04T131 en verder)."""

from __future__ import annotations

from datetime import timedelta

from django.utils import timezone

from products.models import Product
from shop.tests_order_edit import ShopOrderEditTestBase

GEEN_VERZENDPRODUCT_ADRES = {
    "nl": "Deze klant heeft geen bezorgadres; vul dat eerst in op de klantkaart.",
    "en": "This customer has no delivery address; enter it on the customer card first.",
    "de": "Dieser Kunde hat keine Lieferadresse; trage sie zuerst in der Kundenkarte ein.",
    "fr": "Ce client n’a pas d’adresse de livraison ; saisissez-la d’abord sur la fiche client.",
}
BEZORGT_NIET = {
    "nl": "Deze bakkerij bezorgt niet, dus dit kan niet automatisch terugkomen.",
    "en": "This bakery does not deliver, so this cannot repeat automatically.",
    "de": "Diese Bäckerei liefert nicht, daher kann das nicht automatisch wiederkommen.",
    "fr": "Cette boulangerie ne livre pas, cette commande ne peut donc pas revenir automatiquement.",
}


class WeigerredenWebshopTests(ShopOrderEditTestBase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.save(update_fields=["language_pack"])
        self.order.fulfilment_type = "delivery"
        self.order.pickup_date = None
        self.order.pickup_location = None
        self.order.delivery_date = timezone.localdate() + timedelta(days=7)
        self.order.save()
        Product.objects.create(
            tenant=self.tenant,
            name="Bezorgkosten",
            vat_category=self.vat_laag,
            is_active=True,
            is_shipping_fee=True,
        )

    def _toon(self, taal: str) -> str:
        self.customer.language_preference = taal
        self.customer.save(update_fields=["language_preference"])
        self.client.force_login(self.user)
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        return " ".join(response.content.decode().split())

    def test_reden_zonder_bezorgadres_in_de_taal_van_de_klant(self) -> None:
        for taal, zin in GEEN_VERZENDPRODUCT_ADRES.items():
            html = self._toon(taal)
            self.assertIn(zin, html, taal)

    def test_reden_bakkerij_bezorgt_niet_in_de_taal_van_de_klant(self) -> None:
        self.tenant.fulfilment_mode = "pickup_only"
        self.tenant.save(update_fields=["fulfilment_mode"])
        for taal, zin in BEZORGT_NIET.items():
            html = self._toon(taal)
            self.assertIn(zin, html, taal)
