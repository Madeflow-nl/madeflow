"""Tests voor het MollieTerminal-model (mollie-pinterminal COMMIT_2).

Dekt aanmaken, ``__str__``, de uniek-per-tenant-constraint en de tenant-isolatie
via ``TenantQuerySet.for_tenant()``: twee tenants zien elkaars terminals niet.
Sluit aan op ``tests/test_tenant_scoping.py`` (de statische scoping-gate).
"""

from __future__ import annotations

from django.db import IntegrityError, transaction

from core.test_base import TwoTenantTestCase
from orders.models.location import PickupLocation
from payments.models import MollieTerminal


class MollieTerminalModelTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.location = PickupLocation.objects.create(
            tenant=self.tenant,
            name="Winkel",
        )
        self.other_location = PickupLocation.objects.create(
            tenant=self.other_tenant,
            name="Andere winkel",
        )

    def test_aanmaken_zet_velden(self) -> None:
        terminal = MollieTerminal.objects.create(
            tenant=self.tenant,
            location=self.location,
            mollie_terminal_id="term_abc123",
            label="Toonbank",
            brand="PAX",
            model_naam="A920",
            mode=MollieTerminal.MODE_LIVE,
        )
        self.assertEqual(terminal.mollie_terminal_id, "term_abc123")
        self.assertEqual(terminal.location, self.location)
        self.assertEqual(terminal.mode, "live")
        self.assertEqual(terminal.last_status, "")  # default
        self.assertIsNone(terminal.last_seen_at)

    def test_str_toont_label_en_mode(self) -> None:
        terminal = MollieTerminal.objects.create(
            tenant=self.tenant,
            location=self.location,
            mollie_terminal_id="term_abc",
            label="Toonbank",
            mode=MollieTerminal.MODE_TEST,
        )
        self.assertEqual(str(terminal), "MollieTerminal Toonbank (test)")

    def test_str_valt_terug_op_terminal_id_zonder_label(self) -> None:
        terminal = MollieTerminal.objects.create(
            tenant=self.tenant,
            location=self.location,
            mollie_terminal_id="term_xyz",
            mode=MollieTerminal.MODE_LIVE,
        )
        self.assertEqual(str(terminal), "MollieTerminal term_xyz (live)")

    def test_for_tenant_isoleert_per_tenant(self) -> None:
        """Twee tenants zien elkaars terminals niet via ``for_tenant()``."""
        mijn = MollieTerminal.objects.create(
            tenant=self.tenant,
            location=self.location,
            mollie_terminal_id="term_mij",
        )
        ander = MollieTerminal.objects.create(
            tenant=self.other_tenant,
            location=self.other_location,
            mollie_terminal_id="term_ander",
        )

        mijn_qs = MollieTerminal.objects.for_tenant(self.tenant)
        self.assertIn(mijn, mijn_qs)
        self.assertNotIn(ander, mijn_qs)

        ander_qs = MollieTerminal.objects.for_tenant(self.other_tenant)
        self.assertIn(ander, ander_qs)
        self.assertNotIn(mijn, ander_qs)

    def test_terminal_id_uniek_per_tenant(self) -> None:
        """Dezelfde ``mollie_terminal_id`` mag niet twee keer bij dezelfde tenant."""
        MollieTerminal.objects.create(
            tenant=self.tenant,
            location=self.location,
            mollie_terminal_id="term_dup",
        )
        with self.assertRaises(IntegrityError), transaction.atomic():
            MollieTerminal.objects.create(
                tenant=self.tenant,
                location=self.location,
                mollie_terminal_id="term_dup",
            )

    def test_zelfde_terminal_id_mag_bij_andere_tenant(self) -> None:
        """Uniek is per tenant: twee tenants mogen toevallig dezelfde id-string hebben."""
        MollieTerminal.objects.create(
            tenant=self.tenant,
            location=self.location,
            mollie_terminal_id="term_shared",
        )
        ander = MollieTerminal.objects.create(
            tenant=self.other_tenant,
            location=self.other_location,
            mollie_terminal_id="term_shared",
        )
        self.assertEqual(ander.mollie_terminal_id, "term_shared")
