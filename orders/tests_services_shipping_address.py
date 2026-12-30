"""De bezorgadres-dict: precies de sleutels die create_order leest, of een fout.

De sleutels staan hier met naam in de test. Hernoemt iemand er een in
`_apply_shipping_address`, dan valt deze test om in plaats van dat er stil een
bezorgorder zonder adres ontstaat.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

from core.test_base import MadeFlowTestCase
from customers.models import Address
from orders.services.order_create import OrderLineInput, create_order
from orders.services.shipping_address import (
    MissingShippingAddressError,
    build_shipping_address_for_customer,
    build_shipping_address_for_template,
    shipping_address_lines,
    shipping_address_lines_for_template,
)
from products.models import Product, ProductPrice
from recurring_orders.models import ScheduleTemplate

VERWACHTE_SLEUTELS = {
    "billing_name",
    "billing_email",
    "billing_phone",
    "billing_company",
    "billing_vat_id",
    "billing_kvk_number",
    "shipping_name",
    "shipping_company",
    "shipping_address_1",
    "shipping_address_2",
    "shipping_postcode",
    "shipping_city",
    "shipping_country",
}


class BezorgadresDictTests(MadeFlowTestCase):
    """build_shipping_address_for_customer en _for_template."""

    def setUp(self) -> None:
        super().setUp()
        self.customer.company_name = "De Lepel BV"
        self.customer.phone = "0301234567"
        self.customer.save(update_fields=["company_name", "phone"])

    def _shipping_address(self) -> Address:
        return Address.objects.create(
            customer=self.customer,
            kind=Address.KIND_SHIPPING,
            first_name="Anne",
            last_name="Bakker",
            address_1="Keukenstraat 4",
            address_2="achterom",
            postcode="1234 AB",
            city="Teststad",
            country="NL",
        )

    def test_klant_met_bezorgadres_levert_de_volledige_sleutelset(self) -> None:
        self._shipping_address()

        adres = build_shipping_address_for_customer(self.customer)

        self.assertEqual(set(adres), VERWACHTE_SLEUTELS)
        self.assertEqual(adres["shipping_name"], "Anne Bakker")
        self.assertEqual(adres["shipping_address_1"], "Keukenstraat 4")
        self.assertEqual(adres["shipping_address_2"], "achterom")
        self.assertEqual(adres["shipping_postcode"], "1234 AB")
        self.assertEqual(adres["shipping_city"], "Teststad")
        self.assertEqual(adres["shipping_country"], "NL")
        self.assertEqual(adres["billing_name"], self.customer.name)

    def test_klant_zonder_bezorgadres_valt_terug_op_het_factuuradres(self) -> None:
        Address.objects.create(
            customer=self.customer,
            kind=Address.KIND_BILLING,
            address_1="Kantoorlaan 9",
            postcode="5678 CD",
            city="Factuurstad",
        )

        adres = build_shipping_address_for_customer(self.customer)

        self.assertEqual(adres["shipping_address_1"], "Kantoorlaan 9")
        self.assertEqual(adres["shipping_city"], "Factuurstad")

    def test_klant_zonder_enig_adres_gooit_in_plaats_van_leeg_terug_te_geven(self) -> None:
        with self.assertRaises(MissingShippingAddressError):
            build_shipping_address_for_customer(self.customer)

    def test_sjabloon_met_snapshot_levert_dezelfde_sleutelset(self) -> None:
        self._shipping_address()
        template = ScheduleTemplate.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            fulfilment_type="delivery",
            pickup_location=None,
            payment_method="on_account",
            shipping_name="Restaurant De Lepel",
            shipping_address_1="Afwijkendeweg 12",
            shipping_postcode="9999 ZZ",
            shipping_city="Andersstad",
            shipping_country="NL",
        )

        adres = build_shipping_address_for_template(template)

        self.assertEqual(set(adres), VERWACHTE_SLEUTELS)
        self.assertEqual(adres["shipping_address_1"], "Afwijkendeweg 12")
        self.assertEqual(adres["shipping_city"], "Andersstad")

    def test_sjabloon_zonder_snapshot_volgt_het_live_klantadres(self) -> None:
        self._shipping_address()
        template = ScheduleTemplate.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            fulfilment_type="delivery",
            pickup_location=None,
            payment_method="on_account",
        )

        adres = build_shipping_address_for_template(template)

        self.assertEqual(adres["shipping_address_1"], "Keukenstraat 4")

    def test_sjabloon_zonder_snapshot_en_zonder_klantadres_gooit(self) -> None:
        template = ScheduleTemplate.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            fulfilment_type="delivery",
            pickup_location=None,
            payment_method="on_account",
        )

        with self.assertRaises(MissingShippingAddressError):
            build_shipping_address_for_template(template)


class BezorgadresDictVultEenEchteOrderTests(MadeFlowTestCase):
    """De bewijsstap: deze dict maakt via create_order een order met een adres."""

    def setUp(self) -> None:
        super().setUp()
        self.product = Product.objects.create(
            tenant=self.tenant,
            name="Brood",
            vat_category=self.vat_laag,
            is_active=True,
        )
        ProductPrice.objects.create(
            product=self.product, category=self.price_category, price=Decimal("5.00")
        )
        shipping_product = Product.objects.create(
            tenant=self.tenant,
            name="Bezorgkosten",
            vat_category=self.vat_laag,
            is_active=True,
            is_shipping_fee=True,
        )
        ProductPrice.objects.create(
            product=shipping_product, category=self.price_category, price=Decimal("2.50")
        )
        Address.objects.create(
            customer=self.customer,
            kind=Address.KIND_SHIPPING,
            address_1="Keukenstraat 4",
            postcode="1234 AB",
            city="Teststad",
            country="NL",
        )

    def test_de_dict_levert_een_bezorgorder_met_gevuld_adres(self) -> None:
        adres = build_shipping_address_for_customer(self.customer)

        order, _token = create_order(
            tenant=self.tenant,
            customer=self.customer,
            fulfilment_type="delivery",
            pickup_date=None,
            delivery_date=date.today() + timedelta(days=7),
            pickup_location=None,
            lines=[OrderLineInput(product_id=self.product.id, quantity=2)],
            payment_method="on_account",
            shipping_address=adres,
            skip_capacity_check=True,
        )

        self.assertEqual(order.fulfilment_type, "delivery")
        self.assertEqual(order.shipping_address_1, "Keukenstraat 4")
        self.assertEqual(order.shipping_city, "Teststad")


class BezorgadresRegelsTests(MadeFlowTestCase):
    """De weergavekant: leesbare regels, en nooit stilletjes leeg."""

    def test_regels_uit_de_vorm_met_voorvoegsels(self) -> None:
        regels = shipping_address_lines(
            {
                "shipping_company": "Restaurant De Lepel",
                "shipping_address_1": "Keukenstraat 4",
                "shipping_postcode": "1234 AB",
                "shipping_city": "Teststad",
            }
        )

        self.assertEqual(regels, ["Restaurant De Lepel", "Keukenstraat 4", "1234 AB Teststad"])

    def test_regels_uit_de_vorm_zonder_voorvoegsels(self) -> None:
        """Order.get_effective_shipping_address geeft deze vorm; hij mag niet leeg vallen."""
        regels = shipping_address_lines(
            {
                "company": "Restaurant De Lepel",
                "address_1": "Keukenstraat 4",
                "postcode": "1234 AB",
                "city": "Teststad",
            }
        )

        self.assertEqual(regels, ["Restaurant De Lepel", "Keukenstraat 4", "1234 AB Teststad"])

    def test_lege_delen_leveren_geen_lege_regels_op(self) -> None:
        regels = shipping_address_lines({"address_1": "Keukenstraat 4"})

        self.assertEqual(regels, ["Keukenstraat 4"])

    def test_sjabloon_zonder_enig_adres_levert_geen_regels_en_geen_fout(self) -> None:
        template = ScheduleTemplate.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            fulfilment_type="delivery",
            pickup_location=None,
            payment_method="on_account",
        )

        self.assertEqual(shipping_address_lines_for_template(template), [])

    def test_sjabloon_met_snapshot_levert_de_regels_van_de_snapshot(self) -> None:
        template = ScheduleTemplate.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            fulfilment_type="delivery",
            pickup_location=None,
            payment_method="on_account",
            shipping_company="Restaurant De Lepel",
            shipping_address_1="Keukenstraat 4",
            shipping_postcode="1234 AB",
            shipping_city="Teststad",
        )

        self.assertEqual(
            shipping_address_lines_for_template(template),
            ["Restaurant De Lepel", "Keukenstraat 4", "1234 AB Teststad"],
        )
