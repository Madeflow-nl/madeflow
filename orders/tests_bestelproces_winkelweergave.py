"""Kaart "Winkelweergave" op de tab Bestelproces (docs/features/winkelweergave.md)."""

from __future__ import annotations

from django.core.exceptions import ValidationError
from django.urls import reverse

from core.models import ActivityLog, Tenant
from core.test_base import MadeFlowTestCase, TwoTenantTestCase
from orders.forms import BestelprocessForm

URL = reverse("core:settings_tab", kwargs={"tab": "bestelproces"})
BASIS = {"order_cutoff_days": "1", "extra_telt_in_limiet": "on"}
KAART = {
    **BASIS,
    "winkel_kaart": "1",
    "winkel_weergave": "rijen",
    "winkel_synoniemen": "desem,  zuurdesem\n\n  koek , koekje ,",
    "tekst_even_op": "Even op",
}


class WinkelweergaveFormTests(MadeFlowTestCase):
    def _form(self, **data: str) -> BestelprocessForm:
        return BestelprocessForm({**BASIS, **data}, tenant=self.tenant)

    def test_synoniemen_genormaliseerd(self) -> None:
        form = self._form(winkel_synoniemen=" desem ,zuur   desem\n\n,\nkoek")
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["winkel_synoniemen"], "desem, zuur desem\nkoek")

    def test_html_tekens_geweigerd(self) -> None:
        form = self._form(winkel_synoniemen="<b>desem</b>, zuurdesem")
        self.assertFalse(form.is_valid())
        self.assertIn("winkel_synoniemen", form.errors)

    def test_te_lang_geweigerd(self) -> None:
        self.assertFalse(self._form(winkel_synoniemen="a" * 2001).is_valid())
        self.assertFalse(self._form(tekst_even_op="x" * 41).is_valid())

    def test_onbekende_weergave_geweigerd(self) -> None:
        self.assertFalse(self._form(winkel_weergave="tegels").is_valid())


class WinkelweergaveOpslaanTests(MadeFlowTestCase):
    def _tenant(self) -> Tenant:
        return Tenant.objects.get(pk=self.tenant.pk)

    def test_default_is_raster(self) -> None:
        tenant = self._tenant()
        self.assertEqual(
            (tenant.winkel_weergave, tenant.winkel_synoniemen, tenant.tekst_even_op),
            ("raster", "", "Uitverkocht"),
        )

    def test_kaart_getoond(self) -> None:
        response = self.client.get(URL)
        self.assertContains(response, "Winkelweergave")
        self.assertContains(response, 'data-name="winkel_weergave"', count=2)
        self.assertContains(response, 'name="winkel_kaart"')

    def test_opslaan_en_loggen(self) -> None:
        self.client.post(URL, KAART)
        tenant = self._tenant()
        self.assertEqual(tenant.winkel_weergave, "rijen")
        self.assertEqual(tenant.winkel_synoniemen, "desem, zuurdesem\nkoek, koekje")
        self.assertEqual(tenant.tekst_even_op, "Even op")
        log = ActivityLog.objects.filter(tenant=self.tenant, action="settings_updated").latest("pk")
        self.assertEqual(log.changes["winkel_weergave"], {"old": "raster", "new": "rijen"})
        self.assertIn("winkel_synoniemen", log.changes)

    def test_lege_tekst_wordt_default(self) -> None:
        self.client.post(URL, {**KAART, "tekst_even_op": "  "})
        self.assertEqual(self._tenant().tekst_even_op, "Uitverkocht")

    def test_zonder_kaart_ongewijzigd(self) -> None:
        self.tenant.winkel_weergave = "rijen"
        self.tenant.winkel_synoniemen = "desem, zuurdesem"
        self.tenant.save(update_fields=["winkel_weergave", "winkel_synoniemen"])
        self.client.post(URL, BASIS)
        tenant = self._tenant()
        self.assertEqual(tenant.winkel_weergave, "rijen")
        self.assertEqual(tenant.winkel_synoniemen, "desem, zuurdesem")

    def test_html_niet_opgeslagen(self) -> None:
        self.client.post(URL, {**KAART, "winkel_synoniemen": "<script>x</script>"})
        tenant = self._tenant()
        self.assertEqual((tenant.winkel_weergave, tenant.winkel_synoniemen), ("raster", ""))

    def test_vangnet_tenant_clean(self) -> None:
        self.tenant.winkel_synoniemen = "a" * 2001
        with self.assertRaises(ValidationError) as ctx:
            self.tenant.full_clean()
        self.assertIn("winkel_synoniemen", ctx.exception.message_dict)


class WinkelweergaveTenantTests(TwoTenantTestCase):
    def test_andere_bakkerij_ongewijzigd(self) -> None:
        self.client.post(URL, KAART)
        self.assertEqual(Tenant.objects.get(pk=self.tenant.pk).winkel_weergave, "rijen")
        other = Tenant.objects.get(pk=self.other_tenant.pk)
        self.assertEqual((other.winkel_weergave, other.winkel_synoniemen), ("raster", ""))


class WinkelpaginasInstellingTests(MadeFlowTestCase):
    """Vinkje en auteursregel van de winkelpagina's (docs/features/winkelpaginas.md)."""

    def test_aanzetten_met_auteur_en_log(self) -> None:
        data = {
            **KAART,
            "winkelpaginas_aan": "1",
            "winkelpaginas_auteur": "  Sanne   de Vries, bakker ",
        }
        self.client.post(URL, data)
        tenant = Tenant.objects.get(pk=self.tenant.pk)
        self.assertTrue(tenant.winkelpaginas_aan)
        self.assertEqual(tenant.winkelpaginas_auteur, "Sanne de Vries, bakker")
        log = ActivityLog.objects.filter(tenant=self.tenant).order_by("-id").first()
        assert log is not None
        self.assertIn("winkelpaginas_aan", log.changes)

    def test_uitvinken_zet_uit(self) -> None:
        Tenant.objects.filter(pk=self.tenant.pk).update(winkelpaginas_aan=True)
        self.client.post(URL, KAART)
        self.assertFalse(Tenant.objects.get(pk=self.tenant.pk).winkelpaginas_aan)

    def test_zonder_kaart_blijft_het_staan(self) -> None:
        Tenant.objects.filter(pk=self.tenant.pk).update(winkelpaginas_aan=True)
        self.client.post(URL, BASIS)
        self.assertTrue(Tenant.objects.get(pk=self.tenant.pk).winkelpaginas_aan)

    def test_html_in_auteur_geweigerd(self) -> None:
        form = BestelprocessForm(
            {**BASIS, "winkelpaginas_auteur": "<b>Sanne</b>"}, tenant=self.tenant
        )
        self.assertFalse(form.is_valid())

    def test_kaart_toont_velden(self) -> None:
        response = self.client.get(URL)
        self.assertContains(response, "Eigen pagina per product")
        self.assertContains(response, 'name="winkelpaginas_auteur"')
