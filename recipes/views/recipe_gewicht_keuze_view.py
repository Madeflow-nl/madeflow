"""De vraag tussen batchgewicht en productgewicht, voordat het productformulier opslaat.

``GET /recipes/api/recipes/<id>/gewicht-keuze/?product=&gewicht=&stuks=``: geeft
``{"gewicht_keuze": {gewicht, batch_gewicht, stuks_voorstel} | null}``. Het formulier toont de
vraag zodra recept, gewicht of stuks veranderen (klikproef 10 dec 2026: hij kwam pas na een
geweigerde opslag). Dezelfde regel als de controle bij opslaan (``gewicht_keuze_vraag``).

Alleen HTTP; de logica staat in recipes/services/productgewicht.py.
"""

from __future__ import annotations

from django.contrib.auth.decorators import login_required
from django.http import HttpRequest, JsonResponse
from django.utils.translation import gettext as _
from django.views.decorators.http import require_GET
from django_ratelimit.decorators import ratelimit

from core.mixins import role_required
from core.models import TenantStaff
from products.models import Product
from recipes.forms import GewichtKeuzeVraagForm
from recipes.models import Recipe
from recipes.services.productgewicht import gewicht_keuze_vraag


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_BAKER)
@ratelimit(key="user", rate="120/m", method="GET", block=True)  # type: ignore[untyped-decorator]
@require_GET
def recipe_gewicht_keuze_api(request: HttpRequest, recipe_id: int) -> JsonResponse:
    """De keuze die het productformulier nu moet vragen, of null. Alleen lezen."""
    # audit: geen gebruikersactie - alleen lezen
    tenant = request.tenant  # type: ignore[attr-defined]
    form = GewichtKeuzeVraagForm(request.GET)
    if not form.is_valid():
        return JsonResponse({"error": _("Ongeldige invoer")}, status=400)
    recept = Recipe.objects.filter(pk=recipe_id, tenant=tenant, is_active=True).first()
    if recept is None:
        return JsonResponse({"error": _("Recept niet gevonden")}, status=404)
    product = None
    if form.cleaned_data["product"] is not None:
        product = Product.objects.filter(pk=form.cleaned_data["product"], tenant=tenant).first()
        if product is None:
            return JsonResponse({"error": _("Product niet gevonden")}, status=404)
    keuze = gewicht_keuze_vraag(
        product, recept, form.cleaned_data["gewicht"], form.cleaned_data["stuks"]
    )
    return JsonResponse({"gewicht_keuze": keuze})
