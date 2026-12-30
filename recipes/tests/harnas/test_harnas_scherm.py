"""Schermharnas: het echte receptscherm tegen de echte views, per receptvorm (ADR-0027).

Traag (tien tot veertig minuten) en daarom alleen met ``HARNAS_SCHERM=1``. Bouwt de
vormenbibliotheek in de testdatabase, start een kleine doorgever naar de Django-views (ingelogde
testclient) en laat Playwright het receptscherm laden. Per vorm vijf proeven:

- ``laden``: toont het scherm bij openen wat productie afweegt;
- ``opslag``: verandert opslaan zonder wijziging de database of het scherm;
- ``regel``: klopt het scherm nog na één gewijzigde regel en opslaan;
- ``voorbeeld``: stond er na die opslag wat de bakker vóór het opslaan zag;
- ``bijvangst``: veranderde die opslag in de database iets buiten de getypte regel (het
  percentage van een andere regel, of een koppeling). Bij een variant op slot typt de proef een
  percentage, want daar is het gewicht alleen-lezen.

``HARNAS_REKENBLAD=1`` zet voor de bakkerij het rekenblad aan. ``HARNAS_ALLEEN`` (namen met
komma's) meet een deel, ``HARNAS_METEN=1`` meet alles zonder de lijst te toetsen (om hem te
vullen). De uitkomst gaat naar
``HARNAS_UIT`` (map) en wordt vergeleken met ``scherm_verwacht_rood.txt``: een regel per geval,
``<stand> <proef> <vorm>`` met stand ``uit`` of ``aan``. De lijst mag alleen krimpen.
"""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
import time
import traceback
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

from django.conf import settings
from django.db import transaction
from django.test import tag

from core.test_base import MadeFlowTestCase
from recipes.models import Recipe
from recipes.services.calc.rekenwijze import leg_rekenwijze_vast
from recipes.tests.harnas.hulp import productie, staat
from recipes.tests.harnas.vormen import bouw_internet, bouw_vormen

POORT = 8137
LIJST = Path(__file__).with_name("scherm_verwacht_rood.txt")


def _lijst(stand: str) -> set[tuple[str, str]]:
    uit: set[tuple[str, str]] = set()
    for regel in LIJST.read_text().splitlines():
        delen = regel.strip().split(" ", 2)
        if len(delen) == 3 and not regel.startswith("#") and delen[0] == stand:
            uit.add((delen[1], delen[2]))
    return uit


def _wijkt_af(vergelijking: dict[str, Any] | None) -> bool:
    return bool(vergelijking and vergelijking.get("afwijkingen"))


def _rood_bij_laden(r: dict[str, Any]) -> bool:
    laden = r["laden"]
    return _wijkt_af(laden["engine_vs_db"]) or _wijkt_af(laden["kaart_vs_db"])


def _rood_bij_opslag(r: dict[str, Any]) -> bool:
    rondje = r["roundtrip"]
    return bool(
        rondje["opslag1"] or rondje["opslag2"] or _wijkt_af(rondje["scherm_na_opslag_vs_db"])
    )


def _rood_bij_regel(r: dict[str, Any]) -> bool:
    regel = r["regel"]
    return bool(
        _wijkt_af(regel["engine_vs_db"]) or _wijkt_af(regel["kaart_vs_db"]) or regel["opslag2"]
    )


def _rood_bij_voorbeeld(r: dict[str, Any]) -> bool:
    regel = r["regel"]
    return bool(regel.get("gewijzigd")) and _verschilt(regel["getypt"], regel["na_opslag"])


def _rood_bij_bijvangst(r: dict[str, Any]) -> bool:
    return bool(r["regel"].get("bijvangst"))


PROEVEN = {
    "laden": _rood_bij_laden,
    "opslag": _rood_bij_opslag,
    "regel": _rood_bij_regel,
    "voorbeeld": _rood_bij_voorbeeld,
    "bijvangst": _rood_bij_bijvangst,
}


def beoordeel(resultaten: dict[str, Any]) -> set[tuple[str, str]]:
    """De (proef, vorm)-paren die rood zijn in de uitkomst van het schermharnas."""
    rood: set[tuple[str, str]] = set()
    for naam, r in resultaten.items():
        if "uitzondering" in r or not r.get("rust"):
            rood.add(("fout", naam))
            continue
        rood.update((proef, naam) for proef, is_rood in PROEVEN.items() if is_rood(r))
    return rood


def _verschilt(links: dict[str, float], rechts: dict[str, float]) -> bool:
    """Wijken twee standen van het scherm af (meer dan 0,6 g en meer dan 0,3% per ingrediënt)?"""
    for naam in set(links) | set(rechts):
        a, b = links.get(naam, 0.0), rechts.get(naam, 0.0)
        if abs(a - b) > max(0.6, 0.003 * max(a, b)):
            return True
    return False


@tag("harnas-scherm")
class HarnasSchermTests(MadeFlowTestCase):
    def test_scherm_tegen_productie(self) -> None:  # noqa: PLR0915
        if os.environ.get("HARNAS_SCHERM") != "1":
            self.skipTest("alleen met HARNAS_SCHERM=1")
        uit = Path(os.environ.get("HARNAS_UIT") or tempfile.mkdtemp(prefix="harnas-scherm-"))
        uit.mkdir(parents=True, exist_ok=True)
        rekenblad_aan = os.environ.get("HARNAS_REKENBLAD") == "1"
        self.tenant.recept_rekenblad_aan = rekenblad_aan
        self.tenant.save(update_fields=["recept_rekenblad_aan"])
        vormen = {**bouw_vormen(self.tenant), **bouw_internet(self.tenant)}
        # Zoals de datamigratie en elke schrijfactie doen: de rekenwijze volgt de rijen. Zonder
        # dit is geen enkel harnasrecept eenduidig en neemt het scherm het rekenblad nergens over.
        for opgeslagen in Recipe.objects.filter(tenant=self.tenant):
            leg_rekenwijze_vast(opgeslagen)
        test = self
        savepoints: dict[str, Any] = {}
        klaar = {"klaar": False}
        config = {
            "default_production_loss": float(self.tenant.default_production_loss),
            "default_bake_loss": float(self.tenant.default_bake_loss),
            "default_input_mode": self.tenant.default_input_mode,
        }

        def recept(naam: str) -> Recipe:
            return Recipe.objects.get(pk=vormen[naam].pk)

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a: Any) -> None:
                pass

            def _stuur(self, status: int, data: bytes, ct: str = "application/json") -> None:
                self.send_response(status)
                self.send_header("Content-Type", ct)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def _json(self, obj: Any, status: int = 200) -> None:
                self._stuur(status, json.dumps(obj, default=str).encode())

            def do_GET(self) -> None:  # noqa: N802
                self._doe("GET")

            def do_POST(self) -> None:  # noqa: N802
                self._doe("POST")

            def _doe(self, methode: str) -> None:
                url = urlparse(self.path)
                lengte = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(lengte) if lengte else b""
                delen = url.path.split("/")
                naam = unquote(delen[2]) if len(delen) > 2 else ""
                try:
                    if url.path == "/vormen":
                        lijst = [{"naam": n, "id": r.pk} for n, r in vormen.items()]
                        self._json({"vormen": lijst, "config": config})
                    elif url.path == "/einde":
                        klaar["klaar"] = True
                        self._json({"ok": True})
                    elif url.path.startswith("/db/"):
                        r = recept(naam)
                        q = parse_qs(url.query).get("q", [None])[0]
                        if q:
                            r.default_quantity = int(q)
                        self._json(
                            {
                                "per_ingredient": productie(r),
                                "final_weight": str(r.final_weight),
                            }
                        )
                    elif url.path.startswith("/snap/"):
                        savepoints[naam] = transaction.savepoint()
                        self._json({"staat": staat(recept(naam))})
                    elif url.path.startswith("/staat/"):
                        self._json({"staat": staat(recept(naam))})
                    elif url.path.startswith("/terug/"):
                        na = staat(recept(naam))
                        transaction.savepoint_rollback(savepoints.pop(naam))
                        self._json({"staat": na})
                    elif url.path.startswith("/recipes/api/"):
                        pad = url.path + (("?" + url.query) if url.query else "")
                        if methode == "GET":
                            resp = test.client.get(pad)
                        else:
                            resp = test.client.post(
                                pad, data=body or b"{}", content_type="application/json"
                            )
                        soort = resp.get("Content-Type", "application/json")
                        self._stuur(resp.status_code, resp.content, soort)
                    else:
                        self._json({"error": "onbekend"}, 404)
                except Exception as exc:  # noqa: BLE001
                    self._json({"error": repr(exc), "tb": traceback.format_exc()}, 500)

        server = HTTPServer(("127.0.0.1", POORT), H)
        server.timeout = 0.5
        omgeving = {**os.environ, "HARNAS_POORT": str(POORT), "HARNAS_UIT": str(uit)}
        with open(uit / "playwright.log", "w") as log:
            proces = subprocess.Popen(  # noqa: S603
                [  # noqa: S607
                    "npx",
                    "--no-install",
                    "playwright",
                    "test",
                    "--config=tests-browser/harnas/pw.config.js",
                ],
                cwd=str(settings.BASE_DIR),
                env=omgeving,
                stdout=log,
                stderr=subprocess.STDOUT,
            )
            begin = time.time()
            while not klaar["klaar"] and proces.poll() is None and time.time() - begin < 5500:
                server.handle_request()
            try:
                proces.wait(timeout=30)
            except subprocess.TimeoutExpired:
                proces.kill()
        server.server_close()

        resultaten: dict[str, Any] = json.loads((uit / "resultaten.json").read_text())
        alleen = os.environ.get("HARNAS_ALLEEN")
        rood = beoordeel(resultaten)
        (uit / "rood.txt").write_text(
            "".join(f"{proef} {naam}\n" for proef, naam in sorted(rood, key=lambda x: (x[1], x[0])))
        )
        if alleen or os.environ.get("HARNAS_METEN") == "1":
            return  # deelrun of meetrun: alleen meten, de lijst geldt voor de volle run
        self.assertEqual(len(resultaten), len(vormen))
        lijst = _lijst("aan" if rekenblad_aan else "uit")
        self.assertEqual(sorted(rood - lijst), [], "rood buiten scherm_verwacht_rood.txt")
        self.assertEqual(sorted(lijst - rood), [], "groen geworden: haal van de lijst")
