from __future__ import annotations

from typing import TYPE_CHECKING, Any

from django import forms
from django.core.exceptions import ValidationError
from django.utils.translation import gettext
from PIL import Image

from announcements.models import Announcement
from announcements.services_image import prepare_announcement_image
from core.forms import TenantModelForm
from core.validators import validate_uploaded_image
from orders.models import PickupLocation

if TYPE_CHECKING:
    from core.models import Tenant


ANNOUNCEMENT_IMAGE_MAX_BYTES = 10 * 1024 * 1024  # 10 MB, telefoonfoto's


class AnnouncementForm(TenantModelForm):
    # Geen modelveld in Meta.fields: de view zet de foto via
    # services_image.apply_announcement_image (JPEG voor mailclients).
    # ImageField: Pillow weigert server-side niet-afbeeldingen (fail-closed).
    image = forms.ImageField(required=False)
    remove_image = forms.BooleanField(required=False)

    class Meta:
        model = Announcement
        fields = [
            "title",
            "body",
            "start_date",
            "end_date",
            "is_active",
            "blocks_orders",
            "pickup_locations",
            "show_on_website",
            "show_in_order_confirmation",
            "show_in_order_modified",
            "show_in_ready_for_pickup",
            "show_in_invoice",
        ]
        widgets = {
            "start_date": forms.DateInput(attrs={"type": "date"}),
            "end_date": forms.DateInput(attrs={"type": "date"}),
            "body": forms.Textarea(attrs={"rows": 4}),
            "pickup_locations": forms.CheckboxSelectMultiple(),
        }

    def __init__(self, *args: Any, tenant: Tenant | None = None, **kwargs: Any) -> None:
        super().__init__(*args, tenant=tenant, **kwargs)
        # Tenant-isolatie-vangnet: alleen eigen locaties kiesbaar; pks van een andere
        # tenant worden door de queryset geweigerd (ModelMultipleChoiceField).
        location_field = self.fields["pickup_locations"]
        assert isinstance(location_field, forms.ModelMultipleChoiceField)
        location_field.queryset = PickupLocation.objects.filter(tenant=tenant)

    def clean_image(self) -> Any:
        upload = self.cleaned_data.get("image")
        if upload is None:
            return None
        if upload.size is None or upload.size > ANNOUNCEMENT_IMAGE_MAX_BYTES:
            raise ValidationError(gettext("De foto mag maximaal 10 MB zijn."))
        # Zelfde formaatlijst als het modelveld (jpeg/png/gif/webp, magic bytes);
        # het modelveld-validator draait niet omdat image buiten Meta.fields valt.
        validate_uploaded_image(upload)
        # Proefverwerking: een kapotte of niet te decoderen foto wordt hier een
        # nette formulierfout in plaats van een 500 na het opslaan.
        try:
            prepare_announcement_image(upload)
        except (OSError, ValueError, Image.DecompressionBombError) as exc:
            raise ValidationError(
                gettext("Deze foto kan niet worden verwerkt. Kies een andere JPG of PNG.")
            ) from exc
        upload.seek(0)
        return upload

    def clean_title(self) -> str:
        return str(self.cleaned_data["title"]).strip()

    def clean_body(self) -> str:
        return str(self.cleaned_data["body"]).strip()

    def clean(self) -> dict[str, Any]:
        cleaned = super().clean() or {}

        start = cleaned.get("start_date")
        end = cleaned.get("end_date")
        if start and end and end < start:
            raise ValidationError({"end_date": "Einddatum moet op of na startdatum liggen."})

        # Spiegelt de model-relaxatie: een blokkerende sluiting mag stil zijn (geen kanaal).
        channel_fields = (
            "show_on_website",
            "show_in_order_confirmation",
            "show_in_order_modified",
            "show_in_ready_for_pickup",
            "show_in_invoice",
        )
        if not cleaned.get("blocks_orders") and not any(
            cleaned.get(name) for name in channel_fields
        ):
            raise ValidationError(gettext("Selecteer minimaal een kanaal."))

        return cleaned


class ToggleAnnouncementForm(forms.Form):
    pk = forms.IntegerField(min_value=1)

    def __init__(self, *args: Any, tenant: Tenant, **kwargs: Any) -> None:
        self.tenant = tenant
        super().__init__(*args, **kwargs)

    def clean_pk(self) -> Announcement:
        pk = self.cleaned_data["pk"]
        announcement = Announcement.objects.filter(tenant=self.tenant, pk=pk).first()
        if announcement is None:
            raise ValidationError(gettext("Mededeling niet gevonden."))
        return announcement


class DeleteAnnouncementForm(forms.Form):
    pk = forms.IntegerField(min_value=1)

    def __init__(self, *args: Any, tenant: Tenant, **kwargs: Any) -> None:
        self.tenant = tenant
        super().__init__(*args, **kwargs)

    def clean_pk(self) -> Announcement:
        pk = self.cleaned_data["pk"]
        announcement = Announcement.objects.filter(tenant=self.tenant, pk=pk).first()
        if announcement is None:
            raise ValidationError(gettext("Mededeling niet gevonden."))
        return announcement
