"""Pakbon-extractie: een foto/scan van een pakbon -> gestructureerde regels via Claude.

Dunne, mockbare client (zelfde patroon als ``recipe_import/client.py``) op een sterk
vision-model (Sonnet 4.6 - een echte leverancierspakbon is dicht bedrukt; een zwakker
model ging de namen gokken), met een afgedwongen output-schema (``output_config.format``;
kan hier wel, het schema is klein). Hergebruikt
de foto->image-block helper uit de recepten-import. Fail-closed: zonder API-key niets
versturen; een onleesbare pakbon -> ``leesbaar=False`` zonder verzonnen regels. De echte
Claude-call draait pas op de feature/prod-server (key in env); tests injecteren een fake
client.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

import requests

from recipes.services.recipe_import.ingest import (
    IngestError,
    to_document_block,
    to_image_block_from_bytes,
)
from sourcing.services.pakbon_beeld import VOORBEWERKT_MEDIA_TYPE, voorbewerk
from sourcing.services.pakbon_prompt import PAKBON_PROMPT, PAKBON_SCHEMA

ANTHROPIC_URL = "https://api.anthropic.com/v1/messages"
# Sonnet 5, gekozen op een meting en niet op gevoel (18 sep 2026). Op bon 10, de bon die het
# incident van 9 september veroorzaakte, las een blinde Sonnet-agent met deze prompt en dit
# voorbewerkte beeld 200 van de 200 velden goed; Opus 5 kwam op 197 (drie verzonnen
# colli-eenheden). Sonnet 5 neemt bovendien 2576 px in plaats van 1568 px en is goedkoper dan
# Sonnet 4.6. Een zwakker model is eerder afgevallen: Haiku ging namen gokken (Roomboter ->
# Broccoli). Nooit wisselen zonder score op de eval-set, zie de tripwires in het plan.
MODEL = "claude-sonnet-5"
# Beeldlimiet per model: tot en met Sonnet 4.6 kapt de API op 1568 px lange zijde, Sonnet 5
# en de Opus-modellen vanaf 4.7 nemen 2576 px (anderhalf keer zoveel pixels per bonregel).
# Groter versturen levert alleen bytes die het model zelf weggooit. Een onbekend model valt
# fail-closed terug op de laagste limiet: te klein is een slechtere lezing, te groot is een
# fout van de API.
MODEL_MAX_LANGE_ZIJDE: dict[str, int] = {
    "claude-sonnet-4-6": 1568,
    "claude-sonnet-5": 2576,
    "claude-opus-5": 2576,
}
LAAGSTE_MAX_LANGE_ZIJDE = 1568
MAX_LANGE_ZIJDE = MODEL_MAX_LANGE_ZIJDE.get(MODEL, LAAGSTE_MAX_LANGE_ZIJDE)
# Thinking deelt het token-budget met het antwoord, dus mag max_tokens niet krap zijn: een
# bon van 17 regels JSON plus denkwerk past niet in 4000.
MAX_TOKENS = 16000
# Denkdiepte. Een dichte tabel lezen is redeneerwerk: welke prijs hoort bij welke regel.
# "high" is de API-default en het punt waar kwaliteit en kosten in balans zijn; Sonnet 4.6
# kent low/medium/high/max (geen xhigh).
EFFORT = "high"
TIMEOUT_SECONDS = 120


class PakbonExtractError(Exception):
    """Pakbon kon niet door Claude gelezen worden (API/parse-fout); caller mag retryen."""


@dataclass(frozen=True)
class PakbonRegel:
    """Een gelezen pakbonregel (nog niet gekoppeld aan een Ingredient - dat is C5).

    ``inhoud_per_stuk``/``inhoud_eenheid`` (de "25kg" uit de naam) en ``prijs``/
    ``prijs_soort`` zijn meegelezen SUGGESTIES: de AI leest ze als ze er staan, rekent
    niets om en zet nooit zelf een nettogewicht. Afwezig/onleesbaar = None/"".

    De bon kent drie niveaus: ``hoeveelheid`` colli x ``stuks_per_colli`` stuks x
    ``inhoud_per_stuk`` inhoud (10 doos x 6 x 1 ltr = 60 liter). ``bedrag`` is de
    bedrag-kolom van de regel; die maakt de prijs eenduidig en is straks de rekencontrole.
    ``regel_soort`` scheidt producten van emballage en kosten. De huidige prompt (v1) leest
    deze drie nog niet, dus ze zijn optioneel: 4b vraagt ze pas op.
    """

    ruwe_naam: str
    hoeveelheid: float | None
    eenheid: str
    is_organic: bool
    zeker: bool
    inhoud_per_stuk: float | None = None
    inhoud_eenheid: str = ""
    prijs: float | None = None
    prijs_soort: str = ""
    stuks_per_colli: float | None = None
    bedrag: float | None = None
    regel_soort: str = ""


@dataclass(frozen=True)
class PakbonExtractie:
    """Het resultaat van het lezen van één pakbon.

    ``document_bio`` is een meegelezen SUGGESTIE op documentniveau: staat de pakbon-kop
    biologisch/BIO/SKAL/EKO, dan mag de normalisatie losse regels op bio zetten (nooit uit).

    ``ruw`` is wat het model letterlijk teruggaf, ongefilterd. Dat is de feedback-lus: naast
    de gecorrigeerde regels bewaart de worker de ruwe respons, zodat de foutmaat per veld
    meetbaar is. Ook bij ``leesbaar=False`` gevuld, want juist zo'n bon wil je nakijken.
    """

    leverancier: str | None
    leveringsdatum: str | None
    leesbaar: bool
    regels: list[PakbonRegel]
    document_bio: bool = False
    totaalbedrag: float | None = None
    ruw: dict[str, Any] = field(default_factory=dict)
    # De factuurdatum als die op het document staat; de intake gebruikt hem als leverdatum bij
    # een leverancier met ``leverdatum_bron = factuurdatum``.
    factuurdatum: str | None = None


class PakbonExtractClient(Protocol):
    """Een client met precies een methode, zodat tests hem triviaal kunnen mocken."""

    def extract(self, content: list[dict[str, Any]]) -> dict[str, Any]:
        """Stuur de content naar het model en geef de geparste JSON terug."""
        ...


class AnthropicPakbonExtractClient:
    """Productie-client: een Messages-API call via raw HTTP (geen SDK-dependency).

    De prompt en het output-schema zijn instelbaar, zodat de inkoopfactuur-extractie
    hetzelfde HTTP-pad gebruikt in plaats van een tweede kopie ervan.
    """

    def __init__(
        self,
        api_key: str,
        *,
        prompt: str = PAKBON_PROMPT,
        schema: dict[str, Any] | None = None,
    ) -> None:
        self._api_key = api_key
        self._prompt = prompt
        self._schema = schema if schema is not None else PAKBON_SCHEMA

    def extract(self, content: list[dict[str, Any]]) -> dict[str, Any]:
        try:
            resp = requests.post(
                ANTHROPIC_URL,
                headers={
                    "content-type": "application/json",
                    "x-api-key": self._api_key,
                    "anthropic-version": "2023-06-01",
                },
                json=build_request(content, prompt=self._prompt, schema=self._schema),
                timeout=TIMEOUT_SECONDS,
            )
            resp.raise_for_status()
        except requests.HTTPError as exc:
            raise PakbonExtractError(f"Claude-call mislukt: {_http_detail(exc)}") from exc
        except requests.RequestException as exc:
            raise PakbonExtractError(f"Claude-call mislukt: {type(exc).__name__}") from exc
        return extract_json(resp.json())


def build_request(
    content: list[dict[str, Any]],
    *,
    prompt: str = PAKBON_PROMPT,
    schema: dict[str, Any] | None = None,
    effort: str = EFFORT,
) -> dict[str, Any]:
    """Request met afgedwongen output-schema plus adaptive thinking.

    Het model mag nadenken bij het lezen van een dichte tabel: welke prijs bij welke regel
    hoort is redeneerwerk, geen overtypen. ``thinking: adaptive`` laat het model zelf bepalen
    hoe diep (``budget_tokens`` bestaat niet meer), en ``effort`` in ``output_config`` regelt
    de diepte naast het schema. Structured outputs werken naast thinking, dus het schema
    blijft afgedwongen.
    """
    return {
        "model": MODEL,
        "max_tokens": MAX_TOKENS,
        "system": prompt,
        "thinking": {"type": "adaptive"},
        "output_config": {
            "effort": effort,
            "format": {
                "type": "json_schema",
                "schema": schema if schema is not None else PAKBON_SCHEMA,
            },
        },
        "messages": [{"role": "user", "content": content}],
    }


def _http_detail(exc: requests.HTTPError) -> str:
    """HTTP-status + de ``error.message`` uit de respons (afgekapt), of de kale type-naam."""
    resp = exc.response
    if resp is None:
        return type(exc).__name__
    try:
        message = str(resp.json().get("error", {}).get("message", ""))[:200]
    except ValueError:
        message = (resp.text or "")[:200]
    return f"HTTP {resp.status_code} {message}".strip()


def extract_json(response: dict[str, Any]) -> dict[str, Any]:
    """Pak het eerste text-block (output_config garandeert geldige JSON) en parse het.

    Een thinking-block komt vóór het text-block en wordt overgeslagen. Defensief als
    vangnet: een refusal, een afgekapt antwoord (het denkwerk at het budget op) of een
    ontbrekend text-block is fail-closed, nooit een halve lezing.
    """
    if response.get("stop_reason") == "refusal":
        raise PakbonExtractError("Claude weigerde de pakbon te lezen (refusal).")
    if response.get("stop_reason") == "max_tokens":
        raise PakbonExtractError("Antwoord afgekapt op max_tokens; pakbon niet gelezen.")
    for block in response.get("content", []):
        if block.get("type") == "text":
            try:
                parsed: dict[str, Any] = json.loads(str(block.get("text", "")))
            except (json.JSONDecodeError, TypeError) as exc:
                raise PakbonExtractError(
                    f"Geen geldige JSON in Claude-respons: {type(exc).__name__}"
                ) from exc
            return parsed
    raise PakbonExtractError("Geen text-block in Claude-respons.")


def default_client(
    *, prompt: str = PAKBON_PROMPT, schema: dict[str, Any] | None = None
) -> AnthropicPakbonExtractClient:
    """Bouw de productie-client; fail-closed bij ontbrekende key (geen secrets loggen)."""
    api_key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
    if not api_key:
        raise PakbonExtractError("ANTHROPIC_API_KEY ontbreekt; pakbon-extractie fail-closed.")
    return AnthropicPakbonExtractClient(api_key, prompt=prompt, schema=schema)


def build_pakbon_content(foto_path: str | Path) -> list[dict[str, Any]]:
    """Bouw de user-content: het pakbon-beeld (of PDF) + een korte instructie.

    Een beeld gaat door ``voorbewerk`` (rechtop, staand, op ``MAX_LANGE_ZIJDE``) in plaats
    van als ruwe bestandsbytes; een PDF gaat ongewijzigd als document-block, want daar valt
    niets recht te zetten.
    """
    suffix = Path(foto_path).suffix.lower()
    if suffix == ".pdf":
        block: dict[str, Any] = dict(to_document_block(foto_path))
    else:
        bytes_ = voorbewerk(foto_path, max_lange_zijde=MAX_LANGE_ZIJDE)
        block = dict(to_image_block_from_bytes(bytes_, VOORBEWERKT_MEDIA_TYPE))
    return [block, {"type": "text", "text": "Lees deze pakbon en geef de regels."}]


def extract_pakbon(
    foto_path: str | Path, *, client: PakbonExtractClient | None = None
) -> PakbonExtractie:
    """Lees een pakbon-foto/scan en geef een gevalideerde ``PakbonExtractie``.

    Fail-closed: een onleesbare pakbon levert ``leesbaar=False`` + lege regels (geen
    verzonnen data). API/netwerkfouten propageren als ``PakbonExtractError`` zodat de
    caller kan retryen of de levering in de wachtrij kan laten staan.
    """
    client = client or default_client()
    try:
        content = build_pakbon_content(foto_path)
    except IngestError as exc:
        raise PakbonExtractError(str(exc)) from exc
    raw = client.extract(content)
    return _to_extractie(raw)


def _to_extractie(raw: dict[str, Any]) -> PakbonExtractie:
    """Map de (schema-afgedwongen) dict naar het typed resultaat; fail-closed bij onleesbaar."""
    leverancier = raw.get("leverancier")
    leveringsdatum = raw.get("leveringsdatum")
    if not bool(raw.get("leesbaar", False)):
        return PakbonExtractie(
            leverancier=leverancier,
            leveringsdatum=leveringsdatum,
            leesbaar=False,
            regels=[],
            ruw=raw,
            factuurdatum=raw.get("factuurdatum"),
        )
    regels = [_to_regel(r) for r in raw.get("regels", []) if isinstance(r, dict)]
    return PakbonExtractie(
        leverancier=leverancier,
        leveringsdatum=leveringsdatum,
        leesbaar=True,
        regels=regels,
        document_bio=bool(raw.get("document_bio", False)),
        totaalbedrag=_to_number(raw.get("totaalbedrag")),
        ruw=raw,
        factuurdatum=raw.get("factuurdatum"),
    )


def _to_number(value: Any) -> float | None:
    """Defensief: een echt getal-of-None (bool is geen getal hier)."""
    if isinstance(value, int | float) and not isinstance(value, bool):
        return float(value)
    return None


def _to_regel(raw: dict[str, Any]) -> PakbonRegel:
    """Map een ruwe regel-dict naar een ``PakbonRegel`` (defensief: getal-of-None).

    De inhoud-/prijs-velden zijn meegelezen suggesties (zie ``PakbonRegel``); afwezig of
    onleesbaar = None/"". Reken niets om - dat doet de bakker/leerlaag (C4/C5).
    """
    return PakbonRegel(
        ruwe_naam=str(raw.get("ruwe_naam") or "").strip(),
        hoeveelheid=_to_number(raw.get("hoeveelheid")),
        eenheid=str(raw.get("eenheid") or "").strip(),
        is_organic=bool(raw.get("is_organic", False)),
        zeker=bool(raw.get("zeker", False)),
        inhoud_per_stuk=_to_number(raw.get("inhoud_per_stuk")),
        inhoud_eenheid=str(raw.get("inhoud_eenheid") or "").strip(),
        prijs=_to_number(raw.get("prijs")),
        prijs_soort=str(raw.get("prijs_soort") or "").strip(),
        stuks_per_colli=_to_number(raw.get("stuks_per_colli")),
        bedrag=_to_number(raw.get("bedrag")),
        regel_soort=str(raw.get("regel_soort") or "").strip(),
    )
