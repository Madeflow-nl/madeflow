"""Pin Vandaag in de database (PV_4): aanbieder, sleutel, callback-geheim en het label.

Alleen modellen; er is nog geen stekker. Alle waarden zijn verzonnen.
"""

from __future__ import annotations

from django.db import IntegrityError, connection, transaction
from django.utils import translation

from core.test_base import TwoTenantTestCase
from orders.models.location import PickupLocation
from orders.models.order import Order
from payments.models import MollieTerminal, Payment, TenantPaymentSettings

_NEPSLEUTEL = "pv-nepsleutel-voor-de-test"  # noqa: S105


class PinVandaagModelTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.location = PickupLocation.objects.create(tenant=self.tenant, name="Winkel")
        self.other_location = PickupLocation.objects.create(
            tenant=self.other_tenant, name="Andere winkel"
        )

    def maak_terminal(self, terminal_id: str, *, andere: bool = False) -> MollieTerminal:
        return MollieTerminal.objects.create(
            tenant=self.other_tenant if andere else self.tenant,
            location=self.other_location if andere else self.location,
            mollie_terminal_id=terminal_id,
            provider=MollieTerminal.PROVIDER_PINVANDAAG,
        )

    def test_pinvandaag_is_een_geldige_aanbieder_met_alfanumeriek_id(self) -> None:
        terminal = self.maak_terminal("PV-TERM-0001")

        terminal.full_clean()
        terminal.refresh_from_db()

        self.assertEqual(terminal.provider, "pinvandaag")
        self.assertEqual(terminal.mollie_terminal_id, "PV-TERM-0001")

    def test_zelfde_terminal_bij_twee_bakkerijen_wordt_geweigerd(self) -> None:
        self.maak_terminal("100200")

        with self.assertRaises(IntegrityError), transaction.atomic():
            self.maak_terminal("100200", andere=True)

    def test_zelfde_terminal_twee_keer_bij_dezelfde_bakkerij_wordt_geweigerd(self) -> None:
        self.maak_terminal("100300")

        with self.assertRaises(IntegrityError), transaction.atomic():
            self.maak_terminal("100300")

    def test_ander_aanbieder_mag_hetzelfde_id_bij_een_andere_bakkerij(self) -> None:
        """De nieuwe regel geldt alleen voor Pin Vandaag; Mollie en CCV blijven per bakkerij."""
        self.maak_terminal("100400")
        MollieTerminal.objects.create(
            tenant=self.other_tenant,
            location=self.other_location,
            mollie_terminal_id="100400",
            provider=MollieTerminal.PROVIDER_CCV,
        )
        MollieTerminal.objects.create(
            tenant=self.tenant,
            location=self.location,
            mollie_terminal_id="dubbel",
            provider=MollieTerminal.PROVIDER_CCV,
        )
        MollieTerminal.objects.create(
            tenant=self.other_tenant,
            location=self.other_location,
            mollie_terminal_id="dubbel",
            provider=MollieTerminal.PROVIDER_CCV,
        )

        self.assertEqual(MollieTerminal.objects.filter(mollie_terminal_id="dubbel").count(), 2)

    def test_sleutel_staat_versleuteld_in_de_database(self) -> None:
        instellingen, _ = TenantPaymentSettings.objects.get_or_create(tenant=self.tenant)
        instellingen.pinvandaag_api_key = _NEPSLEUTEL
        instellingen.save()

        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT pinvandaag_api_key FROM payments_tenantpaymentsettings WHERE id = %s",
                [instellingen.pk],
            )
            ruw = cursor.fetchone()[0]

        self.assertNotIn(_NEPSLEUTEL, ruw)
        instellingen.refresh_from_db()
        self.assertEqual(instellingen.pinvandaag_api_key, _NEPSLEUTEL)
        self.assertIsNone(instellingen.pinvandaag_api_key_checked_at)

    def test_nieuwe_instellingen_hebben_geen_sleutel(self) -> None:
        instellingen, _ = TenantPaymentSettings.objects.get_or_create(tenant=self.tenant)
        self.assertEqual(instellingen.pinvandaag_api_key, "")

    def test_callback_geheim_is_standaard_leeg_ook_in_de_database(self) -> None:
        """Een default in de database zelf: de vorige versie kan nog betalingen aanmaken."""
        veld = Payment._meta.get_field("pos_callback_secret_hash")
        self.assertEqual(veld.default, "")
        self.assertEqual(veld.db_default, "")
        self.assertTrue(veld.db_index)  # type: ignore[attr-defined]

    def test_betaalwijze_ccv_heet_pin_extern_en_houdt_de_waarde(self) -> None:
        keuzes = dict(Order.PAYMENT_METHOD_CHOICES)
        with translation.override("nl"):
            self.assertEqual(str(keuzes["ccv"]), "Pin (extern)")
        self.assertNotIn("pinvandaag", keuzes)
