"""Boekregels per btw-tarief x grootboek, sluitend op de canonieke btw-breakdown.

Gedeelde bouwsteen voor de dagomzet (externe verkoopfactuur) en de factuur-sync:
beide sturen per combinatie van btw-tarief en grootboek één regel naar de
boekhouding. De canonieke grondslag en btw per tarief (uit ``vat_breakdown``)
worden over die regels verdeeld via :func:`pricing.vat.allocate_pro_rata`.

Contract:
- Gegarandeerd: per tarief is de som van ``base`` en de som van ``vat`` exact gelijk
  aan de canonieke breakdown; de volgorde is deterministisch (tarief, grootboekcode).
- Niet: hier wordt geen btw herberekend en niets afgerond; afronding gebeurt alleen in
  ``pricing.vat`` (borging: ``pricing/tests_vat_borging.py``).
- Fail-closed: een tarief zonder canoniek bedrag, of canonieke btw/grondslag zonder
  groepen, geeft ``ValueError``.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import TYPE_CHECKING, Any

from core.constants import GIFT_VOUCHER_LEDGER_CATEGORY
from pricing.vat import allocate_pro_rata

if TYPE_CHECKING:
    from orders.models import OrderLine

_ZERO = Decimal("0.00")

SHIPPING_LEDGER_CATEGORY = "8010"
DEFAULT_LEDGER_CATEGORY = "0000"


def ledger_category_for_line(line: OrderLine) -> str:
    """Bepaal de grootboekcode van een orderregel (één bron voor dagomzet en factuur).

    Volgorde: gesnapshotte code van een vrije regel (overleeft het wijzigen van de
    bronpreset), dan verzendkosten (``8010``), dan ``tegoedbon`` als één van de
    productcategorieën die code heeft, dan de eerste productcategorie met een code,
    anders ``0000``. Let op: leest ``product.categories`` (één query per
    productregel); dit is het enige deel van deze module dat de database raakt.
    """
    if line.ledger_category:
        return str(line.ledger_category)
    if line.product and getattr(line.product, "is_shipping_fee", False):
        return SHIPPING_LEDGER_CATEGORY
    if line.product:
        codes = [
            str(code)
            for code in line.product.categories.order_by("id").values_list(
                "ledger_category", flat=True
            )
            if code
        ]
        if GIFT_VOUCHER_LEDGER_CATEGORY in codes:
            # Een bonproduct in twee categorieën blijft een bon, welke categorie ook het
            # laagste id heeft; zo rekenen kassa (``bonregels_voor_kassa``), uitgifte en
            # boeking hetzelfde (koude blik trein 5 dec 2026, punt 5).
            return GIFT_VOUCHER_LEDGER_CATEGORY
        if codes:
            return codes[0]
        if line.product.parent_id and _parent_is_voucher(line.product.parent_id):
            # Variant van een cadeaubon (€ 10, € 25, € 50): de backoffice geeft een variant geen
            # eigen categorie. Alleen tegoedbon erft van het hoofdproduct, zodat de boeking van
            # andere varianten niet verandert (docs/features/kassa-cadeaubon.md).
            return GIFT_VOUCHER_LEDGER_CATEGORY
    return DEFAULT_LEDGER_CATEGORY


def _parent_is_voucher(parent_id: int) -> bool:
    from products.models import ProductCategory

    return ProductCategory.objects.filter(
        products__pk=parent_id, ledger_category=GIFT_VOUCHER_LEDGER_CATEGORY
    ).exists()  # tenant-unscoped: het hoofdproduct van een eigen orderregel


@dataclass(frozen=True)
class LedgerGroup:
    """Invoer: opgetelde grondslag voor één grootboekcode binnen één btw-tarief."""

    ledger_category: str
    rate: Decimal
    base: Decimal


@dataclass(frozen=True)
class AccountingLine:
    """Uitvoer: één boekregel met zijn aandeel in de canonieke grondslag en btw."""

    ledger_category: str
    rate: Decimal
    base: Decimal
    vat: Decimal

    @property
    def incl(self) -> Decimal:
        return self.base + self.vat


CanonicalByRate = Mapping[Decimal, tuple[Decimal, Decimal]]


def build_accounting_lines(
    groups: Iterable[LedgerGroup], canonical_by_rate: CanonicalByRate
) -> list[AccountingLine]:
    """Bouw de regels per (tarief, grootboek) die per tarief exact op de canonieke bedragen sluiten.

    ``canonical_by_rate`` bevat per tarief ``(grondslag, btw)``. De btw wordt naar rato
    van de groeps-grondslag verdeeld. De grondslag wordt alleen herverdeeld als de som
    van de groepen afwijkt van de canonieke grondslag (factuur in de incl-stand).
    """
    merged: dict[tuple[Decimal, str], Decimal] = {}
    for group in groups:
        key = (group.rate, group.ledger_category)
        merged[key] = merged.get(key, _ZERO) + group.base

    rates = {rate for rate, _ in merged}
    for rate in rates:
        if rate not in canonical_by_rate:
            raise ValueError(f"Tarief {rate} heeft regels maar geen canoniek btw-bedrag.")
    for rate, (base, vat) in canonical_by_rate.items():
        if rate not in rates and (base != 0 or vat != 0):
            raise ValueError(f"Tarief {rate} heeft een canoniek bedrag maar geen regels.")

    lines: list[AccountingLine] = []
    for rate in sorted(rates):
        keys = sorted(ledger for r, ledger in merged if r == rate)
        bases = [merged[(rate, ledger)] for ledger in keys]
        canonical_base, canonical_vat = canonical_by_rate[rate]
        if sum(bases, _ZERO) != canonical_base:
            bases = allocate_pro_rata(canonical_base, bases)
        vats = allocate_pro_rata(canonical_vat, bases)
        lines.extend(
            AccountingLine(ledger_category=ledger, rate=rate, base=base, vat=vat)
            for ledger, base, vat in zip(keys, bases, vats, strict=True)
        )
    return lines


def canonical_from_vat_breakdown(
    vat_breakdown: Iterable[Mapping[str, Any]]
) -> dict[Decimal, tuple[Decimal, Decimal]]:
    """Zet een ``vat_breakdown``-lijst (str-velden) om naar ``{tarief: (grondslag, btw)}``.

    Het tarief wordt een breuk (``"9.00"`` en ``"0.0900"`` worden allebei 0.09), zodat
    dagomzet en factuur hetzelfde pad nemen. Een onleesbaar tarief faalt dicht.
    """
    out: dict[Decimal, tuple[Decimal, Decimal]] = {}
    for entry in vat_breakdown:
        try:
            rate = Decimal(str(entry.get("rate", "")))
        except InvalidOperation as exc:
            raise ValueError(
                f"Onleesbaar btw-tarief in vat_breakdown: {entry.get('rate')!r}"
            ) from exc
        if rate >= 1:
            rate = rate / 100
        base = Decimal(str(entry.get("base", "0")))
        vat = Decimal(str(entry.get("amount", "0")))
        prev_base, prev_vat = out.get(rate, (_ZERO, _ZERO))
        out[rate] = (prev_base + base, prev_vat + vat)
    return out


# Systeemsleutels voor "omzetrekening per btw-tarief" in ledger_accounts_mapping.
# Zodra een tenant er één heeft ingevuld, kiest MadeFlow de omzetrekening op het
# tarief van de regel en niet meer op de productcategorie (besluit 27 sep 2026:
# categorieën mengen tarieven, omzetrekeningen zijn per tarief ingericht).
REVENUE_RATE_KEYS: tuple[str, ...] = ("omzet_0", "omzet_9", "omzet_21")


def revenue_rate_key(rate: Decimal) -> str:
    """Mapping-sleutel voor een tarief als breuk: 0.09 -> ``omzet_9``, 0.21 -> ``omzet_21``."""
    pct = (rate * 100).normalize()
    return f"omzet_{pct:f}"


def uses_revenue_per_rate(mapping: Mapping[str, Any]) -> bool:
    """True als de tenant de omzetrekening per btw-tarief heeft ingesteld."""
    return any(mapping.get(key) for key in REVENUE_RATE_KEYS)


def revenue_account_for(mapping: Mapping[str, Any], ledger_category: str, rate: Decimal) -> str:
    """Kies de omzetrekening (provider-id) voor een regel: per tarief of per categorie.

    Per tarief als :func:`uses_revenue_per_rate`, anders de categoriecode. Fail-closed:
    geen (of een lege) rekening voor het gebruikte tarief of de code geeft ``ValueError``.
    """
    if uses_revenue_per_rate(mapping):
        key = revenue_rate_key(rate)
        account = str(mapping.get(key) or "")
        if not account:
            raise ValueError(
                f"Geen omzetrekening ingesteld voor btw-tarief {key.removeprefix('omzet_')}%."
            )
        return account
    account = str(mapping.get(ledger_category) or "")
    if not account:
        raise ValueError(f"Geen grootboekrekening gekoppeld aan code {ledger_category}.")
    return account
