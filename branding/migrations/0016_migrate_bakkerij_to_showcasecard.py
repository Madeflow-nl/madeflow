"""Data migration: copy BrandKit bakkerij fields to ShowcaseCard."""

from __future__ import annotations

from django.db import migrations


def migrate_bakkerij_card(apps, schema_editor):
    """Copy existing bakkerij card data from BrandKit to ShowcaseCard."""
    BrandKit = apps.get_model("branding", "BrandKit")
    ShowcaseCard = apps.get_model("branding", "ShowcaseCard")
    try:
        bk = BrandKit.objects.get(pk=1)
        if bk.bakkerij_photo and bk.bakkerij_quote:
            ShowcaseCard.objects.create(
                image=bk.bakkerij_photo,
                caption=bk.bakkerij_photo_caption or "",
                quote=bk.bakkerij_quote,
                signature=bk.bakkerij_signature or "",
                sort_order=0,
            )
    except BrandKit.DoesNotExist:
        pass


def reverse_migration(apps, schema_editor):
    """Reverse: copy first ShowcaseCard back to BrandKit."""
    BrandKit = apps.get_model("branding", "BrandKit")
    ShowcaseCard = apps.get_model("branding", "ShowcaseCard")
    card = ShowcaseCard.objects.order_by("sort_order", "created_at").first()
    if card:
        try:
            bk = BrandKit.objects.get(pk=1)
            bk.bakkerij_photo = card.image
            bk.bakkerij_photo_caption = card.caption
            bk.bakkerij_quote = card.quote
            bk.bakkerij_signature = card.signature
            bk.save()
        except BrandKit.DoesNotExist:
            pass


class Migration(migrations.Migration):

    dependencies = [
        ("branding", "0015_showcasecard_model"),
    ]

    operations = [
        migrations.RunPython(migrate_bakkerij_card, reverse_migration),
    ]
