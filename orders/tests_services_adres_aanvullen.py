"""Adres aanvullen: delen en adresregel samen, alleen zolang er geen label is."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from django.utils import timezone

from core.models import ActivityLog
from core.test_base import TwoTenantTestCase
from integrations.models import VervoerderKoppeling, Zending
from orders.forms_verzenden import AdresAanvullenForm
from orders.models import Order
from orders.services.adres_aanvullen import AdresGeweigerd, adres_weigerreden, vul_adres_aan

DELEN = {
    "straat": "Mariënhoven",
    "huisnummer": "6",
    "toevoeging": "",
    "postcode": "6721SV",
    "plaats": "Bennekom",
}


class AdresAanvullenTests(TwoTenantTestCase):
    def _order(self, tenant: Any = None, **velden: Any) -> Order:
        tenant = tenant or self.tenant
        data: dict[str, Any] = {
            "tenant": tenant,
            "customer": self.customer if tenant == self.tenant else self.other_customer,
            "fulfilment_type": "delivery",
            "shipping_method": "pakket",
            "status": "processing",
            "order_date": timezone.now(),
            "total": Decimal("10"),
            "shipping_address_1": "Mariënhoven",
            "shipping_street": "Mariënhoven",
            "shipping_postcode": "6721SV",
            "shipping_city": "Bennekom",
        }
        data.update(velden)
        return Order.objects.create(**data)

    def test_zet_delen_en_adresregel_samen_en_logt(self) -> None:
        order = self._order()
        vul_adres_aan(
            tenant=self.tenant, order=order, delen={**DELEN, "toevoeging": "A"}, actor=self.user
        )
        order.refresh_from_db()
        self.assertEqual(order.shipping_house_number, "6")
        self.assertEqual(order.shipping_house_number_suffix, "A")
        self.assertEqual(order.shipping_address_1, "Mariënhoven 6 A")
        log = ActivityLog.objects.get(action="order_adres_aangevuld")
        self.assertEqual(log.changes["shipping_house_number"], {"old": "", "new": "6"})

    def test_na_een_label_mag_het_niet_meer(self) -> None:
        order = self._order()
        koppeling = VervoerderKoppeling.objects.create(tenant=self.tenant, provider="nep")
        Zending.objects.create(
            tenant=self.tenant,
            order=order,
            koppeling=koppeling,
            soort="pakket",
            referentie="r",
            status="label_gemaakt",
        )
        with self.assertRaisesMessage(AdresGeweigerd, "heeft al een label"):
            vul_adres_aan(tenant=self.tenant, order=order, delen=DELEN, actor=self.user)

    def test_na_een_mislukt_label_mag_het_wel(self) -> None:
        order = self._order()
        koppeling = VervoerderKoppeling.objects.create(tenant=self.tenant, provider="nep")
        Zending.objects.create(
            tenant=self.tenant,
            order=order,
            koppeling=koppeling,
            soort="pakket",
            referentie="r",
            status="fout",
        )
        self.assertIsNone(adres_weigerreden(self.tenant, order))

    def test_andere_bakkerij_of_onderweg_wordt_geweigerd(self) -> None:
        for order in (self._order(tenant=self.other_tenant), self._order(status="ready_shipping")):
            with self.subTest(order=order.pk), self.assertRaises(AdresGeweigerd):
                vul_adres_aan(tenant=self.tenant, order=order, delen=DELEN, actor=self.user)

    def test_form_controleert_nummer_en_postcode(self) -> None:
        order = self._order()
        goed = AdresAanvullenForm(
            {**DELEN, "order": order.pk, "postcode": "6721 sv"}, tenant=self.tenant
        )
        self.assertTrue(goed.is_valid(), goed.errors)
        self.assertEqual(goed.cleaned_data["postcode"], "6721SV")
        fout = AdresAanvullenForm(
            {**DELEN, "order": order.pk, "huisnummer": "6a", "postcode": "BE-1000"},
            tenant=self.tenant,
        )
        self.assertFalse(fout.is_valid())
        self.assertIn("huisnummer", fout.errors)
        self.assertIn("postcode", fout.errors)
        vreemd = self._order(tenant=self.other_tenant)
        self.assertFalse(
            AdresAanvullenForm({**DELEN, "order": vreemd.pk}, tenant=self.tenant).is_valid()
        )

    def test_na_mislukt_label_bij_de_vervoerder_komt_er_een_nieuwe_zending(self) -> None:
        order = self._order()
        koppeling = VervoerderKoppeling.objects.create(tenant=self.tenant, provider="nep")
        zending = Zending.objects.create(
            tenant=self.tenant,
            order=order,
            koppeling=koppeling,
            soort="pakket",
            referentie="PP-1-heen",
            status="fout",
            extern_id="NEP-1",
            barcode="3SOUD",
        )
        vul_adres_aan(tenant=self.tenant, order=order, delen=DELEN, actor=self.user)
        zending.refresh_from_db()
        self.assertEqual((zending.extern_id, zending.barcode), ("", ""))
        self.assertNotEqual(zending.referentie, "PP-1-heen")

    def test_opslaan_zonder_wijziging_houdt_de_zending(self) -> None:
        order = self._order()
        vul_adres_aan(tenant=self.tenant, order=order, delen=DELEN, actor=self.user)
        koppeling = VervoerderKoppeling.objects.create(tenant=self.tenant, provider="nep")
        zending = Zending.objects.create(
            tenant=self.tenant,
            order=order,
            koppeling=koppeling,
            soort="pakket",
            referentie="PP-2-heen",
            extern_id="X1",
            status="fout",
        )
        vul_adres_aan(tenant=self.tenant, order=order, delen=DELEN, actor=self.user)
        zending.refresh_from_db()
        self.assertEqual((zending.referentie, zending.extern_id), ("PP-2-heen", "X1"))

    def test_na_time_out_zonder_extern_id_ook_een_nieuwe_referentie(self) -> None:
        order = self._order()
        koppeling = VervoerderKoppeling.objects.create(tenant=self.tenant, provider="nep")
        zending = Zending.objects.create(
            tenant=self.tenant,
            order=order,
            koppeling=koppeling,
            soort="pakket",
            referentie="PP-2-heen",
            status="fout",
        )
        vul_adres_aan(tenant=self.tenant, order=order, delen=DELEN, actor=self.user)
        zending.refresh_from_db()
        self.assertNotEqual(zending.referentie, "PP-2-heen")
