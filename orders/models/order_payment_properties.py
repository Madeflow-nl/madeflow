"""Betaal-/geld-status-properties voor het Order-model.

Uit ``order.py`` geëxtraheerd als coherente mixin zodat het Order-model onder de
architectuur-size-cap (ADR-0007) blijft. Pure verplaatsing: geen gedragswijziging.
``Order`` erft deze read-only properties; de onderliggende velden/relaties
(``payments``, ``total``, ``payment_method``, split-velden) leeft op ``Order``.

De ``TYPE_CHECKING``-stubs declareren die door Order aangeleverde attributen
alleen voor mypy; ze bestaan niet op runtime (Order levert ze).
"""

from __future__ import annotations

from decimal import Decimal
from typing import TYPE_CHECKING, Any

from django.utils.translation import gettext, pgettext

from core.constants import (
    GIFT_VOUCHER_METHOD,
    TERMINAL_PAYMENT_METHODS,
    UNSETTLED_PAYMENT_METHODS,
)

# Mollie's Point-of-Sale-methode; tevens ``Payment.method`` voor een pinterminal-
# betaling. Bewust een lokale constante (geen import uit ``payments``) zodat
# ``orders.models`` geen circulaire import krijgt; de waarde spiegelt
# ``payments.services_terminal.POS_METHOD`` (beide "pointofsale").
_POS_METHOD = "pointofsale"


class OrderPaymentPropertiesMixin:
    """Read-only betaal-, saldo- en terugbetaal-properties voor ``Order``."""

    if TYPE_CHECKING:
        # Aangeleverd door Order (velden/relaties); puur voor mypy, geen runtime.
        total: Decimal
        payment_method: str
        status: str
        payment_link_url: str
        import_reference: str | None
        created_via: str
        paid_via_split_parent: bool
        split_covered_amount: Decimal | None
        payments: Any

        def get_payment_method_display(self) -> str: ...

    @property
    def mollie_paid_amount(self) -> Decimal | None:
        """Som van de betaalde payments, None als er geen betaalde payment is."""
        paid = [p.amount for p in self.payments.all() if p.status == "paid"]
        return sum(paid, Decimal("0")) if paid else None

    @property
    def verschil_teruggegeven(self) -> Decimal:
        """Wat van een verlaging al terug is of onderweg (Mollie-verschil of kassa-contant).

        Telt alleen refunds die het verschil na verlagen terugbetalen
        (``metadata.soort == "verschil"`` of kassa ``metadata.method == "contant"``),
        niet mislukt of geannuleerd. Een annulerings- of creditrefund is een andere
        gebeurtenis en telt hier niet. N+1-veilig via geprefetchte ``payments__refunds``.
        """
        return sum(
            (
                r.amount
                for p in self.payments.all()
                if p.status == "paid"
                for r in p.refunds.all()
                if r.status not in ("failed", "canceled")
                and (
                    (r.metadata or {}).get("soort") == "verschil"
                    or (r.metadata or {}).get("method") == "contant"
                )
            ),
            Decimal("0"),
        )

    @property
    def mollie_paid_netto(self) -> Decimal | None:
        """Betaald min het al teruggegeven verschil; ``None`` zonder betaling."""
        paid = self.mollie_paid_amount
        return None if paid is None else paid - self.verschil_teruggegeven

    @property
    def payment_difference(self) -> Decimal | None:
        """Verschil tussen huidig ordertotaal en Mollie-betaling.

        Positief = klant moet bijbetalen, negatief = klant krijgt terug.
        None als er geen Mollie-betaling is of geen verschil.
        """
        paid = self.mollie_paid_amount
        if paid is None:
            return None
        diff = self.total - (paid - self.verschil_teruggegeven)
        if abs(diff) <= Decimal("0.01"):
            return None
        return diff

    @property
    def mollie_voldaan_zonder_payment(self) -> bool:
        """Mollie-order die als betaald geldt zonder betaalde ``Payment``-rij.

        Eén bron voor order-detail, pakbon, bestellijst en kassa (koude blik 11 dec 2026,
        MIDDEL 6). Alleen voorbij ``pending`` (``pending``, ``cancelled`` en ``failed``
        zijn nooit voldaan zonder betaling), en dan alleen bij:
        - een import (``import_reference`` gezet; in productie 642 orders): betaald bij
          het oude systeem;
        - een totaal van 0: niets te betalen, dus geen "Nog te betalen € 0,00".
        Een gratis order die ná activering is opgehoogd (totaal > 0, geen Payment, bv.
        KRS-2026-2712) is NIET voldaan: de bezorger moet het bedrag kunnen innen.
        Bewust geen "geen ``created_via``" als importkenmerk: dat veld is ook bij nieuwe
        orders vaak leeg, dan zou een onbetaalde order stil "Betaald" lezen.
        """
        if (self.payment_method or "").strip() != "mollie":
            return False
        if self.status in ("pending", "cancelled", "failed"):
            return False
        if any(p.status == "paid" for p in self.payments.all()):
            return False
        return (self.total or Decimal("0")) <= 0 or bool(self.import_reference)

    @property
    def betaald_via_betaalverzoek(self) -> bool:
        """Een betaalde bestellingsbetaling via de order-betaallink (Mollie)."""
        return any(
            p.status == "paid"
            and p.method == "mollie"
            and getattr(p, "purpose", "order") == "order"
            for p in self.payments.all()
        )

    @property
    def amount_paid(self) -> Decimal:
        """Som van ALLE betaalde payments (mollie + contant/pin).

        N+1-veilig via ``self.payments.all()`` (benut ``prefetch_related``).
        Grondslag voor het openstaand saldo bij meerdere betalingen, bv. online
        vooruitbetaald plus een restbedrag na een afhaal-upsell.
        """
        return sum(
            (p.amount for p in self.payments.all() if p.status == "paid"),
            Decimal("0"),
        )

    @property
    def outstanding_balance(self) -> Decimal:
        """Openstaand saldo = ordertotaal - betaald, nooit negatief.

        Gezaghebbende bron voor de kassa-restbedrag-flow: een Mollie-vooruit-
        betaalde afhaal-order die er via upsell extra artikelen bij krijgt, heeft
        hier het bij te betalen verschil staan. Saldo 0 = volledig betaald.

        Een ``paid_via_split_parent``-kind is voldaan via de moeder-order tot
        ``split_covered_amount`` (het kind-totaal toen het gesplitst werd). Saldo =
        ``total - covered - amount_paid``: bij een onbewerkt kind 0, na een
        ophoging boven het gedekte bedrag het restbedrag, en na inning van dat
        restbedrag (een eigen delta-Payment) weer 0. ``amount_paid`` blijft
        ongemoeid (som van Payments).
        """
        if self.paid_via_split_parent:
            covered = self.split_covered_amount or Decimal("0")
            return max(Decimal("0"), (self.total or Decimal("0")) - covered - self.amount_paid)
        if self.mollie_voldaan_zonder_payment:
            return Decimal("0")
        # Geld dat via de betaallink van een aanvullende factuur binnenkwam telt mee.
        link = Decimal("0")
        if getattr(self, "invoice_id", None) is not None:
            from orders.services.aanvullende_factuur import aanvulling_betaald

            link = aanvulling_betaald(self)  # type: ignore[arg-type]
        return max(Decimal("0"), (self.total or Decimal("0")) - self.amount_paid - link)

    @property
    def amount_refunded(self) -> Decimal:
        """Som van ALLE voltooide terugstortingen (Mollie-refund EN kassa-contant).

        N+1-veilig via de reverse-relaties (benut ``prefetch_related('payments',
        'payments__refunds')``). Een contante terugbetaling aan de balie (afhaal-
        order verlaagd) is een ``Refund``-record met ``mollie_refund_id=None`` en
        status ``refunded``; een Mollie-refund komt op ``refunded`` via de webhook.
        """
        return sum(
            (
                r.amount
                for p in self.payments.all()
                for r in p.refunds.all()
                if r.status == "refunded"
            ),
            Decimal("0"),
        )

    @property
    def amount_refund_reserved(self) -> Decimal:
        """Teruggestort plus wat nog onderweg is: alles behalve mislukt en geannuleerd.

        Een terugstorting via Mollie staat eerst uren of dagen op "in behandeling".
        Dat geld is voor de klant al onderweg en mag dus niet nog eens worden
        aangeboden. Zelfde regel als ``orders/services/verschil_terugstorten.py``.
        """
        return sum(
            (
                r.amount
                for p in self.payments.all()
                for r in p.refunds.all()
                if r.status not in ("failed", "canceled")
            ),
            Decimal("0"),
        )

    @property
    def refund_due(self) -> Decimal:
        """Aan de balie terug te geven bedrag = (betaald - teruggestort of onderweg) - totaal.

        Nooit negatief: spiegel van ``outstanding_balance``. Wordt > 0 wanneer een
        vooruitbetaalde afhaal-order aan de balie onder het betaalde bedrag wordt
        verlaagd; zakt naar 0 zodra de contant-terug als ``Refund`` is vastgelegd, of
        zodra het verschil via Mollie is teruggestort, ook als die terugstorting nog
        loopt. Server-leidend: de UI rekent dit nooit zelf.
        """
        net_paid = self.amount_paid - self.amount_refund_reserved
        return max(Decimal("0"), net_paid - (self.total or Decimal("0")))

    @property
    def needs_no_payment(self) -> bool:
        """EUR 0 zonder betaalwijze: er valt niets te betalen (cadeauorder, spec 24).

        De EUR 0-checkout laat ``payment_method`` bewust leeg en maakt geen
        Payment. Zo'n order is voldaan zonder betaalstap; nooit een betaalverzoek.
        """
        return not (self.payment_method or "").strip() and (self.total or Decimal("0")) <= 0

    @property
    def payment_method_label(self) -> str:
        """Leesbare betaalwijze; bij een EUR 0-order zonder betaalwijze een uitleg."""
        if self.needs_no_payment:
            return gettext("Geen betaling nodig")
        if self.payment_method == "mollie" and self.created_via == "kassa":
            # Aan de kassa de echte methode volgens Mollie (iDEAL, Creditcard, ...).
            from payments.methode_naam import online_betaalnaam

            return online_betaalnaam(self)  # type: ignore[arg-type]
        return str(self.get_payment_method_display())

    @property
    def klant_betaalwijze_label(self) -> str:
        """``payment_method_label`` voor de klant (Mijn bestellingen) in de paginataal (51T015).

        Alleen het klantpad: backoffice en bakkersmail houden ``payment_method_label``.
        NL woordelijk gelijk; een onbekende of merknaam ("Bitcoin") valt terug op dat label.
        """
        if self.needs_no_payment:
            return gettext("Geen betaling nodig")
        labels = {
            "mollie": gettext("Online betaling"),
            "cod": pgettext("betaalwijze", "Contant / pin"),
            "contant": pgettext("betaalwijze", "Contant"),
            "pin": pgettext("betaalwijze", "Pin"),
            "on_account": gettext("Op rekening"),
            "not_paid": gettext("Nog niet betaald"),
            GIFT_VOUCHER_METHOD: gettext("Cadeaubon"),
        }
        return labels.get(self.payment_method or "", self.payment_method_label)

    @property
    def is_paid(self) -> bool:
        """Of de order als betaald geldt. Gedeelde bron (geen drift met pakbon).

        N+1-veilig: gebruikt ``self.payments.all()`` zodat een
        ``prefetch_related("payments")`` benut wordt.

        - paid_via_split_parent: kind van een betaalde split, voldaan via de
          moeder-order (geen eigen Payment-record) -> geldt als betaald.
        - contant/pin: aan de toonbank betaald (``payment_method`` = instrument).
        - mollie/bitcoin: een Payment met status ``paid``. Bitcoin loopt via de
          BTCPay-webhook; expired/invalid laat de order onbetaald (retry-pad).
          Mollie ook zonder Payment als ``mollie_voldaan_zonder_payment`` (import of
          gratis order voorbij pending).
        - pointofsale: een via de pinterminal betaalde order (Payment-records-leidend);
          leest als betaald ook al blijft ``payment_method`` op ``cod`` staan (bv. een
          cod-afhaal die aan de balie gepind wordt).
        - cod/not_paid: niet betaald (cod = betaalt bij afhalen).
        - on_account: niet "aan de balie betaald" (loopt via factuur).
        """
        if self.paid_via_split_parent:
            return True
        if self.needs_no_payment:
            return True
        pm = (self.payment_method or "").strip()
        if pm in ("contant", "pin", GIFT_VOUCHER_METHOD):
            # Kassa-instrumenten en de cadeaubon: de methode staat er pas als alles voldaan is.
            return True
        if pm in ("mollie", "bitcoin"):
            if self.mollie_voldaan_zonder_payment:
                return True
            return any(p.status == "paid" for p in self.payments.all())
        if pm in UNSETTLED_PAYMENT_METHODS and self.betaald_via_betaalverzoek:
            # Achteraf betaald via de betaallink: de betaling is leidend, niet het veld.
            # Zelfde regel als het afronddag-pad van de omzet (revenue_selection, paid_later).
            return True
        # Payment-records-leidend vangnet: een via de pinterminal (pointofsale)
        # betaalde order leest als betaald, ongeacht ``payment_method``. Alleen
        # pointofsale telt hier nieuw mee; andere methodes houden hun semantiek en
        # ``payment_method`` blijft ongemoeid (ontwerpkeuze 1).
        if any(p.status == "paid" and p.method == _POS_METHOD for p in self.payments.all()):
            return True
        return False

    def _paid_text_with_difference(self) -> str:
        """ "Betaald", met het verschil als het ordertotaal van de betaling afwijkt.

        Gedeeld door de mollie- en bitcoin-tak van ``packing_slip_payment_text``:
        een vooruitbetaalde order die aan de balie is opgehoogd of verlaagd toont
        het bij te betalen of terug te geven bedrag. Pure extractie van de
        bestaande Mollie-tekst; de bewoording is ongewijzigd.
        """
        diff = self.payment_difference
        if diff is not None and diff > 0:
            return gettext("Betaald — €%(bedrag)s bij te betalen") % {"bedrag": f"{diff:.2f}"}
        if diff is not None and diff < 0:
            bedrag = f"{abs(diff):.2f}"
            return gettext("Betaald — €%(bedrag)s terug te geven") % {"bedrag": bedrag}
        return pgettext("betaalstatus", "Betaald")

    def _mollie_payment_text(self) -> str:
        """Betaalstatus van een mollie-order: alleen "Betaald" als het echt zo is.

        Een betaalde ``Payment`` -> "Betaald" (met verschil). Zonder betaalde Payment:
        - ``pending``: de klant moet nog betalen; met een betaallink "Betaalverzoek
          verstuurd", anders (webshop-checkout niet afgemaakt) "Nog niet betaald";
        - verder volgt de tekst ``is_paid`` (met ``mollie_voldaan_zonder_payment``), dus
          dezelfde bron als bestellijst en kassa: imports en gratis orders "Betaald", al
          het andere zonder betaling (ook een opgehoogde gratis order) "Nog niet betaald".
        Aanleiding: betaalverzoek-orders lazen "Betaald" terwijl ze wachtten (11 dec 2026).
        """
        if self.is_paid:
            return self._paid_text_with_difference()
        if self.status == "pending" and self.payment_link_url:
            return gettext("Betaalverzoek verstuurd")
        return gettext("Nog niet betaald")

    @property
    def packing_slip_payment_text(self) -> str:
        """
        Return payment status text for packing slip display.

        In de actieve taal: op de pakbon de ordertaal (65T008), in de backoffice die van
        de medewerker.

        Logic based on payment_method:
        - paid_via_split_parent: "Betaald via samengestelde bestelling" (kind van
          een betaalde split, voldaan via de moeder-order)
        - mollie: "Betaald" na een betaalde Payment; wachtend op betaling
          "Betaalverzoek verstuurd" of "Nog niet betaald" (``_mollie_payment_text``)
        - bitcoin: "Betaald" zodra de BTCPay-webhook de betaling settelde, anders
          "Nog niet betaald" (Payment-leidend; een expired invoice laat de order
          onbetaald, zie docs/features/bitcoin-betaalmethode.md)
        - cod: "Te voldoen bij afhalen" (cash on delivery)
        - on_account: "Op factuur" (B2B invoice)
        - not_paid: "Nog niet betaald" (pending payment)

        Bij Mollie-orders waar het totaal afwijkt van het betaalde bedrag
        wordt het verschil getoond zodat het bij afhalen afgerekend kan worden.
        """
        if self.paid_via_split_parent:
            return gettext("Betaald via samengestelde bestelling")
        pm = (self.payment_method or "").strip()
        if pm == "mollie":
            return self._mollie_payment_text()
        if pm == "bitcoin":
            # Payment-leidend, anders dan Mollie: bij bitcoin blijft
            # ``payment_method`` ook staan als de invoice verloopt (retry-pad), dus
            # alleen een settled betaling mag "Betaald" op de pakbon zetten.
            if any(p.status == "paid" for p in self.payments.all()):
                return self._paid_text_with_difference()
            return gettext("Nog niet betaald")
        # Payment-records-leidend: een via de pinterminal (pointofsale) betaalde order
        # is betaald, ongeacht ``payment_method`` (bv. een cod-afhaal aan de balie
        # gepind). Vóór de cod-tak, anders leest de pakbon "Te voldoen bij afhalen".
        if any(p.status == "paid" and p.method == _POS_METHOD for p in self.payments.all()):
            return pgettext("betaalstatus", "Betaald")
        if pm in ("contant", "pin", GIFT_VOUCHER_METHOD):
            # Kassa-instrumenten en de cadeaubon: aan de toonbank afgerekend = betaald.
            return pgettext("betaalstatus", "Betaald")
        if pm in TERMINAL_PAYMENT_METHODS:
            # Pin via een terminal-aanbieder zonder betaalde terminalbetaling (die tak staat
            # hierboven): gestart maar niet afgerond, of niet bevestigd.
            return gettext("Nog niet betaald")
        if pm == "cod":
            return gettext("Te voldoen bij afhalen")
        if pm == "on_account":
            return gettext("Op factuur")
        if pm == "not_paid":
            if self.is_paid:
                return self._paid_text_with_difference()
            return gettext("Nog niet betaald")
        if self.needs_no_payment:
            return gettext("Niets te betalen")
        return pgettext("betaalstatus", "Onbekend")
