"""Forms for production settings tabs (pakbon, recepturen, bereiding) en voorraad-correctie."""

from __future__ import annotations

from decimal import Decimal
from typing import TYPE_CHECKING, Any

from django import forms
from django.db.models import Q
from django.utils import timezone
from django.utils.translation import gettext
from django.utils.translation import gettext_lazy as _

from branding.model_choices import (
    PACKBON_PAPER_SIZE_CHOICES,
    PACKBON_SORT_DIRECTION_CHOICES,
    PACKBON_SORT_STRATEGY_CHOICES,
)
from core.forms import DutchDecimalField, TenantForm
from orders.models import PickupLocation
from production.models import BereidingsGroep, BereidingsVerkoopdag, Weekdag
from production.weekdag_namen import weekdag_naam
from products.models import Product
from recipes.constants import Uitgang
from recipes.models import Recipe

if TYPE_CHECKING:
    from core.models import Tenant


class PrintForm(TenantForm):
    packbon_footer_text = forms.CharField(widget=forms.Textarea, required=False)
    packbon_header_text_2 = forms.CharField(widget=forms.Textarea, required=False)
    packbon_show_prices = forms.BooleanField(required=False)
    packbon_paper_size = forms.ChoiceField(choices=PACKBON_PAPER_SIZE_CHOICES, initial="A5")
    packbon_sort_strategy = forms.ChoiceField(choices=PACKBON_SORT_STRATEGY_CHOICES, initial="sku")
    packbon_sort_direction = forms.ChoiceField(
        choices=PACKBON_SORT_DIRECTION_CHOICES, initial="asc"
    )
    packbon_show_sort_info = forms.BooleanField(required=False)
    clear_packbon_logo = forms.BooleanField(required=False)


class RecepturenForm(TenantForm):
    # Onder 100: verlies is een percentage van het deeg (besluit productowner 10 dec 2026).
    default_production_loss = DutchDecimalField(min_value=0, max_value=Decimal("99.9"))
    default_bake_loss = DutchDecimalField(min_value=0, max_value=Decimal("99.9"))
    default_input_mode = forms.ChoiceField(choices=[("gram", "Gram"), ("pct", "Percentage")])
    voorraad_actief = forms.BooleanField(required=False)


class ResetRecipeLossForm(TenantForm):
    """Buitendeur voor de modal-bulkactie 'volg voortaan de standaard'.

    De aangevinkte recepten laten hun eigen verlies-override vallen. De
    tenant-gescopte queryset weigert cross-tenant ids al aan de deur; de service
    ``reset_recipe_loss_to_default`` is het fail-closed vangnet. Lege keuze
    (geen vinkjes) is toegestaan: dan gebeurt er niets.
    """

    reset_recipe_ids = forms.ModelMultipleChoiceField(
        queryset=Recipe.objects.none(),
        required=False,
    )

    def __init__(self, *args: Any, tenant: Tenant | None = None, **kwargs: Any) -> None:
        super().__init__(*args, tenant=tenant, **kwargs)
        if tenant is not None:
            self.fields["reset_recipe_ids"].queryset = Recipe.objects.for_tenant(  # type: ignore[attr-defined]
                tenant
            )


class VoorraadCorrectieForm(TenantForm):
    """Buitendeur voor de voorraad-correctie in de matrix.

    De product-queryset is tenant-gescoped EN beperkt tot artikelen die voorraad
    bijhouden: recept-opt-in (``houd_voorraad`` + ``uitgang=verkoop``) OF
    product-opt-in (``Product.houd_voorraad``, het ingekochte artikel zonder
    recept). Een product van een andere tenant of zonder een van beide opt-ins
    valt aan de deur weg (nette 400). De service ``boek_voorraad_correctie`` is
    het fail-closed vangnet. Negatieve telstand wordt geweigerd (min_value=0).
    """

    product = forms.ModelChoiceField(queryset=Product.objects.none())
    correction_date = forms.DateField()
    gecorrigeerde_stand = forms.IntegerField(min_value=0)
    note = forms.CharField(max_length=200, required=False)

    def __init__(self, *args: Any, tenant: Tenant | None = None, **kwargs: Any) -> None:
        super().__init__(*args, tenant=tenant, **kwargs)
        if tenant is not None:
            self.fields["product"].queryset = Product.objects.filter(  # type: ignore[attr-defined]
                Q(houd_voorraad=True)
                | Q(recipe__houd_voorraad=True, recipe__uitgang=Uitgang.VERKOOP),
                tenant=tenant,
            )


class CopyStockForm(TenantForm):
    """Buitendeur voor "kopieer extra's van een eerdere dag".

    Regels: de bron is vandaag of eerder, het doel vandaag of later, en bron en
    doel verschillen. ``voorbeeld`` aan = alleen laten zien wat er gebeurt. De
    service ``copy_stock_production`` weigert bron == doel ook (vangnet).
    """

    source_date = forms.DateField(error_messages={"required": _("Kies de dag om van te kopiëren.")})
    target_date = forms.DateField(
        error_messages={"required": _("Kies de dag om naar te kopiëren.")}
    )
    voorbeeld = forms.BooleanField(required=False)

    def clean_source_date(self) -> Any:
        bron = self.cleaned_data["source_date"]
        if bron > timezone.localdate():
            raise forms.ValidationError(
                _("Je kunt alleen kopiëren van vandaag of een eerdere dag.")
            )
        return bron

    def clean_target_date(self) -> Any:
        doel = self.cleaned_data["target_date"]
        if doel < timezone.localdate():
            raise forms.ValidationError(_("Je kunt niet kopiëren naar een dag die al voorbij is."))
        return doel

    def clean(self) -> dict[str, Any]:
        data = super().clean() or {}
        if data.get("source_date") and data.get("source_date") == data.get("target_date"):
            raise forms.ValidationError(_("Kies een andere dag dan de dag zelf."))
        return data


class MatrixDagForm(forms.Form):
    """``?dag=YYYY-MM-DD`` op de productiematrix: open de quickview op die dag.

    Gezet door de dagpijlen als ze over de weekgrens gaan. Rommel of een lege
    waarde is geen fout maar "geen selectie"; of de dag in het getoonde bereik
    valt, toetst de view.
    """

    dag = forms.DateField(required=False, input_formats=["%Y-%m-%d"])


class BereidingsGroepForm(TenantForm):
    """Een bereidingsdag met haar verkoopdagen en vastlegtijd.

    ``groep_id`` leeg betekent een nieuwe groep. De service
    ``sla_groep_op`` herhaalt de regels als fail-closed vangnet.
    """

    groep_id = forms.IntegerField(required=False, min_value=1)
    bereidingsweekdag = forms.TypedChoiceField(choices=Weekdag.choices, coerce=int)
    vastlegtijd = forms.TimeField(
        error_messages={"invalid": _("Vul een geldig tijdstip in, bijvoorbeeld 06:00.")}
    )
    verkoopweekdagen = forms.TypedMultipleChoiceField(
        choices=Weekdag.choices,
        coerce=int,
        error_messages={"required": _("Kies minstens een verkoopdag.")},
    )
    actief = forms.BooleanField(required=False)

    def clean(self) -> dict[str, Any]:
        data = super().clean() or {}
        groep_id = data.get("groep_id")
        eigen = BereidingsGroep.objects.filter(tenant=self.tenant)
        if groep_id is not None and not eigen.filter(pk=groep_id).exists():
            raise forms.ValidationError(_("Deze bereidingsdag bestaat niet."))
        weekdag = data.get("bereidingsweekdag")
        if (
            weekdag is not None
            and eigen.exclude(pk=groep_id).filter(bereidingsweekdag=weekdag).exists()
        ):
            self.add_error(
                "bereidingsweekdag", gettext("Voor deze bereidingsdag bestaat al een groep.")
            )
        dagen = data.get("verkoopweekdagen") or []
        bezet = BereidingsVerkoopdag.objects.filter(tenant=self.tenant, weekdag__in=dagen)
        if groep_id is not None:
            bezet = bezet.exclude(groep_id=groep_id)
        if bezet.exists():
            namen = ", ".join(weekdag_naam(dag.weekdag) for dag in bezet)
            self.add_error(
                "verkoopweekdagen",
                gettext("Deze verkoopdag hoort al bij een andere bereidingsdag: %(namen)s.")
                % {"namen": namen},
            )
        return data


class VastlegtijdForm(TenantForm):
    """Het vastlegmoment van een bereidingsdag die uit de deegpotten komt."""

    bereidingsweekdag = forms.TypedChoiceField(choices=Weekdag.choices, coerce=int)
    vastlegtijd = forms.TimeField(
        error_messages={"invalid": _("Vul een geldig tijdstip in, bijvoorbeeld 06:00.")}
    )


class BereidingSchakelaarForm(TenantForm):
    """De bakkerij-schakelaar voor bereidingsdagen."""

    bereiding_actief = forms.BooleanField(required=False)
    vandaag_te_koop_publiek = forms.BooleanField(required=False)
    # Reserveer direct (docs/features/reserveer-direct.md): alleen samen met het venster.
    vandaag_reserveren = forms.BooleanField(required=False)
    reserveer_minuten = forms.IntegerField(
        required=False,
        min_value=1,
        max_value=30,
        error_messages={
            "min_value": _("Het brood ligt minstens 1 minuut vast."),
            "max_value": _("Het brood ligt hooguit 30 minuten vast."),
        },
    )

    def clean(self) -> dict[str, Any]:
        data: dict[str, Any] = super().clean() or {}
        if data.get("vandaag_reserveren") and not data.get("vandaag_te_koop_publiek"):
            self.add_error(
                "vandaag_reserveren",
                gettext("Reserveren kan alleen als je ook toont wat er vandaag nog te koop is."),
            )
        return data


class WinkelTellingForm(TenantForm):
    """Een brood tellen op het scherm Winkelvoorraad nu: hoeveel ligt er echt."""

    product = forms.ModelChoiceField(
        queryset=Product.objects.none(),
        error_messages={"invalid_choice": _("Kies een product van deze bakkerij.")},
    )
    geteld = forms.IntegerField(
        min_value=0, error_messages={"min_value": _("Een telling kan niet onder nul liggen.")}
    )

    def __init__(self, *args: Any, tenant: Tenant | None = None, **kwargs: Any) -> None:
        super().__init__(*args, tenant=tenant, **kwargs)
        if tenant is not None:
            self.fields["product"].queryset = Product.objects.for_tenant(  # type: ignore[attr-defined]
                tenant
            )


class WinkellocatieForm(TenantForm):
    """Welke afhaallocatie de winkel is; leeg haalt de aanwijzing weg."""

    locatie = forms.ModelChoiceField(
        queryset=PickupLocation.objects.none(),
        required=False,
        error_messages={"invalid_choice": _("Kies een locatie van deze bakkerij.")},
    )

    def __init__(self, *args: Any, tenant: Tenant | None = None, **kwargs: Any) -> None:
        super().__init__(*args, tenant=tenant, **kwargs)
        if tenant is not None:
            self.fields["locatie"].queryset = PickupLocation.objects.filter(  # type: ignore[attr-defined]
                tenant=tenant, is_active=True
            )


class VerwijderBereidingsGroepForm(TenantForm):
    groep_id = forms.IntegerField(min_value=1)


class WinkelBodemForm(TenantForm):
    """Bodem voor de winkel per product; leeg minimum haalt de bodem weg."""

    product = forms.ModelChoiceField(
        queryset=Product.objects.none(),
        error_messages={"invalid_choice": _("Kies een product van deze bakkerij.")},
    )
    minimum = forms.IntegerField(
        required=False,
        min_value=0,
        error_messages={"min_value": _("De bodem kan niet onder nul liggen.")},
    )

    def __init__(self, *args: Any, tenant: Tenant | None = None, **kwargs: Any) -> None:
        super().__init__(*args, tenant=tenant, **kwargs)
        if tenant is not None:
            self.fields["product"].queryset = Product.objects.for_tenant(  # type: ignore[attr-defined]
                tenant
            )
