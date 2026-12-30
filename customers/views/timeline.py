"""Klant-tijdlijn als los verzoek (partial), pas geladen bij de eerste klik op de tab.

De klantpagina rendert alle tabs bij het laden (Tripwire "Tabs laden pas bij klikken"
in ``docs/plans/PLAN_KLANT_TIJDLIJN.md``); de tijdlijn komt daarom via dit endpoint,
zodat het query-budget van het overzicht niet stijgt.

``beoordeling_verwijderen`` hoort bij dezelfde lijst: een beoordeling die de klant per
ongeluk gaf, kan de bakker hier weghalen. POST-only, dezelfde rol als de lijst zelf.
"""

from __future__ import annotations

from django.contrib.auth.decorators import login_required
from django.http import HttpRequest, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, render
from django.utils.translation import gettext as _
from django.views.decorators.http import require_GET, require_POST

from core.mixins import role_required
from core.models import TenantStaff
from customers.forms_timeline import BeoordelingVerwijderForm, TimelineFilterForm
from customers.models import Customer
from customers.services.customer_timeline import SOORTEN, bouw_tijdlijn
from products.services.rating_verwijderen import verwijder_beoordeling


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_EMPLOYEE)
@require_GET
def customer_timeline(request: HttpRequest, customer_id: int) -> HttpResponse:
    """Render één pagina van de tijdlijn van een klant van deze tenant als HTML-partial."""
    tenant = request.tenant  # type: ignore[attr-defined]
    customer = get_object_or_404(Customer.objects.for_tenant(tenant), pk=customer_id)
    filters = TimelineFilterForm(request.GET, tenant=tenant).filters()
    context = {
        "customer": customer,
        "tijdlijn": bouw_tijdlijn(customer, tenant, **filters),
        "filters": filters,
        "soorten": [(slug, _(label)) for slug, label in SOORTEN.items()],
        "gefilterd": bool(filters["soort"] or filters["alleen_misging"]),
    }
    return render(request, "customers/_partials/_tijdlijn_lijst.html", context)


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_EMPLOYEE)
@require_POST
def beoordeling_verwijderen(request: HttpRequest, customer_id: int) -> JsonResponse:
    """Haal één sterren-beoordeling van deze klant weg; antwoordt in JSON.

    De lijst wordt daarna door de browser opnieuw opgehaald, dus hier geen HTML terug.
    Een beoordeling van een andere klant of een andere bakkerij bestaat voor dit
    endpoint niet (400), net als een beoordeling die er niet meer is.
    """
    tenant = request.tenant  # type: ignore[attr-defined]
    customer = get_object_or_404(Customer.objects.for_tenant(tenant), pk=customer_id)
    form = BeoordelingVerwijderForm(request.POST, tenant=tenant, customer=customer)
    if not form.is_valid():
        return JsonResponse(
            {"ok": False, "melding": _("Deze beoordeling kon niet worden gevonden.")}, status=400
        )

    productnaam = verwijder_beoordeling(
        rating=form.cleaned_data["beoordeling_id"],
        tenant=tenant,
        customer=customer,
        actor=request.user,
    )
    return JsonResponse(
        {
            "ok": True,
            "melding": _("De beoordeling van %(product)s is weg.") % {"product": productnaam},
        }
    )
