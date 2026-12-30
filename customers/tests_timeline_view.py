"""Tijdlijn-endpoints: rechten, tenant-isolatie, filter, escaping, en het weghalen
van een beoordeling (customers:timeline en customers:beoordeling_verwijderen)."""

from __future__ import annotations

from typing import Any

from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from core.models import ActivityLog, TenantStaff
from customers.models import Customer
from customers.tests_services_customer_timeline import TijdlijnBasis, _om
from products.models import ProductRating


class TimelineViewTests(TijdlijnBasis):
    def _get(self, customer_id: int | None = None, **params: str) -> Any:
        url = reverse("customers:timeline", args=[customer_id or self.customer.pk])
        return self.client.get(url, params, HTTP_HOST=self.tenant.get_backoffice_domain())

    def test_staff_ziet_de_boerderij_de_linde_tijdlijn(self) -> None:
        self._boerderij_de_linde()
        resp = self._get()
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Bestelling geweigerd: de beveiligingscontrole lukte niet.")
        self.assertContains(resp, "Binnengekomen in de webshop via de link in een mail")
        self.assertContains(resp, "Gisteren")

    def test_lege_tijdlijn_en_leeg_filter(self) -> None:
        self.assertContains(self._get(), "Nog niets gebeurd met deze klant.")
        self.assertContains(self._get(soort="mails"), "Niets gevonden met dit filter.")

    def test_ongeldige_filterwaarde_toont_alles(self) -> None:
        self._boerderij_de_linde()
        resp = self._get(soort="bestaat-niet", pagina="abc")
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Bestel-herinnering bezorgd")

    def test_niet_ingelogd_gaat_naar_login(self) -> None:
        self.client.logout()
        resp = self._get()
        self.assertEqual(resp.status_code, 302)
        self.assertIn("/login/", resp["Location"])

    def test_kassarol_heeft_geen_toegang(self) -> None:
        TenantStaff.objects.filter(user=self.user, tenant=self.tenant).update(
            role=TenantStaff.ROLE_CASHIER
        )
        self.assertEqual(self._get().status_code, 403)

    def test_klant_van_andere_tenant_is_404(self) -> None:
        self.assertEqual(self._get(self.other_customer.pk).status_code, 404)

    def test_alleen_get(self) -> None:
        url = reverse("customers:timeline", args=[self.customer.pk])
        resp = self.client.post(url, HTTP_HOST=self.tenant.get_backoffice_domain())
        self.assertEqual(resp.status_code, 405)

    def test_html_in_een_melding_wordt_tekst(self) -> None:
        self._activiteit(
            _om(5, 10, 1),
            "bestelpoging_geweigerd",
            changes={"reden": "validatie", "melding": "<b>vet</b><script>x()</script>"},
        )
        resp = self._get()
        self.assertNotContains(resp, "<script>x()</script>")
        self.assertContains(resp, "&lt;script&gt;")


class TijdlijnTabTests(TijdlijnBasis):
    """De tab staat op de klantpagina, maar de inhoud komt pas via het losse verzoek."""

    def _detail(self, **params: str) -> Any:
        url = reverse("customers:detail", args=[self.customer.pk])
        return self.client.get(url, params, HTTP_HOST=self.tenant.get_backoffice_domain())

    def test_tab_en_endpoint_staan_op_de_pagina_zonder_tijdlijn_inhoud(self) -> None:
        self._boerderij_de_linde()
        resp = self._detail()
        self.assertContains(resp, 'data-tab="tijdlijn"')
        self.assertContains(resp, reverse("customers:timeline", args=[self.customer.pk]))
        self.assertContains(resp, "Alleen wat misging")
        self.assertNotContains(resp, "de beveiligingscontrole lukte niet")
        choices = {slug: count for slug, _, count in resp.context["tab_choices"]}
        self.assertIsNone(choices["tijdlijn"])

    def test_deep_link_opent_de_tijdlijn_tab(self) -> None:
        self.assertEqual(self._detail(tab="tijdlijn").context["selected_tab"], "tijdlijn")

    def test_tijdlijn_kost_de_klantpagina_geen_extra_queries(self) -> None:
        self._detail()  # warm de gedeelde caches, net als bij een echte tweede klik
        with CaptureQueriesContext(connection) as zonder:
            self._detail()
        # Alleen bronnen die enkel de tijdlijn leest; orders en mails tellen de
        # Bestellingen- en Mail-tab al mee.
        for minuut in range(10):
            self._activiteit(_om(5, 9, minuut), "webshop_ingelogd_via_link")
            self._activiteit(_om(5, 10, minuut), "bestelpoging_geweigerd", changes={})
        with CaptureQueriesContext(connection) as met:
            self._detail()
        self.assertEqual(len(met.captured_queries), len(zonder.captured_queries))


class BeoordelingVerwijderenViewTests(TijdlijnBasis):
    """De bakker haalt een beoordeling weg die de klant per ongeluk gaf."""

    def setUp(self) -> None:
        super().setUp()
        self.rating = self._beoordeling(
            _om(5, 9, 0), 1, product=self.desem, feedback="Verkeerd ingevuld, ik ben wel blij."
        )

    def _post(self, beoordeling_id: Any, customer_id: int | None = None) -> Any:
        url = reverse("customers:beoordeling_verwijderen", args=[customer_id or self.customer.pk])
        return self.client.post(
            url,
            {"beoordeling_id": beoordeling_id},
            HTTP_HOST=self.tenant.get_backoffice_domain(),
        )

    def _lijst(self) -> str:
        url = reverse("customers:timeline", args=[self.customer.pk])
        resp = self.client.get(url, HTTP_HOST=self.tenant.get_backoffice_domain())
        return resp.content.decode()

    def test_de_rij_heeft_een_verwijderknop_met_het_id(self) -> None:
        self.assertIn(f'data-beoordeling-verwijderen="{self.rating.pk}"', self._lijst())

    def test_verwijderen_haalt_de_rij_en_de_beoordeling_weg(self) -> None:
        resp = self._post(self.rating.pk)
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.json()["ok"])
        self.assertIn("Desembrood", resp.json()["melding"])
        self.assertFalse(ProductRating.objects.filter(pk=self.rating.pk).exists())
        self.assertNotIn("Beoordeling: 1 ster", self._lijst())

    def test_het_verwijderen_wordt_vastgelegd_op_de_bestelling(self) -> None:
        self._post(self.rating.pk)
        log = ActivityLog.objects.get(action="beoordeling_verwijderd")
        self.assertEqual(log.target_type, "order")
        self.assertEqual(log.target_id, self.rating.order_id)
        self.assertEqual(log.actor_id, self.user.pk)
        self.assertEqual(log.changes["sterren"], 1)
        self.assertTrue(log.changes["had_tekst"])
        # De reactietekst zelf gaat niet mee in het audit-log.
        self.assertNotIn("Verkeerd ingevuld", str(log.changes))

    def test_er_komt_geen_nieuwe_rij_in_de_plaats(self) -> None:
        # De audit-regel hangt aan de bestelling, niet aan de klant, dus de tijdlijn houdt
        # alleen de bestelling zelf over: geen "Wijziging bij deze klant" op de plek waar
        # de bakker juist iets weghaalde.
        self._post(self.rating.pk)
        lijst = self._lijst()
        self.assertNotIn("Wijziging bij deze klant", lijst)
        self.assertNotIn("Beoordeling:", lijst)
        self.assertIn("Besteld: KRS-R1", lijst)

    def test_beoordeling_van_een_andere_klant_kan_niet_weg(self) -> None:
        andere = Customer.objects.create(
            tenant=self.tenant, name="Andere klant", email="anders@example.com"
        )
        van_andere = self._beoordeling(_om(5, 10, 0), 2, product=self.spelt, customer=andere)
        resp = self._post(van_andere.pk)
        self.assertEqual(resp.status_code, 400)
        self.assertTrue(ProductRating.objects.filter(pk=van_andere.pk).exists())

    def test_onbekend_id_is_een_nette_fout(self) -> None:
        resp = self._post(999999)
        self.assertEqual(resp.status_code, 400)
        self.assertFalse(resp.json()["ok"])

    def test_rommel_als_id_is_een_nette_fout(self) -> None:
        self.assertEqual(self._post("; DROP TABLE").status_code, 400)
        self.assertEqual(self._post(-1).status_code, 400)
        self.assertTrue(ProductRating.objects.filter(pk=self.rating.pk).exists())

    def test_kassarol_mag_niet_verwijderen(self) -> None:
        TenantStaff.objects.filter(user=self.user, tenant=self.tenant).update(
            role=TenantStaff.ROLE_CASHIER
        )
        self.assertEqual(self._post(self.rating.pk).status_code, 403)
        self.assertTrue(ProductRating.objects.filter(pk=self.rating.pk).exists())

    def test_niet_ingelogd_gaat_naar_login(self) -> None:
        self.client.logout()
        resp = self._post(self.rating.pk)
        self.assertEqual(resp.status_code, 302)
        self.assertTrue(ProductRating.objects.filter(pk=self.rating.pk).exists())

    def test_alleen_post(self) -> None:
        url = reverse("customers:beoordeling_verwijderen", args=[self.customer.pk])
        resp = self.client.get(url, HTTP_HOST=self.tenant.get_backoffice_domain())
        self.assertEqual(resp.status_code, 405)

    def test_klant_van_een_andere_tenant_is_404(self) -> None:
        resp = self._post(self.rating.pk, customer_id=self.other_customer.pk)
        self.assertEqual(resp.status_code, 404)
        self.assertTrue(ProductRating.objects.filter(pk=self.rating.pk).exists())
