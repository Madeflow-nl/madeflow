"""Buitendeur voor bio-certificaten in de backoffice (docs/features/winkelpaginas.md)."""

from __future__ import annotations

from typing import Any

from django import forms
from django.utils.translation import gettext, gettext_lazy

from core.models import Tenant
from sourcing.models import Supplier
from sourcing.models_certificaat import BioCertificaat, traces_url_fout


class BioCertificaatForm(forms.ModelForm):  # type: ignore[type-arg]
    """Certificaat toevoegen of wijzigen; leverancier leeg = de eigen bakkerij."""

    class Meta:
        model = BioCertificaat
        fields = [
            "supplier",
            "nummer",
            "controleorgaan",
            "geldig_van",
            "geldig_tot",
            "traces_url",
            "producten",
            "laatste_inspectie",
        ]
        labels = {
            "supplier": gettext_lazy("Van wie"),
            "nummer": gettext_lazy("Certificaatnummer"),
            "controleorgaan": gettext_lazy("Controleorgaan"),
            "geldig_van": gettext_lazy("Geldig van"),
            "geldig_tot": gettext_lazy("Geldig tot en met"),
            "traces_url": gettext_lazy("Link naar TRACES"),
            "producten": gettext_lazy("Wat het dekt"),
            "laatste_inspectie": gettext_lazy("Laatste goedgekeurde inspectie"),
        }
        widgets = {
            "geldig_van": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
            "geldig_tot": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
            "laatste_inspectie": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
            "producten": forms.Textarea(attrs={"rows": 2}),
        }

    def __init__(self, *args: Any, tenant: Tenant, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.instance.tenant = tenant
        veld = self.fields["supplier"]
        assert isinstance(veld, forms.ModelChoiceField)
        veld.queryset = Supplier.objects.for_tenant(tenant).filter(is_active=True)
        veld.empty_label = gettext("Mijn eigen bakkerij")
        veld.required = False
        for naam, f in self.fields.items():
            klasse = "form-textarea" if naam == "producten" else "form-input"
            f.widget.attrs.setdefault("class", klasse)

    def clean_traces_url(self) -> str:
        url = str(self.cleaned_data.get("traces_url") or "").strip()
        fout = traces_url_fout(url)
        if fout:
            raise forms.ValidationError(fout)
        return url

    def clean_nummer(self) -> str:
        nummer = str(self.cleaned_data.get("nummer") or "").strip()
        dubbel = BioCertificaat.objects.for_tenant(self.instance.tenant).filter(nummer=nummer)
        if self.instance.pk:
            dubbel = dubbel.exclude(pk=self.instance.pk)
        if dubbel.exists():
            raise forms.ValidationError(gettext("Dit certificaatnummer staat er al in."))
        return nummer
