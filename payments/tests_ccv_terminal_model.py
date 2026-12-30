"""Een terminal van CCV en de CCV-sleutel van de bakkerij (CCV_1b).

Alleen de modellen: er is nog geen stekker en geen scherm, dus een CCV-terminal kan nog
niet pinnen. Alle waarden hieronder zijn verzonnen.
"""

from __future__ import annotations

from typing import Any
from unittest.mock import patch

from django.core.exceptions import ImproperlyConfigured, ValidationError
from django.db import IntegrityError, connection, transaction
from django.utils import timezone

from core.forms_pinterminal import PinTerminalKoppelForm
from core.test_base import TwoTenantTestCase
from orders.models.location import PickupLocation
from payments.models import MollieTerminal, TenantPaymentSettings
from payments.services_terminal import DiscoveredTerminal, discover_terminals
from payments.terminal_providers import provider_for_terminal
from payments.tests_terminal_discovery import _CLIENT, _page, _term

_NEPSLEUTEL = "t_nepsleutel-voor-de-test"  # noqa: S105


class _MetLocaties(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.location = PickupLocation.objects.create(tenant=self.tenant, name="Winkel")
        self.other_location = PickupLocation.objects.create(
            tenant=self.other_tenant, name="Andere winkel"
        )

    def maak_terminal(
        self, terminal_id: str, provider: str = "ccv", **velden: Any
    ) -> MollieTerminal:
        return MollieTerminal.objects.create(
            tenant=velden.pop("tenant", self.tenant),
            location=velden.pop("location", self.location),
            mollie_terminal_id=terminal_id,
            provider=provider,
            **velden,
        )


class CcvTerminalTests(_MetLocaties):
    def test_ccv_is_een_geldige_aanbieder(self) -> None:
        terminal = self.maak_terminal(
            "T-0001", management_system_id="MS-0001", ip="192.0.2.10", port=4100
        )

        terminal.full_clean()
        terminal.refresh_from_db()

        self.assertEqual(terminal.provider, MollieTerminal.PROVIDER_CCV)
        self.assertEqual(terminal.management_system_id, "MS-0001")
        self.assertEqual((terminal.ip, terminal.port), ("192.0.2.10", 4100))

    def test_ccv_terminal_zonder_ip_en_poort_is_geldig(self) -> None:
        """Via de cloud wakker maken heeft geen ip of poort nodig."""
        terminal = self.maak_terminal("T-0002", management_system_id="MS-0002")

        terminal.full_clean()

        self.assertIsNone(terminal.ip)
        self.assertIsNone(terminal.port)

    def test_poort_boven_het_bereik_wordt_geweigerd(self) -> None:
        terminal = MollieTerminal(
            tenant=self.tenant,
            location=self.location,
            mollie_terminal_id="T-0003",
            provider="ccv",
            port=70000,
        )

        with self.assertRaises(ValidationError) as ctx:
            terminal.full_clean()

        self.assertIn("port", ctx.exception.message_dict)

    def test_mollie_terminal_heeft_lege_ccv_velden(self) -> None:
        terminal = self.maak_terminal("term_mollie", provider="mollie")

        terminal.refresh_from_db()

        self.assertEqual(terminal.management_system_id, "")
        self.assertIsNone(terminal.ip)
        self.assertIsNone(terminal.port)

    def test_vorige_versie_kan_nog_een_terminal_koppelen(self) -> None:
        """Een INSERT die de nieuwe kolommen niet noemt blijft werken (terugdraaien)."""
        nu = timezone.now()
        with connection.cursor() as cursor:
            cursor.execute(
                "INSERT INTO payments_mollieterminal (tenant_id, location_id, "
                "mollie_terminal_id, label, brand, model_naam, mode, last_status, "
                "created_at, updated_at) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                [self.tenant.pk, self.location.pk, "term_oud", "", "", "", "live", "", nu, nu],
            )

        terminal = MollieTerminal.objects.get(mollie_terminal_id="term_oud")

        self.assertEqual(terminal.provider, "mollie")
        self.assertEqual(terminal.management_system_id, "")

    def test_ccv_terminal_krijgt_de_ccv_stekker_en_nooit_die_van_mollie(self) -> None:
        self.assertEqual(provider_for_terminal(self.maak_terminal("T-0004")).key, "ccv")

    def test_aanbieder_zonder_stekker_is_een_configuratiefout(self) -> None:
        """Fail-closed: geen stekker, dan ook geen terugval op een andere aanbieder."""
        terminal = self.maak_terminal("T-0005", provider="onbekend")

        with self.assertRaises(ImproperlyConfigured):
            provider_for_terminal(terminal)


class TerminalUniekPerAanbiederTests(_MetLocaties):
    def test_hetzelfde_id_mag_een_keer_per_aanbieder(self) -> None:
        self.maak_terminal("1234567", provider="mollie")

        ccv = self.maak_terminal("1234567", provider="ccv")

        self.assertEqual(
            MollieTerminal.objects.for_tenant(self.tenant)
            .filter(mollie_terminal_id="1234567")
            .count(),
            2,
        )
        self.assertEqual(ccv.provider, "ccv")

    def test_hetzelfde_id_kan_niet_twee_keer_bij_dezelfde_aanbieder(self) -> None:
        self.maak_terminal("1234567", provider="ccv")

        with self.assertRaises(IntegrityError), transaction.atomic():
            self.maak_terminal("1234567", provider="ccv")

    def test_twee_bakkerijen_mogen_hetzelfde_id_hebben(self) -> None:
        self.maak_terminal("1234567", provider="ccv")

        andere = self.maak_terminal(
            "1234567", provider="ccv", tenant=self.other_tenant, location=self.other_location
        )

        self.assertEqual(andere.tenant, self.other_tenant)
        self.assertEqual(MollieTerminal.objects.for_tenant(self.tenant).count(), 1)


class MolliePadenRakenCcvTerminalNietTests(_MetLocaties):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.mollie_api_key = "live_eigenkey"
        self.tenant.save(update_fields=["mollie_api_key"])
        self.ccv = self.maak_terminal("term_zelfde", provider="ccv", label="CCV-toonbank")

    def test_discovery_werkt_alleen_de_mollie_rij_bij(self) -> None:
        mollie = self.maak_terminal("term_zelfde", provider="mollie")
        with patch(_CLIENT) as mock_client_cls:
            mock_client_cls.return_value.terminals.list.return_value = _page(
                [_term(id="term_zelfde", status="active")]
            )
            discover_terminals(self.tenant)

        mollie.refresh_from_db()
        self.ccv.refresh_from_db()
        self.assertEqual(mollie.last_status, "active")
        self.assertEqual(self.ccv.last_status, "")
        self.assertIsNone(self.ccv.last_seen_at)

    def test_mollie_koppelen_maakt_een_eigen_rij_en_laat_ccv_met_rust(self) -> None:
        ontdekt = DiscoveredTerminal(
            terminal_id="term_zelfde",
            label="Mollie-toonbank",
            brand="PAX",
            model="A920",
            status="active",
            mode="live",
        )
        with patch("core.forms_pinterminal.discover_terminals", return_value=[ontdekt]):
            form = PinTerminalKoppelForm(
                {"terminal_id": "term_zelfde", "location": self.location.pk}, tenant=self.tenant
            )
            self.assertTrue(form.is_valid(), form.errors)
            terminal, created = form.save()

        self.ccv.refresh_from_db()
        self.assertTrue(created)
        self.assertEqual(terminal.provider, "mollie")
        self.assertNotEqual(terminal.pk, self.ccv.pk)
        self.assertEqual(self.ccv.label, "CCV-toonbank")
        self.assertEqual(self.ccv.provider, "ccv")


class CcvSleutelTests(_MetLocaties):
    def instellingen(self, tenant: Any = None) -> TenantPaymentSettings:
        return TenantPaymentSettings.objects.get(tenant=tenant or self.tenant)

    def ruwe_kolom(self, pk: int) -> str:
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT ccv_api_key FROM payments_tenantpaymentsettings WHERE id = %s", [pk]
            )
            return str(cursor.fetchone()[0])

    def test_nieuwe_bakkerij_heeft_geen_sleutel(self) -> None:
        self.assertEqual(self.instellingen().ccv_api_key, "")
        self.assertEqual(self.ruwe_kolom(self.instellingen().pk), "")

    def test_sleutel_staat_versleuteld_in_de_database_en_komt_leesbaar_terug(self) -> None:
        instellingen = self.instellingen()
        instellingen.ccv_api_key = _NEPSLEUTEL
        instellingen.save(update_fields=["ccv_api_key"])

        ruw = self.ruwe_kolom(instellingen.pk)

        self.assertTrue(ruw.startswith("enc::"))
        self.assertNotIn(_NEPSLEUTEL, ruw)
        self.assertEqual(self.instellingen().ccv_api_key, _NEPSLEUTEL)

    def test_sleutel_van_de_ene_bakkerij_is_niet_die_van_de_andere(self) -> None:
        instellingen = self.instellingen()
        instellingen.ccv_api_key = _NEPSLEUTEL
        instellingen.save(update_fields=["ccv_api_key"])

        self.assertEqual(self.instellingen(self.other_tenant).ccv_api_key, "")

    def test_sleutel_staat_niet_in_de_weergave_van_de_instellingen(self) -> None:
        instellingen = self.instellingen()
        instellingen.ccv_api_key = _NEPSLEUTEL

        self.assertNotIn(_NEPSLEUTEL, str(instellingen))
        self.assertNotIn(_NEPSLEUTEL, repr(instellingen))

    def test_vorige_versie_kan_nog_instellingen_aanmaken(self) -> None:
        """Een INSERT die de sleutelkolom niet noemt krijgt een lege sleutel."""
        oud = self.instellingen()
        kolommen = [
            veld.column
            for veld in TenantPaymentSettings._meta.concrete_fields
            if veld.column not in {"id", "ccv_api_key"}
        ]
        with connection.cursor() as cursor:
            cursor.execute(
                f"SELECT {', '.join(kolommen)} FROM payments_tenantpaymentsettings "  # noqa: S608
                "WHERE id = %s",
                [oud.pk],
            )
            waarden = list(cursor.fetchone())
            oud.delete()
            plekken = ", ".join(["%s"] * len(kolommen))
            cursor.execute(
                f"INSERT INTO payments_tenantpaymentsettings ({', '.join(kolommen)}) "  # noqa: S608
                f"VALUES ({plekken})",
                waarden,
            )

        self.assertEqual(self.instellingen().ccv_api_key, "")
