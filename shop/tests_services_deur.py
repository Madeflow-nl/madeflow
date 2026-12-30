"""Twee deuren: wanneer staan ze aan en wat doet de deur (docs/features/twee-deuren.md)."""

from __future__ import annotations

from typing import Any

from core.test_base import TwoTenantTestCase
from products.models import Product, ProductCategory
from shop.services import deur as deur_svc


class DeurServiceTests(TwoTenantTestCase):
    def test_deuren_alleen_bij_afhalen_en_post_zonder_dag(self) -> None:
        pc = self.price_category
        pc.fulfilment_mode = "pickup_and_delivery"
        pc.bezorgdag_kiezen = False
        pc.save()
        self.assertTrue(deur_svc.deuren_aan(self.tenant, pc, None))
        pc.bezorgdag_kiezen = True  # horeca: bezorgen met dag, geen deuren
        pc.save()
        self.assertFalse(deur_svc.deuren_aan(self.tenant, pc, None))
        pc.fulfilment_mode = "pickup_only"
        pc.bezorgdag_kiezen = False
        pc.save()
        self.assertFalse(deur_svc.deuren_aan(self.tenant, pc, None))

    def test_deuren_voor_bezoeker_volgt_de_standaardcategorie(self) -> None:
        from django.contrib.auth.models import AnonymousUser
        from django.contrib.sessions.backends.db import SessionStore
        from django.test import RequestFactory

        request = RequestFactory().get("/")
        request.user = AnonymousUser()
        request.session = SessionStore()
        request.tenant = self.tenant  # type: ignore[attr-defined]
        pc = self.price_category
        pc.is_default = True
        pc.fulfilment_mode = "pickup_and_delivery"
        pc.bezorgdag_kiezen = False
        pc.save()
        self.assertTrue(deur_svc.deuren_voor_bezoeker(request, self.tenant))
        pc.fulfilment_mode = "pickup_only"
        pc.save()
        self.assertFalse(deur_svc.deuren_voor_bezoeker(request, self.tenant))

    def test_modus_volgt_de_deur(self) -> None:
        self.assertEqual(
            deur_svc.modus_voor_deur("pickup_and_delivery", deur_svc.OPHALEN), "pickup_only"
        )
        self.assertEqual(
            deur_svc.modus_voor_deur("pickup_and_delivery", deur_svc.POST), "delivery_only"
        )
        self.assertEqual(
            deur_svc.modus_voor_deur("pickup_and_delivery", None), "pickup_and_delivery"
        )
        self.assertEqual(deur_svc.modus_voor_deur("pickup_only", deur_svc.POST), "pickup_only")


class DeurSessieTests(TwoTenantTestCase):
    def _request(self, cookies: dict[str, str] | None = None) -> Any:
        from django.contrib.sessions.backends.db import SessionStore
        from django.test import RequestFactory

        request = RequestFactory().get("/")
        request.session = SessionStore()
        request.COOKIES.update(cookies or {})
        return request

    def test_zet_en_lees_de_deur(self) -> None:
        request = self._request()
        self.assertIsNone(deur_svc.gekozen_deur(request))
        deur_svc.zet_deur(request, deur_svc.POST)
        self.assertEqual(deur_svc.gekozen_deur(request), deur_svc.POST)
        with self.assertRaises(ValueError):
            deur_svc.zet_deur(request, "achterdeur")


class DeurCatalogusTests(TwoTenantTestCase):
    def test_open_categorie_is_de_eerste_met_vers_brood(self) -> None:
        brood_cat = ProductCategory.objects.create(
            tenant=self.tenant, name="Brood", slug="brood", display_order=0
        )
        meel_cat = ProductCategory.objects.create(
            tenant=self.tenant, name="Meel", slug="meel", display_order=1
        )
        brood = Product.objects.create(tenant=self.tenant, name="Masteluin", niet_per_post=True)
        brood.categories.add(brood_cat)
        meel = Product.objects.create(tenant=self.tenant, name="Roggemeel")
        meel.categories.add(meel_cat)
        self.assertEqual(deur_svc.open_categorie_ids(self.tenant), [brood_cat.pk])
        self.assertEqual(deur_svc.open_categorie_ids(self.other_tenant), [])

    def test_zonder_foto_blijven_de_deuren_tekst(self) -> None:
        self.assertEqual(deur_svc.deur_fotos(self.tenant), {"brood": "", "winkel": ""})


class DeurWinkelTests(TwoTenantTestCase):
    def _request(self) -> Any:
        from django.contrib.sessions.backends.db import SessionStore
        from django.test import RequestFactory

        request = RequestFactory().get("/")
        request.session = SessionStore()
        return request

    def test_oude_link_met_datum_gaat_naar_ophalen(self) -> None:
        request = self._request()
        deur_svc.zet_deur(request, deur_svc.POST)
        self.assertEqual(deur_svc.deur_na_link(request, {"date": "2026-11-07"}), deur_svc.OPHALEN)
        self.assertEqual(deur_svc.gekozen_deur(request), deur_svc.OPHALEN)
        # Zonder gekozen deur blijft het zonder deur.
        self.assertIsNone(deur_svc.deur_na_link(self._request(), {"date": "2026-11-07"}))

    def test_opent_winkel(self) -> None:
        self.assertTrue(deur_svc.opent_winkel(deur_svc.POST, {}))
        self.assertTrue(deur_svc.opent_winkel(None, {"browse": "1"}))
        self.assertFalse(deur_svc.opent_winkel(deur_svc.OPHALEN, {}))

    def test_effectieve_modus_volgt_deur_alleen_als_deuren_aan(self) -> None:
        pc = self.price_category
        pc.fulfilment_mode = "pickup_and_delivery"
        pc.bezorgdag_kiezen = False
        pc.save()
        request = self._request()
        deur_svc.zet_deur(request, deur_svc.OPHALEN)
        self.assertEqual(
            deur_svc.effectieve_modus(request, self.tenant, pc, None, "pickup_and_delivery"),
            "pickup_only",
        )
        # Postdeur: bij het afrekenen blijft afhalen te kiezen (1 nov).
        deur_svc.zet_deur(request, deur_svc.POST)
        self.assertEqual(
            deur_svc.effectieve_modus(request, self.tenant, pc, None, "pickup_and_delivery"),
            "pickup_and_delivery",
        )
        pc.bezorgdag_kiezen = True
        pc.save()
        self.assertEqual(
            deur_svc.effectieve_modus(request, self.tenant, pc, None, "pickup_and_delivery"),
            "pickup_and_delivery",
        )

    def test_winkel_context_en_modus(self) -> None:
        leeg = deur_svc.winkel_context(self.tenant, False, deur_svc.POST)
        self.assertIsNone(leeg["deur"])
        post = deur_svc.winkel_context(self.tenant, True, deur_svc.POST)
        self.assertEqual(post["deur"], deur_svc.POST)
        self.assertEqual(post["niet_per_post_ids"], [])
        # Ook achter Brood een kaart met foto naar de andere deur.
        ophalen = deur_svc.winkel_context(self.tenant, True, deur_svc.OPHALEN)
        self.assertEqual(ophalen["deur_fotos"], {"brood": "", "winkel": ""})
        self.assertEqual(
            deur_svc.winkel_modus("pickup_and_delivery", False, deur_svc.POST),
            "pickup_and_delivery",
        )
