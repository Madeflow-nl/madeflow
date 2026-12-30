"""Gesloten datacontract voor herkomstimport; geen ORM-velden uit brondata overnemen."""

from __future__ import annotations

from datetime import date
from typing import Any

from django.core.exceptions import ValidationError
from django.core.validators import URLValidator


def _object(data: Any, verplicht: str, optioneel: str, pad: str) -> dict[str, Any]:
    nodig = set(verplicht.split())
    if (
        not isinstance(data, dict)
        or not nodig <= data.keys()
        or data.keys() - nodig - set(optioneel.split())
    ):
        raise ValidationError(f"{pad}: verwacht een object met alleen de afgesproken velden.")
    return data


def _lijst(data: Any, pad: str, *, gevuld: bool = False, maximum: int | None = None) -> list[Any]:
    if not isinstance(data, list) or (gevuld and not data):
        raise ValidationError(f"{pad}: verwacht een {'niet-lege ' if gevuld else ''}lijst.")
    if maximum is not None and len(data) > maximum:
        raise ValidationError(f"{pad}: hooguit {maximum} regels passen in het volgordeveld.")
    return data


def _tekst(data: Any, pad: str, grens: int | None = None, *, leeg: bool = True) -> None:
    if (
        not isinstance(data, str)
        or (not leeg and not data.strip())
        or (grens is not None and len(data) > grens)
    ):
        raise ValidationError(f"{pad}: ongeldige tekst of overschreden veldlengte.")
    if "\x00" in data:
        raise ValidationError(f"{pad}: tekst mag geen NUL-teken bevatten.")
    try:
        data.encode("utf-8")
    except UnicodeError as fout:
        raise ValidationError(f"{pad}: tekst kan niet als UTF-8 worden opgeslagen.") from fout
    if pad.endswith("_url") and data:
        try:
            URLValidator()(data)
        except ValidationError as fout:
            raise ValidationError(f"{pad}: verwacht een geldige URL.") from fout


def _teksten(
    data: dict[str, Any], velden: dict[str, int | None], pad: str, *, gevuld: str = ""
) -> None:
    for key, grens in velden.items():
        if key in data:
            _tekst(data[key], f"{pad}.{key}", grens, leeg=key not in gevuld.split())


def _getal(data: Any, pad: str, *, minimum: int = 1, maximum: int = 2**63 - 1) -> None:
    if type(data) is not int or not minimum <= data <= maximum:
        raise ValidationError(f"{pad}: verwacht een geheel getal tussen {minimum} en {maximum}.")


def _datum(data: Any, pad: str) -> date:
    try:
        if not isinstance(data, str):
            raise ValueError
        waarde = date.fromisoformat(data)
        if waarde.isoformat() != data:
            raise ValueError
        return waarde
    except ValueError as fout:
        raise ValidationError(f"{pad}: verwacht een bestaande datum als YYYY-MM-DD.") from fout


def _certificaat(data: Any) -> None:
    if data is None:
        return
    cert = _object(
        data,
        "nummer geldig_van geldig_tot",
        "controleorgaan traces_url producten laatste_inspectie",
        "certificaat",
    )
    _teksten(
        cert,
        {"nummer": 80, "controleorgaan": 120, "traces_url": 300, "producten": None},
        "certificaat",
        gevuld="nummer controleorgaan",
    )
    begin = _datum(cert["geldig_van"], "certificaat.geldig_van")
    eind = _datum(cert["geldig_tot"], "certificaat.geldig_tot")
    if eind < begin:
        raise ValidationError("certificaat.geldig_tot: ligt vóór de begindatum.")
    if cert.get("laatste_inspectie") is not None:
        _datum(cert["laatste_inspectie"], "certificaat.laatste_inspectie")


def _analyses(data: Any) -> None:
    gezien: set[tuple[int, str]] = set()
    for i, item in enumerate(_lijst(data, "analyses")):
        pad = f"analyses[{i}]"
        rij = _object(item, "product oogstjaar rapportdatum waarden", "partij lab bron_url", pad)
        _getal(rij["product"], f"{pad}.product")
        _getal(rij["oogstjaar"], f"{pad}.oogstjaar", minimum=0, maximum=32767)
        _datum(rij["rapportdatum"], f"{pad}.rapportdatum")
        _teksten(rij, {"partij": 80, "lab": 120, "bron_url": 300}, pad)
        identiteit = (rij["oogstjaar"], rij.get("partij", ""))
        if identiteit in gezien:
            raise ValidationError(f"{pad}: dubbele analyse voor oogstjaar en partij.")
        gezien.add(identiteit)
        for j, item in enumerate(
            _lijst(rij["waarden"], f"{pad}.waarden", gevuld=True, maximum=32768)
        ):
            waarde_pad = f"{pad}.waarden[{j}]"
            waarde = _object(item, "sleutel waarde", "eenheid", waarde_pad)
            _teksten(
                waarde,
                {"sleutel": 60, "waarde": 40, "eenheid": 20},
                waarde_pad,
                gevuld="sleutel waarde",
            )


def valideer_herkomst(data: Any) -> dict[str, Any]:
    """Valideer de volledige regel, ook velden die wegens bestaande data worden overgeslagen."""
    regel = _object(
        data,
        "namen_in_madeflow",
        "plaats korte_tekst bron_url feiten producten certificaat analyses",
        "leverancier",
    )
    for naam in _lijst(regel["namen_in_madeflow"], "namen_in_madeflow", gevuld=True):
        _tekst(naam, "namen_in_madeflow", 200, leeg=False)
    _teksten(regel, {"plaats": 120, "korte_tekst": None, "bron_url": 300}, "leverancier")
    ids = _lijst(regel.get("producten", []), "producten")
    for pk in ids:
        _getal(pk, "producten")
    if len(ids) != len(set(ids)):
        raise ValidationError("producten: herhaalde ID's zijn niet toegestaan.")
    # PositiveSmallIntegerField volgorde telt vanaf nul, dus maximaal 32768 regels.
    for i, item in enumerate(_lijst(regel.get("feiten", []), "feiten", maximum=32768)):
        pad = f"feiten[{i}]"
        feit = _object(item, "sleutel waarde", "bron_url", pad)
        _teksten(
            feit, {"sleutel": 80, "waarde": 300, "bron_url": 300}, pad, gevuld="sleutel waarde"
        )
    _certificaat(regel.get("certificaat"))
    _analyses(regel.get("analyses", []))
    return regel
