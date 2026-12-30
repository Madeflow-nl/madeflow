"""MyParcel-adapter (docs/features/verzendkoppeling.md, sectie MyParcel).

Bron: developer.myparcel.nl/api-reference (nagelopen 5 okt 2026). Elke call gaat
door ``_request``: timeouts ``(5, 20)`` en bij 429 één nieuwe poging na hooguit 5 s,
zodat het slechtste geval (twee pogingen plus wachttijd) onder de Celery-soft-limit
van 45 s blijft. Bewust geen e-mail of telefoon van de klant in een heen-zending:
dan kan MyParcel de klant niet mailen. De API-key komt nooit in een log of fouttekst.
"""

from __future__ import annotations

import base64
import time
from collections.abc import Mapping
from io import BytesIO
from typing import Any
from urllib.parse import quote

import requests
from pypdf import PdfReader

from core.logging import get_logger
from integrations.vervoerders.base import (
    RetourAanvraag,
    Statusvertaling,
    VervoerderFout,
    VervoerderTijdelijkeFout,
    ZendingAanvraag,
    ZendingResultaat,
)
from integrations.vervoerders.myparcel_status import vertaal_myparcel_status

logger = get_logger(__name__)

BASIS_URL = "https://api.myparcel.nl"
TIMEOUT = (5, 20)
MAX_WACHT_429 = 5.0
POSTNL = 1
STANDAARD_LEVERING = 2
PACKAGE_TYPE = {"pakket": 1, "brievenbuspakje": 2}
CT_ZENDING = "application/vnd.shipment+json;charset=utf-8;version=1.1"
CT_RETOUR = "application/vnd.return_shipment+json;charset=utf-8"
CT_JSON = "application/json;charset=utf-8"
POSTNL_TRACK_URL = "https://postnl.nl/tracktrace/?B={barcode}&P={postcode}&D=NL&T=C"
_KEY_FOUT = "De API-key klopt niet. Maak in je MyParcel-account een nieuwe key en vul die hier in."
_WEIGER = "MyParcel weigert dit."
# Bij het label vraagt de adapter om een PDF; een weigering komt dan zonder uitleg terug. In de
# praktijk (27 okt 2026) was dat een account op vooruitbetalen met een onbetaalde zending.
_LABEL_WEIGER = (
    "MyParcel geeft het label niet vrij. Staat de zending in je MyParcel-account op "
    '"Nog niet betaald"? Betaal hem daar en probeer het daarna opnieuw.'
)


_MULTI_COLLO_WEIGER = (
    "Meer pakketten in één zending kan alleen voor een pakket naar Nederland of België. "
    "Maak de extra labels in je MyParcel-account."
)


def _paginas(pdf: bytes) -> int:
    try:
        return len(PdfReader(BytesIO(pdf)).pages)
    except Exception:  # noqa: BLE001 - kapotte PDF telt als nog geen label
        return 0


def _melding(response: requests.Response) -> str:
    """De foutmelding van MyParcel in gewone taal, zonder de request zelf."""
    try:
        body = response.json()
    except ValueError:
        return ""
    fouten = body.get("errors") if isinstance(body, dict) else None
    if isinstance(fouten, list) and fouten and isinstance(fouten[0], dict):
        return str(fouten[0].get("message") or fouten[0].get("human") or "")[:200]
    return str(body.get("message", ""))[:200] if isinstance(body, dict) else ""


class MyParcelAdapter:
    def __init__(self, api_key: str) -> None:
        if not api_key:
            raise VervoerderFout("Vul een API-key in.")
        self._auth = "bearer " + base64.b64encode(api_key.encode()).decode()

    def _request(
        self,
        methode: str,
        pad: str,
        *,
        content_type: str = CT_JSON,
        accept: str = CT_JSON,
        weiger_tekst: str = _WEIGER,
        **kwargs: Any,
    ) -> requests.Response:
        headers = {
            "Authorization": self._auth,
            "User-Agent": "MadeFlow/1.0 CustomApiCall/2",
            "Content-Type": content_type,
            "Accept": accept,
        }
        for poging in (1, 2):
            try:
                response = requests.request(
                    methode, BASIS_URL + pad, headers=headers, timeout=TIMEOUT, **kwargs
                )
            except requests.RequestException as exc:
                logger.warning(
                    "myparcel_onbereikbaar", extra={"pad": pad, "fout": type(exc).__name__}
                )
                raise VervoerderTijdelijkeFout("MyParcel is even niet bereikbaar.") from None
            if response.status_code == 429 and poging == 1:
                try:
                    wacht = float(response.headers.get("Retry-After", "1"))
                except ValueError:
                    wacht = 1.0
                time.sleep(min(max(wacht, 0.0), MAX_WACHT_429))
                continue
            return self._controleer(response, pad, weiger_tekst)
        raise AssertionError("onbereikbaar")  # pragma: no cover

    @staticmethod
    def _controleer(
        response: requests.Response, pad: str, weiger_tekst: str = _WEIGER
    ) -> requests.Response:
        code = response.status_code
        if code < 400:
            return response
        logger.warning("myparcel_fout", extra={"pad": pad, "status": code})
        if code == 429 or code >= 500:
            raise VervoerderTijdelijkeFout("MyParcel is even te druk of niet bereikbaar.")
        if code in (401, 403):
            raise VervoerderFout(_KEY_FOUT)
        melding = _melding(response)
        raise VervoerderFout(f"MyParcel weigert dit: {melding}" if melding else weiger_tekst)

    def _zoek_op_referentie(self, referentie: str) -> str | None:
        data = self._request(
            "GET", "/shipments", params={"reference_identifier": referentie}
        ).json()
        zendingen = (data.get("data") or {}).get("shipments") or []
        # Bij multi collo kopieert MyParcel de gegevens van de hoofdzending naar de extra
        # pakketten (mogelijk ook de referentie): adopteer altijd de hoofdzending.
        hoofd = [z for z in zendingen if not z.get("multi_collo_main_shipment_id")] or [
            z for z in zendingen if z.get("multi_collo_main_shipment_id") == z.get("id")
        ]
        if hoofd:
            return str(hoofd[0]["id"])
        if zendingen:
            return str(zendingen[0]["multi_collo_main_shipment_id"])
        return None

    @staticmethod
    def _eerste_id(response: requests.Response) -> str:
        try:
            return str(response.json()["data"]["ids"][0]["id"])
        except (ValueError, KeyError, IndexError, TypeError):
            raise VervoerderTijdelijkeFout("MyParcel gaf geen zending-id terug.") from None

    def maak_zending(self, aanvraag: ZendingAanvraag) -> ZendingResultaat:
        bestaand = self._zoek_op_referentie(aanvraag.referentie)
        if bestaand:
            return ZendingResultaat(extern_id=bestaand, barcode="", track_url="")
        if aanvraag.soort not in PACKAGE_TYPE:
            raise VervoerderFout(f"Onbekende verzendsoort: {aanvraag.soort}")
        if aanvraag.colli > 1 and (aanvraag.soort != "pakket" or aanvraag.land not in ("NL", "BE")):
            # PostNL kent multi collo alleen voor pakketten binnen Nederland (en België).
            raise VervoerderFout(_MULTI_COLLO_WEIGER)
        zending = {
            "reference_identifier": aanvraag.referentie,
            "carrier": POSTNL,
            "recipient": {
                "cc": aanvraag.land,
                "postal_code": aanvraag.postcode,
                "city": aanvraag.plaats,
                "street": aanvraag.straat,
                "number": aanvraag.huisnummer,
                "number_suffix": aanvraag.toevoeging,
                "person": aanvraag.naam[:40],
            },
            "options": {
                "package_type": PACKAGE_TYPE[aanvraag.soort],
                "delivery_type": STANDAARD_LEVERING,
                "label_description": aanvraag.omschrijving[:45],
            },
        }
        if aanvraag.colli > 1:
            # Multi collo: lege objecten, MyParcel kopieert adres en opties van de hoofdzending.
            zending["secondary_shipments"] = [{} for _ in range(aanvraag.colli - 1)]
        response = self._request(
            "POST", "/shipments", content_type=CT_ZENDING, json={"data": {"shipments": [zending]}}
        )
        return ZendingResultaat(extern_id=self._eerste_id(response), barcode="", track_url="")

    def _alle_ids(self, extern_id: str, colli: int) -> list[str]:
        """Hoofdzending plus de extra pakketten van een multi collo-zending."""
        if colli <= 1:
            return [extern_id]
        data = self._request("GET", f"/shipments/{quote(extern_id, safe='')}").json()
        zendingen = (data.get("data") or {}).get("shipments") or []
        extra = (zendingen[0].get("secondary_shipments") or []) if zendingen else []
        ids = [str(z["id"]) for z in extra if isinstance(z, dict) and z.get("id")]
        if len(ids) < colli - 1:
            raise VervoerderTijdelijkeFout("MyParcel heeft nog niet alle pakketten aangemaakt.")
        return [extern_id, *ids[: colli - 1]]

    def _label(self, ids: list[str]) -> bytes:
        response = self._request(
            "GET",
            "/shipment_labels/" + ";".join(quote(i, safe="") for i in ids),
            accept="application/pdf",
            weiger_tekst=_LABEL_WEIGER,
            params={"format": "A6"},
        )
        if not response.content.startswith(b"%PDF"):
            raise VervoerderTijdelijkeFout("MyParcel gaf (nog) geen label als PDF.")
        return response.content

    def haal_label(self, extern_id: str, colli: int = 1) -> bytes:
        """Het label op A6; bij meer pakketten één PDF met een pagina per pakket.

        Volgens de API-docs (6.F.1) maakt het label van een multi collo-zending de labels
        van alle pakketten. Geeft de hoofdzending alleen niet genoeg pagina's, dan vragen
        we de labels op met alle zending-ids (puntkomma, zelfde PDF). Minder pagina's dan
        pakketten: tijdelijke fout, nooit een half label opslaan.
        """
        pdf = self._label([extern_id])
        if colli <= 1 or _paginas(pdf) >= colli:
            return pdf
        pdf = self._label(self._alle_ids(extern_id, colli))
        if _paginas(pdf) < colli:
            raise VervoerderTijdelijkeFout("MyParcel gaf nog niet alle labels.")
        return pdf

    def maak_retour(self, aanvraag: RetourAanvraag) -> ZendingResultaat:
        # Niet zeker of MyParcel reference_identifier bij een retour bewaart (de docs tonen
        # het alleen bij heen-zendingen); verifiëren in de echte test (verzendkoppeling.md).
        if aanvraag.referentie:
            bestaand = self._zoek_op_referentie(aanvraag.referentie)
            if bestaand:
                return ZendingResultaat(extern_id=bestaand, barcode="", track_url="")
        retour = {
            "parent": int(aanvraag.parent_extern_id),
            "reference_identifier": aanvraag.referentie or None,
            "carrier": POSTNL,
            "name": aanvraag.naam[:40],
            "email": aanvraag.email,
            "options": {"package_type": PACKAGE_TYPE["pakket"]},
        }
        response = self._request(
            "POST",
            "/shipments",
            content_type=CT_RETOUR,
            json={"data": {"return_shipments": [retour]}},
        )
        return ZendingResultaat(extern_id=self._eerste_id(response), barcode="", track_url="")

    def vertaal_status(
        self, gebeurtenis: Mapping[str, Any], postcode: str
    ) -> Statusvertaling | None:
        try:
            status = vertaal_myparcel_status(int(gebeurtenis.get("status", 0) or 0))
        except (TypeError, ValueError):
            return None
        if status is None:
            return None
        barcode = str(gebeurtenis.get("barcode") or "")
        track_url = (
            POSTNL_TRACK_URL.format(
                barcode=quote(barcode), postcode=quote(postcode.replace(" ", ""))
            )
            if barcode
            else ""
        )
        return Statusvertaling(status=status, barcode=barcode, track_url=track_url)

    def controleer_verbinding(self) -> None:
        self._request("GET", "/shipments", params={"size": 1})

    def registreer_webhook(self, url: str) -> None:
        """Abonneer ``url`` op statuswijzigingen; idempotent (bestaat hij al, dan niets)."""
        data = self._request("GET", "/webhook_subscriptions").json()
        bestaande = (data.get("data") or {}).get("webhook_subscriptions") or []
        if any(
            s.get("hook") == "shipment_status_change" and s.get("url") == url for s in bestaande
        ):
            return
        abonnement = {"hook": "shipment_status_change", "url": url}
        self._request(
            "POST", "/webhook_subscriptions", json={"data": {"webhook_subscriptions": [abonnement]}}
        )
