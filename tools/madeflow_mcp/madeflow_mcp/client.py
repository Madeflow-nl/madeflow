"""HTTP-kant van madeflow-mcp: configuratie, sleutel uit de keyring en de API-aanroepen.

Alleen de standaardbibliotheek voor HTTP. De sleutel komt nooit in een foutmelding, log of
configbestand: hij staat in de systeem-keyring (op macOS de Keychain) onder dienst
``madeflow-mcp`` en het backoffice-adres als gebruikersnaam. Het profiel ``inkoop``
(``MADEFLOW_MCP_PROFIEL``) gebruikt een eigen dienst ``madeflow-mcp-inkoop``, zodat de
onbewaakte inkoopsleutel nooit de gewone sleutel is (ADR-0019 Regel 8). Een bon gaat alleen
uit de map in ``MADEFLOW_MCP_BONNENMAP``; de client opent niets daarbuiten.
"""

from __future__ import annotations

import json
import os
import tomllib
import urllib.error
import urllib.parse
import urllib.request
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

KEYRING_DIENST = "madeflow-mcp"
PROFIELEN = {"": KEYRING_DIENST, "inkoop": "madeflow-mcp-inkoop"}
MAX_BON_BYTES = 25 * 1024 * 1024
CONFIG_PAD = Path.home() / ".config" / "madeflow-mcp" / "config.toml"
LOKAAL = {"localhost", "127.0.0.1", "::1"}
# Eigen user-agent: Cloudflare weigert de standaard "Python-urllib" (fout 1010, E2E 19 nov 2026).
USER_AGENT = "madeflow-mcp/0.1"


class ConfigFout(RuntimeError):
    """Configuratie of sleutel ontbreekt of is onveilig; de server start niet."""


class ApiFout(RuntimeError):
    """Nette fout voor de AI-assistent, zonder sleutel of interne details."""


@dataclass(frozen=True)
class Config:
    adres: str
    sleutel: str = field(repr=False)
    profiel: str = ""
    bonnenmap: Path | None = None


def controleer_adres(adres: str) -> str:
    """Alleen https, behalve voor een lokale ontwikkelserver."""
    adres = adres.strip().rstrip("/")
    deel = urllib.parse.urlsplit(adres)
    if not deel.hostname or deel.path not in ("", "/") or deel.query:
        raise ConfigFout(
            "Geef alleen het backoffice-adres op, bijvoorbeeld https://backoffice.bakkerij.nl"
        )
    if deel.scheme != "https" and not (deel.scheme == "http" and deel.hostname in LOKAAL):
        raise ConfigFout("Het backoffice-adres moet met https:// beginnen.")
    return adres


def laad_config(
    *,
    omgeving: dict[str, str] | None = None,
    config_pad: Path = CONFIG_PAD,
    keyring_get: Callable[[str, str], str | None] | None = None,
) -> Config:
    """Adres uit ``MADEFLOW_MCP_ADRES`` of het configbestand, sleutel uit de keyring."""
    env = os.environ if omgeving is None else omgeving
    adres = env.get("MADEFLOW_MCP_ADRES", "")
    if not adres and config_pad.is_file():
        adres = str(tomllib.loads(config_pad.read_text(encoding="utf-8")).get("adres", ""))
    if not adres:
        raise ConfigFout(
            f"Geen backoffice-adres. Zet MADEFLOW_MCP_ADRES of 'adres' in {config_pad}."
        )
    adres = controleer_adres(adres)
    profiel = env.get("MADEFLOW_MCP_PROFIEL", "").strip()
    if profiel not in PROFIELEN:
        raise ConfigFout(f"Onbekend profiel '{profiel}'; kies 'inkoop' of laat het leeg.")
    dienst = PROFIELEN[profiel]
    if keyring_get is None:
        import keyring

        keyring_get = keyring.get_password
    sleutel = keyring_get(dienst, adres)
    if not sleutel or not sleutel.startswith("mfa_"):
        raise ConfigFout(
            f"Geen sleutel in de keyring voor {adres}. Maak er een op de kaart Agent-toegang en zet hem met: "
            f"keyring set {dienst} {adres}"
        )
    map_tekst = env.get("MADEFLOW_MCP_BONNENMAP", "")
    bonnenmap = Path(map_tekst).expanduser().resolve() if map_tekst else None
    if bonnenmap is not None and not bonnenmap.is_dir():
        raise ConfigFout(f"De bonnenmap {bonnenmap} bestaat niet.")
    return Config(adres=adres, sleutel=sleutel, profiel=profiel, bonnenmap=bonnenmap)


def kies_bon(bonnenmap: Path | None, pad: str) -> Path:
    """Het bonbestand, alleen als het een PDF binnen de bonnenmap is (na symlinks en ``..``)."""
    if bonnenmap is None:
        raise ApiFout("Er is geen bonnenmap ingesteld (MADEFLOW_MCP_BONNENMAP).")
    bestand = (bonnenmap / pad).resolve()
    if not bestand.is_relative_to(bonnenmap) or not bestand.is_file():
        raise ApiFout("Alleen een bestaand bestand in de bonnenmap.")
    if bestand.suffix.lower() != ".pdf":
        raise ApiFout("Alleen een PDF.")
    if bestand.stat().st_size > MAX_BON_BYTES:
        raise ApiFout("De PDF is groter dan 25 MB.")
    return bestand


def _multipart(veld: str, bestand: Path) -> tuple[bytes, str]:
    grens = uuid.uuid4().hex
    kop = (
        f'--{grens}\r\nContent-Disposition: form-data; name="{veld}"; filename="bon.pdf"\r\n'
        "Content-Type: application/pdf\r\n\r\n"
    ).encode()
    return kop + bestand.read_bytes() + f"\r\n--{grens}--\r\n".encode(), grens


Opener = Callable[[urllib.request.Request, float], Any]


def _standaard_opener(request: urllib.request.Request, timeout: float) -> Any:
    return urllib.request.urlopen(request, timeout=timeout)  # noqa: S310 - adres gecontroleerd


class AgentClient:
    """Dunne client: één methode per agent-route."""

    def __init__(self, config: Config, opener: Opener = _standaard_opener) -> None:
        self._config = config
        self._open = opener

    def _vraag(
        self,
        methode: str,
        pad: str,
        query: dict[str, str] | None = None,
        body: Any = None,
        *,
        bestand: Path | None = None,
    ) -> Any:
        url = f"{self._config.adres}/api/v1/agent/{pad}"
        schoon = {k: v for k, v in (query or {}).items() if v}
        if schoon:
            url += "?" + urllib.parse.urlencode(schoon)
        data = json.dumps(body).encode("utf-8") if body is not None else None
        soort = "application/json"
        if bestand is not None:
            data, grens = _multipart("foto", bestand)
            soort = f"multipart/form-data; boundary={grens}"
        request = urllib.request.Request(  # noqa: S310 - adres via controleer_adres (https)
            url, data=data, method=methode
        )
        request.add_header("Authorization", f"Agent {self._config.sleutel}")
        request.add_header("Accept", "application/json")
        request.add_header("User-Agent", USER_AGENT)
        if data is not None:
            request.add_header("Content-Type", soort)
        try:
            with self._open(request, 60.0 if bestand else 20.0) as antwoord:
                return json.loads(antwoord.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            raise ApiFout(_foutzin(exc.code, exc.read())) from None
        except (urllib.error.URLError, TimeoutError, OSError):
            raise ApiFout("De backoffice is niet bereikbaar.") from None

    def ping(self) -> Any:
        return self._vraag("GET", "ping/")

    def ontgrendel(self, code: str) -> Any:
        return self._vraag("POST", "ontgrendel/", body={"code": code})

    def beheer_lees(self, tool: str, params: dict[str, Any]) -> Any:
        return self._vraag("POST", "beheer/lees/", body={"tool": tool, "params": params})

    def beheer_actie(self, tool: str, params: dict[str, Any]) -> Any:
        return self._vraag("POST", "beheer/actie/", body={"tool": tool, "params": params})

    def beheer_uitvoeren(self, voorstel_id: int) -> Any:
        return self._vraag("POST", f"beheer/voorstellen/{int(voorstel_id)}/uitvoeren/")

    def bestellingen_zoeken(self, tekst: str = "", van: str = "", tot: str = "") -> Any:
        return self._vraag("GET", "bestellingen/", {"tekst": tekst, "van": van, "tot": tot})

    def bestelling_lezen(self, bestelnummer: str) -> Any:
        return self._vraag("GET", f"bestellingen/{urllib.parse.quote(bestelnummer, safe='')}/")

    def producten_zoeken(self, tekst: str = "", bestelnummer: str = "") -> Any:
        return self._vraag("GET", "producten/", {"tekst": tekst, "bestelnummer": bestelnummer})

    def regel_voorstel(
        self,
        bestelnummer: str,
        product_id: int,
        aantal: int,
        overrulen: bool = False,
        reden: str = "",
    ) -> Any:
        body = {"bestelnummer": bestelnummer, "product_id": product_id, "aantal": aantal}
        return self._vraag("POST", "voorstellen/", body=_met_overrulen(body, overrulen, reden))

    def aantal_voorstel(
        self,
        bestelnummer: str,
        regel_id: int,
        aantal: int,
        overrulen: bool = False,
        reden: str = "",
    ) -> Any:
        body = {"bestelnummer": bestelnummer, "regel_id": regel_id, "aantal": aantal}
        return self._vraag("POST", "voorstellen/", body=_met_overrulen(body, overrulen, reden))

    def voorstel_uitvoeren(self, voorstel_id: int) -> Any:
        return self._vraag("POST", f"voorstellen/{int(voorstel_id)}/uitvoeren/", body={})

    # Inkoop (profiel ``inkoop``, ADR-0019 Regel 8).

    def leveringen_zoeken(
        self, leverancier: str = "", van: str = "", tot: str = "", status: str = ""
    ) -> Any:
        query = {"leverancier": leverancier, "van": van, "tot": tot, "status": status}
        return self._vraag("GET", "inkoop/leveringen/", query)

    def levering_lezen(self, levering_id: int) -> Any:
        return self._vraag("GET", f"inkoop/leveringen/{int(levering_id)}/")

    def ingredienten_zoeken(self, tekst: str) -> Any:
        return self._vraag("GET", "inkoop/ingredienten/", {"tekst": tekst})

    def bon_aanbieden(self, pad: str) -> Any:
        bestand = kies_bon(self._config.bonnenmap, pad)
        return self._vraag("POST", "inkoop/bonnen/", bestand=bestand)

    def levering_herlezen(self, levering_id: int) -> Any:
        return self._vraag("POST", f"inkoop/leveringen/{int(levering_id)}/herlezen/", body={})

    def levering_annuleren(self, levering_id: int) -> Any:
        return self._vraag("POST", f"inkoop/leveringen/{int(levering_id)}/annuleren/", body={})

    def regel_koppelen(
        self,
        levering_id: int,
        regel_id: int,
        ingredient_id: int,
        inhoud_per_stuk: str | None = None,
        inhoud_eenheid: str = "",
        stuks_per_colli: str | None = None,
    ) -> Any:
        velden = {"inhoud_per_stuk": inhoud_per_stuk, "stuks_per_colli": stuks_per_colli}
        body = {"ingredient_id": ingredient_id, "inhoud_eenheid": inhoud_eenheid}
        body.update({k: v for k, v in velden.items() if v is not None})
        pad = f"inkoop/leveringen/{int(levering_id)}/regels/{int(regel_id)}/koppelen/"
        return self._vraag("POST", pad, body=body)

    def levering_handmatig(
        self, leverancier: str, leveringsdatum: str, regels: list[dict[str, Any]]
    ) -> Any:
        body = {"leverancier": leverancier, "leveringsdatum": leveringsdatum, "regels": regels}
        return self._vraag("POST", "inkoop/handmatig/", body=body)

    def levering_bevestigen(self, levering_id: int, verwacht: list[dict[str, Any]]) -> Any:
        pad = f"inkoop/leveringen/{int(levering_id)}/bevestigen/"
        return self._vraag("POST", pad, body={"verwacht": verwacht})


def _met_overrulen(body: dict[str, Any], overrulen: bool, reden: str) -> dict[str, Any]:
    if overrulen:
        body.update(overrulen=True, reden=reden)
    return body


def _foutzin(status: int, inhoud: bytes) -> str:
    vast = {
        401: "De sleutel werkt niet (ingetrokken, verlopen of onbekend).",
        403: "Deze sleutel heeft daar geen recht op.",
        404: "Niet gevonden, of agent-toegang staat uit bij deze bakkerij.",
        429: "Te veel verzoeken; probeer het over een minuut opnieuw.",
    }
    if status == 403:
        return _servermelding(inhoud) or vast[403]
    if status in vast:
        return vast[status]
    if status in (400, 409, 410):
        try:
            inhoud_json = json.loads(inhoud.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return "Geweigerd door de backoffice."
        melding = inhoud_json.get("fout") if isinstance(inhoud_json, dict) else None
        redenen = inhoud_json.get("redenen") if isinstance(inhoud_json, dict) else None
        if melding and isinstance(redenen, list):
            melding = f"{melding} " + " ".join(str(r) for r in redenen)
        return str(melding or f"Ongeldige invoer: {inhoud_json}")[:1500]
    return f"De backoffice gaf een fout ({status})."


def _servermelding(inhoud: bytes) -> str:
    """De korte reden die de backoffice bij een 403 meegeeft ("Sleutel op slot: ..."), anders leeg.

    Zo ziet de gebruiker het verschil tussen een sleutel op slot en een sleutel zonder recht.
    """
    try:
        inhoud_json = json.loads(inhoud.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return ""
    if not isinstance(inhoud_json, dict):
        return ""
    melding = inhoud_json.get("fout") or inhoud_json.get("detail")
    return melding[:300] if isinstance(melding, str) else ""
