"""Geldvelden op de tab Bestelproces: komma tonen, punt en komma aannemen (NL-14b).

Rondreis: alleen openen en opslaan verandert geen enkel opgeslagen bedrag. Een geweigerde
invoer geeft de fout bij het veld en de getypte tekst blijft staan.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from django.urls import reverse

from core.models import Tenant
from core.test_base import MadeFlowTestCase, TwoTenantTestCase
from orders.views_settings_verzendsoorten import BEDRAGVELDEN
from products.models import ProductPrice

URL = reverse("core:settings_tab", kwargs={"tab": "bestelproces"})
BASIS = {"order_cutoff_days": "1", "extra_telt_in_limiet": "on", "verzendsoorten_kaart": "1"}


class BestelprocesBedragenViewTests(MadeFlowTestCase):
    def _opgeslagen(self) -> dict[str, Any]:
        tenant = Tenant.objects.get(pk=self.tenant.pk)
        prijzen = {
            prijs.product.shipping_kind: prijs.price
            for prijs in ProductPrice.objects.filter(
                product__tenant=self.tenant, product__is_shipping_fee=True, category__slug="retail"
            ).select_related("product")
        }
        return {
            "drempel": tenant.free_shipping_threshold,
            "minimum": tenant.minimum_order_amount,
            "prijzen": prijzen,
        }

    def _getoond(self) -> dict[str, str]:
        velden = self.client.get(URL).context["bedragvelden"]
        return {naam: velden[naam]["waarde"] for naam in BEDRAGVELDEN}

    def test_punt_komma_en_duizendtal_opslaan_en_met_komma_tonen(self) -> None:
        self.client.get(URL)  # maakt het verzendproduct voor bezorgen aan
        self.client.post(
            URL,
            {
                **BASIS,
                "shipping_fee_amount": "6.95",
                "free_shipping_threshold": "1.128",
                "minimum_order_amount": "25,50",
                "pakket_prijs": "7,95",
                "brievenbus_prijs": "3.95",
                "brievenbuspakje_aan": "on",
            },
        )
        tenant = Tenant.objects.get(pk=self.tenant.pk)
        self.assertEqual(tenant.free_shipping_threshold, Decimal("1128.00"))
        self.assertEqual(tenant.minimum_order_amount, Decimal("25.50"))
        self.assertEqual(
            self._getoond(),
            {
                "shipping_fee_amount": "6,95",
                "free_shipping_threshold": "1128,00",
                "minimum_order_amount": "25,50",
                "pakket_prijs": "7,95",
                "brievenbus_prijs": "3,95",
            },
        )
        response = self.client.get(URL)
        self.assertContains(response, 'value="1128,00"')
        self.assertNotContains(response, 'type="number"\n                           id="shipping')

    def test_rondreis_openen_en_opslaan_verandert_niets(self) -> None:
        self.client.get(URL)
        self.client.post(
            URL,
            {
                **BASIS,
                "shipping_fee_amount": "6,95",
                "free_shipping_threshold": "1234,50",
                "minimum_order_amount": "25",
                "pakket_prijs": "7,95",
                "brievenbus_prijs": "3,95",
                "brievenbuspakje_aan": "on",
            },
        )
        voor = self._opgeslagen()
        self.assertEqual(len(voor["prijzen"]), 3)
        for _ronde in range(2):
            getoond = self._getoond()
            self.client.post(URL, {**BASIS, **getoond, "brievenbuspakje_aan": "on"})
            self.assertEqual(self._opgeslagen(), voor)
            self.assertEqual(self._getoond(), getoond)

    def test_rondreis_lege_velden_blijven_leeg(self) -> None:
        self.client.get(URL)
        getoond = self._getoond()
        self.assertEqual(getoond["free_shipping_threshold"], "")
        self.assertEqual(getoond["minimum_order_amount"], "")
        voor = self._opgeslagen()
        self.client.post(URL, {**BASIS, **getoond})
        self.assertEqual(self._opgeslagen(), voor)
        self.assertIsNone(voor["drempel"])
        self.assertIsNone(voor["minimum"])

    def test_fout_bij_het_veld_en_getypte_tekst_blijft_staan(self) -> None:
        Tenant.objects.filter(pk=self.tenant.pk).update(minimum_order_amount=Decimal("25.00"))
        self.client.post(
            URL,
            {
                **BASIS,
                "minimum_order_amount": "12,34,56",
                "free_shipping_threshold": "1.128.55",
                "shipping_fee_amount": "abc",
            },
        )
        # Niets stil omgerekend of opgeslagen.
        tenant = Tenant.objects.get(pk=self.tenant.pk)
        self.assertEqual(tenant.minimum_order_amount, Decimal("25.00"))
        self.assertIsNone(tenant.free_shipping_threshold)
        response = self.client.get(URL)
        velden = response.context["bedragvelden"]
        self.assertEqual(
            velden["minimum_order_amount"],
            {"waarde": "12,34,56", "fout": "Ongeldige waarde voor minimum bestelbedrag"},
        )
        self.assertEqual(velden["free_shipping_threshold"]["waarde"], "1.128.55")
        self.assertEqual(velden["shipping_fee_amount"]["waarde"], "abc")
        self.assertContains(response, 'value="12,34,56"')
        self.assertContains(response, 'id="minimum_order_amount-fout"')
        self.assertContains(response, 'aria-describedby="shipping_fee_amount-fout"')
        # Eenmalig: daarna staat de opgeslagen waarde er weer, zonder fout.
        opnieuw = self.client.get(URL).context["bedragvelden"]
        self.assertEqual(opnieuw["minimum_order_amount"], {"waarde": "25,00", "fout": ""})

    def test_fout_in_los_bedrag_bewaart_alleen_dat_veld(self) -> None:
        self.client.get(URL)
        self.client.post(
            URL, {**BASIS, "shipping_fee_amount": "6,9,5", "minimum_order_amount": "30.00"}
        )
        self.assertEqual(
            Tenant.objects.get(pk=self.tenant.pk).minimum_order_amount, Decimal("30.00")
        )
        velden = self.client.get(URL).context["bedragvelden"]
        self.assertEqual(velden["shipping_fee_amount"]["waarde"], "6,9,5")
        self.assertTrue(velden["shipping_fee_amount"]["fout"])
        self.assertEqual(velden["minimum_order_amount"], {"waarde": "30,00", "fout": ""})


class BestelprocesBedragenTenantTests(TwoTenantTestCase):
    def test_andere_bakkerij_wordt_niet_geraakt(self) -> None:
        Tenant.objects.filter(pk=self.other_tenant.pk).update(
            minimum_order_amount=Decimal("10.00"), free_shipping_threshold=Decimal("40.00")
        )
        self.client.post(
            URL, {**BASIS, "minimum_order_amount": "25,00", "free_shipping_threshold": "1.128"}
        )
        ander = Tenant.objects.get(pk=self.other_tenant.pk)
        self.assertEqual(ander.minimum_order_amount, Decimal("10.00"))
        self.assertEqual(ander.free_shipping_threshold, Decimal("40.00"))
        eigen = Tenant.objects.get(pk=self.tenant.pk)
        self.assertEqual(eigen.minimum_order_amount, Decimal("25.00"))
        self.assertEqual(eigen.free_shipping_threshold, Decimal("1128.00"))
