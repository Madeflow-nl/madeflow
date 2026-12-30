"""IndexNow voor de winkelpagina's (docs/features/winkelpaginas.md, "IndexNow")."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from io import StringIO
from unittest.mock import MagicMock, patch

import requests
from django.core.management import call_command
from django.test import override_settings
from django.utils import timezone

from products.models import ProductPrice
from shop.models import IndexNowMelding
from shop.services.indexnow import adres_van, meld, op_huidige_basis, verstuur
from shop.tests_winkelpagina import HOST, WinkelpaginaBasis

SLEUTEL = "abc123sleutel"


@override_settings(INDEXNOW_KEY=SLEUTEL)
class IndexNowTests(WinkelpaginaBasis):
    def _urls(self) -> list[str]:
        return list(IndexNowMelding.objects.values_list("url", flat=True))

    def test_productwijziging_meldt_de_pagina_een_keer(self) -> None:
        with self.captureOnCommitCallbacks(execute=True):
            self.lennox.gebruik = "Nieuw"
            self.lennox.save()
            self.lennox.save()
        self.assertEqual(self._urls(), [f"https://{HOST}/winkel/{self.lennox.slug}/"])

    def test_prijs_van_een_zak_meldt_de_ouder(self) -> None:
        prijs = ProductPrice.objects.filter(product__parent=self.lennox).first()
        assert prijs is not None
        with self.captureOnCommitCallbacks(execute=True):
            prijs.price = Decimal("4.00")
            prijs.save()
        self.assertEqual(self._urls(), [f"https://{HOST}/winkel/{self.lennox.slug}/"])

    def test_stille_velden_melden_niet(self) -> None:
        with self.captureOnCommitCallbacks(execute=True):
            self.lennox.webshop_order = 5
            self.lennox.save(update_fields=["webshop_order"])
        self.assertEqual(self._urls(), [])

    @override_settings(INDEXNOW_KEY="")
    def test_zonder_sleutel_niets(self) -> None:
        with self.captureOnCommitCallbacks(execute=True):
            meld(self.lennox)
        self.assertEqual(self._urls(), [])

    def test_zonder_vinkje_niets(self) -> None:
        self.tenant.winkelpaginas_aan = False
        self.tenant.save()
        self.lennox.refresh_from_db()
        with self.captureOnCommitCallbacks(execute=True):
            meld(self.lennox)
        self.assertEqual(self._urls(), [])

    def test_adres_van_zak_is_dat_van_de_ouder(self) -> None:
        zak = self.lennox.variants.first()
        assert zak is not None
        self.assertEqual(adres_van(zak), f"https://{HOST}/winkel/{self.lennox.slug}/")

    @patch("shop.services.indexnow.requests.post")
    def test_verstuur_stuurt_alles_samen_en_ruimt_op(self, post: MagicMock) -> None:
        post.return_value = MagicMock(status_code=200)
        IndexNowMelding.objects.create(tenant=self.tenant, url=f"https://{HOST}/winkel/a/")
        IndexNowMelding.objects.create(tenant=self.tenant, url=f"https://{HOST}/winkel/b/")
        self.assertEqual(verstuur(self.tenant), 2)
        body = post.call_args.kwargs["json"]
        self.assertEqual(body["host"], HOST)
        self.assertEqual(body["key"], SLEUTEL)
        self.assertEqual(body["keyLocation"], f"https://{HOST}/winkel/indexnow.txt")
        self.assertEqual(len(body["urlList"]), 2)
        self.assertEqual(self._urls(), [])

    @patch("shop.services.indexnow.requests.post")
    def test_fout_bewaart_de_wachtrij_en_faalt_stil(self, post: MagicMock) -> None:
        IndexNowMelding.objects.create(tenant=self.tenant, url=f"https://{HOST}/winkel/a/")
        post.side_effect = requests.ConnectionError("weg")
        with self.assertLogs("shop.services.indexnow", level="WARNING"):
            self.assertEqual(verstuur(self.tenant), 0)
        post.side_effect = None
        post.return_value = MagicMock(status_code=422)
        with self.assertLogs("shop.services.indexnow", level="WARNING"):
            self.assertEqual(verstuur(self.tenant), 0)
        self.assertEqual(len(self._urls()), 1)

    @patch("shop.services.indexnow.requests.post")
    def test_melding_van_het_oude_domein_gaat_mee_op_het_nieuwe(self, post: MagicMock) -> None:
        """Na een domeinwissel (winkel_op_hoofddomein) stond er nog een adres van het oude
        host in de wachtrij; IndexNow weigerde dan het hele verzoek (422), tot 7 dagen lang.
        Nu gaat elk adres mee op de huidige basis, zonder dubbele."""
        post.return_value = MagicMock(status_code=200)
        IndexNowMelding.objects.create(tenant=self.tenant, url="https://oud.example/winkel/a/")
        IndexNowMelding.objects.create(tenant=self.tenant, url=f"https://{HOST}/winkel/a/")
        IndexNowMelding.objects.create(tenant=self.tenant, url="https://oud.example/winkel/b/")
        self.assertEqual(verstuur(self.tenant), 2)
        body = post.call_args.kwargs["json"]
        self.assertEqual(
            body["urlList"], [f"https://{HOST}/winkel/a/", f"https://{HOST}/winkel/b/"]
        )
        self.assertEqual(self._urls(), [])

    def test_op_huidige_basis(self) -> None:
        self.assertEqual(
            op_huidige_basis(
                ["https://oud.example/winkel/a/", "https://nieuw.example/winkel/a/"],
                "https://nieuw.example",
            ),
            ["https://nieuw.example/winkel/a/"],
        )

    @patch("shop.services.indexnow.requests.post")
    def test_oude_meldingen_vervallen(self, post: MagicMock) -> None:
        oud = IndexNowMelding.objects.create(tenant=self.tenant, url=f"https://{HOST}/winkel/oud/")
        IndexNowMelding.objects.filter(pk=oud.pk).update(
            aangemaakt_op=timezone.now() - timedelta(days=8)
        )
        self.assertEqual(verstuur(self.tenant), 0)
        post.assert_not_called()
        self.assertEqual(self._urls(), [])

    @patch("shop.services.indexnow.requests.post")
    def test_commando(self, post: MagicMock) -> None:
        post.return_value = MagicMock(status_code=202)
        IndexNowMelding.objects.create(tenant=self.tenant, url=f"https://{HOST}/winkel/a/")
        uit = StringIO()
        call_command("ping_indexnow", stdout=uit)
        self.assertIn("1 adressen", uit.getvalue())

    def test_sleutelpagina(self) -> None:
        resp = self._get("/winkel/indexnow.txt")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.content.decode(), SLEUTEL)

    @override_settings(INDEXNOW_KEY="")
    def test_sleutelpagina_zonder_sleutel_404(self) -> None:
        self.assertEqual(self._get("/winkel/indexnow.txt").status_code, 404)
