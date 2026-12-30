"""Integratietests voor de kassa Dagafsluiten-pagina (HTTP-laag, A3).

De relevante-set + het wegschrijven zijn in kassa/tests_services.py gedekt, de form
in kassa/tests_forms.py; hier het end-to-end HTTP-gedrag: tonen (GET, relevante
producten + empty-state), opslaan + idempotent (POST), de terugblik (een vergeten dag
alsnog invullen, fail-closed buiten het venster) en de gating (anoniem, vreemde
tenant). FrozenTimeMixin zet 'vandaag' vast zodat production_date = vandaag klopt.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from django.contrib.auth.models import User
from django.test import Client, override_settings

from core.middleware import TenantRoutingMiddleware
from core.models import Tenant, TenantStaff
from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from forecasting.services.events import is_day_anomaly, set_day_anomaly
from kassa.forms import DAGAFSLUIT_TERUGBLIK_DAGEN
from kassa.models import Leftover
from kassa.services.tafelplan import open_table, save_floor_plan
from orders.models.order import Order
from orders.models.order_line import OrderLine
from products.models import Product, ProductPrice


@override_settings(ALLOWED_HOSTS=["*"])
class DagafsluitenViewTests(FrozenTimeMixin, MadeFlowTestCase):
    """/dagafsluiten/ toont de vandaag-relevante producten en schrijft de over-aantallen."""

    # FrozenTimeMixin: today = woensdag 6 mei 2026.
    TODAY = date(2026, 5, 6)

    def setUp(self) -> None:
        super().setUp()
        self.tenant.domain = "testbakkerij.nl"
        self.tenant.save(update_fields=["domain"])
        self.kassa_host = "kassa.testbakkerij.nl"
        TenantRoutingMiddleware.invalidate_cache()

        self.cashier_user = User.objects.create_user(
            username="cashier", password="cashierpass", first_name="Sanne"  # noqa: S106
        )
        TenantStaff.objects.create(
            user=self.cashier_user,
            tenant=self.tenant,
            role=TenantStaff.ROLE_CASHIER,
            # De kassarechten aan (PLAN_KASSA_RECHTEN_EN_DAGRAPPORT): standaard staan ze uit.
            mag_derving=True,
            mag_kastelling=True,
            mag_dagrapport=True,
        )
        self.client = Client()
        self.client.login(username="cashier", password="cashierpass")

        self.brood = Product.objects.create(tenant=self.tenant, name="Volkoren", webshop_order=0)

    def _verkoop_vandaag(self) -> None:
        self._verkoop_op(0)

    def _verkoop_op(self, dagen_terug: int) -> None:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="completed",
            order_date=self._fixed_now_minus(dagen_terug),
            production_date=self.TODAY - timedelta(days=dagen_terug),
            total=Decimal("10.00"),
        )
        OrderLine.objects.create(
            order=order,
            product=self.brood,
            quantity=3,
            unit_price=Decimal("1.000000"),
            unit_price_incl=Decimal("1.09"),
            total_price=Decimal("1.00"),
            total_tax=Decimal("0.09"),
        )

    def _post(self, over: int) -> Any:
        return self.client.post(
            "/dagafsluiten/", {f"over_{self.brood.pk}": str(over)}, HTTP_HOST=self.kassa_host
        )

    def test_get_toont_relevante_producten(self) -> None:
        self._verkoop_vandaag()
        resp = self.client.get("/dagafsluiten/", HTTP_HOST=self.kassa_host)
        self.assertEqual(resp.status_code, 200)
        self.assertIn("kassa/dagafsluiten.html", [t.name for t in resp.templates])
        self.assertIn("Volkoren", resp.content.decode())

    def test_get_zonder_data_toont_empty_state(self) -> None:
        resp = self.client.get("/dagafsluiten/", HTTP_HOST=self.kassa_host)
        self.assertEqual(resp.status_code, 200)
        self.assertIn("nog geen producten om af te sluiten", resp.content.decode())

    def test_post_slaat_over_op_en_redirect(self) -> None:
        self._verkoop_vandaag()
        resp = self._post(7)
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(resp["Location"], "/dagafsluiten/")
        rij = Leftover.objects.get(tenant=self.tenant, date=self.TODAY, product=self.brood)
        self.assertEqual(rij.aantal_over, 7)

    def test_post_idempotent_verdubbelt_niet(self) -> None:
        self._verkoop_vandaag()
        self._post(7)
        self._post(2)
        rijen = Leftover.objects.filter(tenant=self.tenant, product=self.brood)
        self.assertEqual(rijen.count(), 1)
        self.assertEqual(rijen.get().aantal_over, 2)

    def test_post_met_vinkje_markeert_dag_als_uitschieter(self) -> None:
        self._verkoop_vandaag()
        resp = self.client.post(
            "/dagafsluiten/",
            {f"over_{self.brood.pk}": "0", "is_uitschieter": "on"},
            HTTP_HOST=self.kassa_host,
        )
        self.assertEqual(resp.status_code, 302)
        self.assertTrue(is_day_anomaly(self.tenant, self.TODAY))

    def test_post_zonder_vinkje_haalt_bestaande_markering_weg(self) -> None:
        self._verkoop_vandaag()
        set_day_anomaly(
            tenant=self.tenant, day=self.TODAY, is_anomalie=True, actor=self.cashier_user
        )
        self._post(0)  # geen is_uitschieter in de POST -> vinkje uit
        self.assertFalse(is_day_anomaly(self.tenant, self.TODAY))

    def test_openstaande_tafel_waarschuwt_bij_het_afsluiten(self) -> None:
        """Geld dat nog op een tafel staat mag de dag niet stil uit lopen."""
        [tafel] = save_floor_plan(
            tenant=self.tenant,
            actor=self.cashier_user,
            tafels=[
                {
                    "naam": "Terras 3",
                    "pos_x": 200,
                    "pos_y": 200,
                    "shape": "rond",
                    "seats": 2,
                    "size_x": 110,
                    "size_y": 110,
                }
            ],
        )
        # Op een tafel wordt echt besteld, dus het product heeft een btw-categorie nodig.
        self.brood.vat_category = self.vat_laag
        self.brood.save(update_fields=["vat_category"])
        ProductPrice.objects.create(
            product=self.brood, category=self.price_category, price=Decimal("2.50")
        )
        open_table(
            tenant=self.tenant,
            actor=self.cashier_user,
            table_id=tafel.pk,
            lines=[{"product_id": self.brood.pk, "quantity": 2}],
        )

        resp = self.client.get("/dagafsluiten/", HTTP_HOST=self.kassa_host)

        tekst = resp.content.decode()
        self.assertIn("Er staan nog 1 tafel open", tekst)
        self.assertIn("Terras 3", tekst)

    def test_zonder_openstaande_tafel_geen_waarschuwing(self) -> None:
        resp = self.client.get("/dagafsluiten/", HTTP_HOST=self.kassa_host)

        self.assertNotIn("Er staan nog", resp.content.decode())

    def test_anoniem_wordt_naar_login_gestuurd(self) -> None:
        resp = Client().get("/dagafsluiten/", HTTP_HOST=self.kassa_host)
        self.assertEqual(resp.status_code, 302)
        self.assertIn("/login/", resp["Location"])

    def test_staf_van_andere_tenant_krijgt_403(self) -> None:
        Tenant.objects.create(
            name="Andere Bakkerij", slug="ander", domain="anderbakkerij.nl", domain_verified=True
        )
        TenantRoutingMiddleware.invalidate_cache()
        resp = self.client.get("/dagafsluiten/", HTTP_HOST="kassa.anderbakkerij.nl")
        self.assertEqual(resp.status_code, 403)

    # --- Terugblik: een vergeten dag alsnog invullen ---

    def test_get_met_datum_toont_producten_van_die_dag(self) -> None:
        self._verkoop_op(1)
        gisteren = self.TODAY - timedelta(days=1)
        resp = self.client.get(
            "/dagafsluiten/", {"datum": gisteren.isoformat()}, HTTP_HOST=self.kassa_host
        )
        self.assertEqual(resp.status_code, 200)
        self.assertIn("Volkoren", resp.content.decode())

    def test_get_vandaag_toont_gisteren_niet(self) -> None:
        self._verkoop_op(1)
        resp = self.client.get("/dagafsluiten/", HTTP_HOST=self.kassa_host)
        self.assertNotIn("Volkoren", resp.content.decode())

    def test_post_met_datum_schrijft_op_die_dag(self) -> None:
        self._verkoop_op(1)
        gisteren = self.TODAY - timedelta(days=1)
        resp = self.client.post(
            "/dagafsluiten/",
            {"datum": gisteren.isoformat(), f"over_{self.brood.pk}": "4"},
            HTTP_HOST=self.kassa_host,
        )
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(resp["Location"], f"/dagafsluiten/?datum={gisteren.isoformat()}")
        rij = Leftover.objects.get(tenant=self.tenant, product=self.brood)
        self.assertEqual(rij.date, gisteren)
        self.assertEqual(rij.aantal_over, 4)

    def test_post_met_datum_markeert_die_dag_als_uitschieter(self) -> None:
        self._verkoop_op(1)
        gisteren = self.TODAY - timedelta(days=1)
        self.client.post(
            "/dagafsluiten/",
            {"datum": gisteren.isoformat(), f"over_{self.brood.pk}": "0", "is_uitschieter": "on"},
            HTTP_HOST=self.kassa_host,
        )
        self.assertTrue(is_day_anomaly(self.tenant, gisteren))
        self.assertFalse(is_day_anomaly(self.tenant, self.TODAY))

    def test_post_buiten_venster_schrijft_niets(self) -> None:
        te_oud = self.TODAY - timedelta(days=DAGAFSLUIT_TERUGBLIK_DAGEN + 1)
        self._verkoop_op(DAGAFSLUIT_TERUGBLIK_DAGEN + 1)
        resp = self.client.post(
            "/dagafsluiten/",
            {"datum": te_oud.isoformat(), f"over_{self.brood.pk}": "4"},
            HTTP_HOST=self.kassa_host,
        )
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(resp["Location"], "/dagafsluiten/")
        self.assertFalse(Leftover.objects.filter(tenant=self.tenant).exists())

    def test_get_toekomst_wordt_geweigerd(self) -> None:
        morgen = self.TODAY + timedelta(days=1)
        resp = self.client.get(
            "/dagafsluiten/", {"datum": morgen.isoformat()}, HTTP_HOST=self.kassa_host
        )
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(resp["Location"], "/dagafsluiten/")

    def test_get_met_datum_toont_al_ingevoerde_stand(self) -> None:
        self._verkoop_op(2)
        eergisteren = self.TODAY - timedelta(days=2)
        self.client.post(
            "/dagafsluiten/",
            {"datum": eergisteren.isoformat(), f"over_{self.brood.pk}": "9"},
            HTTP_HOST=self.kassa_host,
        )
        resp = self.client.get(
            "/dagafsluiten/", {"datum": eergisteren.isoformat()}, HTTP_HOST=self.kassa_host
        )
        self.assertIn('value="9"', resp.content.decode())
