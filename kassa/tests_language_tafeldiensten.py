"""Foutteksten van de tafeldiensten in vier talen (BO02T085 e.v.).

De tekst van een ``TableError`` komt via ``str(exc)`` op het zaalscherm van de
kassamedewerker. Elke test roept de dienst aan in nl, en, de en fr.
"""

from __future__ import annotations

from collections.abc import Callable
from decimal import Decimal
from typing import Any
from uuid import uuid4

from django.utils import timezone
from django.utils.translation import override

from core.test_base import MadeFlowTestCase
from kassa.services.floorplan import FloorPlanError, save_elements, save_floor_size
from kassa.services.tafel_annuleren import cancel_table
from kassa.services.tafel_betalen import (
    PIN,
    cancel_qr_for_table,
    lopende_betaling_naam,
    start_qr_for_table,
    weiger_bij_andere_betaling,
)
from kassa.services.tafel_samenvoegen import merge_tables
from kassa.services.tafelplan import (
    TableError,
    add_lines_to_table,
    add_tip_to_table,
    edit_table_lines,
    move_table,
    open_table,
    release_table,
    save_floor_plan,
    settle_table,
    split_pay_table,
    table_receipt,
)
from kassa.services.upsell import MAX_UPSELL_LINES, UpsellError, _check_upsellable, add_upsell_lines
from kassa.tests_services_tafelplan import _TafelFixtureMixin
from orders.models import Order
from payments.models import Payment
from payments.services_terminal import POS_METHOD

TALEN = ("nl", "en", "de", "fr")
Teksten = dict[str, str]


class _TafelDienstTests(_TafelFixtureMixin, MadeFlowTestCase):
    """Een zaal met een vrije tafel `Terras 3` en een tweede tafel `Terras 4`."""

    def setUp(self) -> None:
        super().setUp()
        self.tafel, self.tafel2 = save_floor_plan(
            tenant=self.tenant, actor=self.user, tafels=self._plan("Terras 3", "Terras 4")
        )

    def open_tafel(self) -> Order:
        return open_table(
            tenant=self.tenant, actor=self.user, table_id=self.tafel.pk, lines=self._lines(qty=2)
        )

    def betaal_alles(self, order: Order) -> None:
        Payment.objects.create(
            order=order,
            amount=order.total,
            status="paid",
            method="cod",
            paid_at=timezone.now(),
            mollie_payment_id=f"tr_taal_{order.pk}",
        )

    def controleer(self, aanroep: Callable[[], Any], verwacht: Teksten) -> None:
        """De dienst gooit in elke taal een TableError met de verwachte tekst."""
        for taal in TALEN:
            with override(taal), self.subTest(taal=taal):
                with self.assertRaises(TableError) as ctx:
                    aanroep()
                self.assertEqual(str(ctx.exception), verwacht[taal])


class TafelBetalenFoutenTests(_TafelDienstTests):
    def start_qr(self) -> Any:
        return start_qr_for_table(
            tenant=self.tenant,
            actor=self.user,
            table_id=self.tafel.pk,
            redirect_url="https://kassa.test/betaald/",
            webhook_url="https://kassa.test/api/payments/webhook/",
        )

    def test_vrije_tafel_niets_af_te_rekenen_of_te_breken(self) -> None:
        self.controleer(
            self.start_qr,
            {
                "nl": "Terras 3 is vrij; er valt niets af te rekenen.",
                "en": "Terras 3 is free; there is nothing to settle.",
                "de": "Terras 3 ist frei; es gibt nichts abzurechnen.",
                "fr": "Terras 3 est libre ; il n’y a rien à encaisser.",
            },
        )
        self.controleer(
            lambda: cancel_qr_for_table(
                tenant=self.tenant, actor=self.user, table_id=self.tafel.pk
            ),
            {
                "nl": "Terras 3 is vrij; er valt niets af te breken.",
                "en": "Terras 3 is free; there is nothing to cancel.",
                "de": "Terras 3 ist frei; es gibt nichts abzubrechen.",
                "fr": "Terras 3 est libre ; il n’y a rien à interrompre.",
            },
        )

    def test_bestelling_niet_meer_open(self) -> None:
        order = self.open_tafel()
        Order.objects.filter(pk=order.pk).update(status="completed")
        self.controleer(
            self.start_qr,
            {
                "nl": "De bestelling van Terras 3 staat niet meer open.",
                "en": "The order of Terras 3 is no longer open.",
                "de": "Die Bestellung von Terras 3 ist nicht mehr offen.",
                "fr": "La commande de Terras 3 n’est plus ouverte.",
            },
        )

    def test_rekening_al_voldaan_en_al_betaald_bij_afbreken(self) -> None:
        self.betaal_alles(self.open_tafel())
        self.controleer(
            self.start_qr,
            {
                "nl": "De rekening van Terras 3 is al voldaan.",
                "en": "The bill of Terras 3 has already been settled.",
                "de": "Die Rechnung von Terras 3 ist bereits beglichen.",
                "fr": "L’addition de Terras 3 est déjà réglée.",
            },
        )
        self.controleer(
            lambda: cancel_qr_for_table(
                tenant=self.tenant, actor=self.user, table_id=self.tafel.pk
            ),
            {
                "nl": "Er is al betaald aan Terras 3; reken de tafel af in plaats van af te breken.",
                "en": "Payment has already been made on Terras 3; settle the table instead of cancelling.",
                "de": "Auf Terras 3 wurde bereits bezahlt; rechne den Tisch ab, statt abzubrechen.",
                "fr": "Un paiement a déjà été effectué pour Terras 3 ; encaissez la table au lieu d’interrompre.",
            },
        )

    def test_andere_betaling_loopt_al(self) -> None:
        order = self.open_tafel()
        Payment.objects.create(
            order=order,
            amount=order.total,
            status="pending",
            method="mollie",
            mollie_payment_id="tr_taal_qr",
        )
        namen = {
            "nl": "online betaling",
            "en": "online payment",
            "de": "Online-Zahlung",
            "fr": "paiement en ligne",
        }
        for taal in TALEN:
            with override(taal), self.subTest(taal=taal):
                self.assertEqual(lopende_betaling_naam(order), namen[taal])
        zinnen = {
            "nl": "Er loopt al een online betaling op Terras 3; breek die eerst af.",
            "en": "The online payment is already in progress on Terras 3; cancel it first.",
            "de": "Auf Terras 3 läuft bereits eine Online-Zahlung; brich sie zuerst ab.",
            "fr": "Un paiement en ligne est déjà en cours sur Terras 3 ; interrompez-le d’abord.",
        }
        self.controleer(
            lambda: weiger_bij_andere_betaling(table=self.tafel, order=order, weg=PIN), zinnen
        )

    def test_namen_van_pin_en_bitcoin(self) -> None:
        order = self.open_tafel()
        pin = Payment.objects.create(
            order=order,
            amount=order.total,
            status="pending",
            method=POS_METHOD,
            mollie_payment_id="tr_pos_taal",
        )
        verwacht = {
            "nl": "pinbetaling",
            "en": "card payment",
            "de": "Kartenzahlung",
            "fr": "paiement par carte",
        }
        for taal in TALEN:
            with override(taal), self.subTest(taal=taal, weg="pin"):
                self.assertEqual(lopende_betaling_naam(order), verwacht[taal])
        pin.delete()
        Payment.objects.create(
            order=order,
            amount=order.total,
            status="pending",
            method="bitcoin",
            btcpay_invoice_id="BTC-TAAL-1",
        )
        verwacht = {
            "nl": "bitcoin-betaling",
            "en": "bitcoin payment",
            "de": "Bitcoin-Zahlung",
            "fr": "paiement bitcoin",
        }
        for taal in TALEN:
            with override(taal), self.subTest(taal=taal, weg="bitcoin"):
                self.assertEqual(lopende_betaling_naam(order), verwacht[taal])


class TafelplanFoutenTests(_TafelDienstTests):
    """Tafel openen, bijbestellen, corrigeren en verhuizen."""

    def open_aanroep(self, tafel_id: int, regels: list[dict[str, Any]]) -> Callable[[], Any]:
        return lambda: open_table(
            tenant=self.tenant, actor=self.user, table_id=tafel_id, lines=regels
        )

    def test_openen_zonder_regels_onbekend_en_bezet(self) -> None:
        self.controleer(
            self.open_aanroep(self.tafel.pk, []),
            {
                "nl": "Geen regels om aan de tafel te zetten.",
                "en": "There are no items to put on the table.",
                "de": "Es gibt keine Positionen für den Tisch.",
                "fr": "Aucun article à mettre sur la table.",
            },
        )
        self.controleer(
            self.open_aanroep(999999, self._lines()),
            {
                "nl": "Onbekende tafel.",
                "en": "Unknown table.",
                "de": "Unbekannter Tisch.",
                "fr": "Table inconnue.",
            },
        )
        self.open_tafel()
        self.controleer(
            self.open_aanroep(self.tafel.pk, self._lines()),
            {
                "nl": "Terras 3 is al bezet.",
                "en": "Terras 3 is already occupied.",
                "de": "Terras 3 ist bereits belegt.",
                "fr": "Terras 3 est déjà occupée.",
            },
        )

    def test_bijbestellen_op_vrije_tafel(self) -> None:
        self.controleer(
            lambda: add_lines_to_table(
                tenant=self.tenant,
                actor=self.user,
                table_id=self.tafel.pk,
                lines=self._lines(),
                idempotency_key=uuid4(),
            ),
            {
                "nl": "Terras 3 is vrij; open de tafel eerst.",
                "en": "Terras 3 is free; open the table first.",
                "de": "Terras 3 ist frei; öffne den Tisch zuerst.",
                "fr": "Terras 3 est libre ; ouvrez d’abord la table.",
            },
        )

    def test_bijbestellen_terwijl_er_een_betaling_loopt(self) -> None:
        order = self.open_tafel()
        Payment.objects.create(
            order=order,
            amount=order.total,
            status="pending",
            method="mollie",
            mollie_payment_id="tr_taal_loopt",
        )
        self.controleer(
            lambda: add_lines_to_table(
                tenant=self.tenant,
                actor=self.user,
                table_id=self.tafel.pk,
                lines=self._lines(),
                idempotency_key=uuid4(),
            ),
            {
                "nl": "Er loopt een online betaling op Terras 3; wacht die af of breek hem af.",
                "en": "The online payment is in progress on Terras 3; wait for it to finish or cancel it.",
                "de": "Auf Terras 3 läuft eine Online-Zahlung; warte sie ab oder brich sie ab.",
                "fr": "Un paiement en ligne est en cours sur Terras 3 ; attendez qu’il se termine ou interrompez-le.",
            },
        )

    def corrigeer(self, regels: list[dict[str, Any]]) -> Callable[[], Any]:
        return lambda: edit_table_lines(
            tenant=self.tenant, actor=self.user, table_id=self.tafel.pk, lines=regels
        )

    def test_corrigeren_vrij_zonder_regels_en_vreemde_regel(self) -> None:
        self.controleer(
            self.corrigeer([]),
            {
                "nl": "Terras 3 is vrij; daar valt niets te wijzigen.",
                "en": "Terras 3 is free; there is nothing to change.",
                "de": "Terras 3 ist frei; es gibt nichts zu ändern.",
                "fr": "Terras 3 est libre ; il n’y a rien à modifier.",
            },
        )
        self.open_tafel()
        self.controleer(
            self.corrigeer([]),
            {
                "nl": "Een tafel zonder regels bestaat niet; reken hem af of geef hem vrij.",
                "en": "A table without items does not exist; settle it or release it.",
                "de": "Einen Tisch ohne Positionen gibt es nicht; rechne ihn ab oder gib ihn frei.",
                "fr": "Une table sans article n’existe pas ; encaissez-la ou libérez-la.",
            },
        )
        self.controleer(
            self.corrigeer([{"line_id": 999999, "quantity": 1}]),
            {
                "nl": "Die regel hoort niet bij deze tafel.",
                "en": "That item does not belong to this table.",
                "de": "Diese Position gehört nicht zu diesem Tisch.",
                "fr": "Cet article n’appartient pas à cette table.",
            },
        )

    def test_corrigeren_onder_het_al_betaalde_bedrag(self) -> None:
        order = self.open_tafel()
        regel = order.lines.first()
        assert regel is not None
        split_pay_table(
            tenant=self.tenant,
            actor=self.user,
            table_id=self.tafel.pk,
            method="contant",
            amount=Decimal("5.00"),
        )
        self.controleer(
            self.corrigeer([{"line_id": regel.pk, "quantity": 1}]),
            {
                "nl": "Er is al EUR 5.00 betaald aan Terras 3; de rekening kan niet lager worden dan dat bedrag.",
                "en": "EUR 5.00 has already been paid on Terras 3; the bill cannot go below that amount.",
                "de": "Auf Terras 3 wurden bereits EUR 5.00 bezahlt; die Rechnung kann nicht unter diesen Betrag sinken.",
                "fr": "Un montant de EUR 5.00 a déjà été payé pour Terras 3 ; l’addition ne peut pas descendre sous ce montant.",
            },
        )

    def test_verhuizen(self) -> None:
        def verhuis(van: int, naar: int) -> Callable[[], Any]:
            return lambda: move_table(tenant=self.tenant, actor=self.user, van_id=van, naar_id=naar)

        self.controleer(
            verhuis(self.tafel.pk, self.tafel.pk),
            {
                "nl": "Dat is dezelfde tafel.",
                "en": "That is the same table.",
                "de": "Das ist derselbe Tisch.",
                "fr": "C’est la même table.",
            },
        )
        self.controleer(
            verhuis(self.tafel.pk, self.tafel2.pk),
            {
                "nl": "Terras 3 is vrij; er is niets te verhuizen.",
                "en": "Terras 3 is free; there is nothing to move.",
                "de": "Terras 3 ist frei; es gibt nichts umzusetzen.",
                "fr": "Terras 3 est libre ; il n’y a rien à déplacer.",
            },
        )
        self.open_tafel()
        open_table(
            tenant=self.tenant, actor=self.user, table_id=self.tafel2.pk, lines=self._lines()
        )
        self.controleer(
            verhuis(self.tafel.pk, self.tafel2.pk),
            {
                "nl": "Terras 4 is bezet; kies samenvoegen op de kaart, of een vrije tafel.",
                "en": "Terras 4 is occupied; choose merge on the map, or a free table.",
                "de": "Terras 4 ist belegt; wähle auf dem Plan Zusammenlegen oder einen freien Tisch.",
                "fr": "Terras 4 est occupée ; choisissez Regrouper sur le plan, ou une table libre.",
            },
        )


class TafelplanFoutenDeel2Tests(_TafelDienstTests):
    """Fooi, afrekenen, bon en vrijgeven."""

    def fooi(self, bedrag: str = "2.00") -> Callable[[], Any]:
        return lambda: add_tip_to_table(
            tenant=self.tenant,
            actor=self.user,
            table_id=self.tafel.pk,
            amount=Decimal(bedrag),
            idempotency_key=uuid4(),
        )

    def test_fooi_zonder_knop_met_btw_nul_en_op_vrije_tafel(self) -> None:
        from orders.models import FreeLinePreset

        self.open_tafel()
        self.controleer(
            self.fooi(),
            {
                "nl": "Er is nog geen fooi-knop ingesteld (vrije-verkoop preset 'Fooi' met 0 procent btw).",
                "en": "No tip button has been set up yet (open-sale preset 'Fooi' with 0 percent VAT).",
                "de": "Es ist noch keine Trinkgeld-Taste eingerichtet (Preset für freien Verkauf 'Fooi' mit 0 Prozent MwSt.).",
                "fr": "Aucun bouton pourboire n’est encore configuré (préréglage de vente libre 'Fooi' avec 0 pour cent de TVA).",
            },
        )
        preset = FreeLinePreset.objects.create(
            tenant=self.tenant, name="Fooi", vat_category=self.vat_laag, ledger_category="fooi"
        )
        tarief = self.vat_laag.rate
        self.controleer(
            self.fooi(),
            {
                "nl": f"De fooi-knop staat op {tarief} procent btw; fooi hoort op nul.",
                "en": f"The tip button is set to {tarief} percent VAT; a tip belongs at zero.",
                "de": f"Die Trinkgeld-Taste steht auf {tarief} Prozent MwSt.; Trinkgeld gehört auf null.",
                "fr": f"Le bouton pourboire est réglé sur {tarief} pour cent de TVA ; un pourboire doit être à zéro.",
            },
        )
        from products.models import VatCategory

        nul, _ = VatCategory.objects.get_or_create(
            tenant=self.tenant, slug="geen", defaults={"name": "Geen btw", "rate": Decimal("0.00")}
        )
        preset.vat_category = nul
        preset.save()
        self.controleer(
            self.fooi("0"),
            {
                "nl": "Een fooi moet groter dan nul zijn.",
                "en": "A tip must be greater than zero.",
                "de": "Trinkgeld muss größer als null sein.",
                "fr": "Un pourboire doit être supérieur à zéro.",
            },
        )
        self.tafel_vrij_maken()
        self.controleer(
            self.fooi(),
            {
                "nl": "Terras 3 is vrij; daar hoort geen fooi bij.",
                "en": "Terras 3 is free; there is no tip to add.",
                "de": "Terras 3 ist frei; dafür gibt es kein Trinkgeld.",
                "fr": "Terras 3 est libre ; il n’y a pas de pourboire à ajouter.",
            },
        )

    def tafel_vrij_maken(self) -> None:
        self.tafel.refresh_from_db()
        self.tafel.current_order = None
        self.tafel.save(update_fields=["current_order"])

    def test_onbekende_betaalmethode(self) -> None:
        self.open_tafel()
        self.controleer(
            lambda: settle_table(
                tenant=self.tenant, actor=self.user, table_id=self.tafel.pk, method="ruilen"
            ),
            {
                "nl": "Onbekende betaalmethode.",
                "en": "Unknown payment method.",
                "de": "Unbekannte Zahlungsart.",
                "fr": "Mode de paiement inconnu.",
            },
        )
        self.controleer(
            lambda: split_pay_table(
                tenant=self.tenant,
                actor=self.user,
                table_id=self.tafel.pk,
                method="ruilen",
                amount=Decimal("1.00"),
            ),
            {
                "nl": "Onbekende betaalmethode.",
                "en": "Unknown payment method.",
                "de": "Unbekannte Zahlungsart.",
                "fr": "Mode de paiement inconnu.",
            },
        )

    def test_bon_van_vrije_tafel(self) -> None:
        self.controleer(
            lambda: table_receipt(tenant=self.tenant, actor=self.user, table_id=self.tafel.pk),
            {
                "nl": "Terras 3 is vrij; er is geen bon.",
                "en": "Terras 3 is free; there is no receipt.",
                "de": "Terras 3 ist frei; es gibt keinen Bon.",
                "fr": "Terras 3 est libre ; il n’y a pas de ticket.",
            },
        )

    def test_afrekenen_van_bestelling_met_andere_status(self) -> None:
        order = self.open_tafel()
        woorden = {
            "completed": ("afgerond", "completed", "abgeschlossen", "terminée"),
            "cancelled": ("geannuleerd", "cancelled", "storniert", "annulée"),
            "refunded": ("terugbetaald", "refunded", "erstattet", "remboursée"),
        }
        for status, rij in woorden.items():
            Order.objects.filter(pk=order.pk).update(status=status)
            self.controleer(
                lambda: settle_table(
                    tenant=self.tenant, actor=self.user, table_id=self.tafel.pk, method="contant"
                ),
                {
                    "nl": f"De bestelling van Terras 3 is al {rij[0]}; geef de tafel vrij.",
                    "en": f"The order of Terras 3 is already {rij[1]}; release the table.",
                    "de": f"Die Bestellung von Terras 3 ist bereits {rij[2]}; gib den Tisch frei.",
                    "fr": f"La commande de Terras 3 est déjà {rij[3]} ; libérez la table.",
                },
            )

    def test_vrijgeven(self) -> None:
        def geef_vrij() -> Any:
            return release_table(tenant=self.tenant, actor=self.user, table_id=self.tafel.pk)

        self.controleer(
            geef_vrij,
            {
                "nl": "Terras 3 is al vrij.",
                "en": "Terras 3 is already free.",
                "de": "Terras 3 ist bereits frei.",
                "fr": "Terras 3 est déjà libre.",
            },
        )
        self.open_tafel()
        self.controleer(
            geef_vrij,
            {
                "nl": "Terras 3 heeft een lopende bestelling; reken die eerst af.",
                "en": "Terras 3 has a running order; settle it first.",
                "de": "Terras 3 hat eine laufende Bestellung; rechne sie zuerst ab.",
                "fr": "Terras 3 a une commande en cours ; encaissez-la d’abord.",
            },
        )


class TafelSamenvoegenFoutenTests(_TafelDienstTests):
    def voeg_samen(self, van: int, naar: int) -> Callable[[], Any]:
        return lambda: merge_tables(tenant=self.tenant, actor=self.user, van_id=van, naar_id=naar)

    def open_tweede(self) -> Order:
        return open_table(
            tenant=self.tenant, actor=self.user, table_id=self.tafel2.pk, lines=self._lines()
        )

    def test_zelfde_tafel_en_vrije_tafels(self) -> None:
        self.controleer(
            self.voeg_samen(self.tafel.pk, self.tafel.pk),
            {
                "nl": "Dat is dezelfde tafel.",
                "en": "That is the same table.",
                "de": "Das ist derselbe Tisch.",
                "fr": "C’est la même table.",
            },
        )
        self.controleer(
            self.voeg_samen(self.tafel.pk, self.tafel2.pk),
            {
                "nl": "Terras 3 is vrij; er is niets samen te voegen.",
                "en": "Terras 3 is free; there is nothing to merge.",
                "de": "Terras 3 ist frei; es gibt nichts zusammenzulegen.",
                "fr": "Terras 3 est libre ; il n’y a rien à regrouper.",
            },
        )
        self.open_tafel()
        self.controleer(
            self.voeg_samen(self.tafel.pk, self.tafel2.pk),
            {
                "nl": "Terras 4 is vrij; verhuis de tafel in plaats van samen te voegen.",
                "en": "Terras 4 is free; move the table instead of merging.",
                "de": "Terras 4 ist frei; setze den Tisch um, statt zusammenzulegen.",
                "fr": "Terras 4 est libre ; déplacez la table au lieu de regrouper.",
            },
        )

    def test_bestelling_niet_meer_open(self) -> None:
        order = self.open_tafel()
        self.open_tweede()
        Order.objects.filter(pk=order.pk).update(status="completed")
        self.controleer(
            self.voeg_samen(self.tafel.pk, self.tafel2.pk),
            {
                "nl": "De bestelling van Terras 3 staat niet meer open.",
                "en": "The order of Terras 3 is no longer open.",
                "de": "Die Bestellung von Terras 3 ist nicht mehr offen.",
                "fr": "La commande de Terras 3 n’est plus ouverte.",
            },
        )

    def test_al_betaald_en_betaling_loopt(self) -> None:
        order = self.open_tafel()
        order2 = self.open_tweede()
        Payment.objects.create(
            order=order2,
            amount=order2.total,
            status="pending",
            method="mollie",
            mollie_payment_id="tr_taal_merge",
        )
        self.controleer(
            self.voeg_samen(self.tafel.pk, self.tafel2.pk),
            {
                "nl": "Er loopt een online betaling op Terras 4; breek die eerst af of reken hem af.",
                "en": "The online payment is in progress on Terras 4; cancel it first or settle the bill.",
                "de": "Auf Terras 4 läuft eine Online-Zahlung; brich sie zuerst ab oder rechne ab.",
                "fr": "Un paiement en ligne est en cours sur Terras 4 ; interrompez-le d’abord ou encaissez la table.",
            },
        )
        Payment.objects.filter(order=order2).delete()
        split_pay_table(
            tenant=self.tenant,
            actor=self.user,
            table_id=self.tafel.pk,
            method="contant",
            amount=Decimal("1.00"),
        )
        self.assertGreater(order.amount_paid, 0)
        self.controleer(
            self.voeg_samen(self.tafel.pk, self.tafel2.pk),
            {
                "nl": "Er is al betaald aan Terras 3; die rekening kan niet samengevoegd worden.",
                "en": "Payment has already been made on Terras 3; that bill cannot be merged.",
                "de": "Auf Terras 3 wurde bereits bezahlt; diese Rechnung kann nicht zusammengelegt werden.",
                "fr": "Un paiement a déjà été effectué pour Terras 3 ; cette addition ne peut pas être regroupée.",
            },
        )


class TafelAnnulerenFoutenTests(_TafelDienstTests):
    def annuleer(
        self, *, order_id: int, bedrag: Decimal, reden: str = "Gast vertrokken"
    ) -> Callable[[], Any]:
        return lambda: cancel_table(
            tenant=self.tenant,
            actor=self.user,
            table_id=self.tafel.pk,
            order_id=order_id,
            bedrag=bedrag,
            reden=reden,
        )

    def test_zonder_reden_en_vrije_tafel(self) -> None:
        self.controleer(
            self.annuleer(order_id=1, bedrag=Decimal("0"), reden="  "),
            {
                "nl": "Vul een reden in.",
                "en": "Enter a reason.",
                "de": "Gib einen Grund an.",
                "fr": "Indiquez un motif.",
            },
        )
        self.controleer(
            self.annuleer(order_id=1, bedrag=Decimal("0")),
            {
                "nl": "Terras 3 is al vrij.",
                "en": "Terras 3 is already free.",
                "de": "Terras 3 ist bereits frei.",
                "fr": "Terras 3 est déjà libre.",
            },
        )

    def test_veranderd_niet_open_en_al_betaald(self) -> None:
        order = self.open_tafel()
        self.controleer(
            self.annuleer(order_id=order.pk, bedrag=Decimal("1.00")),
            {
                "nl": "Terras 3 is intussen veranderd; open de tafel opnieuw.",
                "en": "Terras 3 has changed in the meantime; open the table again.",
                "de": "Terras 3 hat sich inzwischen geändert; öffne den Tisch erneut.",
                "fr": "Terras 3 a changé entre-temps ; rouvrez la table.",
            },
        )
        split_pay_table(
            tenant=self.tenant,
            actor=self.user,
            table_id=self.tafel.pk,
            method="contant",
            amount=Decimal("1.00"),
        )
        order.refresh_from_db()
        self.controleer(
            self.annuleer(order_id=order.pk, bedrag=order.outstanding_balance),
            {
                "nl": "Er is al betaald aan Terras 3; annuleren kan niet, reken de tafel af.",
                "en": "Payment has already been made on Terras 3; it cannot be cancelled, settle the table.",
                "de": "Auf Terras 3 wurde bereits bezahlt; Stornieren ist nicht möglich, rechne den Tisch ab.",
                "fr": "Un paiement a déjà été effectué pour Terras 3 ; l’annulation est impossible, encaissez la table.",
            },
        )
        Order.objects.filter(pk=order.pk).update(status="completed")
        self.controleer(
            self.annuleer(order_id=order.pk, bedrag=order.outstanding_balance),
            {
                "nl": "De bestelling van Terras 3 staat niet meer open; geef de tafel vrij.",
                "en": "The order of Terras 3 is no longer open; release the table.",
                "de": "Die Bestellung von Terras 3 ist nicht mehr offen; gib den Tisch frei.",
                "fr": "La commande de Terras 3 n’est plus ouverte ; libérez la table.",
            },
        )

    def test_mislukte_bestelling_mag_niet_geannuleerd_worden(self) -> None:
        order = self.open_tafel()
        Order.objects.filter(pk=order.pk).update(status="failed")
        order.refresh_from_db()
        self.controleer(
            self.annuleer(order_id=order.pk, bedrag=order.outstanding_balance),
            {
                "nl": "De bestelling van Terras 3 kan niet geannuleerd worden (status: betaling mislukt). Kijk in de backoffice.",
                "en": "The order of Terras 3 cannot be cancelled (status: payment failed). Check the back office.",
                "de": "Die Bestellung von Terras 3 kann nicht storniert werden (Status: Zahlung fehlgeschlagen). Sieh im Backoffice nach.",
                "fr": "La commande de Terras 3 ne peut pas être annulée (statut : paiement échoué). Consultez le back-office.",
            },
        )


class FloorPlanFoutenTests(_TafelDienstTests):
    """De zaalmaat, vorm en elementen die de eigenaar bewaart."""

    def controleer_vloer(self, aanroep: Callable[[], Any], verwacht: Teksten) -> None:
        for taal in TALEN:
            with override(taal), self.subTest(taal=taal):
                with self.assertRaises(FloorPlanError) as ctx:
                    aanroep()
                self.assertEqual(str(ctx.exception), verwacht[taal])

    def maat(self, vorm: str = "rechthoek", breedte: int = 1500) -> Callable[[], Any]:
        return lambda: save_floor_size(
            tenant=self.tenant, actor=self.user, breedte=breedte, diepte=1500, vorm=vorm
        )

    def element(self, **extra: Any) -> Callable[[], Any]:
        rij: dict[str, Any] = {"kind": "muur", "x1": 100, "y1": 100, "x2": 500, "y2": 100}
        rij.update(extra)
        return lambda: save_elements(tenant=self.tenant, actor=self.user, elementen=[rij])

    def test_zaalmaat_en_zaalvorm(self) -> None:
        self.controleer_vloer(
            self.maat(breedte=10),
            {
                "nl": "Die zaalmaat kan niet.",
                "en": "That room size is not possible.",
                "de": "Diese Gastraumgröße ist nicht möglich.",
                "fr": "Cette taille de salle n’est pas possible.",
            },
        )
        self.controleer_vloer(
            self.maat(vorm="driehoek"),
            {
                "nl": "Onbekende zaalvorm.",
                "en": "Unknown room shape.",
                "de": "Unbekannte Gastraumform.",
                "fr": "Forme de salle inconnue.",
            },
        )

    def test_elementen(self) -> None:
        self.controleer_vloer(
            self.element(x2=100),
            {
                "nl": "Een muur zonder lengte kan niet.",
                "en": "A wall without length is not possible.",
                "de": "Eine Wand ohne Länge ist nicht möglich.",
                "fr": "Un mur sans longueur n’est pas possible.",
            },
        )
        self.controleer_vloer(
            self.element(color="paars"),
            {
                "nl": "Onbekende kleur.",
                "en": "Unknown color.",
                "de": "Unbekannte Farbe.",
                "fr": "Couleur inconnue.",
            },
        )
        self.controleer_vloer(
            self.element(x1="ergens"),
            {
                "nl": "Ongeldige plek op de vloer.",
                "en": "Invalid position on the floor.",
                "de": "Ungültige Position auf dem Boden.",
                "fr": "Position non valide sur le sol.",
            },
        )


class UpsellFoutenTests(_TafelDienstTests):
    def controleer_upsell(self, aanroep: Callable[[], Any], verwacht: Teksten) -> None:
        for taal in TALEN:
            with override(taal), self.subTest(taal=taal):
                with self.assertRaises(UpsellError) as ctx:
                    aanroep()
                self.assertEqual(str(ctx.exception), verwacht[taal])

    def test_bestelling_die_geen_extra_artikelen_kan_krijgen(self) -> None:
        self.controleer_upsell(
            lambda: _check_upsellable(Order(fulfilment_type="delivery"), ("pickup",)),
            {
                "nl": "Deze bestelling kan geen extra artikelen krijgen.",
                "en": "This order cannot receive extra items.",
                "de": "Diese Bestellung kann keine zusätzlichen Artikel erhalten.",
                "fr": "Cette commande ne peut pas recevoir d’articles supplémentaires.",
            },
        )
        self.controleer_upsell(
            lambda: _check_upsellable(
                Order(fulfilment_type="pickup", status="completed"), ("pickup",)
            ),
            {
                "nl": "Order met status 'completed' kan geen extra artikelen krijgen.",
                "en": "An order with status 'completed' cannot receive extra items.",
                "de": "Eine Bestellung mit dem Status 'completed' kann keine zusätzlichen Artikel erhalten.",
                "fr": "Une commande au statut 'completed' ne peut pas recevoir d’articles supplémentaires.",
            },
        )
        self.controleer_upsell(
            lambda: _check_upsellable(
                Order(fulfilment_type="pickup", status="processing", invoice_id=1), ("pickup",)
            ),
            {
                "nl": "Order is al gefactureerd; extra artikelen via een losse verkoop.",
                "en": "The order has already been invoiced; add extra items through an open sale.",
                "de": "Die Bestellung ist bereits in Rechnung gestellt; zusätzliche Artikel über einen freien Verkauf.",
                "fr": "La commande est déjà facturée ; ajoutez des articles supplémentaires par une vente libre.",
            },
        )
        self.controleer_upsell(
            lambda: _check_upsellable(
                Order(fulfilment_type="pickup", status="processing", is_split_parent=True),
                ("pickup",),
            ),
            {
                "nl": "Gesplitste bestelling: voeg toe op de deelbestelling.",
                "en": "Split order: add to the part order.",
                "de": "Geteilte Bestellung: Füge die Artikel zur Teilbestellung hinzu.",
                "fr": "Commande scindée : ajoutez à la sous-commande.",
            },
        )

    def voeg_toe(self, aantal: int, order_id: int = 999999) -> Callable[[], Any]:
        regels = [{"product_id": self.product.pk, "quantity": 1}] * aantal
        return lambda: add_upsell_lines(
            tenant=self.tenant, order_id=order_id, lines=regels, idempotency_key=uuid4()
        )

    def test_regels_en_onbekende_bestelling(self) -> None:
        self.controleer_upsell(
            self.voeg_toe(0),
            {
                "nl": "Geen regels om toe te voegen.",
                "en": "There are no items to add.",
                "de": "Es gibt keine Positionen zum Hinzufügen.",
                "fr": "Aucun article à ajouter.",
            },
        )
        self.controleer_upsell(
            self.voeg_toe(MAX_UPSELL_LINES + 1),
            {
                "nl": f"Maximaal {MAX_UPSELL_LINES} regels per keer.",
                "en": f"At most {MAX_UPSELL_LINES} items at a time.",
                "de": f"Höchstens {MAX_UPSELL_LINES} Positionen auf einmal.",
                "fr": f"{MAX_UPSELL_LINES} articles maximum à la fois.",
            },
        )
        self.controleer_upsell(
            self.voeg_toe(1),
            {
                "nl": "Onbekende bestelling.",
                "en": "Unknown order.",
                "de": "Unbekannte Bestellung.",
                "fr": "Commande inconnue.",
            },
        )
