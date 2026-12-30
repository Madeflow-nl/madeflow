"""Een Pin Vandaag-terminal koppelen en ontkoppelen via de instellingen (PV_7b).

Alles verzonnen.
"""

from __future__ import annotations

from typing import Any

from django.urls import reverse
from django.utils import timezone

from core.test_base import TwoTenantTestCase
from orders.models.location import PickupLocation
from payments.models import MollieTerminal, Payment, TenantPaymentSettings

_SLEUTEL = "pv-nepsleutel-die-nooit-in-de-pagina-mag"  # noqa: S105
_TERMINAL = "PV-TERM-1"
_TRANSPORT = "payments.pinvandaag_client.requests_transport"


class _MetBlok(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.url = reverse("core:settings_tab", kwargs={"tab": "betalingen"})
        self.location = PickupLocation.objects.create(tenant=self.tenant, name="Winkel")

    def html(self) -> str:
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        return str(response.content.decode())

    def zet_sleutel(self) -> None:
        TenantPaymentSettings.objects.update_or_create(
            tenant=self.tenant,
            defaults={
                "pinvandaag_api_key": _SLEUTEL,
                "pinvandaag_api_key_checked_at": timezone.now(),
            },
        )

    def koppel(self, terminal_id: str = _TERMINAL, **afwijkend: Any) -> MollieTerminal:
        return MollieTerminal.objects.create(
            tenant=afwijkend.pop("tenant", self.tenant),
            location=afwijkend.pop("location", self.location),
            mollie_terminal_id=terminal_id,
            provider="pinvandaag",
            label=afwijkend.pop("label", "Toonbank"),
        )


class PinVandaagTerminalKoppelTests(_MetBlok):
    def setUp(self) -> None:
        super().setUp()
        self.koppel_url = reverse("core:pinvandaag_terminal_koppel")

    def post_koppel(self, client: Any = None, **velden: Any) -> Any:
        data = {"terminal_id": _TERMINAL, "label": "Toonbank", "location": self.location.pk}
        data.update(velden)
        return (client or self.client).post(self.koppel_url, data)

    def test_koppelen_met_sleutel(self) -> None:
        self.zet_sleutel()

        resp = self.post_koppel()

        self.assertEqual(resp.status_code, 201, resp.content)
        terminal = MollieTerminal.objects.get(pk=resp.json()["id"])
        self.assertEqual(
            (terminal.provider, terminal.mollie_terminal_id, terminal.tenant_id),
            ("pinvandaag", _TERMINAL, self.tenant.pk),
        )

    def test_alleen_cijfers_wordt_als_tekst_gekoppeld(self) -> None:
        self.zet_sleutel()
        resp = self.post_koppel(terminal_id="100200")
        self.assertEqual(resp.status_code, 201)
        self.assertEqual(
            MollieTerminal.objects.get(pk=resp.json()["id"]).mollie_terminal_id, "100200"
        )

    def test_zonder_sleutel_geweigerd(self) -> None:
        resp = self.post_koppel()
        self.assertEqual(resp.status_code, 400)
        self.assertFalse(MollieTerminal.objects.filter(provider="pinvandaag").exists())

    def test_terminal_van_een_andere_bakkerij_geweigerd_zonder_te_zeggen_welke(self) -> None:
        self.zet_sleutel()
        ander = PickupLocation.objects.create(tenant=self.other_tenant, name="Elders")
        self.koppel(tenant=self.other_tenant, location=ander, label="Hun toonbank")

        resp = self.post_koppel()

        self.assertEqual(resp.status_code, 400)
        self.assertNotIn(self.other_tenant.name, resp.json()["error"])
        self.assertNotIn("Hun toonbank", resp.json()["error"])

    def test_locatie_van_een_andere_bakkerij_geweigerd(self) -> None:
        self.zet_sleutel()
        ander = PickupLocation.objects.create(tenant=self.other_tenant, name="Elders")
        resp = self.post_koppel(location=ander.pk)
        self.assertEqual(resp.status_code, 400)

    def test_vreemde_tekens_geweigerd(self) -> None:
        self.zet_sleutel()
        resp = self.post_koppel(terminal_id="../x")
        self.assertEqual(resp.status_code, 400)

    def test_ontkoppelen_en_niet_met_een_lopende_pin(self) -> None:
        self.zet_sleutel()
        terminal = self.koppel()
        url = reverse("core:pinvandaag_terminal_ontkoppel", kwargs={"pk": terminal.pk})
        Payment.objects.create(
            order=self._order(),
            amount="1.00",
            status="pending",
            method="pointofsale",
            provider_creation_status="submitted",
            intent_tenant_id=self.tenant.pk,
            idempotency_key="pv-blok-ontkoppel",
            metadata={"terminal_id": _TERMINAL},
            pos_provider="pinvandaag",
            pos_reference="PV-1",
        )

        self.assertEqual(self.client.post(url).status_code, 400)
        Payment.objects.update(status="paid")
        self.assertEqual(self.client.post(url).status_code, 200)
        self.assertFalse(MollieTerminal.objects.filter(pk=terminal.pk).exists())

    def test_andere_bakkerij_kan_niet_ontkoppelen(self) -> None:
        self.zet_sleutel()
        terminal = self.koppel()
        url = reverse("core:pinvandaag_terminal_ontkoppel", kwargs={"pk": terminal.pk})
        self.assertIn(self.other_client.post(url).status_code, (400, 403))
        self.assertTrue(MollieTerminal.objects.filter(pk=terminal.pk).exists())

    def _order(self) -> Any:
        from orders.models import Order

        return Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_location=self.location,
            pickup_date="2026-12-05",
            order_number="PV-BLOK-1",
            status="processing",
            order_date=timezone.now(),
            total="1.00",
        )
