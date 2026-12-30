"""Tests van madeflow-mcp zonder netwerk en zonder Django.

Draaien: cd tools/madeflow_mcp && python -m unittest tests/test_client.py
"""

from __future__ import annotations

import io
import json
import tempfile
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from madeflow_mcp.client import (
    AgentClient,
    ApiFout,
    Config,
    ConfigFout,
    controleer_adres,
    kies_bon,
    laad_config,
)

GEHEIM = "mfa_" + "s" * 43


class _Antwoord(io.BytesIO):
    def __enter__(self) -> _Antwoord:
        return self

    def __exit__(self, *args: object) -> None:
        return None


class ConfigTests(unittest.TestCase):
    def test_zonder_adres_start_hij_niet(self) -> None:
        with self.assertRaises(ConfigFout):
            laad_config(
                omgeving={}, config_pad=Path("/bestaat/niet"), keyring_get=lambda d, a: GEHEIM
            )

    def test_zonder_sleutel_start_hij_niet(self) -> None:
        with self.assertRaises(ConfigFout):
            laad_config(
                omgeving={"MADEFLOW_MCP_ADRES": "https://bo.voorbeeld.test"},
                keyring_get=lambda d, a: None,
            )

    def test_http_alleen_lokaal(self) -> None:
        with self.assertRaises(ConfigFout):
            controleer_adres("http://bo.voorbeeld.test")
        self.assertEqual(controleer_adres("http://127.0.0.1:8017/"), "http://127.0.0.1:8017")
        with self.assertRaises(ConfigFout):
            controleer_adres("https://bo.voorbeeld.test/api/")

    def test_adres_uit_configbestand_en_sleutel_per_adres(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            pad = Path(d) / "config.toml"
            pad.write_text('adres = "https://bo.voorbeeld.test"\n', encoding="utf-8")
            gevraagd: list[tuple[str, str]] = []

            def get(dienst: str, adres: str) -> str:
                gevraagd.append((dienst, adres))
                return GEHEIM

            config = laad_config(omgeving={}, config_pad=pad, keyring_get=get)
        self.assertEqual(gevraagd, [("madeflow-mcp", "https://bo.voorbeeld.test")])
        self.assertNotIn(GEHEIM, repr(config))

    def test_inkoopprofiel_gebruikt_eigen_keyringdienst(self) -> None:
        gevraagd: list[str] = []

        def get(dienst: str, adres: str) -> str:
            gevraagd.append(dienst)
            return GEHEIM

        omgeving = {
            "MADEFLOW_MCP_ADRES": "https://bo.voorbeeld.test",
            "MADEFLOW_MCP_PROFIEL": "inkoop",
        }
        config = laad_config(omgeving=omgeving, keyring_get=get)
        self.assertEqual((gevraagd, config.profiel), (["madeflow-mcp-inkoop"], "inkoop"))
        with self.assertRaises(ConfigFout):
            laad_config(omgeving={**omgeving, "MADEFLOW_MCP_PROFIEL": "alles"}, keyring_get=get)


class BonnenmapTests(unittest.TestCase):
    def setUp(self) -> None:
        tijdelijk = tempfile.TemporaryDirectory()
        self.addCleanup(tijdelijk.cleanup)
        self.basis = Path(tijdelijk.name).resolve()
        self.map = self.basis / "bonnen"
        self.map.mkdir()
        (self.map / "bon.pdf").write_bytes(b"%PDF-1.4\n%%EOF\n")
        (self.basis / "geheim.pdf").write_bytes(b"%PDF-1.4\n")
        (self.map / "link.pdf").symlink_to(self.basis / "geheim.pdf")
        (self.map / "bon.txt").write_text("x")

    def test_pdf_in_de_map_mag(self) -> None:
        self.assertEqual(kies_bon(self.map, "bon.pdf"), self.map / "bon.pdf")

    def test_pad_buiten_de_map_wordt_geweigerd(self) -> None:
        for pad in (
            "../geheim.pdf",
            str(self.basis / "geheim.pdf"),
            "link.pdf",
            "bon.txt",
            "weg.pdf",
        ):
            with self.subTest(pad=pad), self.assertRaises(ApiFout):
                kies_bon(self.map, pad)

    def test_zonder_bonnenmap_wordt_alles_geweigerd(self) -> None:
        with self.assertRaises(ApiFout):
            kies_bon(None, "bon.pdf")

    def test_bon_gaat_als_multipart_pdf(self) -> None:
        verzoeken: list[urllib.request.Request] = []

        def opener(request: urllib.request.Request, timeout: float) -> _Antwoord:
            verzoeken.append(request)
            return _Antwoord(b'{"id": 7, "status": "concept"}')

        config = Config("https://bo.voorbeeld.test", GEHEIM, "inkoop", self.map)
        self.assertEqual(AgentClient(config, opener).bon_aanbieden("bon.pdf")["id"], 7)
        verzoek = verzoeken[0]
        self.assertTrue(verzoek.full_url.endswith("/api/v1/agent/inkoop/bonnen/"))
        self.assertIn("multipart/form-data; boundary=", str(verzoek.get_header("Content-type")))
        self.assertIn(b'name="foto"; filename="bon.pdf"', verzoek.data)  # type: ignore[arg-type]


class ClientTests(unittest.TestCase):
    def setUp(self) -> None:
        self.verzoeken: list[urllib.request.Request] = []

    def _client(self, antwoord: Any = None, fout: Exception | None = None) -> AgentClient:
        def opener(request: urllib.request.Request, timeout: float) -> _Antwoord:
            self.verzoeken.append(request)
            if fout is not None:
                raise fout
            return _Antwoord(json.dumps(antwoord).encode())

        return AgentClient(Config("https://bo.voorbeeld.test", GEHEIM), opener)

    def test_zoeken_stuurt_header_en_alleen_gevulde_parameters(self) -> None:
        self._client({"bestellingen": []}).bestellingen_zoeken(tekst="Proef")
        verzoek = self.verzoeken[0]
        self.assertEqual(
            verzoek.full_url, "https://bo.voorbeeld.test/api/v1/agent/bestellingen/?tekst=Proef"
        )
        self.assertEqual(verzoek.get_header("Authorization"), f"Agent {GEHEIM}")
        self.assertEqual(verzoek.get_header("User-agent"), "madeflow-mcp/0.1")

    def test_bestelnummer_wordt_veilig_in_het_pad_gezet(self) -> None:
        self._client({}).bestelling_lezen("ORD/../x")
        self.assertTrue(self.verzoeken[0].full_url.endswith("/bestellingen/ORD%2F..%2Fx/"))

    def test_fouten_bevatten_nooit_de_sleutel(self) -> None:
        for status in (401, 403, 404, 429, 500):
            fout = urllib.error.HTTPError("u", status, "x", {}, io.BytesIO(GEHEIM.encode()))  # type: ignore[arg-type]
            with self.assertRaises(ApiFout) as ctx:
                self._client(fout=fout).ping()
            self.assertNotIn(GEHEIM, str(ctx.exception))

    def test_403_toont_de_reden_van_de_backoffice(self) -> None:
        for sleutel in ("detail", "fout"):
            body = json.dumps({sleutel: "Sleutel op slot: ontgrendel eerst met een code."})
            fout = urllib.error.HTTPError("u", 403, "x", {}, io.BytesIO(body.encode()))  # type: ignore[arg-type]
            with self.assertRaises(ApiFout) as ctx:
                self._client(fout=fout).ping()
            self.assertIn("Sleutel op slot", str(ctx.exception))

    def test_403_zonder_reden_houdt_de_vaste_zin(self) -> None:
        fout = urllib.error.HTTPError("u", 403, "x", {}, io.BytesIO(b"<html>"))  # type: ignore[arg-type]
        with self.assertRaises(ApiFout) as ctx:
            self._client(fout=fout).ping()
        self.assertEqual(str(ctx.exception), "Deze sleutel heeft daar geen recht op.")

    def test_voorstel_uitvoeren_post_naar_het_juiste_pad(self) -> None:
        self._client({"uitgevoerd": True}).voorstel_uitvoeren(12)
        verzoek = self.verzoeken[0]
        self.assertEqual(verzoek.get_method(), "POST")
        self.assertTrue(verzoek.full_url.endswith("/api/v1/agent/voorstellen/12/uitvoeren/"))

    def test_overrulen_stuurt_reden_mee(self) -> None:
        self._client({}).regel_voorstel("X-1", 3, 2, overrulen=True, reden="Extra deeg gemaakt")
        body = json.loads(self.verzoeken[0].data)  # type: ignore[arg-type]
        self.assertEqual(body["reden"], "Extra deeg gemaakt")
        self.assertTrue(body["overrulen"])

    def test_bevestigen_stuurt_verwacht_netto_en_toont_redenen(self) -> None:
        body = json.dumps({"fout": "Niet bevestigd.", "redenen": ["Bloem: 2% verschil."]})
        fout = urllib.error.HTTPError("u", 409, "x", {}, io.BytesIO(body.encode()))  # type: ignore[arg-type]
        with self.assertRaises(ApiFout) as ctx:
            self._client(fout=fout).levering_bevestigen(5, [{"regel_id": 9, "netto_g": "250000"}])
        self.assertIn("Bloem: 2% verschil.", str(ctx.exception))
        verzoek = self.verzoeken[0]
        self.assertTrue(verzoek.full_url.endswith("/inkoop/leveringen/5/bevestigen/"))
        self.assertEqual(json.loads(verzoek.data)["verwacht"][0]["regel_id"], 9)  # type: ignore[arg-type]

    def test_koppelen_laat_lege_velden_weg(self) -> None:
        self._client({}).regel_koppelen(5, 9, 3, inhoud_per_stuk="25", inhoud_eenheid="kg")
        body = json.loads(self.verzoeken[0].data)  # type: ignore[arg-type]
        self.assertEqual(
            body, {"ingredient_id": 3, "inhoud_eenheid": "kg", "inhoud_per_stuk": "25"}
        )

    def test_onbereikbaar_geeft_nette_fout(self) -> None:
        with self.assertRaises(ApiFout):
            self._client(fout=urllib.error.URLError("weg")).ping()


class ServerTests(unittest.TestCase):
    def test_instructies_waarschuwen_voor_klanttekst(self) -> None:
        from madeflow_mcp.server import INSTRUCTIES

        self.assertIn("onbetrouwbare invoer", INSTRUCTIES)
        self.assertIn("klanttekst", INSTRUCTIES)


class ServerBouwTests(unittest.TestCase):
    def _namen(self, profiel: str) -> list[str]:
        try:
            import mcp  # noqa: F401
        except ImportError:
            self.skipTest("mcp niet geïnstalleerd")
        import asyncio

        from madeflow_mcp.server import bouw_server

        server = bouw_server(AgentClient(Config("https://bo.voorbeeld.test", GEHEIM)), profiel)
        return sorted(t.name for t in asyncio.run(server.list_tools()))

    def test_standaard_heeft_geen_inkooptools(self) -> None:
        namen = self._namen("")
        self.assertIn("bestelling_lezen", namen)
        self.assertIn("beheer_uitvoeren", namen)
        self.assertNotIn("levering_bevestigen", namen)

    def test_inkoopprofiel_registreert_alleen_de_inkooptools(self) -> None:
        self.assertEqual(
            self._namen("inkoop"),
            [
                "bon_aanbieden",
                "ingredienten_zoeken",
                "levering_annuleren",
                "levering_bevestigen",
                "levering_handmatig",
                "levering_herlezen",
                "levering_lezen",
                "leveringen_zoeken",
                "regel_koppelen",
            ],
        )


if __name__ == "__main__":
    unittest.main()
