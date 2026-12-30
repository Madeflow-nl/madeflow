"""Orders op dit toestel aan of uit (PLAN_KASSA_HANDHELD COMMIT_11, de productowner 10 dec "2b").

Per toestel kiest de eigenaar of Orders op de handheld te zien is; standaard uit. Op tablet en
balie verandert niets: de CSS verbergt de Orders-tab alleen op een smal scherm.
"""

from __future__ import annotations

from pathlib import Path

from django.conf import settings
from django.contrib.auth.models import User
from django.test import override_settings
from django.utils import timezone

from core.models import ActivityLog, TenantStaff
from core.test_base import MadeFlowTestCase, TwoTenantTestCase
from kassa.models import KassaTrustedDevice
from kassa.services.device_trust import DEVICE_TOKEN_COOKIE, hash_device_token
from kassa.services.toestel_orders import zet_orders_tonen
from kassa.tests_korting_verkooppaden import _kassier

URL = "/settings/bonprinters/"


class ZetOrdersTonenTests(TwoTenantTestCase):
    def _toestel(self, label: str = "Handheld 1") -> KassaTrustedDevice:
        return KassaTrustedDevice.objects.create(
            tenant=self.tenant, user=self.user, device_token_hash=label * 4, label=label
        )

    def test_standaard_uit(self) -> None:
        self.assertFalse(self._toestel().orders_tonen)

    def test_aanzetten_logt_en_raakt_ander_toestel_niet(self) -> None:
        toestel, ander = self._toestel(), self._toestel("Balie 1")
        zet_orders_tonen(tenant=self.tenant, actor=self.user, apparaat_id=toestel.pk, aan=True)
        toestel.refresh_from_db()
        ander.refresh_from_db()
        self.assertEqual((toestel.orders_tonen, ander.orders_tonen), (True, False))
        log = ActivityLog.objects.get(action="toestel_orders_gewijzigd")
        self.assertEqual(log.target_id, toestel.pk)

    def test_niets_veranderd_geen_log(self) -> None:
        toestel = self._toestel()
        zet_orders_tonen(tenant=self.tenant, actor=self.user, apparaat_id=toestel.pk, aan=False)
        self.assertFalse(ActivityLog.objects.filter(action="toestel_orders_gewijzigd").exists())

    def test_toestel_van_andere_zaak_of_ingetrokken_wordt_geweigerd(self) -> None:
        toestel = self._toestel()
        with self.assertRaises(KassaTrustedDevice.DoesNotExist):
            zet_orders_tonen(
                tenant=self.other_tenant, actor=self.user, apparaat_id=toestel.pk, aan=True
            )
        toestel.revoked_at = timezone.now()
        toestel.save(update_fields=["revoked_at"])
        with self.assertRaises(KassaTrustedDevice.DoesNotExist):
            zet_orders_tonen(tenant=self.tenant, actor=self.user, apparaat_id=toestel.pk, aan=True)
        toestel.refresh_from_db()
        self.assertFalse(toestel.orders_tonen)


@override_settings(ROOT_URLCONF="bakery_backoffice.urls")
class SchermenTabTests(TwoTenantTestCase):
    def _post(self, toestel: KassaTrustedDevice, **extra: str) -> None:
        self.client.post(
            URL,
            {"action": "scherm_printer", "apparaat_id": str(toestel.pk), "printer_id": "", **extra},
        )

    def test_vinkje_aan_en_uit(self) -> None:
        toestel = KassaTrustedDevice.objects.create(
            tenant=self.tenant, user=self.user, device_token_hash="t1", label="Handheld 1"
        )
        self.assertIn('name="orders_tonen"', self.client.get(URL).content.decode())
        self._post(toestel, orders_tonen="on")
        toestel.refresh_from_db()
        self.assertTrue(toestel.orders_tonen)
        self.assertRegex(self.client.get(URL).content.decode(), r'name="orders_tonen"\s+checked')
        self._post(toestel)
        toestel.refresh_from_db()
        self.assertFalse(toestel.orders_tonen)

    def test_toestel_van_andere_zaak_blijft_ongemoeid(self) -> None:
        vreemd = KassaTrustedDevice.objects.create(
            tenant=self.other_tenant, user=self.user, device_token_hash="t2", label="Elders"
        )
        self._post(vreemd, orders_tonen="on")
        vreemd.refresh_from_db()
        self.assertFalse(vreemd.orders_tonen)

    def test_kassamedewerker_mag_niet(self) -> None:
        toestel = KassaTrustedDevice.objects.create(
            tenant=self.tenant, user=self.user, device_token_hash="t3", label="Handheld 2"
        )
        User.objects.create_user(username="kassa_c11", password="pw")  # noqa: S106
        TenantStaff.objects.create(
            user=User.objects.get(username="kassa_c11"),
            tenant=self.tenant,
            role=TenantStaff.ROLE_CASHIER,
        )
        self.client.logout()
        self.client.login(username="kassa_c11", password="pw")  # noqa: S106
        resp = self.client.post(
            URL,
            {"action": "scherm_printer", "apparaat_id": toestel.pk, "orders_tonen": "on"},
        )
        self.assertIn(resp.status_code, (403, 302))
        toestel.refresh_from_db()
        self.assertFalse(toestel.orders_tonen)


@override_settings(ALLOWED_HOSTS=["*"])
class ShellTests(MadeFlowTestCase):
    kassa_host: str
    cashier: User

    def setUp(self) -> None:
        super().setUp()
        self.kassa = _kassier(self, "kassa_c11_shell")

    def _html(self) -> str:
        resp = self.kassa.get("/", HTTP_HOST=self.kassa_host)
        self.assertEqual(resp.status_code, 200)
        return resp.content.decode()

    def _toestel(self, **extra: object) -> KassaTrustedDevice:
        toestel = KassaTrustedDevice.objects.create(
            tenant=self.tenant,
            user=self.cashier,
            device_token_hash=hash_device_token("c11-token"),
            label="Handheld 1",
            **extra,
        )
        self.kassa.cookies[DEVICE_TOKEN_COOKIE] = "c11-token"
        return toestel

    def test_zonder_toestel_uit(self) -> None:
        self.assertIn('data-orders-tonen="0"', self._html())

    def test_toestel_met_orders_aan(self) -> None:
        self._toestel(orders_tonen=True)
        self.assertIn('data-orders-tonen="1"', self._html())

    def test_ingetrokken_toestel_uit(self) -> None:
        self._toestel(orders_tonen=True, revoked_at=timezone.now())
        self.assertIn('data-orders-tonen="0"', self._html())

    def test_handheld_verbergt_orders_tenzij_aan(self) -> None:
        css = (Path(settings.BASE_DIR) / "static/css/kassa/handheld.css").read_text()
        self.assertIn(
            'body.kassa:not([data-orders-tonen="1"]) .k-modetab[data-toptab="orders"]', css
        )
