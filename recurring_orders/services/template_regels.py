"""Vaste regels bijwerken zonder opties en tekst te verliezen.

Wijzig stuurt per regel product en aantal, en optioneel optie-ids en tekst.
Vroeger wiste `update_template_lines` alle regels en maakte ze opnieuw zonder
opties of tekst; een klant met "2x Brood, gesneden, 'Voor Els'" die het aantal
op 3 zette, kreeg daarna ongesneden brood zonder tekst (vault-bug
`bug-wijzig-in-mijn-herhalingen-wist-opties-en-tekst-van-vaste-regels`).
"""

from __future__ import annotations

from collections import defaultdict
from typing import TYPE_CHECKING, Any

from recurring_orders.models import ScheduleTemplate, ScheduleTemplateLine

if TYPE_CHECKING:
    from products.models import Product


def regels_snapshot(template: ScheduleTemplate, weekday: int | None = None) -> list[dict[str, Any]]:
    """De regels zoals ze nu zijn, voor de audit-log (op volgorde van id).

    `weekday` None: de gedeelde regels; anders de weekdag-set van die dag.
    """
    return [
        {
            "id": regel.pk,
            "product_id": regel.product_id,
            "quantity": regel.quantity,
            "option_ids": _optie_ids(regel.selected_options),
            "custom_text": regel.custom_text or "",
        }
        # Eén set tegelijk: het gewone wijzigpad raakt geen weekdag-sets.
        for regel in _set(template, weekday).order_by("id")
    ]


def _set(template: ScheduleTemplate, weekday: int | None) -> Any:
    """De regels van één set: gedeeld (`weekday` None) of die van één weekdag."""
    if weekday is None:
        return template.lines.filter(weekday__isnull=True)
    return template.lines.filter(weekday=weekday)


def koppel(
    bestaand: list[dict[str, Any]], gevraagd: list[dict[str, Any]], *, op_id: bool = False
) -> list[tuple[int | None, dict[str, Any]]]:
    """Welke bestaande regel (id, of None = nieuw) bij elke gevraagde regel hoort.

    Contract:
        - Draagt een gevraagde regel `line_id`, dan hoort hij bij precies die regel
          (koude blik 3 okt, bevinding 1: per product op volgorde koppelen liet bij
          twee regels van hetzelfde product de verkeerde opties staan). Een regel
          zonder `line_id` is dan nieuw. Onbekende of dubbele `line_id`, of een
          ander product dan de regel: `InvalidProductForTemplateError`.
        - `op_id`: altijd zo, ook als geen enkele regel een id draagt (de schermen
          via `wijzig/`; anders koppelde "weghalen en opnieuw toevoegen" weer op
          volgorde, koude blik ronde 2, C).
        - Anders, als geen enkele gevraagde regel `line_id` draagt (aanroepers
          zonder id, zoals oude tests), per product de n-de op de n-de.
        - `bestaand`: `regels_snapshot`-vorm (met `id`). Muteert niets.
    """
    from recurring_orders.services.template_edit import InvalidProductForTemplateError

    if op_id or any("line_id" in v for v in gevraagd):
        per_id = {int(r["id"]): r for r in bestaand}
        gezien: set[int] = set()
        uit: list[tuple[int | None, dict[str, Any]]] = []
        for vraag in gevraagd:
            if "line_id" not in vraag:
                uit.append((None, vraag))
                continue
            regel_id = int(vraag["line_id"])
            regel = per_id.get(regel_id)
            if regel is None or regel_id in gezien:
                raise InvalidProductForTemplateError(
                    f"Regel {regel_id} hoort niet (meer) bij deze vaste bestelling."
                )
            if int(regel["product_id"]) != int(vraag["product_id"]):
                raise InvalidProductForTemplateError(
                    f"Regel {regel_id} is geen regel van product {vraag['product_id']}."
                )
            gezien.add(regel_id)
            uit.append((regel_id, vraag))
        return uit
    vrij: dict[int, list[int]] = defaultdict(list)
    for r in bestaand:
        vrij[int(r["product_id"])].append(int(r["id"]))
    return [
        (vrij[int(v["product_id"])].pop(0) if vrij[int(v["product_id"])] else None, v)
        for v in gevraagd
    ]


def nieuwe_regels(
    template: ScheduleTemplate,
    gevraagd: list[dict[str, Any]],
    *,
    op_id: bool = False,
    weekday: int | None = None,
) -> None:
    """Breng de regels van `template` naar `gevraagd`.

    Contract:
        - Elke gevraagde regel krijgt zijn bestaande regel via `koppel` (op `line_id`,
          anders per product op volgorde); die krijgt het nieuwe aantal. Opties en
          tekst blijven staan, tenzij `selected_option_ids` of `custom_text` in de
          gevraagde regel staat.
        - Een gevraagde regel zonder bestaande wordt nieuw aangemaakt; een
          bestaande zonder gevraagde verdwijnt.
        - Fail-closed: een optie die niet bij het product hoort, niet actief is of
          niet geldt voor de prijscategorie van de klant, of tekst die het product
          niet toestaat, geeft `InvalidProductForTemplateError` voordat er iets
          is opgeslagen. Caller zorgt voor de transactie en de productcheck.
        - `weekday`: welke set (None = de gedeelde regels, anders die weekdag); de
          andere sets blijven altijd staan.
    """
    # audit: geen gebruikersactie - helper; de aanroeper logt (update_template_lines -> log_template_lines_changed)
    from products.models import Product

    producten = {
        p.pk: p
        for p in Product.objects.for_tenant(template.tenant)
        .select_related("parent", "tenant")
        .filter(pk__in={int(r["product_id"]) for r in gevraagd})
    }
    # Eén set: de andere sets blijven staan (fase B, regels_voor).
    bestaand = {r.pk: r for r in _set(template, weekday).select_for_update().order_by("id")}
    koppeling = koppel(regels_snapshot(template, weekday), gevraagd, op_id=op_id)

    te_bewaren: list[ScheduleTemplateLine] = []
    for regel_id, vraag in koppeling:
        product = producten[int(vraag["product_id"])]
        regel = (
            bestaand.pop(regel_id)
            if regel_id is not None
            else ScheduleTemplateLine(
                template=template, product=product, selected_options=[], weekday=weekday
            )
        )
        regel.quantity = int(vraag["quantity"])
        if "selected_option_ids" in vraag:
            regel.selected_options = _optie_snapshot(
                template, product, vraag["selected_option_ids"]
            )
        if "custom_text" in vraag:
            regel.custom_text = _schone_tekst(product, vraag["custom_text"])
        te_bewaren.append(regel)

    template.lines.filter(pk__in=list(bestaand)).delete()
    for regel in te_bewaren:
        regel.save()


def _optie_snapshot(
    template: ScheduleTemplate, product: Product, optie_ids: list[int]
) -> list[dict[str, str]]:
    """Snapshot in het formaat van een orderregel, via de resolver van de order zelf."""
    from accounts.utils import account_for_customer
    from orders.services.order_line_pricing import _resolve_selected_options
    from recurring_orders.services.template_edit import InvalidProductForTemplateError

    gevraagd = sorted({int(i) for i in optie_ids})
    klant = template.customer
    try:
        snapshot, _totaal = _resolve_selected_options(
            product, gevraagd, klant.price_category, account_for_customer(klant)
        )
    except ValueError as err:
        raise InvalidProductForTemplateError(str(err)) from err
    # De resolver laat vreemde ids stil vallen; hier is dat een weigering.
    if sorted(int(o["id"]) for o in snapshot) != gevraagd:
        raise InvalidProductForTemplateError(
            f"Een gekozen optie hoort niet bij product {product.pk} of is niet actief."
        )
    return snapshot


def _schone_tekst(product: Product, tekst: str | None) -> str | None:
    from orders.services.custom_text_pricing import CustomTextPricingError, schone_custom_text
    from recurring_orders.services.template_edit import InvalidProductForTemplateError

    try:
        return schone_custom_text(product, tekst)
    except CustomTextPricingError as err:
        raise InvalidProductForTemplateError(str(err)) from err


def _optie_ids(selected_options: list[dict[str, Any]] | None) -> list[int]:
    from recurring_orders.services.generate import _extract_option_ids

    return _extract_option_ids(selected_options)
