"""Een CCV-terminal handmatig koppelen en ontkoppelen (CCV_7b)."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from django.utils import timezone

from core.models import ActivityLog
from core.test_base import TwoTenantTestCase
from orders.models import Order
from orders.models.location import PickupLocation
from payments.models import MollieTerminal, Payment, TenantPaymentSettings
from payments.services_ccv_settings import (
    CcvSettingsError,
    link_ccv_terminal,
    unlink_ccv_terminal,
)


class _MetSleutel(TwoTenantTestCase):
    sleutel = "l_nepsleutel-voor-terminals"  # noqa: S105

    def setUp(self) -> None:
        super().setUp()
        TenantPaymentSettings.objects.filter(tenant=self.tenant).update(ccv_api_key=self.sleutel)
        self.location = PickupLocation.objects.create(tenant=self.tenant, name="Winkel")
        self.other_location = PickupLocation.objects.create(
            tenant=self.other_tenant, name="Andere winkel"
        )

    def koppel(self, **afwijkend: Any) -> MollieTerminal:
        velden: dict[str, Any] = {
            "actor": self.user,
            "terminal_id": "T-0001",
            "management_system_id": "MS-0001",
            "label": "Toonbank rechts",
            "location": self.location,
        }
        velden.update(afwijkend)
        return link_ccv_terminal(self.tenant, **velden)

    def aantal(self) -> int:
        return MollieTerminal.objects.filter(provider="ccv").count()


class TerminalKoppelenTests(_MetSleutel):
    def test_koppelen_maakt_een_ccv_terminal_bij_de_locatie_en_logt_het(self) -> None:
        terminal = self.koppel(ip="192.0.2.10", port=4100)

        terminal.refresh_from_db()
        self.assertEqual(
            (terminal.provider, terminal.tenant, terminal.location),
            ("ccv", self.tenant, self.location),
        )
        self.assertEqual(
            (terminal.mollie_terminal_id, terminal.management_system_id, terminal.label),
            ("T-0001", "MS-0001", "Toonbank rechts"),
        )
        self.assertEqual((terminal.ip, terminal.port, terminal.mode), ("192.0.2.10", 4100, "live"))
        log = ActivityLog.objects.get(tenant=self.tenant, action="ccv_terminal_gekoppeld")
        self.assertEqual((log.actor, log.target_id), (self.user, terminal.pk))

    def test_testsleutel_geeft_een_terminal_in_testmodus(self) -> None:
        TenantPaymentSettings.objects.filter(tenant=self.tenant).update(ccv_api_key="t_nepsleutel")

        self.assertEqual(self.koppel().mode, "test")

    def test_zonder_sleutel_wordt_er_niets_gekoppeld(self) -> None:
        TenantPaymentSettings.objects.filter(tenant=self.tenant).update(ccv_api_key="")

        with self.assertRaises(CcvSettingsError):
            self.koppel()

        self.assertEqual(self.aantal(), 0)

    def test_locatie_van_een_andere_bakkerij_wordt_geweigerd(self) -> None:
        with self.assertRaises(CcvSettingsError):
            self.koppel(location=self.other_location)

        self.assertEqual(self.aantal(), 0)

    def test_ip_en_poort_alleen_samen_en_binnen_bereik(self) -> None:
        for ip, port in (
            ("192.0.2.10", None),
            (None, 4100),
            ("192.0.2.10", 0),
            ("192.0.2.10", 70000),
        ):
            with self.subTest(ip=ip, port=port), self.assertRaises(CcvSettingsError):
                self.koppel(ip=ip, port=port)
        self.assertEqual(self.aantal(), 0)

    def test_terminal_id_met_vreemde_tekens_wordt_geweigerd(self) -> None:
        for terminal_id in ("", "  ", "T 0001", "T/0001", "../x", "x" * 65):
            with self.subTest(terminal_id=terminal_id), self.assertRaises(CcvSettingsError):
                self.koppel(terminal_id=terminal_id)
        self.assertEqual(self.aantal(), 0)

    def test_hetzelfde_id_twee_keer_bij_ccv_wordt_geweigerd_naast_mollie_mag_het(self) -> None:
        MollieTerminal.objects.create(
            tenant=self.tenant, location=self.location, mollie_terminal_id="T-0001"
        )
        self.koppel()

        with self.assertRaises(CcvSettingsError) as ctx:
            self.koppel()

        self.assertIn("al gekoppeld", str(ctx.exception))
        self.assertEqual(self.aantal(), 1)

    def test_andere_bakkerij_mag_hetzelfde_id_koppelen(self) -> None:
        self.koppel()
        TenantPaymentSettings.objects.filter(tenant=self.other_tenant).update(ccv_api_key="t_x")

        ander = link_ccv_terminal(
            self.other_tenant,
            actor=self.other_user,
            terminal_id="T-0001",
            management_system_id="MS-0001",
            label="Toonbank",
            location=self.other_location,
        )

        self.assertEqual(ander.tenant, self.other_tenant)

    def test_wie_geen_eigenaar_is_koppelt_niets(self) -> None:
        for actor in (self.other_user, None):
            with self.subTest(actor=actor), self.assertRaises(CcvSettingsError):
                self.koppel(actor=actor)
        self.assertEqual(self.aantal(), 0)


class TerminalOntkoppelenTests(_MetSleutel):
    def setUp(self) -> None:
        super().setUp()
        self.terminal = self.koppel()

    def lopende_pin(self, **velden: Any) -> Payment:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="pending",
            order_date=timezone.now(),
            total=Decimal("9.00"),
        )
        return Payment.objects.create(
            order=order,
            amount=Decimal("9.00"),
            status="pending",
            method="pointofsale",
            provider_creation_status="submitted",
            intent_tenant_id=self.tenant.pk,
            idempotency_key=f"sleutel-{order.pk}",
            metadata={"terminal_id": "T-0001"},
            **velden,
        )

    def test_ontkoppelen_verwijdert_de_terminal_en_logt_het(self) -> None:
        unlink_ccv_terminal(self.tenant, self.terminal.pk, actor=self.user)

        self.assertEqual(self.aantal(), 0)
        log = ActivityLog.objects.get(tenant=self.tenant, action="ccv_terminal_ontkoppeld")
        self.assertEqual(log.changes, {"terminal_id": "T-0001"})

    def test_ontkoppelen_wordt_geweigerd_zolang_er_een_pin_op_loopt(self) -> None:
        self.lopende_pin()

        with self.assertRaises(CcvSettingsError) as ctx:
            unlink_ccv_terminal(self.tenant, self.terminal.pk, actor=self.user)

        self.assertIn("loopt nog", str(ctx.exception))
        self.assertEqual(self.aantal(), 1)

    def test_opzijgezette_of_afgeronde_pin_houdt_ontkoppelen_niet_tegen(self) -> None:
        self.lopende_pin(pos_set_aside_at=timezone.now())
        klaar = self.lopende_pin()
        Payment.objects.filter(pk=klaar.pk).update(status="paid")

        unlink_ccv_terminal(self.tenant, self.terminal.pk, actor=self.user)

        self.assertEqual(self.aantal(), 0)

    def test_terminal_van_een_andere_bakkerij_of_van_mollie_wordt_niet_gevonden(self) -> None:
        mollie = MollieTerminal.objects.create(
            tenant=self.tenant, location=self.location, mollie_terminal_id="term_mollie"
        )
        for tenant, pk, actor in (
            (self.other_tenant, self.terminal.pk, self.other_user),
            (self.tenant, mollie.pk, self.user),
            (self.tenant, 999999, self.user),
        ):
            with self.subTest(pk=pk), self.assertRaises(CcvSettingsError):
                unlink_ccv_terminal(tenant, pk, actor=actor)
        self.assertEqual(MollieTerminal.objects.count(), 2)

    def test_wie_geen_eigenaar_is_ontkoppelt_niets(self) -> None:
        with self.assertRaises(CcvSettingsError):
            unlink_ccv_terminal(self.tenant, self.terminal.pk, actor=self.other_user)

        self.assertEqual(self.aantal(), 1)
