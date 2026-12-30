"""Forms voor de settings-tab 'Agenda' (website-agenda)."""

from __future__ import annotations

from typing import Any

from django import forms
from django.core.files.uploadedfile import UploadedFile
from django.utils.translation import gettext as _

from core.forms import TenantForm

from .models import validate_action_url

IMAGE_MAX_BYTES = 5 * 1024 * 1024  # 5 MB


class AgendaItemForm(TenantForm):
    """Aanmaken en bewerken van een agenda-item (item_id leeg = nieuw)."""

    item_id = forms.IntegerField(required=False)
    title = forms.CharField(max_length=120)
    subtitle = forms.CharField(max_length=160, required=False)
    date = forms.DateField()
    time_text = forms.CharField(max_length=40, required=False)
    price_text = forms.CharField(max_length=80, required=False)
    organizer = forms.CharField(max_length=80, required=False)
    summary = forms.CharField(widget=forms.Textarea, required=False, max_length=600)
    description = forms.CharField(widget=forms.Textarea, required=False, max_length=8000)
    # ImageField: Pillow weigert niet-afbeeldingen server-side (fail-closed) + grootte-check.
    image = forms.ImageField(required=False)
    action_label = forms.CharField(max_length=40, required=False)
    action_url = forms.CharField(max_length=500, required=False)
    is_published = forms.BooleanField(required=False)

    def clean_image(self) -> UploadedFile | None:
        upload = self.cleaned_data.get("image")
        if upload is None:
            return None
        if upload.size is None or upload.size > IMAGE_MAX_BYTES:
            raise forms.ValidationError(_("Afbeelding is te groot (maximaal 5 MB)."))
        return upload  # type: ignore[no-any-return]

    def clean_action_url(self) -> str:
        """Zelfde regel als het model (validate_action_url), zodat save() nooit alsnog weigert."""
        url = str(self.cleaned_data.get("action_url") or "").strip()
        validate_action_url(url)
        return url

    def clean(self) -> dict[str, Any]:
        data: dict[str, Any] = super().clean() or {}
        if data.get("action_url") and not data.get("action_label"):
            data["action_label"] = "Meer informatie"
        return data


class AgendaItemActionForm(TenantForm):
    """ID-only form voor delete/toggle op een agenda-item."""

    item_id = forms.IntegerField()
