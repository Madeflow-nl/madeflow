"""Levende styleguide-pagina (UI-borging COMMIT_5).

Superuser-only, queryloos: rendert specimens van de echte component-CSS en de
runtime-tokens zodat het UI-contract niet kan driften. Zie
``docs/features/ui-styleguide.md``.
"""

from __future__ import annotations

from collections.abc import Callable
from functools import wraps
from typing import Any

from django.http import HttpRequest, HttpResponse, HttpResponseForbidden
from django.shortcuts import redirect, render


def superuser_required(
    view_func: Callable[..., HttpResponse],
) -> Callable[..., HttpResponse]:
    """Alleen superusers: anoniem -> login, niet-superuser -> 403.

    Bewust lokaal gehouden (niet uit ``platform_admin`` geïmporteerd) zodat
    ``core`` niet van ``platform_admin`` afhangt (laag-inversie vermijden).
    """

    @wraps(view_func)
    def wrapper(request: HttpRequest, *args: Any, **kwargs: Any) -> HttpResponse:
        if not request.user.is_authenticated:
            return redirect("login")
        if not request.user.is_superuser:
            return HttpResponseForbidden("Alleen platform admins.")
        return view_func(request, *args, **kwargs)

    return wrapper


@superuser_required
def styleguide_backoffice(request: HttpRequest) -> HttpResponse:
    """Render de backoffice-styleguide (queryloos, geen tenant-data)."""
    return render(request, "backoffice/styleguide/backoffice.html")


@superuser_required
def styleguide_webshop(request: HttpRequest) -> HttpResponse:
    """Render de webshop-styleguide: standalone webshop-CSS, geen backoffice-chrome.

    Bewust geen iframe in de backoffice-pagina: de webshop-stylesheet bevat een
    globale reset die de chrome zou slopen, en framing wordt door CSP/X-Frame-Options
    geblokkeerd. Een kale, superuser-gated webshop-pagina vermijdt beide.
    """
    return render(request, "backoffice/styleguide/webshop.html")


@superuser_required
def styleguide_kassa(request: HttpRequest) -> HttpResponse:
    """Render de kassa-styleguide: standalone kassa-CSS.

    Laadt pos.css + cluster_b.css + dezelfde shell-stijl-partial als de live kassa
    (kassa/_shell_styles.html, één bron). Zelfde standalone-aanpak als webshop (T8).
    """
    return render(request, "backoffice/styleguide/kassa.html")
