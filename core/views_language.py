"""Eén HTTP-ingang voor de gevalideerde interactieve taalvoorkeur."""

from __future__ import annotations

from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.http import HttpRequest, HttpResponse, HttpResponseRedirect, JsonResponse
from django.shortcuts import render
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_http_methods
from django.views.decorators.vary import vary_on_headers
from django_ratelimit.decorators import ratelimit

from core.forms_language import LanguagePreferenceForm, LanguageReturnForm
from core.language_profiles import get_request_staff
from core.services.language_preference import set_language_preference

_BASES = {
    "bakery_backoffice.urls": "base.html",
    "shop.urls": "webshop/base.html",
    "shop.urls_website": "webshop/base.html",
    "kassa.urls": "kassa/language_base.html",
}


def _page(
    request: HttpRequest, form: LanguagePreferenceForm, base: str, *, failed: bool = False
) -> HttpResponse:
    if request.method == "POST" and request.headers.get("Accept") == "application/json":
        return JsonResponse({"error": "invalid_language_preference"}, status=400)
    classes = {
        "base.html": ("form-select", "bo-btn bo-btn-primary", "bo-btn bo-btn-secondary"),
        "webshop/base.html": ("field-input", "btn btn-primary", "btn btn-secondary"),
        "kassa/language_base.html": ("", "k-pin-submit", "k-pin-link"),
    }[base]
    target = form.cleaned_data.get("next", "/") if form.is_bound else form.initial["next"]
    return render(
        request,
        "components/language_form.html",
        {
            "form": form,
            "language_base": base,
            "return_url": target,
            "save_failed": failed,
            "language_select_class": classes[0],
            "language_button_class": classes[1],
            "language_back_class": classes[2],
        },
        status=400 if failed else 200,
    )


def _get_page(request: HttpRequest, base: str) -> HttpResponse:
    return_form = LanguageReturnForm(
        request.GET, host=request.get_host(), require_https=request.is_secure()
    )
    valid = return_form.is_valid()
    form = LanguagePreferenceForm(
        tenant=getattr(request, "tenant", None),
        initial={
            "language": request.LANGUAGE_CODE,
            "next": return_form.cleaned_data.get("next", "/"),
        },
    )
    return _page(request, form, base, failed=not valid)


@require_http_methods(["GET", "POST"])
@csrf_protect
@never_cache
@vary_on_headers("Accept")
@ratelimit(key="ip", rate="30/m", method="POST", block=True)  # type: ignore[untyped-decorator]
def language_preference(request: HttpRequest) -> HttpResponse:
    # audit: profielwijzigingen worden atomair in set_language_preference gelogd.
    face = getattr(request, "urlconf", settings.ROOT_URLCONF)
    if face not in _BASES or getattr(request, "tenant", None) is None:
        raise PermissionDenied
    if face not in ("shop.urls", "shop.urls_website") and (
        not request.user.is_authenticated
        or not request.user.is_active
        or (not request.user.is_superuser and get_request_staff(request) is None)
    ):
        raise PermissionDenied
    base = _BASES[face]
    if request.method == "GET":
        return _get_page(request, base)
    form = LanguagePreferenceForm(
        request.POST,
        tenant=getattr(request, "tenant", None),
        host=request.get_host(),
        require_https=request.is_secure(),
    )
    if not form.is_valid():
        return _page(request, form, base, failed=True)
    try:
        choice = set_language_preference(request=request, language=form.cleaned_data["language"])
    except ValueError:
        return _page(request, form, base, failed=True)
    request.LANGUAGE_CODE = choice.language
    response: HttpResponse = (
        JsonResponse({"language": choice.language, "next": form.cleaned_data["next"]})
        if request.headers.get("Accept") == "application/json"
        else HttpResponseRedirect(form.cleaned_data["next"])
    )
    if choice.guest:
        response.set_cookie(
            settings.LANGUAGE_COOKIE_NAME,
            choice.language,
            max_age=365 * 24 * 60 * 60,
            path="/",
            secure=True,
            httponly=True,
            samesite="Lax",
        )
    return response
