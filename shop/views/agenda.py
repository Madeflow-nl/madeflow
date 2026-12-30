"""Mijn bestellingen als agenda: de view-binding (PLAN_HERHAALBESTELLING_BEGRIJPELIJK COMMIT_21).

De rijen komen uit `shop.services.agenda.komende_leveringen`; een rij met een bestelling
krijgt de bestaande orderkaart (`OrderCardData` uit het overzicht), een geplande datum een
eigen agenda-rij. Zo blijft de orderkaart één bron en verschijnt een bestelling nooit twee keer.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta
from typing import TYPE_CHECKING, Any

from django.urls import reverse
from django.utils import formats, timezone, translation
from django.utils.translation import gettext, ngettext, pgettext

if TYPE_CHECKING:
    from accounts.models import CustomerAccount
    from orders.services.account_orders_overview import AccountOrdersOverview, OrderCardData
    from shop.services.agenda import AgendaRij


@dataclass(frozen=True)
class KomendItem:
    """Eén regel in Komend: óf een orderkaart óf een geplande rij."""

    card: OrderCardData | None = None
    rij: AgendaRij | None = None
    #: "Vaste bestelling, elke zaterdag" onder een geplande rij.
    ritme: str = ""
    #: "za 10 okt" (paginataal): dag waarop de generator de bestelling maakt; leeg = binnenkort.
    nummer_volgt: str = ""
    #: "2x Croissant, 1x Desem": in Python gelijmd, niet in de template.
    regels: str = ""
    #: De lade van deze levering (COMMIT_22), als JSON naar de pagina; None = niet te wijzigen.
    lade: dict[str, Any] | None = None
    lade_id: str = ""
    #: Op de orderkaart: de uitleg als niet alles paste (dezelfde zinnen als de mail).
    callout: str = ""


def komend(
    overview: AccountOrdersOverview, account: CustomerAccount, tenant: Any
) -> list[KomendItem]:
    """Komend op datum: bestellingen (als orderkaart) en geplande leveringen door elkaar.

    Contract: elke actieve bestelling uit het overzicht staat er precies één keer in, ook als
    de agenda hem niet kent (vangnet: dan op zijn eigen datum). Geplande rijen alleen voor de
    vaste bestellingen van deze klant binnen deze tenant.
    """
    from notifications.context.vaste_bestelling_klaar import ritme_tekst
    from shop.services.agenda import komende_leveringen

    vandaag = timezone.localdate()
    vooruit = timedelta(days=tenant.recurring_order_advance_days)
    kaarten = {card.order.pk: card for card in overview.active}
    items: list[tuple[Any, KomendItem]] = []
    gezien: set[int] = set()
    for rij in komende_leveringen(account.customer, tenant, account=account):
        eerste = rij.schedule is not None and rij.schedule.pk not in gezien
        if rij.schedule is not None:
            gezien.add(rij.schedule.pk)
        if rij.order is not None:
            card = kaarten.pop(rij.order.pk, None)
            if card is not None:
                items.append((rij.datum, _kaart_item(card, rij)))
            continue
        assert rij.schedule is not None
        # De generator maakt de bestelling `recurring_order_advance_days` vóór de leverdag
        # (`generate_recurring_orders`), dus dan krijgt de klant zijn bestelnummer.
        volgt = rij.datum - vooruit
        items.append(
            (
                rij.datum,
                KomendItem(
                    rij=rij,
                    ritme=gettext("Vaste bestelling, %(ritme)s")
                    % {"ritme": ritme_tekst(rij.schedule, rij.datum)},
                    nummer_volgt=_kort_taal(volgt) if volgt > vandaag else "",
                    regels=", ".join(f"{r.aantal}x {r.naam}" for r in rij.regels),
                    lade=lade_data(rij, eerste=eerste) if _met_lade(rij) else None,
                    lade_id=f"lade-{rij.schedule.pk}-{rij.datum.isoformat()}",
                ),
            )
        )
    items += [(card.effective_date, KomendItem(card=card)) for card in kaarten.values()]
    items.sort(key=lambda paar: paar[0])
    return [item for _, item in items]


def _met_lade(rij: AgendaRij) -> bool:
    """Te wijzigen, en een dichte dag alleen buiten de pauze (daar weigert verzetten)."""
    pauze = rij.schedule.paused_until if rij.schedule is not None else None
    return rij.te_wijzigen and not (
        rij.soort == "gesloten" and pauze is not None and rij.datum <= pauze
    )


def _kaart_item(card: OrderCardData, rij: AgendaRij) -> KomendItem:
    """Een bestaande bestelling: de orderkaart, uit de vaste bestelling met de lade erbij.

    Een klaarstaande bestelling uit de vaste bestelling opent dezelfde lade als een geplande
    levering (één scherm, mockup 8b); een losse bestelling houdt de gewone wijzigpagina.
    Niet alles paste: dezelfde uitleg als in de mail, op de kaart (mockup 8a).
    """
    if rij.schedule is None or rij.soort != "klaarstaand" or rij.order is None:
        return KomendItem(card=card)
    if rij.order.payment_method == "mollie":
        # Online betaald: de lade-service weigert die; de gewone wijzigpagina regelt hem.
        return KomendItem(card=card)
    callout = ""
    if rij.vol_ids:
        from notifications.context.niet_ingepland import niet_ingepland_zinnen
        from shop.services.klant_status import moment_tekst_taal

        # In de paginataal, net als de zinnen zelf (78T020); NL ongewijzigd.
        tot = moment_tekst_taal(rij.wijzigen_tot) if rij.wijzigen_tot else ""
        callout = " ".join(niet_ingepland_zinnen(rij.order, _kort_taal(rij.datum), tot))
    return KomendItem(
        card=card,
        lade=lade_data(rij),
        lade_id=f"lade-order-{rij.order.pk}",
        callout=callout,
    )


def _kort(dag: Any) -> str:
    with translation.override("nl"):
        return str(formats.date_format(dag, "D j b"))


#: Korte dag per taal voor de agendarij (61T005); NL gelijk aan `_kort` ("za 10 okt").
_KORT_FORMAAT = {"en": "D j M", "de": "D j. M", "fr": "D j b"}


def _kort_taal(dag: Any) -> str:
    """Korte dag in de actieve taal; de mailzinnen houden `_kort` (NL)."""
    formaat = _KORT_FORMAAT.get(translation.get_language() or "nl")
    return str(formats.date_format(dag, formaat)) if formaat else _kort(dag)


#: Dag voluit per taal voor de ladetitel (61T018); NL blijft "vrijdag 15 mei".
_LANG_FORMAAT = {"en": "l j F", "de": "l, j. F", "fr": "l j F"}


def _lang_taal(dag: Any) -> str:
    formaat = _LANG_FORMAAT.get(translation.get_language() or "nl")
    if formaat is None:
        with translation.override("nl"):
            return str(formats.date_format(dag, "l j F"))
    return str(formats.date_format(dag, formaat))


def _lijst_taal(woorden: list[str]) -> str:
    """Opsomming met het voegwoord van de actieve taal ("Croissant en Desem")."""
    if len(woorden) <= 1:
        return "".join(woorden)
    return pgettext("opsomming", "%(reeks)s en %(laatste)s") % {
        "reeks": ", ".join(woorden[:-1]),
        "laatste": woorden[-1],
    }


_MEERVOUD = [
    "maandagen",
    "dinsdagen",
    "woensdagen",
    "donderdagen",
    "vrijdagen",
    "zaterdagen",
    "zondagen",
]


def _meervoud_taal(weekdag: int) -> str:
    """Weekdag-meervoud in de actieve taal ("vrijdagen", "Fridays"); `_MEERVOUD` blijft NL."""
    namen = (
        pgettext("weekdag meervoud", "maandagen"),
        pgettext("weekdag meervoud", "dinsdagen"),
        pgettext("weekdag meervoud", "woensdagen"),
        pgettext("weekdag meervoud", "donderdagen"),
        pgettext("weekdag meervoud", "vrijdagen"),
        pgettext("weekdag meervoud", "zaterdagen"),
        pgettext("weekdag meervoud", "zondagen"),
    )
    return namen[weekdag]


def lade_data(rij: AgendaRij, *, eerste: bool = False) -> dict[str, Any]:
    """Alles wat de lade van één levering toont en terugstuurt (COMMIT_22, mockup 2-5 en 8b).

    Contract: `run_date` is de dag die de levering-API verwacht: de ritmedag van een geplande
    levering, de leverdag van een klaarstaande bestelling. Regels gaan met product, opties en
    tekst ongewijzigd terug, in de vorm van de productkiezer (`name`, `quantity`). Zinnen
    zijn hele zinnen (ADR-0010) in de actieve taal (61T018); NL woordelijk als voorheen.
    Paste niet alles (`vol_ids`), dan gaat het alleen om deze dag: geen scope-vraag, de +
    van een vol product staat uit. Andere dag (PLAN_LEVERING_ANDERE_DAG COMMIT_5): zie
    `_andere_dag`; `eerste` = de eerste rij van deze vaste bestelling in de agenda.
    """
    from shop.services.klant_status import moment_tekst_taal

    assert rij.schedule is not None
    dag = rij.datum
    # Klaarstaand: alleen het vaste deel gaat heen en weer; extra's staan er los bij.
    bron = rij.vaste_regels if rij.order is not None else rij.regels
    regels = [r for r in bron if r.product_id is not None]
    moment = moment_tekst_taal(rij.wijzigen_tot) if rij.wijzigen_tot else ""
    if not moment:
        tot = ""
    elif rij.vol_ids:
        tot = gettext("Kiezen kan tot %(moment)s") % {"moment": moment}
    else:
        tot = gettext("Wijzigen kan tot %(moment)s") % {"moment": moment}
    return {
        "schedule_id": rij.schedule.pk,
        "run_date": dag.isoformat(),
        "soort": rij.soort,
        "titel": gettext("Je bestelling van %(datum)s") % {"datum": _lang_taal(dag)},
        "regels": [
            {
                "product_id": r.product_id,
                "name": r.naam,
                "quantity": r.aantal,
                "option_ids": list(r.option_ids),
                "custom_text": r.custom_text,
            }
            for r in regels
        ],
        "extra_tekst": (
            gettext("Eenmalig erbij: %(regels)s.")
            % {"regels": ", ".join(f"{r.aantal}x {r.naam}" for r in rij.extra_regels)}
            if rij.extra_regels
            else ""
        ),
        "vol_ids": list(rij.vol_ids),
        "vol_tekst": _vol_tekst([r.naam for r in regels if r.product_id in rij.vol_ids], dag),
        "toon_scope": not rij.vol_ids,
        "toon_gewoon": rij.soort == "afwijkend" or rij.uit_uitzondering,
        "meer_url": reverse("shop-order-edit", args=[rij.order.pk]) if rij.order else "",
        "tot": tot,
        **_scope_teksten(rij.schedule, dag),
        **_andere_dag(rij, eerste=eerste),
    }


#: Zo ver vooruit biedt het datumveld een dag aan; verder weigert de besteltijd toch.
_ANDERE_DAG_VENSTER = 90


def _andere_dag(rij: AgendaRij, *, eerste: bool) -> dict[str, Any]:
    """Wat de lade nodig heeft om deze ene levering naar een andere dag te zetten.

    Contract: niet bij een overgeslagen levering. Bij een dichte dag opent de lade meteen
    op de datumkeuze. "Voortaan" alleen bij een wekelijks of tweewekelijks ritme, voor de
    eerstvolgende geplande levering waar nog niets klaarstaat: dan verzet `wijzig/` met
    `pickup_date` precies die dag en loopt het ritme vanaf de nieuwe dag door. De zinnen
    hebben `%(dag)s`, `%(oud)s` en `%(weekdag)s`; de lade vult ze met de gekozen datum in de
    paginataal. De server toetst de dag zelf (COMMIT_3 en 4).
    """
    assert rij.schedule is not None
    if rij.soort == "overgeslagen":
        return {"toon_andere_dag": False}
    schedule = rij.schedule
    vandaag = timezone.localdate()
    voortaan = (
        eerste
        and rij.order is None
        and rij.soort == "gepland"
        and rij.datum == schedule.next_run_date
        and schedule.frequency in ("weekly", "biweekly")
    )
    return {
        "toon_andere_dag": True,
        "alleen_datum": rij.soort == "gesloten",
        "datum_min": (vandaag + timedelta(days=1)).isoformat(),
        "datum_max": (vandaag + timedelta(days=_ANDERE_DAG_VENSTER)).isoformat(),
        "toon_voortaan": voortaan,
        "dicht_uitleg": gettext(
            "Op deze dag zijn we dicht. Kies een andere dag voor deze levering."
        ),
        "datum_teksten": {
            "alleen": gettext("Alleen %(dag)s"),
            "voortaan": gettext("Voortaan op %(weekdag)s"),
            "voortaan_sub": (
                gettext("Vanaf %(dag)s om de week op %(weekdag)s")
                if schedule.frequency == "biweekly"
                else gettext("Vanaf %(dag)s elke %(weekdag)s")
            ),
            "melding_alleen": gettext("Je bestelling van %(oud)s komt nu op %(dag)s."),
            "melding_voortaan": gettext(
                "Je vaste bestelling komt voortaan op %(weekdag)s, vanaf %(dag)s."
            ),
            "melding_samen": gettext(
                "Je levering van %(oud)s zit nu in je bestelling van %(dag)s."
            ),
        },
    }


def _vol_tekst(vol: list[str], dag: Any) -> str:
    """ "Croissant is vol op za 31 okt. Van de rest kun je nog iets kiezen." of leeg (actieve taal)."""
    if not vol:
        return ""
    zin = ngettext(
        "%(producten)s is vol op %(dag)s. Van de rest kun je nog iets kiezen.",
        "%(producten)s zijn vol op %(dag)s. Van de rest kun je nog iets kiezen.",
        len(vol),
    )
    return zin % {"producten": _lijst_taal(vol), "dag": _kort_taal(dag)}


def _scope_teksten(schedule: Any, dag: Any) -> dict[str, str]:
    """De scope-vraag en de meldingen na opslaan, voor één leverdag van deze afspraak.

    "Alle volgende" noemt de weekdag alleen bij een week-ritme; bij meerdere weekdagen
    geldt het voor deze weekdag en blijven de andere dagen zoals ze zijn.
    """
    kort_taal = _kort_taal(dag)
    dagen = sorted(schedule.weekday_mask or []) if schedule.frequency == "specific_weekdays" else []
    per_weekdag = schedule.frequency == "weekly" or bool(dagen)
    andere = [_meervoud_taal(d) for d in dagen if 0 <= d <= 6 and d != dag.weekday()]
    titel_dag = kort_taal[:1].upper() + kort_taal[1:]
    if per_weekdag:
        # Hele zinnen met het weekdag-meervoud als waarde (61T019): in DE en FR is het
        # lidwoord in het meervoud voor elke weekdag gelijk.
        meervoud = _meervoud_taal(dag.weekday())
        vraag = gettext("Voor welke %(dagen)s?") % {"dagen": meervoud}
        volgende_titel = gettext("%(dag)s en alle volgende %(dagen)s") % {
            "dag": titel_dag,
            "dagen": meervoud,
        }
        melding_volgende = gettext("Vanaf %(dag)s geldt dit voor alle volgende %(dagen)s.") % {
            "dag": kort_taal,
            "dagen": meervoud,
        }
    else:
        # Zonder weekdag eigen zinnen (61T020): "livraisons" is in FR vrouwelijk.
        vraag = gettext("Voor welke leveringen?")
        volgende_titel = gettext("%(dag)s en alle volgende leveringen") % {"dag": titel_dag}
        melding_volgende = gettext("Vanaf %(dag)s geldt dit voor alle volgende leveringen.") % {
            "dag": kort_taal
        }
    return {
        "vraag": vraag,
        "alleen_titel": gettext("Alleen %(dag)s") % {"dag": kort_taal},
        "volgende_titel": volgende_titel,
        "volgende_sub": (
            gettext("Je %(dagen)s blijven zoals ze zijn") % {"dagen": _lijst_taal(andere)}
            if andere
            else gettext("Je vaste bestelling verandert mee")
        ),
        "melding_alleen": gettext(
            "Alleen %(dag)s is aangepast. Je vaste bestelling blijft zoals hij is."
        )
        % {"dag": kort_taal},
        "melding_volgende": melding_volgende,
        "melding_overslaan": gettext(
            "Je slaat %(dag)s over. Je vaste bestelling blijft zoals hij is."
        )
        % {"dag": kort_taal},
        "melding_gewoon": gettext("Op %(dag)s krijg je weer je gewone bestelling.")
        % {"dag": kort_taal},
    }
