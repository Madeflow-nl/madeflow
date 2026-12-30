"""Form voor de Producten settings-tab.

Eén veld voor nu: tenant-default voor max aantal tekens op persoonlijke
teksten in de webshop. Toekomstige product-defaults landen hier.

Eigen file (niet in core/forms.py) om baseline-creep op forms.py te
vermijden zoals afgesproken in Tripwire T2 van PLAN_TEKST_OP_PRODUCT.
"""

from __future__ import annotations

from django import forms
from django.core.validators import MaxValueValidator, MinValueValidator

from core.forms import TenantForm


class ProductenSettingsForm(TenantForm):
    """Tenant-defaults voor producten in de webshop."""

    default_custom_text_max_chars = forms.IntegerField(
        min_value=1,
        max_value=500,
        validators=[MinValueValidator(1), MaxValueValidator(500)],
        help_text=(
            "Standaard maximum aantal tekens voor persoonlijke teksten op "
            "producten. Per product overschrijfbaar in de productinstellingen."
        ),
    )
