"""Voorbeeldlink: token-service, cookie en de gate die hem erkent."""

from __future__ import annotations

from decimal import Decimal
from typing import Any
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core import signing
from django.test import Client
from django.utils import timezone

from core.middleware import TenantRoutingMiddleware
from core.models import ActivityLog, TenantStaff
from core.test_base import FrozenTimeMixin, TwoTenantTestCase
from orders.models import Order
from shop.services.winkel_voorbeeld import (
    COOKIE,
    MAX_AGE,
    SALT,
    gate_doel,
    maak_voorbeeld_token,
    nieuwe_voorbeeldlink,
    voorbeeld_geldig,
    voorbeeld_url,
    winkel_dicht_kaart,
    zet_winkel_dicht,
)

HOST = "bestellen.winkelhoekje.example"
DOEL = "https://winkelhoekje.example/"


class WinkelVoorbeeldTests(FrozenTimeMixin, TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.nu = timezone.now().timestamp()
        klok = patch("django.core.signing.time.time", side_effect=lambda: self.nu)
        klok.start()
        self.addCleanup(klok.stop)
        self.tenant.slug = "winkelhoekje"
        self.tenant.domain = "winkelhoekje.example"
        self.tenant.hosting_mode = "module"
        self.tenant.domain_verified = True
        self.tenant.winkel_dicht = True
        self.tenant.save()
        TenantRoutingMiddleware.invalidate_cache()
        self.browser = Client()

    def open_link(self, token: str) -> Any:
        return self.browser.get(f"/winkel-voorbeeld/{token}/", HTTP_HOST=HOST)

    def test_url_op_het_shopdomein(self) -> None:
        url = voorbeeld_url(self.tenant)
        self.assertTrue(url.startswith(f"https://{HOST}/winkel-voorbeeld/"))
        self.assertTrue(voorbeeld_geldig(self.tenant, url.rstrip("/").rsplit("/", 1)[1]))

    def test_link_zet_veilige_cookie_en_opent_de_winkel(self) -> None:
        resp = self.open_link(maak_voorbeeld_token(self.tenant))
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(resp["Location"], "/assortiment/?browse=1")
        koekje = resp.cookies[COOKIE]
        self.assertTrue(koekje["secure"])
        self.assertTrue(koekje["httponly"])
        self.assertEqual(koekje["samesite"], "Lax")
        self.assertEqual(koekje["domain"], "")
        self.assertEqual(int(koekje["max-age"]), MAX_AGE)
        resp = self.browser.get("/winkelwagen/", HTTP_HOST=HOST)
        self.assertNotEqual(resp.get("Location"), DOEL)

    def test_zonder_cookie_dicht(self) -> None:
        resp = self.browser.get("/winkelwagen/", HTTP_HOST=HOST)
        self.assertEqual(resp["Location"], DOEL)

    def test_ongeldige_links(self) -> None:
        anders = signing.dumps(
            {"scope": "winkel-voorbeeld", "tenant": self.other_tenant.pk, "versie": 0}, salt=SALT
        )
        for token in ["onzin", anders, signing.dumps({"scope": "x"}, salt=SALT)]:
            with self.subTest(token=token[:12]):
                resp = self.open_link(token)
                self.assertEqual(resp.status_code, 404)
                self.assertNotIn(COOKIE, resp.cookies)

    def test_verlopen(self) -> None:
        token = maak_voorbeeld_token(self.tenant)
        self.nu += MAX_AGE + 1
        self.assertFalse(voorbeeld_geldig(self.tenant, token))
        self.assertEqual(self.open_link(token).status_code, 404)

    def test_nieuwe_versie_trekt_oude_link_en_cookie_in(self) -> None:
        token = maak_voorbeeld_token(self.tenant)
        self.open_link(token)
        self.tenant.winkel_voorbeeld_versie += 1
        self.tenant.save()
        self.assertFalse(voorbeeld_geldig(self.tenant, token))
        resp = self.browser.get("/winkelwagen/", HTTP_HOST=HOST)
        self.assertEqual(resp["Location"], DOEL)

    def test_cookie_van_andere_tenant_werkt_niet(self) -> None:
        self.assertFalse(voorbeeld_geldig(self.other_tenant, maak_voorbeeld_token(self.tenant)))

    def test_geen_waarde(self) -> None:
        for waarde in [None, "", 5]:
            with self.subTest(waarde=waarde):
                self.assertFalse(voorbeeld_geldig(self.tenant, waarde))


class WinkelDichtKaartTests(TwoTenantTestCase):
    """Backoffice-kaart: zichtbaarheid, schakelen, nieuwe link, rol-gate en audit."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.domain = "winkelhoekje.example"
        self.tenant.hosting_mode = "module"
        self.tenant.domain_verified = True
        self.tenant.winkel_dicht = True
        self.tenant.save()

    def post(self, actie: str, client: Client | None = None) -> Any:
        return (client or self.client).post("/orders/settings/winkel-dicht/", {"actie": actie})

    def test_kaart_bij_dichte_winkel(self) -> None:
        kaart = winkel_dicht_kaart(self.tenant)
        assert kaart is not None
        self.assertTrue(kaart["dicht"])
        self.assertTrue(
            str(kaart["voorbeeld_url"]).startswith("https://bestellen.winkelhoekje.example/")
        )

    def test_geen_kaart_bij_open_winkel_met_bestellingen(self) -> None:
        self.tenant.winkel_dicht = False
        self.tenant.save()
        self.assertIsNotNone(winkel_dicht_kaart(self.tenant))
        Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            order_date=timezone.localdate(),
            status="pending",
            total=Decimal("1.00"),
        )
        self.assertIsNone(winkel_dicht_kaart(self.tenant))

    def test_openen_en_sluiten_met_audit(self) -> None:
        zet_winkel_dicht(self.tenant, False, self.user)
        self.tenant.refresh_from_db()
        self.assertFalse(self.tenant.winkel_dicht)
        zet_winkel_dicht(self.tenant, False, self.user)  # geen dubbele log
        zet_winkel_dicht(self.tenant, True, self.user)
        acties = list(
            ActivityLog.objects.filter(tenant=self.tenant)
            .order_by("id")
            .values_list("action", flat=True)
        )
        self.assertEqual(acties, ["winkel_geopend", "winkel_dicht_gezet"])

    def test_nieuwe_link_trekt_oude_in(self) -> None:
        oud = maak_voorbeeld_token(self.tenant)
        url = nieuwe_voorbeeldlink(self.tenant, self.user)
        self.assertFalse(voorbeeld_geldig(self.tenant, oud))
        self.assertTrue(voorbeeld_geldig(self.tenant, url.rstrip("/").rsplit("/", 1)[1]))
        self.assertTrue(
            ActivityLog.objects.filter(
                tenant=self.tenant, action="winkel_voorbeeldlink_vernieuwd"
            ).exists()
        )

    def test_eigenaar_zet_open_via_de_kaart(self) -> None:
        resp = self.post("open")
        self.assertRedirects(resp, "/settings/bestelproces/", fetch_redirect_response=False)
        self.tenant.refresh_from_db()
        self.assertFalse(self.tenant.winkel_dicht)

    def test_bakker_en_medewerker_niet(self) -> None:
        for rol in (TenantStaff.ROLE_BAKER, TenantStaff.ROLE_EMPLOYEE):
            with self.subTest(rol=rol):
                user = get_user_model().objects.create_user(username=f"u-{rol}", password="pw")
                TenantStaff.objects.create(user=user, tenant=self.tenant, role=rol)
                client = Client()
                client.login(username=f"u-{rol}", password="pw")
                self.assertEqual(self.post("open", client).status_code, 403)
        self.tenant.refresh_from_db()
        self.assertTrue(self.tenant.winkel_dicht)

    def test_onbekende_actie(self) -> None:
        self.post("alles_weg")
        self.tenant.refresh_from_db()
        self.assertTrue(self.tenant.winkel_dicht)

    def test_kaart_staat_op_de_instellingenpagina(self) -> None:
        resp = self.client.get("/settings/bestelproces/")
        self.assertContains(resp, "Winkel nog dicht")
        self.assertContains(resp, "Kopieer voorbeeldlink")


class GateDoelTests(TwoTenantTestCase):
    def test_alleen_bestelmodule_verwijst_naar_het_eigen_domein(self) -> None:
        self.tenant.domain = "winkelhoekje.example"
        for modus, verwacht in [("module", "https://winkelhoekje.example/"), ("full", "")]:
            with self.subTest(modus=modus):
                self.tenant.hosting_mode = modus
                self.assertEqual(gate_doel(self.tenant), verwacht)
        self.tenant.domain = ""
        self.tenant.hosting_mode = "module"
        self.assertEqual(gate_doel(self.tenant), "")
