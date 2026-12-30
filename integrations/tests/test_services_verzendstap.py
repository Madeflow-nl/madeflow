"""verzendstap(): de enige bron voor de statuslijn van een post-bestelling (pure functie)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from django.test import SimpleTestCase
from django.utils import timezone

from core.test_base import MadeFlowTestCase
from integrations.models import Zending
from integrations.services.verzendstap import (
    ACTIE_ADRES,
    ACTIE_BEZORGD,
    ACTIE_INGEPAKT,
    ACTIE_LABEL,
    ACTIE_PRINTEN,
    ACTIE_VERZONDEN,
    BakkerijStand,
    bakkerij_stand,
    heen_zending_prefetch,
    per_post_orders,
    post_te_doen_q,
    verstuurt_per_post,
    verzend_payloads,
    verzendstap,
    verzendstap_payload,
)
from orders.models import Order

_MOMENT = datetime(2026, 10, 8, 9, 41, tzinfo=UTC)


def _order(**velden: Any) -> Order:
    basis: dict[str, Any] = {
        "status": "processing",
        "shipping_method": "pakket",
        "shipping_street": "Arnhemseweg",
        "shipping_house_number": "14",
        "shipping_postcode": "3817 CH",
        "shipping_city": "Amersfoort",
    }
    basis.update(velden)
    return Order(**basis)


def _zending(status: str, **velden: Any) -> Zending:
    return Zending(status=status, **velden)


class VerzendstapTests(SimpleTestCase):
    def test_geen_post_bestelling_geeft_geen_stap(self) -> None:
        self.assertIsNone(verzendstap(_order(shipping_method=""), None))

    def test_onbetaalde_of_geannuleerde_bestelling_geeft_geen_stap(self) -> None:
        for status in ("pending", "cancelled", "failed", "refunded"):
            with self.subTest(status=status):
                self.assertIsNone(verzendstap(_order(status=status), None))

    def test_betaald_zonder_zending_kan_inpakken_en_label_maken(self) -> None:
        stap = verzendstap(_order(), None)
        assert stap is not None
        self.assertEqual(stap.stap, "betaald")
        self.assertEqual(stap.tekst, "Betaald")
        self.assertEqual(stap.acties, (ACTIE_INGEPAKT, ACTIE_LABEL))
        self.assertEqual([s for _, s in stap.stappen], ["klaar", "volgende", "", "", ""])

    def test_ingepakt_zonder_zending_kan_alleen_label_maken(self) -> None:
        stap = verzendstap(_order(ingepakt_op=_MOMENT), None)
        assert stap is not None
        self.assertEqual(stap.stap, "ingepakt")
        self.assertEqual(stap.acties, (ACTIE_LABEL,))
        self.assertEqual([s for _, s in stap.stappen], ["klaar", "klaar", "volgende", "", ""])

    def test_label_aangevraagd_toont_bezig_zonder_acties(self) -> None:
        stap = verzendstap(_order(ingepakt_op=_MOMENT), _zending("aangevraagd"))
        assert stap is not None
        self.assertEqual(stap.stap, "label_bezig")
        self.assertEqual(stap.acties, ())
        self.assertEqual([s for _, s in stap.stappen], ["klaar", "klaar", "bezig", "", ""])

    def test_label_klaar_kan_printen_en_nog_inpakken_als_dat_niet_gebeurde(self) -> None:
        stap = verzendstap(_order(), _zending("label_gemaakt", label_pdf="labels/x.pdf"))
        assert stap is not None
        self.assertEqual(stap.stap, "label_klaar")
        self.assertEqual(stap.acties, (ACTIE_PRINTEN, ACTIE_INGEPAKT))
        ingepakt = verzendstap(
            _order(ingepakt_op=_MOMENT), _zending("label_gemaakt", label_pdf="labels/x.pdf")
        )
        assert ingepakt is not None
        self.assertEqual(ingepakt.acties, (ACTIE_PRINTEN,))

    def test_label_mislukt_toont_melding_en_kan_opnieuw(self) -> None:
        stap = verzendstap(_order(), _zending("fout", fout_melding="Postcode onbekend."))
        assert stap is not None
        self.assertEqual(stap.stap, "label_fout")
        self.assertEqual(stap.kleur, "oranje")
        self.assertEqual(stap.fout, "Postcode onbekend.")
        self.assertEqual(stap.acties, (ACTIE_ADRES, ACTIE_LABEL))

    def test_adres_zonder_huisnummer_blokkeert_label_maken(self) -> None:
        stap = verzendstap(_order(shipping_house_number=""), None)
        assert stap is not None
        self.assertEqual(stap.stap, "adres")
        self.assertFalse(stap.adres_compleet)
        self.assertEqual(stap.acties, (ACTIE_ADRES, ACTIE_INGEPAKT))
        self.assertNotIn(ACTIE_LABEL, stap.acties)

    def test_zending_onderweg_of_order_ready_shipping_is_onderweg(self) -> None:
        via_zending = verzendstap(
            _order(), _zending("onderweg", track_url="https://jouw.postnl.nl/x")
        )
        via_order = verzendstap(_order(status="ready_shipping"), None)
        for stap in (via_zending, via_order):
            assert stap is not None
            self.assertEqual(stap.stap, "onderweg")
            self.assertEqual(stap.acties, ())
            self.assertEqual([s for _, s in stap.stappen], ["klaar"] * 4 + ["volgende"])
        assert via_zending is not None
        self.assertEqual(via_zending.track_url, "https://jouw.postnl.nl/x")

    def test_bezorgd_of_voltooid_is_bezorgd(self) -> None:
        for order, zending in (
            (_order(), _zending("bezorgd")),
            (_order(status="completed"), None),
        ):
            stap = verzendstap(order, zending)
            assert stap is not None
            self.assertEqual(stap.stap, "bezorgd")
            self.assertEqual([s for _, s in stap.stappen], ["klaar"] * 5)

    def test_track_url_valt_terug_op_de_order(self) -> None:
        stap = verzendstap(_order(status="ready_shipping", track_trace_url="https://t.nl/1"), None)
        assert stap is not None
        self.assertEqual(stap.track_url, "https://t.nl/1")

    def test_zonder_koppeling_zelf_verzonden_melden_ook_zonder_huisnummer(self) -> None:
        zelf = BakkerijStand(gekoppeld=False)
        betaald = verzendstap(_order(shipping_house_number=""), None, zelf)
        assert betaald is not None
        self.assertEqual(
            (betaald.stap, betaald.acties), ("betaald", (ACTIE_INGEPAKT, ACTIE_PRINTEN))
        )
        ingepakt = verzendstap(_order(ingepakt_op=_MOMENT), None, zelf)
        assert ingepakt is not None
        self.assertEqual(
            (ingepakt.stap, ingepakt.acties), ("ingepakt", (ACTIE_VERZONDEN, ACTIE_PRINTEN))
        )

    def test_ontkoppeld_met_achtergebleven_zending_zelf_verzonden_melden(self) -> None:
        zelf = BakkerijStand(gekoppeld=False)
        for status in ("label_gemaakt", "fout", "aangevraagd"):
            with self.subTest(status=status):
                stap = verzendstap(_order(ingepakt_op=_MOMENT), _zending(status), zelf)
                assert stap is not None
                self.assertEqual(stap.acties, (ACTIE_VERZONDEN, ACTIE_PRINTEN))
        onderweg = verzendstap(_order(), _zending("onderweg"), zelf)
        assert onderweg is not None
        self.assertEqual(onderweg.stap, "onderweg")

    def test_payload_zegt_of_de_klant_een_ingepakt_mail_krijgt(self) -> None:
        order = _order()
        order.heen_zendingen = []  # type: ignore[attr-defined]
        payload = verzendstap_payload(order, BakkerijStand(ingepakt_mail=False))
        assert payload is not None
        self.assertFalse(payload["ingepakt_mail"])

    def test_zonder_koppeling_onderweg_kan_de_bakker_bezorgd_melden(self) -> None:
        stap = verzendstap(_order(status="ready_shipping"), None, BakkerijStand(gekoppeld=False))
        assert stap is not None
        self.assertEqual((stap.stap, stap.acties), ("onderweg", (ACTIE_BEZORGD,)))
        met_koppeling = verzendstap(_order(status="ready_shipping"), None, BakkerijStand())
        assert met_koppeling is not None
        self.assertEqual(met_koppeling.acties, ())

    def test_op_rekening_heet_niet_betaald(self) -> None:
        stap = verzendstap(_order(payment_method="on_account"), None)
        assert stap is not None
        self.assertEqual(stap.tekst, "Op rekening")
        self.assertEqual(stap.stappen[0][0], "Op rekening")

    def test_onbekende_zendingstatus_geeft_betaald_zonder_acties(self) -> None:
        with self.assertLogs("integrations.services.verzendstap", level="WARNING"):
            stap = verzendstap(_order(), _zending("verdwenen"))
        assert stap is not None
        self.assertEqual(stap.stap, "betaald")
        self.assertEqual(stap.acties, ())

    def test_payload_leest_de_geprefetchte_zending(self) -> None:
        order = _order(shipping_method="brievenbuspakje")
        order.heen_zendingen = [_zending("label_gemaakt", label_pdf="labels/x.pdf")]  # type: ignore[attr-defined]
        payload = verzendstap_payload(order)
        assert payload is not None
        self.assertEqual(payload["stap"], "label_klaar")
        self.assertEqual(payload["soort"], "Brievenbuspakje")
        self.assertEqual(payload["stappen"][2], {"naam": "Label", "staat": "klaar"})
        self.assertIsNone(verzendstap_payload(_order(shipping_method="")))


class PerPostQueryTests(MadeFlowTestCase):
    def _order(self, **velden: Any) -> Order:
        data: dict[str, Any] = {
            "tenant": self.tenant,
            "customer": self.customer,
            "fulfilment_type": "delivery",
            "shipping_method": "pakket",
            "status": "processing",
            "order_date": timezone.now(),
            "delivery_date": timezone.localdate(),
            "total": 0,
        }
        data.update(velden)
        return Order.objects.create(**data)

    def test_per_post_orders_kiest_stap_en_telt(self) -> None:
        open_ = self._order()
        self._order(status="ready_shipping")
        self._order(shipping_method="")
        self._order(is_split_parent=True)
        qs, tellers = per_post_orders(Order.objects.for_tenant(self.tenant), "te_doen")
        self.assertEqual(list(qs), [open_])
        self.assertEqual(tellers, {"te_doen": 1, "onderweg": 1, "bezorgd": 0})

    def test_post_te_doen_q_alleen_betaalde_post_die_nog_weg_moet(self) -> None:
        open_ = self._order()
        self._order(status="ready_shipping")
        self._order(status="pending")
        self._order(shipping_method="")
        self._order(is_split_parent=True)
        qs = Order.objects.for_tenant(self.tenant).filter(post_te_doen_q())
        self.assertEqual(list(qs), [open_])

    def test_verstuurt_per_post_pas_na_een_post_bestelling(self) -> None:
        self._order(shipping_method="")
        self.assertFalse(verstuurt_per_post(self.tenant))
        self._order(status="completed")
        self.assertTrue(verstuurt_per_post(self.tenant))

    def test_heen_zending_prefetch_zet_lijst_op_de_order(self) -> None:
        order = self._order()
        geladen = Order.objects.prefetch_related(heen_zending_prefetch(self.tenant)).get(
            pk=order.pk
        )
        self.assertEqual(geladen.heen_zendingen, [])  # type: ignore[attr-defined]

    def test_bakkerij_stand_koppeling_en_mail(self) -> None:
        from integrations.models import VervoerderKoppeling
        from notifications.models import Verzendmails

        self.assertEqual(
            bakkerij_stand(self.tenant), BakkerijStand(gekoppeld=False, ingepakt_mail=True)
        )
        VervoerderKoppeling.objects.create(tenant=self.tenant, provider="nep")
        Verzendmails.objects.create(tenant=self.tenant, ingepakt_aan=False)
        self.assertEqual(
            bakkerij_stand(self.tenant), BakkerijStand(gekoppeld=True, ingepakt_mail=False)
        )

    def test_verzend_payloads_alleen_voor_post_en_zonder_queries_zonder_post(self) -> None:
        gewoon = self._order(shipping_method="")
        with self.assertNumQueries(0):
            self.assertEqual(verzend_payloads([gewoon], self.tenant), {})
        post = Order.objects.prefetch_related(heen_zending_prefetch(self.tenant)).get(
            pk=self._order().pk
        )
        payloads = verzend_payloads([post, gewoon], self.tenant)
        self.assertEqual(list(payloads), [post.pk])
