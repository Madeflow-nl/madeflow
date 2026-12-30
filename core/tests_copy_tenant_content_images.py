"""Regressie-tests voor image-field save-bypass in copy_tenant_content.

Gesplitst uit core/tests_copy_tenant_content.py om dat hoofdbestand onder
het 400-regel budget te houden. Bevat alleen de regressie-tests voor de
image-bypass logica (Notion bug 33d810d23115814ba852fa5c37106337).

Zie docs/features/copy-tenant-content.md sectie "Image fields:
save-bypass pattern" voor de achtergrond.
"""

from __future__ import annotations

from branding.models import BrandKit, ShowcaseCard
from core.management.commands._copy_tenant_export import export_tenant_content
from core.management.commands._copy_tenant_import import import_tenant_content
from core.test_base import TwoTenantTestCase
from site_settings.models import BakerySettings


class CopyTenantContentImageBypassTests(TwoTenantTestCase):
    """Image fields moeten meegaan zonder dat save() de fysieke file opent.

    Eigen minimale setUp: creeert alleen BrandKit en BakerySettings op
    source zodat de test .update() calls bestaande rows kunnen raken. Geen
    productenfixture nodig (het hoofdbestand heeft die in de bredere
    happy-path test set).
    """

    def setUp(self) -> None:
        super().setUp()
        BakerySettings.objects.update_or_create(
            tenant=self.tenant,
            defaults={"bakery_name": "Korenschoof Bakkerij"},
        )
        BrandKit.objects.update_or_create(
            tenant=self.tenant,
            defaults={"app_title": "Korenschoof", "tagline": "Dagvers brood"},
        )

    def test_image_fields_imported_without_opening_files(self) -> None:
        """BrandKit/BakerySettings/ShowcaseCard image paths moeten meegaan
        zonder dat save() de fysieke file probeert te openen.

        Regressie-vangnet voor Notion bug 33d810d23115814ba852fa5c37106337.
        Voor de fix crashed de import op save() van BrandKit/ShowcaseCard
        omdat process_logo/process_showcase_image het fysieke bestand wil
        openen en de rsync stap nog niet is gedraaid op de feature server.
        """
        # Seed source BrandKit met image paden via .update() om save()
        # bypassen (we kunnen ook geen echte file uploaden in een test).
        BrandKit.objects.filter(tenant=self.tenant).update(
            logo=f"tenants/{self.tenant.pk}/branding/logo/source-logo.webp",
            hero_image=f"tenants/{self.tenant.pk}/branding/hero/source-hero.webp",
            packbon_logo=f"tenants/{self.tenant.pk}/branding/logo/source-pakbon.webp",
        )
        # Seed source BakerySettings logo path
        BakerySettings.objects.filter(tenant=self.tenant).update(
            logo=f"tenants/{self.tenant.pk}/bakery/logo/source-logo.webp",
        )
        # Seed source ShowcaseCard via bulk_create (image is required veld,
        # save() zou process_showcase_image aanroepen op een niet bestaande file).
        ShowcaseCard.objects.bulk_create(
            [
                ShowcaseCard(
                    tenant=self.tenant,
                    image=f"tenants/{self.tenant.pk}/showcase/card1.webp",
                    quote="Het deeg heeft de hele nacht de tijd gehad.",
                    caption="Pain d'Epi",
                    is_active=True,
                ),
            ]
        )

        # Zonder fix crashed save() in import op missing image files.
        data = export_tenant_content(self.tenant)
        import_tenant_content(data, self.other_tenant)

        # Verify paths rewritten to target tenant pk
        target_brand = BrandKit.objects.get(tenant=self.other_tenant)
        self.assertTrue(
            target_brand.logo.name.startswith(f"tenants/{self.other_tenant.pk}/"),
            f"BrandKit.logo.name = {target_brand.logo.name!r}",
        )
        self.assertIn("source-logo.webp", target_brand.logo.name)
        self.assertTrue(target_brand.hero_image.name.startswith(f"tenants/{self.other_tenant.pk}/"))
        self.assertTrue(
            target_brand.packbon_logo.name.startswith(f"tenants/{self.other_tenant.pk}/")
        )

        target_bakery = BakerySettings.objects.get(tenant=self.other_tenant)
        self.assertTrue(
            target_bakery.logo.name.startswith(f"tenants/{self.other_tenant.pk}/"),
            f"BakerySettings.logo.name = {target_bakery.logo.name!r}",
        )

        target_showcase = ShowcaseCard.objects.filter(tenant=self.other_tenant).first()
        self.assertIsNotNone(target_showcase)
        assert target_showcase is not None
        self.assertTrue(
            target_showcase.image.name.startswith(f"tenants/{self.other_tenant.pk}/"),
            f"ShowcaseCard.image.name = {target_showcase.image.name!r}",
        )
        self.assertEqual(target_showcase.quote, "Het deeg heeft de hele nacht de tijd gehad.")
        self.assertEqual(target_showcase.caption, "Pain d'Epi")
