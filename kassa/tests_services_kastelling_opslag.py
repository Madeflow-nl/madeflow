"""Tests voor `sla_telling_op`: de vier rekenregels, de vangnetten en de audit-regel.

De getallen zijn de cijfers van een proefweek over 1 t/m 7 juli 2026 uit
`docs/plans/PLAN_KASSATELLING.md`: startbedrag 134,80, systeem-kasgeld 568,38,
geteld 690,83.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

from core.models import ActivityLog
from core.test_base import MadeFlowTestCase, TwoTenantTestCase
from kassa.models import KassaSettings, Kastelling
from kassa.services.kastelling import KastellingKettingError, sla_telling_op
from kassa.tests_kastelling_model import maak_telling
from orders.models import Order
from payments.models import Payment

VORIG_TELMOMENT = datetime(2026, 6, 30, 18, 0, tzinfo=UTC)
TELMOMENT = datetime(2026, 7, 7, 18, 0, tzinfo=UTC)
MELDGRENS = Decimal("10.00")

# 690,83 in briefjes en munten: 13x50, 2x20, 1x50ct, 1x20ct, 1x10ct, 1x2ct, 1x1ct.
COUPURES_690_83 = {
    "5000": 13,
    "2000": 2,
    "50": 1,
    "20": 1,
    "10": 1,
    "2": 1,
    "1": 1,
}


class SlaTellingOpTests(MadeFlowTestCase):
    def _verkoop(self, bedrag: Decimal, op: datetime | None = None) -> Order:
        """Een contante balie-verkoop met de bijbehorende betaling.

        De betaling is wat telt: het systeembedrag komt van `Payment`, niet van
        het bestellabel op de order.
        """
        moment = op or datetime(2026, 7, 4, 12, 0, tzinfo=UTC)
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="completed",
            fulfilment_type="counter",
            created_via="kassa",
            order_date=moment,
            completed_at=moment,
            payment_method="contant",
            total=bedrag,
        )
        Payment.objects.create(
            order=order, method="contant", status="paid", amount=bedrag, paid_at=moment
        )
        return order

    def _opslaan(self, **overrides: Any) -> Kastelling:
        kwargs: dict[str, Any] = {
            "tenant": self.tenant,
            "actor": self.user,
            "geteld_op": TELMOMENT,
            "coupures": COUPURES_690_83,
            "bankafdracht": Decimal("550.00"),
            "reden": "",
            "meldgrens": MELDGRENS,
            "verwacht_vanaf_moment": VORIG_TELMOMENT,
        }
        kwargs.update(overrides)
        telling: Kastelling = sla_telling_op(**kwargs)
        return telling

    def _ketting(self, restbedrag: Decimal = Decimal("134.80")) -> Kastelling:
        vorige = maak_telling(self.tenant, geteld_op=VORIG_TELMOMENT)
        vorige.restbedrag = restbedrag
        vorige.save(update_fields=["restbedrag"])
        return vorige

    def test_de_vier_rekenregels_met_de_gemeten_cijfers(self) -> None:
        self._ketting()
        self._verkoop(Decimal("568.38"))

        telling = self._opslaan(reden="Kasverschil onderzocht, geen oorzaak gevonden.")

        self.assertEqual(telling.totaal_geteld, Decimal("690.83"))
        self.assertEqual(telling.startbedrag, Decimal("134.80"))
        self.assertEqual(telling.systeem_kasgeld, Decimal("568.38"))
        self.assertEqual(telling.verwacht_in_la, Decimal("703.18"))
        self.assertEqual(telling.verschil, Decimal("-12.35"))
        self.assertEqual(telling.restbedrag, Decimal("140.83"))

    def test_het_startbedrag_komt_uit_de_ketting_en_niet_van_het_scherm(self) -> None:
        self._ketting(restbedrag=Decimal("200.00"))
        self._verkoop(Decimal("490.83"))

        telling = self._opslaan(startbedrag=Decimal("999.00"))

        self.assertEqual(telling.startbedrag, Decimal("200.00"))

    def test_periode_labels_lopen_van_de_dag_na_de_vorige_telling_tot_de_teldag(self) -> None:
        self._ketting()
        self._verkoop(Decimal("568.38"))

        telling = self._opslaan(reden="Onderzocht.")

        self.assertEqual(telling.periode_start, date(2026, 7, 1))
        self.assertEqual(telling.periode_eind, date(2026, 7, 7))

    def test_verschil_boven_de_meldgrens_zonder_reden_wordt_geweigerd(self) -> None:
        self._ketting()
        self._verkoop(Decimal("568.38"))

        with self.assertRaises(ValueError) as ctx:
            self._opslaan(reden="   ")

        self.assertIn("reden", str(ctx.exception))
        self.assertEqual(Kastelling.objects.for_tenant(self.tenant).count(), 1)

    def test_verschil_onder_de_meldgrens_mag_zonder_reden(self) -> None:
        self._ketting()
        self._verkoop(Decimal("560.00"))

        telling = self._opslaan()

        self.assertEqual(telling.verschil, Decimal("-3.97"))
        self.assertEqual(telling.reden, "")

    def test_verschil_precies_op_de_meldgrens_mag_zonder_reden(self) -> None:
        """Grensgeval: 'boven' is strikt, zodat een meldgrens van nul niet alles vangt."""
        self._ketting()
        self._verkoop(Decimal("566.03"))

        telling = self._opslaan()

        self.assertEqual(telling.verschil, Decimal("-10.00"))

    def test_positief_verschil_volgt_dezelfde_meldgrens_regel(self) -> None:
        self._ketting()
        self._verkoop(Decimal("500.00"))

        with self.assertRaises(ValueError):
            self._opslaan()

        telling = self._opslaan(reden="Er lag meer in de la, bank-envelop teruggevonden.")
        self.assertEqual(telling.verschil, Decimal("56.03"))

    def test_bankafdracht_hoger_dan_het_getelde_totaal_wordt_geweigerd(self) -> None:
        self._ketting()

        with self.assertRaises(ValueError) as ctx:
            self._opslaan(bankafdracht=Decimal("800.00"))

        self.assertIn("bank", str(ctx.exception))

    def test_log_activity_wordt_precies_een_keer_geschreven(self) -> None:
        self._ketting()
        self._verkoop(Decimal("568.38"))

        telling = self._opslaan(reden="Onderzocht.")

        regels = ActivityLog.objects.filter(action="kassatelling_opgeslagen")
        self.assertEqual(regels.count(), 1)
        regel = regels.get()
        self.assertEqual(regel.tenant, self.tenant)
        self.assertEqual(regel.actor, self.user)
        self.assertEqual(regel.target_type, "kassatelling")
        self.assertEqual(regel.target_id, telling.pk)
        self.assertEqual(regel.target_label, "01-07-2026 t/m 07-07-2026")

    def test_telmoment_voor_de_vorige_telling_wordt_geweigerd(self) -> None:
        self._ketting()

        with self.assertRaises(KastellingKettingError):
            self._opslaan(
                geteld_op=datetime(2026, 6, 1, 18, 0, tzinfo=UTC),
                verwacht_vanaf_moment=VORIG_TELMOMENT,
            )

    def test_verschoven_ketting_wordt_geweigerd(self) -> None:
        self._ketting()

        with self.assertRaises(KastellingKettingError):
            self._opslaan(verwacht_vanaf_moment=None)

    def test_eerste_telling_telt_vanaf_het_beginmoment_en_niet_eerder(self) -> None:
        """Wat een vorig telsysteem al afhandelde, telt hier niet nog een keer."""
        self._verkoop(Decimal("100.00"), op=datetime(2026, 2, 1, 10, 0, tzinfo=UTC))
        self._verkoop(Decimal("468.38"))

        telling = self._opslaan(
            verwacht_vanaf_moment=None,
            beginmoment=datetime(2026, 7, 1, 6, 0, tzinfo=UTC),
            startbedrag=Decimal("134.80"),
            reden="Eerste telling in MadeFlow.",
        )

        self.assertEqual(telling.systeem_kasgeld, Decimal("468.38"))
        self.assertEqual(telling.startbedrag, Decimal("134.80"))
        self.assertEqual(telling.periode_start, date(2026, 7, 2))

    def test_eerste_telling_zonder_startbedrag_wordt_geweigerd(self) -> None:
        with self.assertRaises(ValueError) as ctx:
            self._opslaan(
                verwacht_vanaf_moment=None,
                beginmoment=datetime(2026, 7, 1, 6, 0, tzinfo=UTC),
                startbedrag=None,
            )

        self.assertIn("startbedrag", str(ctx.exception))

    def test_eerste_telling_zonder_enige_omzet_labelt_de_teldag(self) -> None:
        telling = self._opslaan(
            verwacht_vanaf_moment=None,
            beginmoment=datetime(2026, 7, 7, 6, 0, tzinfo=UTC),
            startbedrag=Decimal("0.00"),
            reden="Eerste telling, lege periode.",
        )

        self.assertEqual(telling.systeem_kasgeld, Decimal("0.00"))
        self.assertEqual(telling.periode_start, date(2026, 7, 7))

    def test_de_opgeslagen_bedragen_hebben_precies_twee_decimalen(self) -> None:
        """Wat de service teruggeeft moet gelijk zijn aan wat de database bewaart."""
        self._ketting()
        self._verkoop(Decimal("566.03"))

        telling = self._opslaan()
        opnieuw = Kastelling.objects.get(pk=telling.pk)

        for veld in ("systeem_kasgeld", "verwacht_in_la", "verschil", "restbedrag"):
            self.assertEqual(
                getattr(telling, veld).as_tuple().exponent, -2, f"{veld}: {getattr(telling, veld)}"
            )
            self.assertEqual(getattr(telling, veld), getattr(opnieuw, veld), veld)


class SlaTellingOpIsolatieTests(TwoTenantTestCase):
    def test_de_telling_van_een_andere_tenant_wordt_nooit_het_vertrekpunt(self) -> None:
        maak_telling(self.other_tenant, geteld_op=VORIG_TELMOMENT)

        telling = sla_telling_op(
            tenant=self.tenant,
            actor=self.user,
            geteld_op=TELMOMENT,
            coupures={"5000": 1},
            bankafdracht=Decimal("0.00"),
            reden="Eerste telling.",
            meldgrens=MELDGRENS,
            verwacht_vanaf_moment=None,
            beginmoment=datetime(2026, 7, 1, 6, 0, tzinfo=UTC),
            startbedrag=Decimal("50.00"),
        )

        self.assertEqual(telling.startbedrag, Decimal("50.00"))
        self.assertEqual(Kastelling.objects.for_tenant(self.tenant).count(), 1)
        self.assertEqual(Kastelling.objects.for_tenant(self.other_tenant).count(), 1)


class MeldgrensUitDeInstellingTests(MadeFlowTestCase):
    """Het contract tussen `KassaSettings.kassatelling_meldgrens` en `sla_telling_op`.

    Legt nu al vast dat de aanroep-laag het tenant-getal doorgeeft in plaats van
    zelf een 10,00 te hardcoderen, voordat de views bestaan die dat gaan doen.
    """

    def _telling_met_verschil_van_15(self, meldgrens: Decimal, reden: str = "") -> Kastelling:
        return sla_telling_op(
            tenant=self.tenant,
            actor=self.user,
            geteld_op=TELMOMENT,
            coupures={"5000": 3},  # 150,00 geteld
            bankafdracht=Decimal("0.00"),
            reden=reden,
            meldgrens=meldgrens,
            verwacht_vanaf_moment=None,
            beginmoment=datetime(2026, 7, 1, 6, 0, tzinfo=UTC),
            startbedrag=Decimal("135.00"),  # verwacht 135,00, verschil +15,00
        )

    def test_een_nieuwe_tenant_meldt_vanaf_tien_euro(self) -> None:
        instellingen, _ = KassaSettings.objects.get_or_create(tenant=self.tenant)

        with self.assertRaises(ValueError):
            self._telling_met_verschil_van_15(instellingen.kassatelling_meldgrens)

    def test_een_ruimere_meldgrens_van_de_tenant_laat_hetzelfde_verschil_door(self) -> None:
        instellingen, _ = KassaSettings.objects.get_or_create(tenant=self.tenant)
        instellingen.kassatelling_meldgrens = Decimal("20.00")
        instellingen.save(update_fields=["kassatelling_meldgrens"])

        telling = self._telling_met_verschil_van_15(instellingen.kassatelling_meldgrens)

        self.assertEqual(telling.verschil, Decimal("15.00"))
        self.assertEqual(telling.reden, "")


class PeriodeLabelTests(MadeFlowTestCase):
    """Het leesbare label boven het tijdvak, in de randgevallen.

    De rekengrens is een timestamp en blijft altijd kloppen; dit gaat over het
    label erboven, dat in de PDF en de bestandsnaam terechtkomt.
    """

    def _telling_na(self, vorige_op: datetime, nu: datetime) -> Kastelling:
        vorige = maak_telling(self.tenant, geteld_op=vorige_op)
        vorige.restbedrag = Decimal("0.00")
        vorige.save(update_fields=["restbedrag"])
        return sla_telling_op(
            tenant=self.tenant,
            actor=self.user,
            geteld_op=nu,
            coupures={},
            bankafdracht=Decimal("0.00"),
            reden="",
            meldgrens=MELDGRENS,
            verwacht_vanaf_moment=vorige_op,
        )

    def test_twee_keer_op_dezelfde_dag_krimpt_het_label_tot_die_dag(self) -> None:
        """12:00 en 18:00 lokaal op 7 juli; niet "8 juli t/m 7 juli"."""
        telling = self._telling_na(
            datetime(2026, 7, 7, 10, 0, tzinfo=UTC), datetime(2026, 7, 7, 16, 0, tzinfo=UTC)
        )

        self.assertEqual(telling.periode_start, date(2026, 7, 7))
        self.assertEqual(telling.periode_eind, date(2026, 7, 7))

    def test_een_gewone_week_houdt_zijn_volle_bereik(self) -> None:
        telling = self._telling_na(
            datetime(2026, 6, 30, 16, 0, tzinfo=UTC), datetime(2026, 7, 7, 16, 0, tzinfo=UTC)
        )

        self.assertEqual(telling.periode_start, date(2026, 7, 1))
        self.assertEqual(telling.periode_eind, date(2026, 7, 7))

    def test_label_volgt_de_lokale_dag_en_niet_de_utc_dag(self) -> None:
        # 00:30 lokale tijd op 8 juli is 22:30 UTC op 7 juli.
        vorige = maak_telling(self.tenant, geteld_op=datetime(2026, 7, 7, 19, 0, tzinfo=UTC))
        vorige.restbedrag = Decimal("0.00")
        vorige.save(update_fields=["restbedrag"])

        telling = sla_telling_op(
            tenant=self.tenant,
            actor=self.user,
            geteld_op=datetime(2026, 7, 7, 22, 30, tzinfo=UTC),
            coupures={},
            bankafdracht=Decimal("0.00"),
            reden="",
            meldgrens=MELDGRENS,
            verwacht_vanaf_moment=datetime(2026, 7, 7, 19, 0, tzinfo=UTC),
        )

        self.assertEqual(telling.periode_eind, date(2026, 7, 8))
        self.assertEqual(telling.periode_start, date(2026, 7, 8))
        self.assertLessEqual(telling.periode_start, telling.periode_eind)


class BeginmomentTests(MadeFlowTestCase):
    """De eerste schakel van de ketting: een bedrag EN een moment.

    Het scenario is een overstap op 9 september 2026: het oude
    geldtel-appje telde voor het laatst op 7 september en liet 155,70 in de la.
    Alles daarvoor is door dat appje al afgehandeld en mag niet nog eens meetellen.
    """

    LAATSTE_OUDE_TELLING = datetime(2026, 9, 7, 16, 28, tzinfo=UTC)

    def _contante_verkoop(self, bedrag: Decimal, op: datetime) -> None:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="completed",
            fulfilment_type="counter",
            created_via="kassa",
            order_date=op,
            completed_at=op,
            payment_method="contant",
            total=bedrag,
        )
        Payment.objects.create(
            order=order, method="contant", status="paid", amount=bedrag, paid_at=op
        )

    def _eerste_telling(self, **overrides: Any) -> Kastelling:
        kwargs: dict[str, Any] = {
            "tenant": self.tenant,
            "actor": self.user,
            "geteld_op": datetime(2026, 9, 9, 6, 0, tzinfo=UTC),
            "coupures": {"10000": 1, "5000": 1, "500": 1, "50": 1, "20": 1},  # 155,70
            "bankafdracht": Decimal("0.00"),
            "reden": "",
            "meldgrens": MELDGRENS,
            "verwacht_vanaf_moment": None,
            "startbedrag": Decimal("155.70"),
            "beginmoment": self.LAATSTE_OUDE_TELLING,
        }
        kwargs.update(overrides)
        return sla_telling_op(**kwargs)

    def test_het_verleden_voor_het_beginmoment_telt_niet_mee(self) -> None:
        """Zonder beginmoment zou 3.172 aan oude betalingen meetellen; nu nul."""
        self._contante_verkoop(Decimal("3172.00"), datetime(2026, 6, 9, 10, 0, tzinfo=UTC))

        telling = self._eerste_telling()

        self.assertEqual(telling.systeem_kasgeld, Decimal("0.00"))
        self.assertEqual(telling.verwacht_in_la, Decimal("155.70"))
        self.assertEqual(telling.totaal_geteld, Decimal("155.70"))
        self.assertEqual(telling.verschil, Decimal("0.00"))

    def test_verkopen_na_het_beginmoment_tellen_gewoon_mee(self) -> None:
        self._contante_verkoop(Decimal("3172.00"), datetime(2026, 6, 9, 10, 0, tzinfo=UTC))
        self._contante_verkoop(Decimal("40.00"), datetime(2026, 9, 8, 9, 0, tzinfo=UTC))

        telling = self._eerste_telling(reden="Onderzocht.")

        self.assertEqual(telling.systeem_kasgeld, Decimal("40.00"))
        self.assertEqual(telling.verwacht_in_la, Decimal("195.70"))
        self.assertEqual(telling.verschil, Decimal("-40.00"))

    def test_eerste_telling_zonder_beginmoment_wordt_geweigerd(self) -> None:
        with self.assertRaises(ValueError) as ctx:
            self._eerste_telling(beginmoment=None)

        self.assertIn("beginmoment", str(ctx.exception))

    def test_beginmoment_na_het_telmoment_wordt_geweigerd(self) -> None:
        with self.assertRaises(ValueError) as ctx:
            self._eerste_telling(beginmoment=datetime(2026, 9, 10, 6, 0, tzinfo=UTC))

        self.assertIn("beginmoment", str(ctx.exception))

    def test_een_vervolgtelling_negeert_een_meegegeven_beginmoment(self) -> None:
        """Na de eerste telling beslist de ketting, niet het scherm."""
        vorige = maak_telling(self.tenant, geteld_op=datetime(2026, 9, 8, 6, 0, tzinfo=UTC))
        vorige.restbedrag = Decimal("100.00")
        vorige.save(update_fields=["restbedrag"])
        self._contante_verkoop(Decimal("25.00"), datetime(2026, 9, 8, 12, 0, tzinfo=UTC))

        telling = self._eerste_telling(
            verwacht_vanaf_moment=datetime(2026, 9, 8, 6, 0, tzinfo=UTC),
            beginmoment=datetime(2026, 6, 9, 10, 0, tzinfo=UTC),
            startbedrag=Decimal("999.00"),
            reden="Onderzocht.",
        )

        self.assertEqual(telling.startbedrag, Decimal("100.00"))
        self.assertEqual(telling.systeem_kasgeld, Decimal("25.00"))
