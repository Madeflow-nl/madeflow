"""De enige buitendeur voor een nieuwe interactieve taalkeuze."""

from __future__ import annotations

from typing import Any

from django import forms
from django.utils.http import url_has_allowed_host_and_scheme

from core.language_policy import LANGUAGE_CHOICES, allowed_languages
from core.models import Tenant


class LanguageReturnForm(forms.Form):
    next = forms.CharField(required=False, max_length=2048, widget=forms.HiddenInput)

    def __init__(
        self, *args: Any, host: str = "", require_https: bool = True, **kwargs: Any
    ) -> None:
        super().__init__(*args, **kwargs)
        self.host = host
        self.require_https = require_https

    def clean_next(self) -> str:
        target: str = self.cleaned_data["next"] or "/"
        if not url_has_allowed_host_and_scheme(
            target,
            allowed_hosts={self.host},
            require_https=self.require_https,
        ):
            raise forms.ValidationError(forms.URLField.default_error_messages["invalid"])
        return target


class LanguagePreferenceForm(LanguageReturnForm):
    def __init__(self, *args: Any, tenant: Tenant | None, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.fields["language"] = forms.ChoiceField(
            label="",
            choices=[
                choice for choice in LANGUAGE_CHOICES if choice[0] in allowed_languages(tenant)
            ],
        )
