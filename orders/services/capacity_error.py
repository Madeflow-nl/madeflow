"""CapacityError: gestructureerde cap-weigering met een klant- en een bakkerzin.

Subclass van ValueError zodat elk bestaand ``except ValueError``-pad (webshop,
kassa, recurring) blijft werken; alleen callers die de structuur willen (de
"Bekijk limieten"-knop) vangen ``CapacityError`` expliciet.

**Klant ziet nooit een deegmelding** (10 okt 2026). ``str(exc)`` is
daarom de klant-veilige zin: bij een pot-tekort de producten uit de bestelling,
nooit de potnaam of kilo's. Fail-closed: een route die vergeet te kiezen, toont
de klantzin. Alleen backoffice-schermen vragen bewust ``bakker_tekst(exc)``, met
de pot erin, want daar zit de knop die de bakker moet omzetten.

**Taal.** ``str(exc)``, ``melding`` en ``bakker_melding`` blijven de Nederlandse bron (voor
logregels, vergelijkingen en tests). Wie de tekst aan een scherm toont, vraagt de
vertaalde vorm: ``klant_tekst(exc)``, ``bakker_tekst(exc)`` of ``CapacityProblem.getoond``;
die bouwen dezelfde zin uit hele gettext-zinnen in de taal van het verzoek.
"""

from __future__ import annotations

import datetime
from dataclasses import dataclass
from decimal import Decimal

from django.utils.translation import gettext, pgettext


@dataclass(frozen=True)
class CapacityProblem:
    """Eén geweigerd product met de cijfers achter de weigering."""

    product_id: int
    product_name: str
    requested: int
    available: int
    fulfilment_date: datetime.date
    # Alleen gevuld bij een tekort dat aan een deegpot hangt in plaats van aan
    # een product. ``product_id``/``product_name`` wijzen dan naar het eerste
    # product uit de groep, zodat de UI ergens naartoe kan; de zin noemt de pot,
    # want daar zit de knop die de bakker moet omzetten.
    pool_name: str | None = None
    # De pot zelf, zodat de webshop de mandje-producten uit die pot kan noemen
    # zonder de potnaam te tonen (``capacity_webshop``).
    pool_id: int | None = None
    pool_available_kilos: Decimal | None = None
    pool_requested_kilos: Decimal | None = None
    # De producten uit deze bestelling die in die pot zitten: de klantzin noemt
    # die in plaats van de pot.
    pool_product_names: tuple[str, ...] = ()
    # Dezelfde producten als ids (capacity-roots), om te zien of elk ervan al een
    # eigen "uitverkocht" heeft (``klant_problemen``).
    pool_product_ids: tuple[int, ...] = ()

    @property
    def melding(self) -> str:
        """Het per-product fragment voor de klant: nooit een potnaam of kilo's.

        Bij een pot-tekort passen de producten elk wel, samen niet; de klant
        hoort welke producten het zijn en dat minder wel kan.
        """
        if self.pool_name is not None:
            namen = list(self.pool_product_names) or [self.product_name]
            return f"{_opsomming(namen)} - uitverkocht bij deze aantallen, minder kan wel"
        return self._product_melding()

    @property
    def bakker_melding(self) -> str:
        """Het fragment voor de backoffice: bij een pot-tekort de pot en de kilo's.

        Het probleem is dan de bak, niet een van de producten erin. Zonder die
        uitzondering zoekt een bakker naar een plafond op het laatste product en
        vindt hij niets.
        """
        if self.pool_name is not None:
            return (
                f"{self.pool_name} - niet genoeg deeg voor deze combinatie "
                f"(nog {self.pool_available_kilos} kg, gevraagd: {self.pool_requested_kilos} kg)"
            )
        return self._product_melding()

    def _product_melding(self) -> str:
        if self.available == 0:
            return f"{self.product_name} - uitverkocht"
        return (
            f"{self.product_name} - nog {self.available} beschikbaar (gevraagd: {self.requested})"
        )

    @property
    def getoond(self) -> str:
        """``melding`` in de taal van het scherm (voor tonen; de bron blijft Nederlands)."""
        if self.pool_name is not None:
            namen = list(self.pool_product_names) or [self.product_name]
            return gettext("%(namen)s - uitverkocht bij deze aantallen, minder kan wel") % {
                "namen": _opsomming_getoond(namen)
            }
        return self._product_getoond()

    @property
    def bakker_getoond(self) -> str:
        """``bakker_melding`` in de taal van het scherm."""
        if self.pool_name is not None:
            return gettext(
                "%(pot)s - niet genoeg deeg voor deze combinatie "
                "(nog %(beschikbaar)s kg, gevraagd: %(gevraagd)s kg)"
            ) % {
                "pot": self.pool_name,
                "beschikbaar": self.pool_available_kilos,
                "gevraagd": self.pool_requested_kilos,
            }
        return self._product_getoond()

    def _product_getoond(self) -> str:
        if self.available == 0:
            return gettext("%(product)s - uitverkocht") % {"product": self.product_name}
        return self.nog_beschikbaar_getoond

    @property
    def nog_beschikbaar_getoond(self) -> str:
        """Het fragment "nog N beschikbaar" ook bij 0 (de vorm van het bewerk-pad)."""
        return gettext("%(product)s - nog %(beschikbaar)s beschikbaar (gevraagd: %(gevraagd)s)") % {
            "product": self.product_name,
            "beschikbaar": self.available,
            "gevraagd": self.requested,
        }


def _opsomming_getoond(namen: list[str]) -> str:
    """``_opsomming`` in de taal van het scherm: A, A en B, A, B en C."""
    if len(namen) == 1:
        return namen[0]
    return pgettext("opsomming", "%(reeks)s en %(laatste)s") % {
        "reeks": ", ".join(namen[:-1]),
        "laatste": namen[-1],
    }


def _opsomming(namen: list[str]) -> str:
    """Namen als zin: A, A en B, A, B en C."""
    if len(namen) == 1:
        return namen[0]
    return f"{', '.join(namen[:-1])} en {namen[-1]}"


def klant_problemen(problems: list[CapacityProblem]) -> list[CapacityProblem]:
    """De problemen zoals de klant ze hoort: zonder pot-tekort dat niets toevoegt.

    Is elk product uit een pot ook zelf uitverkocht (``available == 0``), dan
    klopt "minder kan wel" niet en zegt de pot-zin niets wat de productzinnen niet
    al zeggen. Die pot-regel valt dan weg. De bakker houdt hem (``bakker_melding``).
    """
    op = {p.product_id for p in problems if p.pool_id is None and p.available == 0}
    return [
        p
        for p in problems
        if p.pool_id is None or not p.pool_product_ids or not set(p.pool_product_ids) <= op
    ]


class CapacityError(ValueError):
    """Cap-weigering met gestructureerde ``problems``.

    Waarheids-contract: ``str(exc)`` is de klantzin, standaard "Bestelling niet
    mogelijk: <fragmenten>."; ``bakker_melding`` is dezelfde zin met de
    bakker-fragmenten (pot en kilo's). Zonder pot-tekort zijn ze gelijk. Een
    caller met een eigen formaat (het edit-pad: "Wijziging niet mogelijk: ...")
    geeft ``message`` en ``bakker_message`` expliciet mee.
    """

    def __init__(
        self,
        problems: list[CapacityProblem],
        message: str | None = None,
        *,
        bakker_message: str | None = None,
        wijziging: bool = False,
    ) -> None:
        self.problems = problems
        # Het bewerk-pad ("Wijziging niet mogelijk: ..."): bepaalt de vertaalde zin.
        self.wijziging = wijziging
        self._eigen_tekst = message is not None and not wijziging
        detail = ". ".join(p.melding for p in klant_problemen(problems))
        bakker_detail = ". ".join(p.bakker_melding for p in problems)
        self.bakker_melding = bakker_message or f"Bestelling niet mogelijk: {bakker_detail}."
        super().__init__(message or f"Bestelling niet mogelijk: {detail}.")

    def getoonde_zin(self, *, bakker: bool) -> str:
        """De zin voor een scherm, in de taal van het verzoek.

        Een eigen ``message`` zonder ``wijziging`` blijft zoals de caller hem gaf.
        """
        if self._eigen_tekst:
            return self.bakker_melding if bakker else str(self)
        if self.wijziging:
            fragmenten = [
                (
                    p.nog_beschikbaar_getoond
                    if p.pool_name is None
                    else (p.bakker_getoond if bakker else p.getoond)
                )
                for p in self.problems
            ]
            kop = gettext("Wijziging niet mogelijk: %(melding)s.")
        else:
            bron = self.problems if bakker else klant_problemen(self.problems)
            fragmenten = [p.bakker_getoond if bakker else p.getoond for p in bron]
            kop = gettext("Bestelling niet mogelijk: %(melding)s.")
        return kop % {"melding": ". ".join(fragmenten)}


def klant_tekst(exc: Exception) -> str:
    """De foutzin voor de klant (webshop), vertaald; bij een andere fout ``str(exc)``."""
    return exc.getoonde_zin(bakker=False) if isinstance(exc, CapacityError) else str(exc)


def bakker_tekst(exc: Exception) -> str:
    """De foutzin voor een backoffice-scherm: bij een cap-weigering met de pot erin."""
    return exc.getoonde_zin(bakker=True) if isinstance(exc, CapacityError) else str(exc)


def capacity_problems_payload(problems: list[CapacityProblem]) -> list[dict[str, object]]:
    """JSON-serialiseerbare vorm van de problems (voor API-foutresponses)."""
    return [
        {
            "product_id": p.product_id,
            "product_name": p.product_name,
            "requested": p.requested,
            "available": p.available,
            "fulfilment_date": p.fulfilment_date.isoformat(),
            "pool_name": p.pool_name,
        }
        for p in problems
    ]
