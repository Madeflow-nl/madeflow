"""Tests voor `systeem_kasgeld`: het systeembedrag over een tijdvak.

Alle momenten zijn vaste datums; niets leunt op de live klok. De audit-regel van
een retour krijgt zijn moment expliciet toegewezen, want `timestamp` is
`auto_now_add` en zou anders buiten het tijdvak vallen.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

from django.contrib.auth.models import User
from django.contrib.contenttypes.models import ContentType
from django.db import transaction

from core.models.audit_log import AuditLog
from core.test_base import MadeFlowTestCase, TwoTenantTestCase
from kassa.services.kastelling import (
    KastellingKettingError,
    eerdere_tellingen,
    periode_venster,
    systeem_kasgeld,
    vergrendel_ketting,
    volgende_telling,
)
from kassa.services.retour import process_retour
from kassa.tests_kastelling_model import maak_telling
from orders.models import Order
from payments.models import Payment, Refund

VORIG_TELMOMENT = datetime(2026, 7, 1, 18, 0, tzinfo=UTC)
TELMOMENT = datetime(2026, 7, 7, 18, 0, tzinfo=UTC)
IN_HET_TIJDVAK = datetime(2026, 7, 4, 12, 0, tzinfo=UTC)
RETOURMOMENT = datetime(2026, 7, 5, 9, 0, tzinfo=UTC)


def _verkoop(
    tenant: Any,
    customer: Any,
    *,
    betaald_met: str = "contant",
    betaald_op: datetime | None = None,
    **kwargs: Any,
) -> Order:
    """Een afgeronde balie-verkoop MET de bijbehorende betaling.

    De betaling is wat telt: `systeem_kasgeld` leest die en niet het orderlabel.
    `betaald_met=""` maakt een order zonder geregistreerde betaling.
    """
    defaults: dict[str, Any] = {
        "tenant": tenant,
        "customer": customer,
        "status": "completed",
        "fulfilment_type": "counter",
        "created_via": "kassa",
        "order_date": IN_HET_TIJDVAK,
        "completed_at": IN_HET_TIJDVAK,
        "payment_method": betaald_met or "cod",
        "total": Decimal("10.00"),
    }
    defaults.update(kwargs)
    order = Order.objects.create(**defaults)
    if betaald_met:
        Payment.objects.create(
            order=order,
            method=betaald_met,
            status="paid",
            amount=order.total,
            paid_at=betaald_op or order.completed_at,
        )
    return order


class SysteemKasgeldTests(MadeFlowTestCase):
    def _order(self, **kwargs: Any) -> Order:
        return _verkoop(self.tenant, self.customer, **kwargs)

    def _bedrag(self) -> Decimal:
        return systeem_kasgeld(self.tenant, VORIG_TELMOMENT, TELMOMENT)

    def _retourneer_contant(self, order: Order, op: datetime = RETOURMOMENT) -> None:
        process_retour(
            tenant=self.tenant,
            order_id=order.pk,
            reden="Verkeerd aangeslagen",
            refund_methode="contant",
            actor=self.user,
        )
        AuditLog.objects.filter(action="kassa_retour", target_id=order.pk).update(timestamp=op)

    def test_twee_contante_betalingen_worden_bij_elkaar_opgeteld(self) -> None:
        self._order(total=Decimal("12.50"))
        self._order(total=Decimal("7.25"))

        self.assertEqual(self._bedrag(), Decimal("19.75"))

    def test_cod_order_die_via_mollie_betaald_is_telt_niet_mee(self) -> None:
        """Op productie gemeten: 43 cod-orders, allemaal via Mollie voldaan."""
        self._order(betaald_met="ideal", payment_method="cod", total=Decimal("30.00"))

        self.assertEqual(self._bedrag(), Decimal("0.00"))

    def test_order_zonder_geregistreerde_betaling_telt_niet_mee(self) -> None:
        """Wat niet is vastgelegd hoort als overschot in de la te blijken."""
        self._order(betaald_met="", total=Decimal("30.00"))

        self.assertEqual(self._bedrag(), Decimal("0.00"))

    def test_leeg_tijdvak_geeft_nul_en_nooit_none(self) -> None:
        bedrag = self._bedrag()

        self.assertEqual(bedrag, Decimal("0.00"))
        self.assertIsInstance(bedrag, Decimal)

    def test_pin_betaling_telt_niet_mee(self) -> None:
        self._order(betaald_met="pin", total=Decimal("30.00"))

        self.assertEqual(self._bedrag(), Decimal("0.00"))

    def test_mollie_betaling_telt_niet_mee(self) -> None:
        self._order(betaald_met="ideal", total=Decimal("30.00"))

        self.assertEqual(self._bedrag(), Decimal("0.00"))

    def test_bitcoin_betaling_telt_niet_mee(self) -> None:
        self._order(betaald_met="bitcoin", total=Decimal("30.00"))

        self.assertEqual(self._bedrag(), Decimal("0.00"))

    def test_contante_retour_in_het_tijdvak_verlaagt_het_systeembedrag(self) -> None:
        self._order(total=Decimal("40.00"))
        teruggedraaid = self._order(total=Decimal("15.00"))

        self._retourneer_contant(teruggedraaid)

        # 40,00 verkocht en 15,00 verkocht-en-teruggegeven: netto 40,00 in de la.
        self.assertEqual(self._bedrag(), Decimal("40.00"))

    def test_contante_teruggave_bij_afhalen_verlaagt_het_systeembedrag(self) -> None:
        """Vooruitbetaalde order, er valt iets af, de kassier geeft contant terug.

        De order houdt zijn Mollie-label en telt dus niet als kasgeld mee, maar er
        gaat wel geld de la uit. Zonder deze post zou dat als kastekort opduiken.
        """
        contant = self._order(total=Decimal("40.00"))
        vooruitbetaald = self._order(betaald_met="ideal", payment_method="mollie")
        betaling = vooruitbetaald.payments.get()
        teruggave = Refund.objects.create(
            payment=betaling,
            mollie_refund_id=None,
            amount=Decimal("6.00"),
            status=Refund.STATUS_REFUNDED,
            metadata={"idempotency_key": "abc", "method": "contant"},
        )
        Refund.objects.filter(pk=teruggave.pk).update(created_at=RETOURMOMENT)

        self.assertEqual(contant.total, Decimal("40.00"))
        self.assertEqual(self._bedrag(), Decimal("34.00"))

    def test_mollie_terugstorting_bij_afhalen_raakt_de_la_niet(self) -> None:
        self._order(total=Decimal("40.00"))
        vooruitbetaald = self._order(betaald_met="ideal", payment_method="mollie")
        teruggave = Refund.objects.create(
            payment=vooruitbetaald.payments.get(),
            mollie_refund_id="re_test123",
            amount=Decimal("6.00"),
            status=Refund.STATUS_REFUNDED,
            metadata={"method": "mollie"},
        )
        Refund.objects.filter(pk=teruggave.pk).update(created_at=RETOURMOMENT)

        self.assertEqual(self._bedrag(), Decimal("40.00"))

    def test_retour_van_een_verkoop_uit_een_eerdere_telling_telt_alleen_als_uitgave(self) -> None:
        eerder = self._order(
            total=Decimal("15.00"),
            order_date=datetime(2026, 6, 20, 10, 0, tzinfo=UTC),
            completed_at=datetime(2026, 6, 20, 10, 0, tzinfo=UTC),
        )  # betaald in de vorige periode, dus alleen de teruggave valt hierin

        self._retourneer_contant(eerder)

        self.assertEqual(self._bedrag(), Decimal("-15.00"))

    def test_mollie_retour_raakt_de_la_niet(self) -> None:
        order = self._order(total=Decimal("15.00"))
        order.status = "refunded"
        order.save(update_fields=["status"])
        AuditLog.objects.create(
            tenant=self.tenant,
            target_content_type=ContentType.objects.get_for_model(Order),
            target_id=order.pk,
            actor_type="staff",
            action="kassa_retour",
            field_changes={"bedrag": "15.00", "refund_methode": "mollie"},
        )

        self.assertEqual(self._bedrag(), Decimal("15.00"))

    def test_order_zonder_afhaallocatie_telt_gewoon_mee(self) -> None:
        self._order(pickup_location=None, total=Decimal("22.00"))

        self.assertEqual(self._bedrag(), Decimal("22.00"))

    def test_order_voor_de_ondergrens_telt_niet_mee(self) -> None:
        self._order(completed_at=datetime(2026, 6, 30, 12, 0, tzinfo=UTC))

        self.assertEqual(self._bedrag(), Decimal("0.00"))

    def test_order_na_de_bovengrens_telt_niet_mee(self) -> None:
        self._order(completed_at=datetime(2026, 7, 8, 12, 0, tzinfo=UTC))

        self.assertEqual(self._bedrag(), Decimal("0.00"))

    def test_drie_vaste_aggregaties_ongeacht_het_aantal_verkopen(self) -> None:
        """Geen loop per dag of per betaling: ontvangen, teruggegeven, retour."""
        for dag in (2, 3, 4, 5, 6):
            moment = datetime(2026, 7, dag, 12, 0, tzinfo=UTC)
            self._order(order_date=moment, completed_at=moment)

        with self.assertNumQueries(3):
            systeem_kasgeld(self.tenant, VORIG_TELMOMENT, TELMOMENT)


class SysteemKasgeldIsolatieTests(TwoTenantTestCase):
    def test_order_van_een_andere_tenant_beinvloedt_de_uitkomst_niet(self) -> None:
        _verkoop(self.tenant, self.customer, total=Decimal("10.00"))
        _verkoop(self.other_tenant, self.other_customer, total=Decimal("999.00"))

        self.assertEqual(systeem_kasgeld(self.tenant, VORIG_TELMOMENT, TELMOMENT), Decimal("10.00"))


class VolgendeTellingTests(MadeFlowTestCase):
    def test_eerste_telling_ooit_heeft_geen_vertrekpunt(self) -> None:
        vanaf, startbedrag = volgende_telling(self.tenant)

        self.assertIsNone(vanaf)
        self.assertIsNone(startbedrag)

    def test_tweede_telling_erft_moment_en_restbedrag_van_de_vorige(self) -> None:
        maak_telling(self.tenant, geteld_op=TELMOMENT)

        vanaf, startbedrag = volgende_telling(self.tenant)

        self.assertEqual(vanaf, TELMOMENT)
        self.assertEqual(startbedrag, Decimal("190.83"))

    def test_de_laatste_telling_wint_niet_de_eerste(self) -> None:
        maak_telling(self.tenant, geteld_op=VORIG_TELMOMENT)
        laatste = maak_telling(self.tenant, geteld_op=TELMOMENT)
        laatste.restbedrag = Decimal("42.00")
        laatste.save(update_fields=["restbedrag"])

        vanaf, startbedrag = volgende_telling(self.tenant)

        self.assertEqual(vanaf, TELMOMENT)
        self.assertEqual(startbedrag, Decimal("42.00"))


class VolgendeTellingIsolatieTests(TwoTenantTestCase):
    def test_de_telling_van_een_andere_tenant_is_nooit_de_voorganger(self) -> None:
        maak_telling(self.other_tenant, geteld_op=TELMOMENT)

        vanaf, startbedrag = volgende_telling(self.tenant)

        self.assertIsNone(vanaf)
        self.assertIsNone(startbedrag)


class VergrendelKettingTests(MadeFlowTestCase):
    def test_zonder_voorganger_komt_er_none_uit(self) -> None:
        with transaction.atomic():
            self.assertIsNone(vergrendel_ketting(self.tenant, TELMOMENT, None))

    def test_met_voorganger_komt_de_laatste_telling_terug(self) -> None:
        vorige = maak_telling(self.tenant, geteld_op=VORIG_TELMOMENT)

        with transaction.atomic():
            self.assertEqual(vergrendel_ketting(self.tenant, TELMOMENT, VORIG_TELMOMENT), vorige)

    def test_telmoment_voor_de_vorige_telling_wordt_geweigerd(self) -> None:
        maak_telling(self.tenant, geteld_op=TELMOMENT)

        with self.assertRaises(KastellingKettingError), transaction.atomic():
            vergrendel_ketting(self.tenant, VORIG_TELMOMENT, TELMOMENT)

    def test_telmoment_gelijk_aan_de_vorige_telling_wordt_geweigerd(self) -> None:
        maak_telling(self.tenant, geteld_op=TELMOMENT)

        with self.assertRaises(KastellingKettingError), transaction.atomic():
            vergrendel_ketting(self.tenant, TELMOMENT, TELMOMENT)


class VergrendelKettingIsolatieTests(TwoTenantTestCase):
    def test_de_ketting_van_een_andere_tenant_blokkeert_niets(self) -> None:
        maak_telling(self.other_tenant, geteld_op=TELMOMENT)

        with transaction.atomic():
            self.assertIsNone(vergrendel_ketting(self.tenant, VORIG_TELMOMENT, None))


class VergrendelKettingStaleTests(MadeFlowTestCase):
    def test_vertrekpunt_dat_niet_meer_klopt_wordt_geweigerd(self) -> None:
        """Iemand anders sloeg tussendoor op; dit scherm rekende nog op geen voorganger."""
        maak_telling(self.tenant, geteld_op=VORIG_TELMOMENT)

        with self.assertRaises(KastellingKettingError), transaction.atomic():
            vergrendel_ketting(self.tenant, TELMOMENT, None)


class EerdereTellingenTests(MadeFlowTestCase):
    def test_nieuwste_telling_staat_bovenaan(self) -> None:
        oud = maak_telling(self.tenant, geteld_op=VORIG_TELMOMENT)
        nieuw = maak_telling(self.tenant, geteld_op=TELMOMENT)

        self.assertEqual(list(eerdere_tellingen(self.tenant)), [nieuw, oud])

    def test_de_gebruikerskolom_kost_geen_query_per_rij(self) -> None:
        for n in range(5):
            gebruiker = User.objects.create_user(username=f"teller{n}", password="pw")  # noqa: S106
            telling = maak_telling(self.tenant, geteld_op=TELMOMENT + timedelta(minutes=n))
            telling.aangemaakt_door = gebruiker
            telling.save(update_fields=["aangemaakt_door"])

        with self.assertNumQueries(1):
            namen = [
                t.aangemaakt_door.username
                for t in eerdere_tellingen(self.tenant)
                if t.aangemaakt_door is not None
            ]

        self.assertEqual(len(namen), 5)


class EerdereTellingenIsolatieTests(TwoTenantTestCase):
    def test_de_lijst_toont_nooit_een_telling_van_een_andere_tenant(self) -> None:
        eigen = maak_telling(self.tenant, geteld_op=TELMOMENT)
        maak_telling(self.other_tenant, geteld_op=TELMOMENT)

        self.assertEqual(list(eerdere_tellingen(self.tenant)), [eigen])


class PeriodeVensterTests(MadeFlowTestCase):
    """Het venster dat scherm en service delen, met het aantal dagen erbij."""

    def test_zelfde_dag_is_een_dag(self) -> None:
        start, eind, dagen = periode_venster(
            self.tenant,
            datetime(2026, 7, 7, 10, 0, tzinfo=UTC),
            datetime(2026, 7, 7, 16, 0, tzinfo=UTC),
        )

        self.assertEqual((start, eind, dagen), (date(2026, 7, 7), date(2026, 7, 7), 1))

    def test_een_gewone_week_telt_zeven_dagen(self) -> None:
        start, eind, dagen = periode_venster(
            self.tenant,
            datetime(2026, 6, 30, 16, 0, tzinfo=UTC),
            datetime(2026, 7, 7, 16, 0, tzinfo=UTC),
        )

        self.assertEqual((start, eind, dagen), (date(2026, 7, 1), date(2026, 7, 7), 7))

    def test_eerste_telling_zonder_omzet_labelt_de_teldag(self) -> None:
        start, eind, dagen = periode_venster(
            self.tenant, None, datetime(2026, 7, 7, 16, 0, tzinfo=UTC)
        )

        self.assertEqual((start, eind, dagen), (date(2026, 7, 7), date(2026, 7, 7), 1))
