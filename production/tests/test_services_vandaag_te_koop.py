"""De openbare stand: wat een klant mag zien, en wanneer hij niets ziet."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

from branding.models import BrandKit
from orders.models import PickupLocation
from orders.services.winkel_open import zet_winkellocatie
from pricing.utils import price_excl_to_incl, quantize_for_display
from production.services.vandaag_te_koop import ONZICHTBAAR, vandaag_te_koop
from products.models import ProductPrice
from products.tests.test_services_prepared_layer import DONDERDAG, _Base

AMS = ZoneInfo("Europe/Amsterdam")
DICHT = {"open": False, "from": "", "until": ""}
SCHEMA = {
    str(d): ({"open": True, "from": "08:00", "until": "13:00"} if d >= 4 else DICHT)
    for d in range(1, 8)
}
OPEN = datetime(2026, 5, 7, 10, 42, tzinfo=AMS)  # donderdagochtend
DICHT_MOMENT = datetime(2026, 5, 7, 13, 30, tzinfo=AMS)


class _Opzet(_Base):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.vandaag_te_koop_publiek = True
        self.tenant.company_phone = "0512 000000"
        self.tenant.save(update_fields=["vandaag_te_koop_publiek", "company_phone"])
        self.winkel = PickupLocation.objects.create(
            tenant=self.tenant, name="Proefwinkel", opening_schedule=SCHEMA, open_days=[4, 5, 6, 7]
        )
        zet_winkellocatie(self.tenant, self.winkel)
        self._extra(DONDERDAG, 8)
        self._bestel(DONDERDAG, 3, status="ready_pickup")


class VandaagTeKoopTests(_Opzet):
    def test_open_met_voorraad_toont_alleen_naam_foto_en_vrij(self) -> None:
        stand = vandaag_te_koop(self.tenant, OPEN)
        self.assertEqual(
            set(stand),
            {
                "zichtbaar",
                "bijgewerkt",
                "sluit_om",
                "broden",
                "whatsapp",
                "telefoon",
                "bestel_url",
                "bestel_dag",
            },
        )
        self.assertEqual(
            stand["broden"],
            [{"id": self.brood.pk, "naam": "Proefbrood", "vrij": 8, "foto": None, "prijs": None}],
        )
        self.assertEqual((stand["sluit_om"], stand["telefoon"]), ("13:00", "0512 000000"))
        self.assertEqual(stand["bijgewerkt"], "2026-05-07T10:42:00+02:00")

    def test_gereserveerd_aantal_blijft_binnen(self) -> None:
        (brood,) = vandaag_te_koop(self.tenant, OPEN)["broden"]
        self.assertEqual(set(brood), {"id", "naam", "vrij", "foto", "prijs"})
        # Het gereserveerde aantal (3) lekt niet naar buiten; het id telt niet mee (kan een 3 bevatten).
        self.assertNotIn(3, [waarde for sleutel, waarde in brood.items() if sleutel != "id"])

    def test_brood_dat_op_is_valt_uit_de_lijst(self) -> None:
        rogge = self._product("Proefrogge")
        self._extra(DONDERDAG, 2, rogge)
        self._bestel(DONDERDAG, 2, product=rogge, status="completed", fulfilment_type="counter")
        namen = [b["naam"] for b in vandaag_te_koop(self.tenant, OPEN)["broden"]]
        self.assertEqual(namen, ["Proefbrood"])

    def test_onzichtbaar_als_de_schakelaar_uit_staat(self) -> None:
        self.tenant.vandaag_te_koop_publiek = False
        with self.assertNumQueries(0):
            self.assertEqual(vandaag_te_koop(self.tenant, OPEN), ONZICHTBAAR)

    def test_onzichtbaar_als_de_winkel_dicht_is_of_niet_is_aangewezen(self) -> None:
        self.assertEqual(vandaag_te_koop(self.tenant, DICHT_MOMENT), ONZICHTBAAR)
        zet_winkellocatie(self.tenant, None)
        self.assertEqual(vandaag_te_koop(self.tenant, OPEN), ONZICHTBAAR)

    def test_onzichtbaar_als_er_niets_vrij_is(self) -> None:
        self._bestel(DONDERDAG, 11, status="completed", fulfilment_type="counter")
        self.assertEqual(vandaag_te_koop(self.tenant, OPEN), ONZICHTBAAR)

    def test_whatsapp_alleen_cijfers_en_leeg_wordt_none(self) -> None:
        self.assertIsNone(vandaag_te_koop(self.tenant, OPEN)["whatsapp"])
        brandkit = BrandKit.load(self.tenant)
        brandkit.whatsapp_number = "+31 6 1234 5678"
        brandkit.save()
        self.assertEqual(vandaag_te_koop(self.tenant, OPEN)["whatsapp"], "31612345678")

    def test_besteldag_is_een_weekdag_waarop_de_winkel_open_is(self) -> None:
        self.assertIn(
            vandaag_te_koop(self.tenant, OPEN)["bestel_dag"],
            {"donderdag", "vrijdag", "zaterdag", "zondag"},
        )

    def test_andere_bakkerij_ziet_niets_van_deze(self) -> None:
        self.other_tenant.vandaag_te_koop_publiek = True
        self.assertEqual(vandaag_te_koop(self.other_tenant, OPEN), ONZICHTBAAR)

    def test_zonder_tijdstip_komt_het_antwoord_een_halve_minuut_uit_de_cache(self) -> None:
        eerste = vandaag_te_koop(self.tenant)
        with self.assertNumQueries(0):
            self.assertEqual(vandaag_te_koop(self.tenant), eerste)


class VandaagTeKoopReserverenTests(_Opzet):
    """Prijs per brood en de reserveerknop (reserveer direct)."""

    def _prijs(self, excl: str) -> None:
        self.brood.vat_category = self.vat_laag
        self.brood.save(update_fields=["vat_category"])
        ProductPrice.objects.create(
            product=self.brood, category=self.price_category, price=Decimal(excl)
        )

    def test_gastprijs_inclusief_btw(self) -> None:
        self._prijs("5.00")
        (brood,) = vandaag_te_koop(self.tenant, OPEN)["broden"]
        verwacht = quantize_for_display(price_excl_to_incl(Decimal("5.00"), self.vat_laag.rate))
        self.assertEqual(brood["prijs"], str(verwacht))

    def test_zonder_prijs_is_prijs_leeg(self) -> None:
        (brood,) = vandaag_te_koop(self.tenant, OPEN)["broden"]
        self.assertIsNone(brood["prijs"])

    def test_reserveren_uit_geeft_geen_reserveer_url(self) -> None:
        self.assertNotIn("reserveer_url", vandaag_te_koop(self.tenant, OPEN))

    def test_reserveren_aan_geeft_reserveer_url_zonder_bellen_en_appen(self) -> None:
        brandkit = BrandKit.load(self.tenant)
        brandkit.whatsapp_number = "+31 6 1234 5678"
        brandkit.save()
        self.tenant.vandaag_reserveren = True
        stand = vandaag_te_koop(self.tenant, OPEN)
        self.assertTrue(stand["reserveer_url"].endswith("/vandaag/reserveer/"))
        self.assertIsNone(stand["whatsapp"])
        self.assertIsNone(stand["telefoon"])
