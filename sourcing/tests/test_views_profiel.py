"""Tests voor het leveranciersprofielscherm (docs/features/winkelpaginas.md)."""

from __future__ import annotations

from django.urls import reverse

from core.models import ActivityLog
from core.test_base import AgendaEnBioAanMixin, TwoTenantTestCase
from sourcing.models import Supplier
from sourcing.models_profiel import LeverancierFeit


def _feiten(*rijen: tuple[str, str, str]) -> dict[str, str]:
    data = {
        "feit-TOTAL_FORMS": str(len(rijen)),
        "feit-INITIAL_FORMS": "0",
        "feit-MIN_NUM_FORMS": "0",
        "feit-MAX_NUM_FORMS": "30",
    }
    for i, (sleutel, waarde, bron) in enumerate(rijen):
        data.update(
            {
                f"feit-{i}-sleutel": sleutel,
                f"feit-{i}-waarde": waarde,
                f"feit-{i}-bron_url": bron,
                f"feit-{i}-volgorde": str(i),
            }
        )
    return data


class LeveranciersprofielSchermTests(AgendaEnBioAanMixin, TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.landgoud = Supplier.objects.create(tenant=self.tenant, name="Landgoud")
        self.url = reverse("sourcing:leveranciersprofiel_bewerken", args=[self.landgoud.pk])

    def test_lijst_toont_alleen_eigen_actieve_leveranciers(self) -> None:
        Supplier.objects.create(tenant=self.tenant, name="Oud", is_active=False)
        Supplier.objects.create(tenant=self.other_tenant, name="Geheim")
        resp = self.client.get(reverse("sourcing:leveranciers_page"))
        self.assertContains(resp, "Landgoud")
        self.assertNotContains(resp, "Oud</td>")
        self.assertNotContains(resp, "Geheim")

    def test_profiel_en_feiten_opslaan(self) -> None:
        data = {
            "plaats": "Kloosterburen",
            "korte_tekst": "Familie Havenga.",
            "bron_url": "https://www.landgoud.nl/bedrijf/",
            "foto_maker": "",
            "openbaar": "on",
        }
        data.update(_feiten(("Biologisch sinds", "2002", "https://www.landgoud.nl/bedrijf/")))
        resp = self.client.post(self.url, data)
        self.assertRedirects(resp, reverse("sourcing:leveranciers_page"))
        self.landgoud.refresh_from_db()
        self.assertEqual(self.landgoud.plaats, "Kloosterburen")
        self.assertTrue(self.landgoud.openbaar)
        feit = LeverancierFeit.objects.get(supplier=self.landgoud)
        self.assertEqual((feit.sleutel, feit.waarde), ("Biologisch sinds", "2002"))
        self.assertTrue(
            ActivityLog.objects.filter(
                action="leveranciersprofiel_gewijzigd", target_id=self.landgoud.pk
            ).exists()
        )

    def test_ongeldige_bron_wordt_geweigerd(self) -> None:
        data = {"plaats": "", "korte_tekst": "", "bron_url": "geen-url", "foto_maker": ""}
        data.update(_feiten())
        resp = self.client.post(self.url, data)
        self.assertEqual(resp.status_code, 200)
        self.landgoud.refresh_from_db()
        self.assertEqual(self.landgoud.bron_url, "")

    def test_leverancier_van_andere_tenant_geeft_404(self) -> None:
        vreemd = Supplier.objects.create(tenant=self.other_tenant, name="Vreemd")
        url = reverse("sourcing:leveranciersprofiel_bewerken", args=[vreemd.pk])
        self.assertEqual(self.client.get(url).status_code, 404)
        self.assertEqual(self.client.post(url, _feiten()).status_code, 404)

    def test_scherm_rendert_met_formulieren(self) -> None:
        resp = self.client.get(self.url)
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Toon dit profiel op de productpagina")
        self.assertContains(resp, 'name="feit-TOTAL_FORMS"')

    def test_certificaten_linkt_naar_leveranciers(self) -> None:
        resp = self.client.get(reverse("sourcing:certificaten_page"))
        self.assertContains(resp, reverse("sourcing:leveranciers_page"))
