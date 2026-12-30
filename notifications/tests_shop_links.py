"""Maillinks naar de webshop via één helper (PLAN_HERHAALBESTELLING_BEGRIJPELIJK COMMIT_23)."""

from __future__ import annotations

from django.urls import resolve

from core.test_base import MadeFlowTestCase
from notifications.context.shop_links import bestelling_url, vaste_bestelling_url


class ShopLinksTests(MadeFlowTestCase):
    def test_vaste_bestelling_is_het_blok_op_mijn_bestellingen(self) -> None:
        url = vaste_bestelling_url("bakkerij.test")
        self.assertEqual(url, "https://bakkerij.test/account/bestellingen/#vaste-bestelling")
        self.assertEqual(
            resolve("/account/bestellingen/", urlconf="shop.urls").url_name, "shop-orders"
        )

    def test_bestelling_is_de_pagina_van_die_bestelling(self) -> None:
        self.assertEqual(
            bestelling_url("bakkerij.test", 42),
            "https://bakkerij.test/account/bestellingen/42/wijzig/",
        )

    def test_zonder_shop_domein_geen_link(self) -> None:
        self.assertEqual(vaste_bestelling_url(""), "")
        self.assertEqual(bestelling_url("", 42), "")
