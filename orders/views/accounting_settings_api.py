"""API endpoints for accounting settings (test connection, disconnect, SnelStart connect)."""

from __future__ import annotations

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import HttpRequest, HttpResponse, JsonResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.formats import date_format
from django.utils.translation import gettext
from django.views.decorators.http import require_POST

from core.exceptions import AccountingSyncError
from core.logging import get_logger
from core.mixins import role_required
from core.models import TenantStaff
from orders.forms import (
    AutoBookInvoicesForm,
    SnelStartConnectForm,
    SnelStartSelectAdminForm,
    SyncFrequencyForm,
)
from orders.forms_accounting_setup import (
    AccountingDisconnectForm,
    ExactDivisionForm,
    SnelStartActivateForm,
)
from orders.models import AccountingConfig
from orders.services.accounting_disconnect import UnknownDelivery, disconnect
from orders.services.accounting_ledger_refresh import refresh_ledger_accounts
from orders.services.exact_connect import choose_division
from orders.services.snelstart_coupling import activation_url, connect_with_key, retry_connect

logger = get_logger(__name__)


@require_POST
@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_OWNER)
def accounting_test_connection(request: HttpRequest) -> JsonResponse:
    """Test the accounting provider connection."""
    tenant = request.tenant  # type: ignore[attr-defined]
    try:
        config = tenant.accounting_config
    except AccountingConfig.DoesNotExist:
        return JsonResponse({"success": False, "error": gettext("Geen koppeling geconfigureerd")})

    if not config.is_active:
        return JsonResponse({"success": False, "error": gettext("Koppeling niet actief")})

    try:
        if config.provider == "moneybird":
            from orders.services.providers.moneybird import test_connection
        elif config.provider == "exact":
            from orders.services.providers.exact import test_connection
        elif config.provider == "snelstart":
            from orders.services.providers.snelstart import test_connection
        else:
            return JsonResponse({"success": False, "error": gettext("Onbekende provider")})

        success = test_connection(config)
        if success:
            config.last_error = ""
            config.save(update_fields=["last_error", "updated_at"])
        return JsonResponse(
            {"success": success, "error": "" if success else gettext("Verbinding mislukt")}
        )
    except Exception as e:
        config.last_error = str(e)[:500]
        config.save(update_fields=["last_error", "updated_at"])
        return JsonResponse({"success": False, "error": str(e)[:200]})


@require_POST
@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_OWNER)
def accounting_refresh_ledger(request: HttpRequest) -> JsonResponse:
    """Ververs de grootboek-keuzelijst opnieuw uit het boekhoudpakket.

    Parameterloze actie-POST (geen user-input, dus geen Form - precedent
    ``accounting_test_connection``/``accounting_disconnect``). Delegeert de
    provider-dispatch + empty-guard volledig aan de service; raakt alleen de
    cache, nooit de mapping. OWNER-gate via ``role_required``.
    """
    tenant = request.tenant  # type: ignore[attr-defined]
    try:
        config = tenant.accounting_config
    except AccountingConfig.DoesNotExist:
        return JsonResponse({"success": False, "error": gettext("Geen koppeling geconfigureerd")})

    if not config.is_active:
        return JsonResponse({"success": False, "error": gettext("Koppeling niet actief")})

    try:
        count = refresh_ledger_accounts(config)
    except AccountingSyncError as e:
        config.last_error = str(e)[:500]
        config.save(update_fields=["last_error", "updated_at"])
        return JsonResponse({"success": False, "error": str(e)[:200]})

    _refresh_financial_accounts_safely(config)
    return JsonResponse({"success": True, "count": count})


@require_POST
@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_OWNER)
def accounting_refresh_financial_accounts(request: HttpRequest) -> JsonResponse:
    """Haal de rekeningenlijst op voor de bitcoin-tegenrekening.

    Bestaat als eigen actie omdat een koppeling die al vóór deze feature gemaakt
    was de lijst nooit heeft opgehaald: die zou anders een lege keuzelijst zien
    zonder manier om hem te vullen. Parameterloze actie-POST (geen user-input,
    dus geen Form), OWNER-gate, alleen Moneybird.
    """
    tenant = request.tenant  # type: ignore[attr-defined]
    try:
        config = tenant.accounting_config
    except AccountingConfig.DoesNotExist:
        return JsonResponse({"success": False, "error": gettext("Geen koppeling geconfigureerd")})

    if not config.is_active or config.provider != "moneybird":
        return JsonResponse(
            {"success": False, "error": gettext("Geen actieve Moneybird-koppeling")}
        )

    from orders.services.providers.moneybird import fetch_financial_accounts

    try:
        accounts = fetch_financial_accounts(config)
    except AccountingSyncError as e:
        return JsonResponse({"success": False, "error": str(e)[:200]})

    config.save(update_fields=["credentials", "updated_at"])
    return JsonResponse({"success": True, "count": len(accounts)})


def _refresh_financial_accounts_safely(config: AccountingConfig) -> None:
    """Ververs en passant ook de rekeningenlijst (Moneybird, bitcoin-tegenrekening).

    Fail-open: dit is een bijvangst van de grootboek-ververs, dus een fout mag de
    geslaagde ledger-refresh niet alsnog laten mislukken. De bakker ziet dan
    gewoon de vorige rekeningenlijst.
    """
    if config.provider != "moneybird":
        return
    try:
        from orders.services.providers.moneybird import fetch_financial_accounts

        fetch_financial_accounts(config)
        config.save(update_fields=["credentials", "updated_at"])
    except Exception:
        logger.exception("moneybird_fetch_financial_accounts_failed")


@require_POST
@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_OWNER)
def accounting_disconnect(request: HttpRequest) -> JsonResponse:
    """Ontkoppel het pakket; wat nog niet geboekt is wordt "zelf boeken" (COMMIT_6d)."""
    tenant = request.tenant  # type: ignore[attr-defined]
    form = AccountingDisconnectForm(request.POST, tenant=tenant)
    if not form.is_valid():
        return JsonResponse({"success": False, "error": gettext("Ongeldige invoer")}, status=400)
    try:
        disconnect(tenant, request.user, request, seen=form.cleaned_data["gezien"])
    except UnknownDelivery as exc:
        # Geen "uiterlijk vannacht": bij frequentie "Uit" verstuurt de nachtrun niet (6g).
        unknown = gettext(
            "Van een verzending naar het boekhoudpakket weet MadeFlow nog niet of hij is "
            "aangekomen: de dagomzet van %(datum)s. Druk bij Rapportage op Verstuur voor een "
            "periode met die dag; daarna kun je ontkoppelen."
        ) % {"datum": date_format(exc.day)}
        return JsonResponse({"success": False, "error": unknown}, status=409)
    except AccountingSyncError:
        # Er loopt een verzending (die kan nog aankomen).
        busy = gettext(
            "Er loopt nog een verzending naar het pakket; probeer het over een kwartier opnieuw."
        )
        return JsonResponse({"success": False, "error": busy}, status=409)
    return JsonResponse({"success": True})


def _snelstart_connect_error(e: AccountingSyncError) -> JsonResponse:
    """Map een provider-fout naar een specifieke error_key + HTTP-status voor de UI.

    De frontend mapt `error_key` op de gebruikers-copy (zie connect-flow in
    `templates/settings/_tab_facturatie.html`).
    """
    status = e.status_code
    if status == 401:
        return JsonResponse(
            {"success": False, "error_key": "invalid_key", "error": str(e)}, status=400
        )
    if status == 403:
        return JsonResponse(
            {"success": False, "error_key": "no_api_access", "error": str(e)}, status=400
        )
    if status is not None and 500 <= status < 600:
        return JsonResponse(
            {"success": False, "error_key": "unavailable", "error": str(e)}, status=502
        )
    return JsonResponse({"success": False, "error_key": "error", "error": str(e)}, status=400)


@require_POST
@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_OWNER)
def accounting_snelstart_connect(request: HttpRequest) -> JsonResponse:
    """Connect SnelStart (scenario B: tenant levert alleen de maatwerksleutel).

    De platform-brede primary_key komt uit settings. Na het opslaan haalt de view
    eenmalig metadata op (dat valideert meteen de sleutel) en cachet die. Faalt het,
    dan blijft de koppeling niet-actief en krijgt de UI een specifieke error_key.
    """
    tenant = request.tenant  # type: ignore[attr-defined]
    form = SnelStartConnectForm(request.POST, tenant=tenant)
    if not form.is_valid():
        return JsonResponse(
            {
                "success": False,
                "error_key": "invalid_input",
                "error": gettext("Vul je maatwerksleutel in."),
            },
            status=400,
        )

    primary_key = settings.SNELSTART_PRIMARY_KEY
    if not primary_key:
        return JsonResponse(
            {
                "success": False,
                "error_key": "not_available",
                "error": gettext(
                    "SnelStart-koppeling is nog niet beschikbaar. Neem contact op met MadeFlow."
                ),
            },
            status=503,
        )

    client_key = form.cleaned_data["maatwerksleutel"]
    config, _created = AccountingConfig.objects.get_or_create(
        tenant=tenant, defaults={"provider": "snelstart"}
    )
    try:
        metadata = connect_with_key(config, client_key, actor=request.user, request=request)
    except AccountingSyncError as e:
        return _snelstart_connect_error(e)
    administrations = metadata["administrations"]

    default_admin_name = administrations[0].get("naam", "") if administrations else ""
    return JsonResponse(
        {
            "success": True,
            "needs_admin_choice": len(administrations) > 1,
            "administrations": [
                {"id": str(a.get("id", "")), "naam": a.get("naam", "")} for a in administrations
            ],
            "admin_count": len(administrations),
            "tax_rate_count": len(metadata["tax_rates"]),
            "ledger_count": len(metadata["ledger_accounts"]),
            "default_admin_name": default_admin_name,
        }
    )


@require_POST
@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_OWNER)
def accounting_snelstart_select_admin(request: HttpRequest) -> JsonResponse:
    """Sla de gekozen SnelStart-administratie op (alleen relevant bij >1 admin)."""
    tenant = request.tenant  # type: ignore[attr-defined]
    try:
        config = tenant.accounting_config
    except AccountingConfig.DoesNotExist:
        return JsonResponse({"success": False, "error": gettext("Geen koppeling")}, status=400)

    form = SnelStartSelectAdminForm(request.POST, tenant=tenant)
    if not form.is_valid():
        return JsonResponse(
            {"success": False, "error": gettext("Kies een administratie.")}, status=400
        )

    admin_id = form.cleaned_data["administration_id"]
    creds = config.credentials or {}
    valid_ids = {str(a.get("id", "")) for a in creds.get("administrations_cache", [])}
    if admin_id not in valid_ids:
        return JsonResponse(
            {"success": False, "error": gettext("Onbekende administratie.")}, status=400
        )

    creds["selected_admin_id"] = admin_id
    config.credentials = creds
    config.save(update_fields=["credentials", "updated_at"])
    return JsonResponse({"success": True})


@require_POST
@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_OWNER)
def accounting_exact_choose_division(request: HttpRequest) -> HttpResponse:
    """Leg vast in welke Exact-administratie MadeFlow boekt en haal de rekeningen op."""
    from orders.views.accounting_oauth import load_exact_ledgers

    tenant = request.tenant  # type: ignore[attr-defined]
    back = redirect("core:settings_tab", tab="boekhouding")
    try:
        config = tenant.accounting_config
    except AccountingConfig.DoesNotExist:
        return back
    form = ExactDivisionForm(request.POST, tenant=tenant)
    valid = form.is_valid()
    if form.cleaned_data.get("wizard"):
        back = redirect(f"{reverse('orders:setup_wizard')}?step=2")
    if not valid:
        messages.error(request, "Kies een administratie.")
        return back
    try:
        choose_division(config, form.cleaned_data["division"], actor=request.user, request=request)
        load_exact_ledgers(tenant, config)
        config.save(update_fields=["credentials", "updated_at"])
    except AccountingSyncError as e:
        # Geen halve koppeling: zonder rekeningen blijft hij uit tot het opnieuw lukt.
        config.is_active = False
        config.save(update_fields=["is_active", "updated_at"])
        messages.error(request, f"Administratie kiezen mislukt: {e}")
        return back
    from orders.services.providers.exact_rights import check_rights_after_connect

    check_rights_after_connect(config)
    messages.success(request, "Administratie gekozen. Richt nu de boekhouding in.")
    return back


@require_POST
@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_OWNER)
def accounting_save_sync_frequency(request: HttpRequest) -> JsonResponse:
    """Save sync frequency setting for the accounting config."""
    tenant = request.tenant  # type: ignore[attr-defined]
    try:
        config = tenant.accounting_config
    except AccountingConfig.DoesNotExist:
        return JsonResponse({"success": False, "error": gettext("Geen koppeling")}, status=400)

    freq_form = SyncFrequencyForm(request.POST, tenant=tenant)
    if not freq_form.is_valid():
        return JsonResponse(
            {"success": False, "error": gettext("Ongeldige frequentie")}, status=400
        )
    frequency = freq_form.cleaned_data["sync_frequency"]
    valid_choices = {c[0] for c in AccountingConfig.SYNC_FREQUENCY_CHOICES}
    if frequency not in valid_choices:
        return JsonResponse(
            {"success": False, "error": gettext("Ongeldige frequentie")}, status=400
        )

    config.sync_frequency = frequency
    config.save(update_fields=["sync_frequency", "updated_at"])
    return JsonResponse({"success": True})


@require_POST
@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_OWNER)
def accounting_save_auto_book_invoices(request: HttpRequest) -> JsonResponse:
    """Sla de toggle 'facturen automatisch open boeken' op (alleen Moneybird)."""
    tenant = request.tenant  # type: ignore[attr-defined]
    try:
        config = tenant.accounting_config
    except AccountingConfig.DoesNotExist:
        return JsonResponse({"success": False, "error": gettext("Geen koppeling")}, status=400)

    if config.provider != "moneybird":
        return JsonResponse(
            {"success": False, "error": gettext("Alleen beschikbaar voor Moneybird")}, status=400
        )

    form = AutoBookInvoicesForm(request.POST, tenant=tenant)
    if not form.is_valid():
        return JsonResponse({"success": False, "error": gettext("Ongeldige waarde")}, status=400)

    config.auto_book_invoices = form.cleaned_data["auto_book_invoices"]
    config.save(update_fields=["auto_book_invoices", "updated_at"])
    return JsonResponse({"success": True})


@require_POST
@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_OWNER)
def accounting_save_ledger_mapping(request: HttpRequest) -> JsonResponse:
    """Sla de grootboek-mapping fail-closed op (COMMIT_3).

    Body = JSON-dict ``{ledger_category: grootboek-id}``. De mapping is een
    dynamische dict (keys hangen af van de tenant-categorieën), dus geen rigide
    Django-Form maar expliciete server-side validatie (ADR-0002 staat dit toe):

    * elke key moet een ``ledger_category`` van deze tenant zijn, OF een vaste
      systeemsleutel uit ``SYSTEM_LEDGER_KEY_SET`` (1300/1600/kas);
    * elke niet-lege value moet een grootboek-id zijn dat in de provider-cache
      van deze tenant zit (via ``ledger_options``);
    * lege value = "rubriek niet ingesteld" -> overgeslagen, niet opgeslagen.

    Eén ongeldige key/value -> 400 en niets opslaan (geen halve mapping, geen
    id-injectie, geen cross-tenant id).
    """
    import json

    from orders.services.accounting_ledger_options import (
        SYSTEM_LEDGER_KEY_SET,
        ledger_options,
    )
    from orders.services.accounting_lines import REVENUE_RATE_KEYS
    from products.models import ProductCategory

    tenant = request.tenant  # type: ignore[attr-defined]
    try:
        config = tenant.accounting_config
    except AccountingConfig.DoesNotExist:
        return JsonResponse({"success": False, "error": gettext("Geen koppeling")}, status=400)

    try:
        mapping = json.loads(request.body)
    except (json.JSONDecodeError, ValueError):
        return JsonResponse({"success": False, "error": gettext("Ongeldig formaat")}, status=400)

    if not isinstance(mapping, dict):
        return JsonResponse({"success": False, "error": gettext("Ongeldig formaat")}, status=400)

    valid_categories = set(
        ProductCategory.objects.for_tenant(tenant)
        .exclude(ledger_category="")
        .values_list("ledger_category", flat=True)
    )
    valid_ids = {opt["id"] for opt in ledger_options(config)}

    cleaned: dict[str, str] = {}
    cleared: set[str] = set()
    for key, value in mapping.items():
        # Geldig = een tenant-rubriek OF een vaste systeemsleutel (1300/1600/kas).
        # De systeemsleutels zijn een gesloten allowlist uit SYSTEM_LEDGER_KEYS.
        if key not in valid_categories and key not in SYSTEM_LEDGER_KEY_SET:
            return JsonResponse(
                {
                    "success": False,
                    "error": gettext("Onbekende rubriek: %(sleutel)s") % {"sleutel": key},
                },
                status=400,
            )
        value_str = str(value or "")
        if value_str == "":
            # Omzet per tarief is een modus-schakelaar: leeg betekent echt "uit" (ADR-0014).
            # Andere systeemsleutels blijven bij leeg staan (anders breekt de dagomzet).
            if key in REVENUE_RATE_KEYS:
                cleared.add(key)
            continue
        if value_str not in valid_ids:
            return JsonResponse(
                {"success": False, "error": gettext("Ongeldig grootboek")}, status=400
            )
        cleaned[key] = value_str

    # Merge i.p.v. replace: wat het scherm niet meestuurt blijft staan. Sinds 10c3 (2 dec 2026)
    # toont de tab alleen nog de rekeningen van het oude memoriaal; rubrieken, omzet per tarief
    # en 1300 kiest de eigenaar in de wizard en mogen hier nooit verdwijnen.
    existing = config.credentials.get("ledger_accounts_mapping", {})
    merged = {**existing, **cleaned}
    for key in cleared:
        merged.pop(key, None)
    config.credentials["ledger_accounts_mapping"] = merged
    config.save(update_fields=["credentials", "updated_at"])
    return JsonResponse({"success": True})


@require_POST
@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_OWNER)
def accounting_snelstart_retry(request: HttpRequest) -> HttpResponse:
    """Koppel opnieuw na een mislukte Create van SnelStart, met de sleutel die er al ligt."""
    tenant = request.tenant  # type: ignore[attr-defined]
    config = AccountingConfig.objects.filter(tenant=tenant).first()
    try:
        if config is None:
            raise AccountingSyncError(
                gettext("Er is geen mislukte SnelStart-koppeling om opnieuw te proberen.")
            )
        retry_connect(config, actor=request.user, request=request)
        messages.success(request, gettext("Gekoppeld met SnelStart."))
    except AccountingSyncError as e:
        messages.error(request, str(e))
    return redirect("core:settings_tab", tab="boekhouding")


@require_POST
@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_OWNER)
def accounting_snelstart_activate(request: HttpRequest) -> HttpResponse:
    """Stuur de eigenaar naar SnelStart om de koppeling te leggen (activatielink + webhook)."""
    tenant = request.tenant  # type: ignore[attr-defined]
    back = request.build_absolute_uri(reverse("core:settings_tab", kwargs={"tab": "boekhouding"}))
    form = SnelStartActivateForm(request.POST, tenant=tenant)
    akkoord = bool(form.is_valid() and form.cleaned_data["scopes_akkoord"])
    try:
        url = activation_url(
            tenant,
            back,
            scopes_akkoord=akkoord,
            actor=request.user,
            request=request,
        )
    except AccountingSyncError as e:
        messages.error(request, str(e))
        return redirect("core:settings_tab", tab="boekhouding")
    logger.info("snelstart_activate_started", extra={"tenant": tenant.pk})
    # Geen redirect(url): de CSP (form-action 'self') weigert een 302 naar SnelStart
    # na een formulier stil. Zie templates/settings/snelstart_doorsturen.html.
    return render(request, "settings/snelstart_doorsturen.html", {"activation_url": url})
