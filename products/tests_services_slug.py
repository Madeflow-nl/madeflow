"""Tests voor de stabiele productslug (docs/features/winkelpaginas.md, "Adressen")."""

from __future__ import annotations

import importlib

from django.apps import apps
from django.db import IntegrityError, transaction

from core.test_base import TwoTenantTestCase
from products.models import Product
from products.services.slug import (
    basis_slug,
    ken_slug_toe,
    vrije_slug,
    zet_slug_vast,
    zet_slugs_vast,
)

vul_migratie = importlib.import_module("products.migrations.0077_product_slug_vullen")


class BasisSlugTests(TwoTenantTestCase):
    def test_naam_wordt_genormaliseerd(self) -> None:
        self.assertEqual(basis_slug("Tarwebloem T55 Lennox"), "tarwebloem-t55-lennox")
        self.assertEqual(basis_slug("Pain aux céréales"), "pain-aux-cereales")

    def test_pad_trucs_en_lege_naam(self) -> None:
        self.assertEqual(basis_slug("../../etc"), "etc")
        self.assertEqual(basis_slug("€€€"), "product")
        self.assertEqual(basis_slug(""), "product")

    def test_lengte_begrensd(self) -> None:
        self.assertLessEqual(len(basis_slug("a" * 400)), 200)


class SlugToekennenTests(TwoTenantTestCase):
    def _maak(self, naam: str, **extra: object) -> Product:
        return Product.objects.create(tenant=self.tenant, name=naam, **extra)

    def test_nieuw_product_krijgt_slug(self) -> None:
        p = self._maak("Speltbloem")
        p.refresh_from_db()
        self.assertEqual(p.slug, "speltbloem")

    def test_botsing_krijgt_volgnummer(self) -> None:
        self._maak("Speltbloem")
        tweede = self._maak("Speltbloem")
        derde = self._maak("Speltbloem")
        self.assertEqual(tweede.slug, "speltbloem-2")
        self.assertEqual(derde.slug, "speltbloem-3")

    def test_zelfde_slug_bij_andere_tenant_mag(self) -> None:
        self._maak("Speltbloem")
        ander = Product.objects.create(tenant=self.other_tenant, name="Speltbloem")
        self.assertEqual(ander.slug, "speltbloem")

    def test_variant_krijgt_geen_slug(self) -> None:
        ouder = self._maak("Tarwebloem")
        variant = self._maak("Tarwebloem 5 kg", parent=ouder)
        variant.refresh_from_db()
        self.assertIsNone(variant.slug)

    def test_hernoemen_voor_vastzetten_volgt_de_naam(self) -> None:
        p = self._maak("Speltbloem")
        p.name = "Speltbloem Landgoud"
        p.save()
        p.refresh_from_db()
        self.assertEqual(p.slug, "speltbloem-landgoud")

    def test_hernoemen_na_vastzetten_houdt_de_slug(self) -> None:
        p = self._maak("Speltbloem")
        zet_slug_vast(p)
        p.name = "Iets heel anders"
        p.save()
        p.refresh_from_db()
        self.assertEqual(p.slug, "speltbloem")
        self.assertIsNotNone(p.slug_vastgezet_op)

    def test_bulk_vastzetten_alleen_losse_en_alleen_deze_tenant(self) -> None:
        a = self._maak("Speltbloem")
        b = self._maak("Roggemeel")
        zet_slug_vast(b)
        b.refresh_from_db()
        eerder = b.slug_vastgezet_op
        vreemd = Product.objects.create(tenant=self.other_tenant, name="Speltbloem")
        n = zet_slugs_vast(Product.objects.for_tenant(self.tenant))
        self.assertEqual(n, 1)
        a.refresh_from_db()
        b.refresh_from_db()
        vreemd.refresh_from_db()
        self.assertIsNotNone(a.slug_vastgezet_op)
        self.assertEqual(b.slug_vastgezet_op, eerder)
        self.assertIsNone(vreemd.slug_vastgezet_op)

    def test_opslaan_zonder_naamwijziging_houdt_volgnummer(self) -> None:
        self._maak("Speltbloem")
        tweede = self._maak("Speltbloem")
        tweede.description = "Nieuw"
        tweede.save()
        tweede.refresh_from_db()
        self.assertEqual(tweede.slug, "speltbloem-2")

    def test_save_met_andere_update_fields_raakt_slug_niet(self) -> None:
        p = self._maak("Speltbloem")
        Product.objects.filter(pk=p.pk).update(slug=None)
        p.refresh_from_db()
        p.save(update_fields=["description"])
        p.refresh_from_db()
        self.assertIsNone(p.slug)

    def test_database_weigert_dubbele_slug_binnen_tenant(self) -> None:
        self._maak("Speltbloem")
        tweede = self._maak("Roggemeel")
        with self.assertRaises(IntegrityError), transaction.atomic():
            Product.objects.filter(pk=tweede.pk).update(slug="speltbloem")

    def test_vastzetten_zonder_slug_doet_niets(self) -> None:
        p = self._maak("Speltbloem")
        Product.objects.filter(pk=p.pk).update(slug=None)
        p.refresh_from_db()
        zet_slug_vast(p)
        p.refresh_from_db()
        self.assertIsNone(p.slug_vastgezet_op)

    def test_vrije_slug_slaat_bezette_nummers_over(self) -> None:
        self._maak("Roggemeel")
        self._maak("Roggemeel")
        nieuw = self._maak("Speltmeel")
        self.assertEqual(vrije_slug(nieuw, "roggemeel"), "roggemeel-3")
        self.assertEqual(vrije_slug(nieuw, "haver"), "haver")

    def test_ken_slug_toe_op_onopgeslagen_product_doet_niets(self) -> None:
        p = Product(tenant=self.tenant, name="Los")
        ken_slug_toe(p)
        self.assertIsNone(p.slug)


class SlugMigratieTests(TwoTenantTestCase):
    def test_vult_lege_slugs_per_tenant_en_slaat_varianten_over(self) -> None:
        a = Product.objects.create(tenant=self.tenant, name="Roggemeel")
        b = Product.objects.create(tenant=self.tenant, name="Roggemeel")
        variant = Product.objects.create(tenant=self.tenant, name="Roggemeel 1 kg", parent=a)
        ander = Product.objects.create(tenant=self.other_tenant, name="Roggemeel")
        Product.objects.update(slug=None)

        vul_migratie.vul_slugs(apps, None)

        slugs = dict(Product.objects.values_list("pk", "slug"))
        self.assertEqual(slugs[a.pk], "roggemeel")
        self.assertEqual(slugs[b.pk], "roggemeel-2")
        self.assertIsNone(slugs[variant.pk])
        self.assertEqual(slugs[ander.pk], "roggemeel")

    def test_bestaande_slug_blijft_staan(self) -> None:
        a = Product.objects.create(tenant=self.tenant, name="Roggemeel")
        b = Product.objects.create(tenant=self.tenant, name="Speltmeel")
        Product.objects.filter(pk=b.pk).update(slug=None)

        vul_migratie.vul_slugs(apps, None)

        a.refresh_from_db()
        b.refresh_from_db()
        self.assertEqual(a.slug, "roggemeel")
        self.assertEqual(b.slug, "speltmeel")


class SlugInBeheerApiTests(TwoTenantTestCase):
    def test_slug_is_alleen_lezen_in_de_beheer_api(self) -> None:
        from api.serializers.product_mgmt import ProductManagementSerializer

        p = Product.objects.create(tenant=self.tenant, name="Speltbloem")
        self.assertIn("slug", ProductManagementSerializer.Meta.read_only_fields)
        self.assertEqual(ProductManagementSerializer(p).data["slug"], "speltbloem")
