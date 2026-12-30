"""Forms for pages settings tab."""

from __future__ import annotations

from typing import Any

from django import forms
from django.core.exceptions import ValidationError
from django.utils.translation import gettext as _

from core.forms import TenantForm
from core.sanitize import sanitize_html
from core.validators import validate_uploaded_image, validate_uploaded_video
from pages.models import PageSection


class PaginaActionForm(TenantForm):
    """ID-only form voor delete/set_landing acties op Page."""

    page_id = forms.IntegerField()


class PaginaReorderForm(TenantForm):
    """Reorder form voor Page: page_id + direction."""

    page_id = forms.IntegerField()
    direction = forms.ChoiceField(choices=[("up", "Up"), ("down", "Down")])


class PaginaCreateForm(TenantForm):
    title = forms.CharField(max_length=200)
    slug = forms.SlugField(max_length=200, required=False)
    page_type = forms.ChoiceField(
        choices=[("content", "Content pagina"), ("shop", "Webshop")],
        initial="content",
    )
    content = forms.CharField(widget=forms.Textarea, required=False)
    meta_description = forms.CharField(max_length=160, required=False)
    external_url = forms.URLField(required=False, assume_scheme="https")
    show_in_nav = forms.BooleanField(required=False)

    RESERVED_SLUGS = [
        "assortiment",
        "bestellen",
        "betaling",
        "bevestiging",
        "privacy",
        "voorwaarden",
        "cookies",
        "over-ons",
        "faq",
        "api",
        "account",
        "branding",
        "admin",
        "login",
        "winkelwagen",
        "product",
        "sitemap.xml",
        "robots.txt",
        "bestelling",
    ]

    def clean_slug(self) -> str:
        from django.utils.text import slugify

        slug = self.cleaned_data.get("slug", "")
        if not slug:
            slug = str(slugify(self.cleaned_data.get("title", "")))
        if not slug:
            raise ValidationError(_("Ongeldige slug."))
        if slug in self.RESERVED_SLUGS:
            raise ValidationError(
                _('De slug "%(slug)s" is gereserveerd. Kies een andere.') % {"slug": slug}
            )
        return str(slug)

    def clean_content(self) -> str:
        content = self.cleaned_data.get("content", "")
        if self.cleaned_data.get("page_type") == "content" and content:
            return str(sanitize_html(content))
        return str(content)


class PaginaUpdateForm(TenantForm):
    page_id = forms.IntegerField(widget=forms.HiddenInput)
    title = forms.CharField(max_length=200)
    slug = forms.SlugField(max_length=200, required=False)
    content = forms.CharField(widget=forms.Textarea, required=False)
    meta_description = forms.CharField(max_length=160, required=False)
    external_url = forms.URLField(required=False, assume_scheme="https")
    show_in_nav = forms.BooleanField(required=False)
    is_active = forms.BooleanField(required=False)


class SectieActionForm(TenantForm):
    """ID-only form voor verwijderen en aan/uit zetten van een blok."""

    section_id = forms.IntegerField()


class SectieReorderForm(TenantForm):
    """Een blok een plek omhoog of omlaag."""

    section_id = forms.IntegerField()
    direction = forms.ChoiceField(choices=[("up", "Omhoog"), ("down", "Omlaag")])


class SectieCreateForm(TenantForm):
    """Een blok toevoegen aan een pagina.

    Alleen het type en de pagina; de inhoud vult de bakker daarna in het blok
    zelf in. Zo is toevoegen één klik en staat ze niet meteen voor een leeg
    formulier met acht velden.
    """

    page_id = forms.IntegerField()
    section_type = forms.ChoiceField(choices=PageSection.TYPE_CHOICES)


class SectieUpdateForm(TenantForm):
    """De inhoud van een blok."""

    section_id = forms.IntegerField()
    kicker = forms.CharField(max_length=80, required=False)
    heading = forms.CharField(max_length=200, required=False)
    body = forms.CharField(widget=forms.Textarea, required=False)
    image = forms.ImageField(required=False)
    clear_image = forms.BooleanField(required=False)
    image_alt = forms.CharField(max_length=200, required=False)
    link_url = forms.URLField(required=False, assume_scheme="https")
    link_text = forms.CharField(max_length=60, required=False)
    # Alleen het welkomblok toont deze; bij andere blokken blijven ze leeg.
    portret = forms.ImageField(required=False, validators=[validate_uploaded_image])
    clear_portret = forms.BooleanField(required=False)
    video = forms.FileField(required=False, validators=[validate_uploaded_video])
    clear_video = forms.BooleanField(required=False)
    ondertekening = forms.CharField(max_length=80, required=False)

    def clean_body(self) -> str:
        """Los getypte tekst wordt alinea's; bestaande opmaak blijft staan.

        De bakker hoort geen tags te typen. De omzetting zit hier en niet in het
        template, zodat wat er opgeslagen wordt ook is wat er getoond wordt.
        """
        from pages.services import tekst_naar_html

        return str(sanitize_html(tekst_naar_html(self.cleaned_data.get("body") or "")))

    def clean(self) -> dict[str, Any]:
        """Een knoptekst zonder bestemming levert een knop die nergens heen gaat.

        Dezelfde regel staat in PageSection.clean(); die is het vangnet voor
        code die deze buitendeur overslaat (ADR-0002).
        """
        cleaned: dict[str, Any] = super().clean() or {}
        if cleaned.get("link_text") and not cleaned.get("link_url"):
            raise ValidationError({"link_url": _("Vul in waar de knop naartoe moet.")})
        # Filmpje erbij en tegelijk het portret weg: zelfde regel als
        # PageSection.clean(), hier zodat de bakker meteen hoort wat er mis is.
        if cleaned.get("video") and cleaned.get("clear_portret"):
            raise ValidationError({"portret": _("Kies eerst een portret voor bij het filmpje.")})
        return cleaned


class ItemActionForm(TenantForm):
    """ID-only form voor het verwijderen van een item."""

    item_id = forms.IntegerField()


class ItemReorderForm(TenantForm):
    """Een item een plek omhoog of omlaag binnen zijn blok."""

    item_id = forms.IntegerField()
    direction = forms.ChoiceField(choices=[("up", "Omhoog"), ("down", "Omlaag")])


class ItemCreateForm(TenantForm):
    """Een kaart of vraag toevoegen aan een blok."""

    section_id = forms.IntegerField()
    title = forms.CharField(max_length=200)


class ItemUpdateForm(TenantForm):
    """De inhoud van een kaart of vraag."""

    item_id = forms.IntegerField()
    title = forms.CharField(max_length=200)
    body = forms.CharField(widget=forms.Textarea, required=False)
    link_url = forms.URLField(required=False, assume_scheme="https")
    link_text = forms.CharField(max_length=60, required=False)

    def clean_body(self) -> str:
        """Zelfde omzetting als bij een blok: de bakker typt geen HTML."""
        from pages.services import tekst_naar_html

        return str(sanitize_html(tekst_naar_html(self.cleaned_data.get("body") or "")))

    def clean(self) -> dict[str, Any]:
        cleaned: dict[str, Any] = super().clean() or {}
        if cleaned.get("link_text") and not cleaned.get("link_url"):
            raise ValidationError({"link_url": _("Vul in waar de link naartoe moet.")})
        return cleaned
