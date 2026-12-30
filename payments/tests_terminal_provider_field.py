"""Het aanbieder-veld op de terminal (ADR-0020, NAAD_1a).

Elke terminal weet bij welke aanbieder hij hoort. Zonder opgave is dat "mollie"; de
keuze "ccv" kwam erbij in CCV_1b (zie ``tests_ccv_terminal_model.py``).
"""

from __future__ import annotations

from django.core.exceptions import ValidationError
from django.db import connection
from django.utils import timezone

from core.test_base import MadeFlowTestCase
from orders.models.location import PickupLocation
from payments.models import MollieTerminal


class TerminalProviderFieldTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.location = PickupLocation.objects.create(tenant=self.tenant, name="Winkel")

    def test_terminal_zonder_opgave_is_van_mollie(self) -> None:
        terminal = MollieTerminal.objects.create(
            tenant=self.tenant, location=self.location, mollie_terminal_id="term_1"
        )

        terminal.refresh_from_db()

        self.assertEqual(terminal.provider, MollieTerminal.PROVIDER_MOLLIE)
        self.assertEqual(terminal.provider, "mollie")

    def test_onbekende_aanbieder_komt_niet_door_validatie(self) -> None:
        terminal = MollieTerminal(
            tenant=self.tenant,
            location=self.location,
            mollie_terminal_id="term_2",
            provider="onbekend",
        )

        with self.assertRaises(ValidationError) as ctx:
            terminal.full_clean()

        self.assertIn("provider", ctx.exception.message_dict)

    def test_keuzes_zijn_mollie_ccv_en_pinvandaag(self) -> None:
        keuzes = [waarde for waarde, _label in MollieTerminal.PROVIDER_CHOICES]

        self.assertEqual(keuzes, ["mollie", "ccv", "pinvandaag"])

    def test_vorige_versie_kan_nog_een_terminal_koppelen(self) -> None:
        """Terugdraaien zonder datastap: een INSERT die het veld niet kent krijgt "mollie".

        Bootst de code van vóór dit veld na: die noemt de kolom niet. Zonder default in de
        database zelf zou dat op NOT NULL stranden.
        """
        nu = timezone.now()
        with connection.cursor() as cursor:
            cursor.execute(
                "INSERT INTO payments_mollieterminal (tenant_id, location_id, "
                "mollie_terminal_id, label, brand, model_naam, mode, last_status, "
                "created_at, updated_at) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                [self.tenant.pk, self.location.pk, "term_oud", "", "", "", "live", "", nu, nu],
            )

        self.assertEqual(
            MollieTerminal.objects.get(mollie_terminal_id="term_oud").provider, "mollie"
        )
