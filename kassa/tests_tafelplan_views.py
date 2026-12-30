"""Tests voor de tafelplan-endpoints (het HTTP-oppervlak van de zaal).

Dekt wat de servicetests niet raken: wie wat mag (de zaal verbouwen is voor de
eigenaar, bedienen voor de kassa), of een botsing echt 409 geeft, en de
tenant-isolatie. Dat laatste is hier extra van belang: aan een tafel hangt een
bestelling met geld, dus een bakkerij mag nooit bij de tafels van een andere
bakkerij kunnen.

De servicelaag zelf staat in ``tests_services_tafelplan`` en
``tests_services_floorplan``.
"""

from __future__ import annotations

import json
from decimal import Decimal
from typing import Any
from unittest.mock import MagicMock, patch
from uuid import uuid4

from django.contrib.auth.models import User
from django.test import Client, override_settings

from core.middleware import TenantRoutingMiddleware
from core.models import TenantStaff
from core.test_base import TwoTenantTestCase
from kassa.models import FloorElement, Table
from kassa.services.tafelplan import open_table, save_floor_plan
from orders.models import Order
from payments.models import Payment, TenantPaymentSettings
from products.models import Product, ProductPrice


@override_settings(ALLOWED_HOSTS=["*"])
class TafelplanViewTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.domain = "testbakkerij.nl"
        self.tenant.save(update_fields=["domain"])
        self.kassa_host = "kassa.testbakkerij.nl"
        TenantRoutingMiddleware.invalidate_cache()

        self.product = Product.objects.create(
            tenant=self.tenant,
            name="Coupe",
            is_active=True,
            vat_category=self.vat_laag,
        )
        ProductPrice.objects.create(
            product=self.product,
            category=self.price_category,
            price=Decimal("4.00"),
        )
        [self.tafel] = save_floor_plan(
            tenant=self.tenant,
            actor=self.user,
            tafels=[
                {
                    "naam": "Tafel 1",
                    "pos_x": 200,
                    "pos_y": 200,
                    "shape": "rond",
                    "seats": 2,
                    "size_x": 110,
                    "size_y": 110,
                }
            ],
        )

        self.cashier = User.objects.create_user(username="kassa1", password="pw")  # noqa: S106
        TenantStaff.objects.create(
            user=self.cashier, tenant=self.tenant, role=TenantStaff.ROLE_CASHIER
        )
        self.owner = User.objects.create_user(username="baas", password="pw")  # noqa: S106
        TenantStaff.objects.create(user=self.owner, tenant=self.tenant, role=TenantStaff.ROLE_OWNER)
        self.client = Client()
        self.client.login(username="kassa1", password="pw")

    def _post(self, path: str, body: dict[str, Any], *, client: Client | None = None) -> Any:
        return (client or self.client).post(
            path, data=json.dumps(body), content_type="application/json", HTTP_HOST=self.kassa_host
        )

    def _get(self, path: str, *, client: Client | None = None) -> Any:
        return (client or self.client).get(path, HTTP_HOST=self.kassa_host)

    def _regels(self) -> list[dict[str, Any]]:
        return [{"product_id": self.product.pk, "quantity": 2}]

    def _owner_client(self) -> Client:
        client = Client()
        client.login(username="baas", password="pw")
        return client

    # ── Bedienen ────────────────────────────────────────────────────────

    def test_tafels_lezen_mag_de_kassa(self) -> None:
        resp = self._get("/api/tables/")

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(len(resp.json()["tafels"]), 1)

    def test_alleen_de_kassa_tab_krijgt_het_schuifpaneel(self) -> None:
        """De kolom Open tafels op de Zaal-tab blijft een kolom (koude blik 10 okt 2026).

        Dezelfde partial staat op twee plekken; alleen verkoop.html geeft
        schuifpaneel=True mee. Kreeg de Zaal ook de paneelklasse, dan viel zijn
        kolom buiten beeld en zag de bediening de hint bij een vrije tafel niet.
        """
        html = self._get("/").content.decode()

        self.assertEqual(html.count('class="k-opentafels k-opentafels--paneel"'), 1)
        self.assertEqual(html.count('class="k-opentafels"'), 1)

    def test_tafellijst_geeft_een_korte_naam_voor_de_balk(self) -> None:
        resp = self._get("/api/tables/")

        self.assertEqual(resp.json()["tafels"][0]["kort"], "1")

    def test_tafel_openen_maakt_een_bestelling(self) -> None:
        resp = self._post(
            "/api/tables/open/",
            {"table_id": self.tafel.pk, "lines": self._regels(), "idempotency_key": str(uuid4())},
        )

        self.assertEqual(resp.status_code, 200)
        self.tafel.refresh_from_db()
        self.assertTrue(self.tafel.is_bezet)

    def test_tafel_die_al_bezet_is_geeft_409(self) -> None:
        """De botsing tussen twee kassa's: geen tweede bestelling, wel een reden."""
        open_table(
            tenant=self.tenant, actor=self.user, table_id=self.tafel.pk, lines=self._regels()
        )

        resp = self._post(
            "/api/tables/open/",
            {"table_id": self.tafel.pk, "lines": self._regels(), "idempotency_key": str(uuid4())},
        )

        self.assertEqual(resp.status_code, 409)
        self.assertIn("bezet", resp.json()["detail"])

    def test_dezelfde_sleutel_boekt_maar_een_keer(self) -> None:
        """Een herhaalde poging (dubbele tik, netwerk-retry) mag niets extra's doen."""
        open_table(
            tenant=self.tenant, actor=self.user, table_id=self.tafel.pk, lines=self._regels()
        )
        sleutel = str(uuid4())
        body = {"table_id": self.tafel.pk, "lines": self._regels(), "idempotency_key": sleutel}

        eerste = self._post("/api/tables/add/", body)
        tweede = self._post("/api/tables/add/", body)

        self.assertEqual(eerste.status_code, 200)
        self.assertEqual(tweede.status_code, 200)
        self.tafel.refresh_from_db()
        order = self.tafel.current_order
        assert order is not None
        self.assertEqual(order.lines.count(), 1)
        self.assertEqual(order.lines.first().quantity, 4)  # type: ignore[union-attr]

    def test_afrekenen_zet_de_tafel_vrij(self) -> None:
        open_table(
            tenant=self.tenant, actor=self.user, table_id=self.tafel.pk, lines=self._regels()
        )

        resp = self._post("/api/tables/settle/", {"table_id": self.tafel.pk, "method": "contant"})

        self.assertEqual(resp.status_code, 200)
        self.tafel.refresh_from_db()
        self.assertFalse(self.tafel.is_bezet)

    def test_afrekenen_van_een_afgeronde_bestelling_geeft_409(self) -> None:
        order = open_table(
            tenant=self.tenant, actor=self.user, table_id=self.tafel.pk, lines=self._regels()
        )
        Order.objects.filter(pk=order.pk).update(status="cancelled")

        resp = self._post("/api/tables/settle/", {"table_id": self.tafel.pk, "method": "contant"})

        self.assertEqual(resp.status_code, 409)

    def test_vrijgeven_van_een_vastgelopen_tafel(self) -> None:
        order = open_table(
            tenant=self.tenant, actor=self.user, table_id=self.tafel.pk, lines=self._regels()
        )
        Order.objects.filter(pk=order.pk).update(status="cancelled")

        resp = self._post("/api/tables/release/", {"table_id": self.tafel.pk})

        self.assertEqual(resp.status_code, 200)
        self.tafel.refresh_from_db()
        self.assertFalse(self.tafel.is_bezet)

    def test_vrijgeven_van_een_lopende_tafel_geeft_409(self) -> None:
        open_table(
            tenant=self.tenant, actor=self.user, table_id=self.tafel.pk, lines=self._regels()
        )

        resp = self._post("/api/tables/release/", {"table_id": self.tafel.pk})

        self.assertEqual(resp.status_code, 409)

    def test_onbekende_tafel_geeft_409(self) -> None:
        resp = self._post(
            "/api/tables/open/",
            {"table_id": 999999, "lines": self._regels(), "idempotency_key": str(uuid4())},
        )

        self.assertEqual(resp.status_code, 409)

    # ── Verbouwen ───────────────────────────────────────────────────────

    def test_zaal_tekenen_mag_de_kassa_niet(self) -> None:
        """Het plan is een instelling: de kassa-rol bedient, de eigenaar verbouwt."""
        resp = self._post("/api/tables/plan/", {"tafels": []})

        self.assertEqual(resp.status_code, 403)

    def test_zaal_tekenen_mag_de_eigenaar_wel(self) -> None:
        resp = self._post("/api/tables/plan/", {"tafels": []}, client=self._owner_client())

        self.assertEqual(resp.status_code, 200)

    def test_bouwlaag_opslaan_mag_de_kassa_niet(self) -> None:
        resp = self._post("/api/floor/save/", {"elementen": []})

        self.assertEqual(resp.status_code, 403)

    def test_zaalmaat_zetten_mag_de_eigenaar(self) -> None:
        resp = self._post(
            "/api/floor/size/",
            {"breedte": 1250, "diepte": 1000, "vorm": "rond"},
            client=self._owner_client(),
        )

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["vorm"], "rond")

    def test_bezette_tafel_van_het_plan_halen_geeft_409(self) -> None:
        open_table(
            tenant=self.tenant, actor=self.user, table_id=self.tafel.pk, lines=self._regels()
        )

        resp = self._post("/api/tables/plan/", {"tafels": []}, client=self._owner_client())

        self.assertEqual(resp.status_code, 409)

    # ── Tenant-isolatie ─────────────────────────────────────────────────

    def test_andere_bakkerij_ziet_de_tafels_niet(self) -> None:
        vreemde = Client()
        gast = User.objects.create_user(username="buurman", password="pw")  # noqa: S106
        TenantStaff.objects.create(
            user=gast, tenant=self.other_tenant, role=TenantStaff.ROLE_CASHIER
        )
        vreemde.login(username="buurman", password="pw")

        resp = self._get("/api/tables/", client=vreemde)

        # De host bepaalt de tenant; deze gebruiker hoort er niet bij.
        self.assertIn(resp.status_code, (302, 403))

    def test_tafel_van_een_andere_bakkerij_openen_kan_niet(self) -> None:
        vreemde_tafel = Table.objects.create(
            tenant=self.other_tenant, naam="Andermans tafel", pos_x=100, pos_y=100
        )

        resp = self._post(
            "/api/tables/open/",
            {
                "table_id": vreemde_tafel.pk,
                "lines": self._regels(),
                "idempotency_key": str(uuid4()),
            },
        )

        self.assertEqual(resp.status_code, 409)
        vreemde_tafel.refresh_from_db()
        self.assertFalse(vreemde_tafel.is_bezet)

    def test_bouwlaag_van_een_andere_bakkerij_blijft_staan(self) -> None:
        """De hele-zaal-opslag mag nooit de elementen van een ander wissen."""
        vreemd = FloorElement.objects.create(
            tenant=self.other_tenant, kind="muur", x1=0, y1=0, x2=500, y2=0
        )

        resp = self._post("/api/floor/save/", {"elementen": []}, client=self._owner_client())

        self.assertEqual(resp.status_code, 200)
        self.assertTrue(FloorElement.objects.filter(pk=vreemd.pk).exists())

    # ── Corrigeren, splitsen, fooi en bon ────────────────────────────────

    def test_regels_corrigeren_via_de_kassa(self) -> None:
        order = open_table(
            tenant=self.tenant, actor=self.user, table_id=self.tafel.pk, lines=self._regels()
        )
        regel = order.lines.first()
        assert regel is not None

        resp = self._post(
            "/api/tables/edit-lines/",
            {"table_id": self.tafel.pk, "lines": [{"line_id": regel.pk, "quantity": 1}]},
        )

        self.assertEqual(resp.status_code, 200)
        regel.refresh_from_db()
        self.assertEqual(regel.quantity, 1)

    def test_verhuizen_via_de_kassa(self) -> None:
        tweede = Table.objects.create(tenant=self.tenant, naam="Tafel 2", pos_x=400, pos_y=400)
        open_table(
            tenant=self.tenant, actor=self.user, table_id=self.tafel.pk, lines=self._regels()
        )

        resp = self._post("/api/tables/move/", {"van_id": self.tafel.pk, "naar_id": tweede.pk})

        self.assertEqual(resp.status_code, 200)
        tweede.refresh_from_db()
        self.assertTrue(tweede.is_bezet)

    def test_deelbetaling_laat_de_tafel_staan(self) -> None:
        open_table(
            tenant=self.tenant, actor=self.user, table_id=self.tafel.pk, lines=self._regels()
        )

        resp = self._post(
            "/api/tables/split-pay/",
            {"table_id": self.tafel.pk, "method": "contant", "amount": "1.00"},
        )

        self.assertEqual(resp.status_code, 200)
        self.assertFalse(resp.json()["klaar"])
        self.tafel.refresh_from_db()
        self.assertTrue(self.tafel.is_bezet)

    def test_te_grote_deelbetaling_geeft_409(self) -> None:
        open_table(
            tenant=self.tenant, actor=self.user, table_id=self.tafel.pk, lines=self._regels()
        )

        resp = self._post(
            "/api/tables/split-pay/",
            {"table_id": self.tafel.pk, "method": "contant", "amount": "9999.00"},
        )

        self.assertEqual(resp.status_code, 409)

    def test_fooi_zonder_knop_geeft_409(self) -> None:
        open_table(
            tenant=self.tenant, actor=self.user, table_id=self.tafel.pk, lines=self._regels()
        )

        resp = self._post(
            "/api/tables/tip/",
            {"table_id": self.tafel.pk, "amount": "2.00", "idempotency_key": str(uuid4())},
        )

        self.assertEqual(resp.status_code, 409)

    def test_bon_van_een_lopende_tafel(self) -> None:
        open_table(
            tenant=self.tenant, actor=self.user, table_id=self.tafel.pk, lines=self._regels()
        )

        resp = self._post("/api/tables/receipt/", {"table_id": self.tafel.pk})

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["tafel"], "Tafel 1")
        self.assertEqual(len(resp.json()["regels"]), 1)

    def test_overzicht_van_openstaande_tafels(self) -> None:
        open_table(
            tenant=self.tenant, actor=self.user, table_id=self.tafel.pk, lines=self._regels()
        )

        resp = self._get("/api/tables/open/overview/")

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(len(resp.json()["tafels"]), 1)

    # ── Samenvoegen en de tafellijst ─────────────────────────────────────

    def test_samenvoegen_via_de_kassa(self) -> None:
        tweede = Table.objects.create(tenant=self.tenant, naam="Tafel 2", pos_x=400, pos_y=400)
        open_table(
            tenant=self.tenant, actor=self.user, table_id=self.tafel.pk, lines=self._regels()
        )
        open_table(tenant=self.tenant, actor=self.user, table_id=tweede.pk, lines=self._regels())

        resp = self._post("/api/tables/merge/", {"van_id": self.tafel.pk, "naar_id": tweede.pk})

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["naam"], "Tafel 2")
        self.tafel.refresh_from_db()
        tweede.refresh_from_db()
        self.assertFalse(self.tafel.is_bezet)
        self.assertTrue(tweede.is_bezet)

    def test_samenvoegen_met_een_deelbetaling_geeft_409_met_reden(self) -> None:
        tweede = Table.objects.create(tenant=self.tenant, naam="Tafel 2", pos_x=400, pos_y=400)
        open_table(
            tenant=self.tenant, actor=self.user, table_id=self.tafel.pk, lines=self._regels()
        )
        open_table(tenant=self.tenant, actor=self.user, table_id=tweede.pk, lines=self._regels())
        self._post(
            "/api/tables/split-pay/",
            {"table_id": self.tafel.pk, "method": "contant", "amount": "1.00"},
        )

        resp = self._post("/api/tables/merge/", {"van_id": self.tafel.pk, "naar_id": tweede.pk})

        self.assertEqual(resp.status_code, 409)
        self.assertIn("al betaald", resp.json()["detail"])
        self.tafel.refresh_from_db()
        self.assertTrue(self.tafel.is_bezet)

    def test_samenvoegen_met_onleesbare_json_geeft_400(self) -> None:
        resp = self.client.post(
            "/api/tables/merge/",
            data="{kapot",
            content_type="application/json",
            HTTP_HOST=self.kassa_host,
        )

        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.json()["detail"], "Ongeldige JSON.")

    def test_samenvoegen_zonder_login_mag_niet(self) -> None:
        resp = self._post(
            "/api/tables/merge/",
            {"van_id": self.tafel.pk, "naar_id": self.tafel.pk + 1},
            client=Client(),
        )

        self.assertEqual(resp.status_code, 302)
        self.assertIn("/login/", resp["Location"])

    def test_samenvoegen_met_een_tafel_van_een_andere_bakkerij_kan_niet(self) -> None:
        vreemde_tafel = Table.objects.create(
            tenant=self.other_tenant, naam="Andermans tafel", pos_x=100, pos_y=100
        )
        order = open_table(
            tenant=self.tenant, actor=self.user, table_id=self.tafel.pk, lines=self._regels()
        )

        resp = self._post(
            "/api/tables/merge/", {"van_id": self.tafel.pk, "naar_id": vreemde_tafel.pk}
        )

        self.assertEqual(resp.status_code, 409)
        self.tafel.refresh_from_db()
        self.assertEqual(self.tafel.current_order_id, order.pk)

    def test_de_lijst_levert_een_regels_preview(self) -> None:
        open_table(
            tenant=self.tenant, actor=self.user, table_id=self.tafel.pk, lines=self._regels()
        )

        resp = self._get("/api/tables/")

        [tafel] = resp.json()["tafels"]
        self.assertEqual(tafel["regels_kort"], ["2x Coupe"])
        self.assertEqual(tafel["regels"], 1)


@override_settings(ALLOWED_HOSTS=["*"])
class TafelLijstZonderZaalTests(TwoTenantTestCase):
    """Een bakkerij die de zaal nog niet getekend heeft krijgt toch tafels.

    Eigen opzet in plaats van erven van ``TafelplanViewTests``: die tekent juist
    wel een zaal, en dit is de stand ervoor.
    """

    def setUp(self) -> None:
        super().setUp()
        self.tenant.domain = "testbakkerij.nl"
        self.tenant.save(update_fields=["domain"])
        self.kassa_host = "kassa.testbakkerij.nl"
        TenantRoutingMiddleware.invalidate_cache()

        User.objects.create_user(username="kassa2", password="pw")  # noqa: S106
        TenantStaff.objects.create(
            user=User.objects.get(username="kassa2"),
            tenant=self.tenant,
            role=TenantStaff.ROLE_CASHIER,
        )
        self.client = Client()
        self.client.login(username="kassa2", password="pw")

    def _get(self, path: str) -> Any:
        return self.client.get(path, HTTP_HOST=self.kassa_host)

    def _post(self, path: str, body: dict[str, Any]) -> Any:
        return self.client.post(
            path, data=json.dumps(body), content_type="application/json", HTTP_HOST=self.kassa_host
        )

    def test_de_standaardrij_ontstaat_op_de_post(self) -> None:
        resp = self._post("/api/tables/standaardrij/", {})

        namen = [t["naam"] for t in resp.json()["tafels"]]
        self.assertEqual(namen, [f"Tafel {n}" for n in range(1, 7)])
        self.assertEqual(Table.objects.filter(tenant=self.tenant).count(), 6)

    def test_twee_keer_vragen_maakt_niet_nog_een_rij(self) -> None:
        self._post("/api/tables/standaardrij/", {})
        self._post("/api/tables/standaardrij/", {})

        self.assertEqual(Table.objects.filter(tenant=self.tenant).count(), 6)

    def test_de_standaardrij_raakt_de_tafels_van_een_andere_bakkerij_niet(self) -> None:
        vreemd = Table.objects.create(
            tenant=self.other_tenant, naam="Andermans tafel", pos_x=100, pos_y=100
        )

        self._post("/api/tables/standaardrij/", {})

        self.assertEqual(Table.objects.filter(tenant=self.other_tenant).count(), 1)
        vreemd.refresh_from_db()
        self.assertEqual(vreemd.naam, "Andermans tafel")


@override_settings(ALLOWED_HOSTS=["*"])
class TafelBetalenViewTests(TafelplanViewTests):
    """De vier betaal-endpoints aan tafel: QR en Bitcoin, starten en afbreken."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.mollie_api_key = "test_mock_key"  # noqa: S105
        self.tenant.bitcoin_enabled = True
        self.tenant.save(update_fields=["mollie_api_key", "bitcoin_enabled"])
        instellingen, _ = TenantPaymentSettings.objects.get_or_create(tenant=self.tenant)
        instellingen.btcpay_server_url = "https://btcpay.example.nl"
        instellingen.btcpay_store_id = "store123"
        instellingen.btcpay_api_key = "token_abc"  # noqa: S105
        instellingen.btcpay_webhook_secret = "whsec_xyz"  # noqa: S105
        instellingen.save()

    def _mollie(self) -> MagicMock:
        betaling = MagicMock()
        betaling.id = "tr_tafel_view"
        betaling.checkout_url = "https://checkout.mollie.test/tafel"
        client = MagicMock()
        client.payments.create.return_value = betaling
        return client

    @patch("payments.services.MollieClient")
    def test_qr_starten_geeft_de_code_en_het_openstaande_bedrag(self, mock_cls: MagicMock) -> None:
        mock_cls.return_value = self._mollie()
        order = open_table(
            tenant=self.tenant, actor=self.user, table_id=self.tafel.pk, lines=self._regels()
        )

        resp = self._post("/api/tables/qr/start/", {"table_id": self.tafel.pk})

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["bedrag"], str(order.outstanding_balance))
        self.assertTrue(resp.json()["qr"].startswith("data:image"))
        self.tafel.refresh_from_db()
        self.assertTrue(self.tafel.is_bezet)

    @patch("payments.services.MollieClient")
    def test_qr_op_een_vrije_tafel_geeft_409(self, mock_cls: MagicMock) -> None:
        mock_cls.return_value = self._mollie()

        resp = self._post("/api/tables/qr/start/", {"table_id": self.tafel.pk})

        self.assertEqual(resp.status_code, 409)
        self.assertIn("vrij", resp.json()["detail"])

    def test_qr_starten_met_onleesbare_json_geeft_400(self) -> None:
        resp = self.client.post(
            "/api/tables/qr/start/",
            data="{kapot",
            content_type="application/json",
            HTTP_HOST=self.kassa_host,
        )

        self.assertEqual(resp.status_code, 400)

    @patch("payments.services.MollieClient")
    def test_qr_starten_zonder_login_mag_niet(self, mock_cls: MagicMock) -> None:
        mock_cls.return_value = self._mollie()
        open_table(
            tenant=self.tenant, actor=self.user, table_id=self.tafel.pk, lines=self._regels()
        )

        resp = self._post("/api/tables/qr/start/", {"table_id": self.tafel.pk}, client=Client())

        self.assertEqual(resp.status_code, 302)

    @patch("payments.services.MollieClient")
    def test_qr_op_een_tafel_van_een_andere_bakkerij_geeft_409(self, mock_cls: MagicMock) -> None:
        mock_cls.return_value = self._mollie()
        vreemd = Table.objects.create(
            tenant=self.other_tenant, naam="Andermans tafel", pos_x=100, pos_y=100
        )

        resp = self._post("/api/tables/qr/start/", {"table_id": vreemd.pk})

        self.assertEqual(resp.status_code, 409)

    @patch("payments.services.MollieClient")
    def test_qr_afbreken_laat_de_tafel_bezet(self, mock_cls: MagicMock) -> None:
        mock_cls.return_value = self._mollie()
        order = open_table(
            tenant=self.tenant, actor=self.user, table_id=self.tafel.pk, lines=self._regels()
        )
        self._post("/api/tables/qr/start/", {"table_id": self.tafel.pk})

        resp = self._post("/api/tables/qr/cancel/", {"table_id": self.tafel.pk})

        self.assertEqual(resp.status_code, 200)
        self.tafel.refresh_from_db()
        order.refresh_from_db()
        self.assertTrue(self.tafel.is_bezet)
        self.assertEqual(order.payment_method, "not_paid")

    @patch("payments.services_btcpay.BtcpayService.lightning_payment_details")
    @patch("payments.services_btcpay.BtcpayService.create_invoice")
    def test_bitcoin_starten_geeft_een_lightning_link(
        self, mock_create: MagicMock, mock_link: MagicMock
    ) -> None:
        order = open_table(
            tenant=self.tenant, actor=self.user, table_id=self.tafel.pk, lines=self._regels()
        )
        link = "lightning:lnbc18020n1p4g2mlu"
        mock_link.return_value = (link, Decimal("55514.1"))

        def _invoice(order_arg: Order, **kwargs: Any) -> tuple[Payment, str]:
            # Pas TIJDENS de call aanmaken: een payment die er al staat zou de
            # idempotente tak raken en een lege link teruggeven.
            betaling = Payment.objects.create(
                order=order_arg,
                amount=kwargs.get("amount") or order_arg.total,
                status="pending",
                method="bitcoin",
                btcpay_invoice_id="BTC-VIEW-1",
            )
            return betaling, "https://btcpay.example.nl/i/x"

        mock_create.side_effect = _invoice

        resp = self._post("/api/tables/bitcoin/start/", {"table_id": self.tafel.pk})

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["link"], link)
        self.assertEqual(resp.json()["bedrag"], str(order.outstanding_balance))


@override_settings(ALLOWED_HOSTS=["*"])
class ZaalBewerkenRolTests(TafelplanViewTests):
    """ "Zaal bewerken" is eigenaarswerk; een cashier ziet die knop niet."""

    # De knop zelf, niet de uitleg elders op het scherm ("De eigenaar tekent de
    # zaal via Zaal bewerken" staat ook in de Tafel-opslaan-modal).
    KNOP = "x-cloak>Zaal bewerken</button>"

    def test_cashier_ziet_de_knop_zaal_bewerken_niet(self) -> None:
        resp = self._get("/")

        self.assertEqual(resp.status_code, 200)
        self.assertNotIn(self.KNOP, resp.content.decode())

    def test_eigenaar_ziet_de_knop_wel(self) -> None:
        resp = self._get("/", client=self._owner_client())

        self.assertEqual(resp.status_code, 200)
        self.assertIn(self.KNOP, resp.content.decode())


@override_settings(ALLOWED_HOSTS=["*"])
class TafelAnnulerenKnopRolTests(TafelplanViewTests):
    """ "Tafel annuleren" onder Meer is eigenaarswerk; de cashier ziet hem niet.

    De server-gate op /api/tables/cancel/ is leidend (tests_services_tafel_annuleren);
    dit voorkomt alleen een knop die een cashier een 403 geeft.
    """

    KNOP = '@click="annuleerOpenen()">Tafel annuleren</button>'

    def test_cashier_ziet_tafel_annuleren_niet(self) -> None:
        resp = self._get("/")

        self.assertEqual(resp.status_code, 200)
        self.assertNotIn(self.KNOP, resp.content.decode())

    def test_eigenaar_ziet_tafel_annuleren_wel(self) -> None:
        resp = self._get("/", client=self._owner_client())

        self.assertEqual(resp.status_code, 200)
        self.assertIn(self.KNOP, resp.content.decode())


@override_settings(ALLOWED_HOSTS=["*"])
class StandaardrijNietUitDeGetTests(TafelplanViewTests):
    """Een GET die elke 30 seconden pollt mag geen data aanmaken.

    De eigenaar die zijn zaal opnieuw wil tekenen leegt de plattegrond; de
    serializer staat een lege lijst expliciet toe als "alle tafels weg". Maakte
    de tafellijst er dan meteen weer zes aan, dan was die verwijdering stil
    ongedaan gemaakt en had de eigenaar geen weg terug.
    """

    def test_de_lijst_maakt_geen_tafels_aan(self) -> None:
        Table.objects.filter(tenant=self.tenant).delete()

        resp = self._get("/api/tables/")

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["tafels"], [])
        self.assertEqual(Table.objects.filter(tenant=self.tenant).count(), 0)

    def test_de_standaardrij_komt_van_een_eigen_post(self) -> None:
        Table.objects.filter(tenant=self.tenant).delete()

        resp = self._post("/api/tables/standaardrij/", {})

        self.assertEqual(resp.status_code, 200)
        namen = [t["naam"] for t in resp.json()["tafels"]]
        self.assertEqual(namen, [f"Tafel {n}" for n in range(1, 7)])

    def test_die_post_laat_een_getekende_zaal_met_rust(self) -> None:
        resp = self._post("/api/tables/standaardrij/", {})

        self.assertEqual(resp.status_code, 200)
        self.assertEqual([t["naam"] for t in resp.json()["tafels"]], ["Tafel 1"])

    def test_die_post_vraagt_een_sessie(self) -> None:
        resp = self._post("/api/tables/standaardrij/", {}, client=Client())

        self.assertEqual(resp.status_code, 302)


@override_settings(ALLOWED_HOSTS=["*"])
class TafelPinCancelViewTests(TafelplanViewTests):
    """De route api/tables/pin/cancel/ bestaat en doet wat de knop belooft.

    Zonder deze test mag de route uit urls.py verdwijnen zonder dat er iets
    rood wordt: de browser-unit-spec toetst alleen dat de frontend die string
    post, niet dat de server hem accepteert. Een typo in pad of view-naam levert
    dan een 404 op waar de kassier "Afbreken" ziet mislukken.
    """

    @patch("kassa.services.pin_sale._stop_pos_payment_at_mollie")
    def test_afbreken_geeft_200_en_laat_de_rekening_staan(self, mock_stop: MagicMock) -> None:
        order = open_table(
            tenant=self.tenant, actor=self.user, table_id=self.tafel.pk, lines=self._regels()
        )
        betaling = Payment.objects.create(
            order=order,
            amount=order.total,
            status="pending",
            method="pointofsale",
            mollie_payment_id="tr_pos_view",
            provider_creation_status="submitted",
            intent_tenant_id=self.tenant.pk,
            idempotency_key=str(uuid4()),
        )

        resp = self._post("/api/tables/pin/cancel/", {"table_id": self.tafel.pk})

        self.assertEqual(resp.status_code, 200)
        betaling.refresh_from_db()
        order.refresh_from_db()
        self.tafel.refresh_from_db()
        self.assertIsNotNone(betaling.pos_set_aside_at)
        self.assertNotEqual(order.status, "cancelled")
        self.assertTrue(self.tafel.is_bezet)

    def test_afbreken_op_een_vrije_tafel_geeft_409(self) -> None:
        resp = self._post("/api/tables/pin/cancel/", {"table_id": self.tafel.pk})

        self.assertEqual(resp.status_code, 409)

    def test_afbreken_zonder_login_mag_niet(self) -> None:
        resp = self._post("/api/tables/pin/cancel/", {"table_id": self.tafel.pk}, client=Client())

        self.assertEqual(resp.status_code, 302)
