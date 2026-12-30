"""Tests voor het certificatenscherm in de backoffice (docs/features/winkelpaginas.md)."""

from __future__ import annotations

from datetime import date

from django.urls import reverse

from core.models import ActivityLog
from core.test_base import AgendaEnBioAanMixin, TwoTenantTestCase
from sourcing.models import Supplier
from sourcing.models_certificaat import BioCertificaat

TRACES = "https://webgate.ec.europa.eu/tracesnt/directory/publication/organic-operator/x.pdf"


class CertificatenSchermTests(AgendaEnBioAanMixin, TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.url = reverse("sourcing:certificaten_page")
        self.landgoud = Supplier.objects.create(tenant=self.tenant, name="Landgoud")

    def _post(self, **velden: object) -> dict[str, object]:
        data: dict[str, object] = {
            "supplier": self.landgoud.pk,
            "nummer": "NL-BIO-01.528-0001910.2026.002",
            "controleorgaan": "Skal Biocontrole",
            "geldig_van": "2026-07-08",
            "geldig_tot": "2029-01-01",
            "traces_url": TRACES,
            "producten": "tarwebloem, tarwemeel, spelt",
            "laatste_inspectie": "",
        }
        data.update(velden)
        return data

    def test_lege_lijst_toont_uitleg_en_formulier(self) -> None:
        resp = self.client.get(self.url)
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Er staan nog geen certificaten in.")
        self.assertContains(resp, "Mijn eigen bakkerij")

    def test_toevoegen_slaat_op_en_logt(self) -> None:
        resp = self.client.post(self.url, self._post())
        self.assertRedirects(resp, self.url)
        cert = BioCertificaat.objects.get()
        self.assertEqual(cert.tenant, self.tenant)
        self.assertEqual(cert.supplier, self.landgoud)
        self.assertTrue(
            ActivityLog.objects.filter(
                action="bio_certificaat_toegevoegd", target_id=cert.pk
            ).exists()
        )
        lijst = self.client.get(self.url)
        self.assertContains(lijst, "NL-BIO-01.528-0001910.2026.002")
        self.assertContains(lijst, "Landgoud")

    def test_eigen_bakkerij_zonder_leverancier(self) -> None:
        self.client.post(self.url, self._post(supplier="", nummer="XX-BIO-99.0001"))
        self.assertIsNone(BioCertificaat.objects.get().supplier)

    def test_traces_link_naar_ander_domein_wordt_geweigerd(self) -> None:
        resp = self.client.post(self.url, self._post(traces_url="https://evil.example/x.pdf"))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "webgate.ec.europa.eu")
        self.assertFalse(BioCertificaat.objects.exists())

    def test_einddatum_voor_begindatum_wordt_geweigerd(self) -> None:
        resp = self.client.post(self.url, self._post(geldig_tot="2020-01-01"))
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(BioCertificaat.objects.exists())

    def test_dubbel_nummer_wordt_geweigerd(self) -> None:
        self.client.post(self.url, self._post())
        resp = self.client.post(self.url, self._post())
        self.assertContains(resp, "Dit certificaatnummer staat er al in.")
        self.assertEqual(BioCertificaat.objects.count(), 1)

    def test_leverancier_van_andere_tenant_wordt_geweigerd(self) -> None:
        vreemd = Supplier.objects.create(tenant=self.other_tenant, name="Vreemd")
        resp = self.client.post(self.url, self._post(supplier=vreemd.pk))
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(BioCertificaat.objects.exists())

    def test_wijzigen(self) -> None:
        self.client.post(self.url, self._post())
        cert = BioCertificaat.objects.get()
        url = reverse("sourcing:certificaat_bewerken", args=[cert.pk])
        self.assertEqual(self.client.get(url).status_code, 200)
        resp = self.client.post(url, self._post(geldig_tot="2030-01-01"))
        self.assertRedirects(resp, self.url)
        cert.refresh_from_db()
        self.assertEqual(cert.geldig_tot, date(2030, 1, 1))

    def test_certificaat_van_andere_tenant_geeft_404(self) -> None:
        vreemd = BioCertificaat.objects.create(
            tenant=self.other_tenant,
            nummer="X",
            geldig_van=date(2026, 1, 1),
            geldig_tot=date(2027, 1, 1),
        )
        url = reverse("sourcing:certificaat_bewerken", args=[vreemd.pk])
        self.assertEqual(self.client.get(url).status_code, 404)
        self.assertEqual(self.client.post(url, self._post()).status_code, 404)
        self.assertNotContains(self.client.get(self.url), "X</")

    def test_inloggen_verplicht(self) -> None:
        self.client.logout()
        self.assertEqual(self.client.get(self.url).status_code, 302)

    def test_massabalans_linkt_naar_certificaten(self) -> None:
        resp = self.client.get(reverse("sourcing:massabalans_page"))
        self.assertContains(resp, self.url)
