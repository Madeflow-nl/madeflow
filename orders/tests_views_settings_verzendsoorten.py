"""Kaart "Verzendsoorten" op de bestelproces-tab: tonen, opslaan, partial save (COMMIT_14a)."""

from __future__ import annotations

from decimal import Decimal

from django.urls import reverse

from core.models import Tenant
from core.test_base import MadeFlowTestCase
from orders.forms_verzendsoorten import VerzendsoortenForm
from products.models import ProductPrice
from products.services.verzendproduct import verzendproduct_voor

URL = reverse("core:settings_tab", kwargs={"tab": "bestelproces"})
BASIS = {"order_cutoff_days": "1", "extra_telt_in_limiet": "on", "verzendsoorten_kaart": "1"}


class VerzendsoortenViewTests(MadeFlowTestCase):
    def test_get_toont_kaart(self) -> None:
        response = self.client.get(URL)
        self.assertContains(response, "Verzendsoorten")
        self.assertContains(response, 'name="pakket_prijs"')
        self.assertEqual(response.context["bedragvelden"]["pakket_prijs"]["waarde"], "")

    def test_post_happy_path_en_weergave_incl(self) -> None:
        self.client.post(
            URL,
            {
                **BASIS,
                "pakket_prijs": "7,95",
                "brievenbuspakje_aan": "on",
                "brievenbus_prijs": "3,95",
            },
        )
        self.assertTrue(Tenant.objects.get(pk=self.tenant.pk).brievenbuspakje_aan)
        response = self.client.get(URL)
        velden = response.context["bedragvelden"]
        self.assertEqual(velden["pakket_prijs"]["waarde"], "7,95")
        self.assertEqual(velden["brievenbus_prijs"]["waarde"], "3,95")
        self.assertContains(response, 'name="pakket_prijs"\n                       value="7,95"')

    def test_ongeldige_pakketprijs_blokkeert_rest_niet(self) -> None:
        self.client.post(URL, {**BASIS, "pakket_prijs": "abc", "order_cutoff_days": "3"})
        self.assertEqual(Tenant.objects.get(pk=self.tenant.pk).order_cutoff_days, 3)
        self.assertIsNone(verzendproduct_voor(self.tenant, "pakket"))

    def test_punt_komma_en_duizendtal(self) -> None:
        for invoer, verwacht in (("7,95", "7.95"), ("7.95", "7.95"), ("12", "12")):
            with self.subTest(invoer=invoer):
                form = VerzendsoortenForm(
                    {**BASIS, "pakket_prijs": invoer, "brievenbus_prijs": invoer},
                    tenant=self.tenant,
                )
                self.assertTrue(form.is_valid(), form.errors)
                self.assertEqual(form.cleaned_data["pakket_prijs"], Decimal(verwacht))
                self.assertEqual(form.cleaned_data["brievenbus_prijs"], Decimal(verwacht))
        # "1.128" is 1128 en valt dus boven de grens van 999: geweigerd, nooit 1,13.
        for invoer in ("1.128", "12,34,56", "1.128.55", "7,955"):
            with self.subTest(invoer=invoer):
                form = VerzendsoortenForm(
                    {**BASIS, "pakket_prijs": invoer, "brievenbus_prijs": invoer},
                    tenant=self.tenant,
                )
                self.assertFalse(form.is_valid())
                self.assertIn("pakket_prijs", form.errors)
                self.assertIn("brievenbus_prijs", form.errors)

    def test_fout_staat_bij_het_veld_en_tekst_blijft_staan(self) -> None:
        self.client.post(URL, {**BASIS, "pakket_prijs": "12,34,56", "brievenbus_prijs": "abc"})
        response = self.client.get(URL)
        velden = response.context["bedragvelden"]
        self.assertEqual(velden["pakket_prijs"]["waarde"], "12,34,56")
        self.assertEqual(velden["pakket_prijs"]["fout"], "Ongeldige prijs voor een pakket")
        self.assertEqual(velden["brievenbus_prijs"]["waarde"], "abc")
        self.assertContains(response, 'id="pakket_prijs-fout"')
        self.assertContains(response, 'id="brievenbus_prijs-fout"')
        # Eenmalig: bij de volgende keer openen staat de opgeslagen waarde er weer.
        opnieuw = self.client.get(URL)
        self.assertEqual(
            opnieuw.context["bedragvelden"]["pakket_prijs"], {"waarde": "", "fout": ""}
        )

    def test_zonder_kaart_niets_veranderd(self) -> None:
        self.tenant.brievenbuspakje_aan = True
        self.tenant.save(update_fields=["brievenbuspakje_aan"])
        self.client.post(URL, {"order_cutoff_days": "1"})
        self.assertTrue(Tenant.objects.get(pk=self.tenant.pk).brievenbuspakje_aan)

    def test_form_aan_zonder_prijs(self) -> None:
        form = VerzendsoortenForm({**BASIS, "brievenbuspakje_aan": "on"}, tenant=self.tenant)
        self.assertFalse(form.is_valid())
        self.assertIn("brievenbus_prijs", form.errors)
        for prijs in ("-1", "abc", "1e9"):
            with self.subTest(prijs=prijs):
                self.assertFalse(
                    VerzendsoortenForm(
                        {**BASIS, "pakket_prijs": prijs}, tenant=self.tenant
                    ).is_valid()
                )

    def test_prijs_niet_van_andere_soort(self) -> None:
        self.client.post(URL, {**BASIS, "pakket_prijs": "7,95"})
        self.assertFalse(
            ProductPrice.objects.filter(product__shipping_kind="brievenbuspakje").exists()
        )
        self.assertIsNotNone(verzendproduct_voor(self.tenant, "pakket"))


class PakketMaxGramViewTests(MadeFlowTestCase):
    """Veld "Maximaal gewicht per pakket" in de kaart Verzendsoorten."""

    def test_get_toont_veld_leeg(self) -> None:
        response = self.client.get(URL)
        self.assertContains(response, 'name="pakket_max_gram"')
        self.assertContains(response, 'id="pakket_max_gram"')

    def test_post_slaat_op_en_leeg_wist(self) -> None:
        self.client.post(URL, {**BASIS, "pakket_max_gram": "20000"})
        self.assertEqual(Tenant.objects.get(pk=self.tenant.pk).pakket_max_gram, 20000)
        self.assertContains(self.client.get(URL), 'value="20000"')
        self.client.post(URL, {**BASIS, "pakket_max_gram": ""})
        self.assertIsNone(Tenant.objects.get(pk=self.tenant.pk).pakket_max_gram)

    def test_zonder_kaart_blijft_maximum_staan(self) -> None:
        Tenant.objects.filter(pk=self.tenant.pk).update(pakket_max_gram=20000)
        self.client.post(URL, {"order_cutoff_days": "1"})
        self.assertEqual(Tenant.objects.get(pk=self.tenant.pk).pakket_max_gram, 20000)

    def test_form_grenzen(self) -> None:
        for waarde, geldig in (("999", False), ("1000", True), ("31500", True), ("31501", False)):
            with self.subTest(waarde=waarde):
                form = VerzendsoortenForm({**BASIS, "pakket_max_gram": waarde}, tenant=self.tenant)
                self.assertEqual(form.is_valid(), geldig)
