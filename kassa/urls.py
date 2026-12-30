"""URL configuration voor de kassa-subdomein-app (kassa.<tenant>).

De sessie wordt NIET over subdomeinen gedeeld (`SESSION_COOKIE_DOMAIN` is niet
gezet, cookies zijn host-only), dus de cashier logt op `kassa.<tenant>` zelf in.
We hergebruiken de bestaande backoffice-login-view (Django `LoginView` +
`auth/login.html`); geen eigen login-logica.

`next_page="/"` zorgt dat de default post-login-redirect naar de kassa-landing
gaat i.p.v. de globale `LOGIN_REDIRECT_URL` (= "/orders/", bestaat hier niet).
"""

from __future__ import annotations

from axes.decorators import axes_dispatch
from django.conf import settings
from django.conf.urls.static import static
from django.contrib.auth.views import LogoutView
from django.urls import include, path
from django_ratelimit.decorators import ratelimit

from accounts.views.totp import totp_recovery_login, totp_verify
from api.views.printbrug import PrintOpdrachtenView, PrintResultaatView
from api.views.webshop_dates import available_dates
from api.views.webshop_slots import slot_availability_view
from core.views_language import language_preference
from core.views_offline import offline_service_worker
from customers.views.detail import customer_search
from kassa import (
    views,
    views_balie,
    views_bitcoin,
    views_bonprinter,
    views_cadeaubon,
    views_dagafsluiten,
    views_dagrapport,
    views_factuur,
    views_factuur_betalen,
    views_kastelling,
    views_korting,
    views_pin,
    views_pin_receipt,
    views_pin_terminal,
    views_profiel,
    views_reservering,
    views_softpos,
    views_tafel_keuzes,
    views_tafelplan,
)
from kassa.views_afhaal_edit import pickup_edit_lines, pickup_refund
from kassa.views_manifest import kassa_manifest
from orders.views.order_list_api import order_list_api
from orders.views.picker_api import free_line_config, picker_categories, picker_products
from payments.terminal_provider_ccv import NOTIFICATION_PATH as CCV_NOTIFICATION_PATH
from payments.terminal_provider_pinvandaag import CALLBACK_PATH as PINVANDAAG_CALLBACK_PATH
from payments.views import webhook_view
from payments.views_ccv_notification import ccv_notification
from payments.views_pinvandaag_callback import pinvandaag_callback

app_name = "kassa"

urlpatterns = [
    path("taal/", language_preference, name="language"),
    # Offline afrekenen: service worker op de kassa-host (bereik "/"), zie core.views_offline.
    path("offline-sw.js", offline_service_worker, name="offline_service_worker"),
    # De kassa als app (PLAN_KASSA_HANDHELD C12): manifest per zaak, publiek (zonder cookies).
    path("manifest.webmanifest", kassa_manifest, name="manifest"),
    # brandkit.css levert de per-tenant K5-tokens; nodig op zowel de
    # login-pagina als de shell. branding is niet globaal, dus expliciet
    # mounten op het kassa-subdomein.
    path("branding/", include("branding.urls")),
    # Picker-API hergebruikt op het kassa-subdomein (zelfde paden als de
    # backoffice, zodat product-picker.js' default + hardcoded categories-URL
    # werken). Cashier-gated via role_required in de view zelf.
    path("orders/api/picker-products/", picker_products, name="picker_products"),
    path("orders/api/picker-categories/", picker_categories, name="picker_categories"),
    path("orders/api/free-line-config/", free_line_config, name="free_line_config"),
    # Klant-zoeken voor modus "Nieuwe bestelling" (cashier-gated in de view zelf).
    path("customers/api/search/", customer_search, name="customer_search"),
    # Afhaal-modus: orderlijst (filter=vandaag_afhalen) hergebruikt op het kassa-
    # subdomein; cashier-gated in de view zelf.
    path("orders/api/list/", order_list_api, name="order_list_api"),
    # Tijdslot-beschikbaarheid voor modus "Nieuwe bestelling": hergebruikt het
    # bestaande webshop-checkout-endpoint (AllowAny + ratelimit, tenant uit host).
    path("api/checkout-config/slots/", slot_availability_view, name="checkout-slots"),
    # Beschikbare afhaaldatums voor de kassa-datumkiezer ("Nieuwe bestelling"):
    # hergebruikt het webshop-endpoint (AllowAny + tenant uit host). Read-only.
    path("api/available-dates/", available_dates, name="available-dates"),
    # Printbrug (ADR-0024): de kassa-app leidt de server af van het kassa-adres, dus de
    # ingang moet ook op deze host staan. Zelfde views als op de backoffice-host.
    path(
        "api/v1/printbrug/opdrachten/",
        PrintOpdrachtenView.as_view(),
        name="printbrug-opdrachten",
    ),
    path(
        "api/v1/printbrug/opdrachten/<int:job_id>/resultaat/",
        PrintResultaatView.as_view(),
        name="printbrug-resultaat",
    ),
    # Eigen kassa-login met "onthoud mij op dit apparaat" (COMMIT_5). Eigen
    # template zodat de gedeelde backoffice-login (auth/login.html) ongemoeid blijft.
    # axes_dispatch geeft ook de kassa-wachtwoord-login de brute-force-lockout;
    # de IP-rem begrenst raden over veel accounts tegelijk (AUTH-01).
    path(
        "login/",
        ratelimit(key="ip", rate="30/h", method="POST", block=True)(
            axes_dispatch(views_pin.KassaLoginView.as_view())
        ),
        name="login",
    ),
    # Tweede factor na een wachtwoordlogin op de kassa-host (ISO-2); zelfde namen als
    # op de backoffice zodat de TOTP-gate en de templates ze hier ook vinden.
    # Inschrijven blijft op de backoffice.
    path("account/2fa/verifieren/", totp_verify, name="totp-verify"),
    path("account/2fa/herstelcode/", totp_recovery_login, name="totp-recovery-login"),
    # "Onthoud mij" na de tweede factor: apparaat pas dan vertrouwen.
    path("apparaat/vertrouwen/", views_pin.device_trust_after_2fa, name="device_trust_after_2fa"),
    # Pincode-ontgrendelen op een vertrouwd apparaat (COMMIT_4/6a): lock-scherm,
    # device-gate + lockout in de service.
    path("pin/unlock/", views_pin.pin_unlock, name="pin_unlock"),
    # Pincode instellen door de ingelogde medewerker (COMMIT_6b).
    path("pin/set/", views_pin.pin_set, name="pin_set"),
    # Wachtwoord instellen op de kassa-host na een invite (cashier/employee,
    # voornaam-login COMMIT_6); reverse zonder namespace.
    path("wachtwoord-instellen/<uidb64>/<token>/", views_pin.password_set, name="password_set"),
    # Eigen Profiel: voornaam instellen (uniek per bakkerij) + uitloggen.
    # Elke ingelogde medewerker (cashier-rol of hoger); reverse zonder namespace.
    path("profiel/", views_profiel.profiel, name="profiel"),
    # Dagafsluiten: over-aantallen per product invoeren (derving-vangst A3);
    # bereikt vanuit het profiel-menu, cashier-gated in de view.
    path("dagafsluiten/", views_dagafsluiten.dagafsluiten, name="dagafsluiten"),
    # Kassatelling: de la tellen en naast het systeembedrag leggen (kassatelling
    # COMMIT_8); bereikt vanuit het profiel-menu, cashier-gated in de view.
    path("kassatelling/", views_kastelling.kastelling, name="kastelling"),
    path("kassatelling/eerdere/", views_kastelling.kastelling_lijst, name="kastelling-lijst"),
    path(
        "kassatelling/<int:telling_id>/",
        views_kastelling.kastelling_detail,
        name="kastelling-detail",
    ),
    path(
        "kassatelling/<int:telling_id>/pdf/",
        views_kastelling.kastelling_pdf,
        name="kastelling-pdf",
    ),
    path("logout/", LogoutView.as_view(next_page="/login/"), name="logout"),
    path("api/checkout/", views.checkout, name="checkout"),
    # Sessiecheck bij de eerste tik: verlopen = doorverwijzing, sessie.js -> pin-scherm.
    path("api/sessie/", views.sessie_check, name="sessie_check"),
    path("api/korting/quote/", views_korting.korting_quote, name="korting_quote"),
    path("api/cadeaubon/saldo/", views_cadeaubon.cadeaubon_saldo_api, name="cadeaubon_saldo"),
    path(
        "api/cadeaubon/verkocht/", views_cadeaubon.cadeaubon_verkocht_api, name="cadeaubon_verkocht"
    ),
    path("api/cadeaubon/printen/", views_cadeaubon.cadeaubon_printen_api, name="cadeaubon_printen"),
    path(
        "api/cadeaubon/inwisselen/",
        views_cadeaubon.cadeaubon_inwisselen_api,
        name="cadeaubon_inwisselen",
    ),
    # Bonprinters (PLAN_BONPRINTERS C7): storingen, "Bon printen" en "La open".
    path("api/printstatus/", views_bonprinter.printstatus_view, name="printstatus"),
    path("api/bon-printen/", views_bonprinter.bon_printen, name="bon_printen"),
    path("api/la-open/", views_bonprinter.la_open, name="la_open"),
    path("api/dagrapport/", views_dagrapport.dagrapport_api, name="dagrapport_api"),
    path(
        "api/printopdracht/<int:pk>/",
        views_bonprinter.printopdracht_status,
        name="printopdracht_status",
    ),
    path("api/place-order/", views.place_order, name="place_order"),
    # Tafel opslaan (parked sale): opslaan/lijst/weggooien/terugladen, cashier-gated.
    path("api/held-cart/save/", views.held_cart_save, name="held_cart_save"),
    path("api/held-cart/list/", views.held_cart_list, name="held_cart_list"),
    path("api/held-cart/discard/", views.held_cart_discard, name="held_cart_discard"),
    path("api/held-cart/resume/", views.held_cart_resume, name="held_cart_resume"),
    # Tafelplan (horeca-prototype): de zaal tekenen en aan een tafel bestellen.
    # Anders dan held-cart hangt hier een echte Order aan de tafel.
    # Reserveer direct: melding over het hele scherm tot 'Gezien' (docs/features/reserveer-direct.md)
    path(
        "api/reserveringen/meldingen/",
        views_reservering.reservering_meldingen,
        name="reservering_meldingen",
    ),
    path(
        "api/reserveringen/gezien/",
        views_reservering.reservering_gezien,
        name="reservering_gezien",
    ),
    path("api/tables/", views_tafelplan.tables_list, name="tables_list"),
    path("api/tables/plan/", views_tafelplan.floor_plan_save, name="floor_plan_save"),
    # Bouwlaag van de zaal: muren, deuren, ramen en inrichting.
    path("api/floor/", views_tafelplan.floor_elements, name="floor_elements"),
    path("api/floor/save/", views_tafelplan.floor_elements_save, name="floor_elements_save"),
    path("api/floor/size/", views_tafelplan.floor_size_save, name="floor_size_save"),
    path("api/tables/open/", views_tafelplan.table_open, name="table_open"),
    path("api/balie/open/", views_balie.balie_open, name="balie_open"),
    path("api/balie/teruggeven/", views_balie.balie_teruggeven, name="balie_teruggeven"),
    path("api/factuur/zoeken/", views_factuur_betalen.factuur_zoeken, name="factuur_zoeken"),
    path("api/factuur/betalen/", views_factuur_betalen.factuur_betalen, name="factuur_betalen"),
    path("api/tables/add/", views_tafelplan.table_add_lines, name="table_add_lines"),
    path("api/tables/settle/", views_tafelplan.table_settle, name="table_settle"),
    path("api/tables/release/", views_tafelplan.table_release, name="table_release"),
    path("api/tables/cancel/", views_tafelplan.table_cancel, name="table_cancel"),
    path("api/tables/pin/start/", views_tafelplan.table_pin_start, name="table_pin_start"),
    path("api/tables/edit-lines/", views_tafelplan.table_edit_lines, name="table_edit_lines"),
    path(
        "api/tables/line-keuzes/",
        views_tafel_keuzes.table_line_keuzes,
        name="table_line_keuzes",
    ),
    path("api/tables/move/", views_tafelplan.table_move, name="table_move"),
    path("api/tables/merge/", views_tafelplan.table_merge, name="table_merge"),
    path(
        "api/tables/standaardrij/",
        views_tafelplan.table_standaardrij,
        name="table_standaardrij",
    ),
    path("api/tables/qr/start/", views_tafelplan.table_qr_start, name="table_qr_start"),
    path("api/tables/qr/cancel/", views_tafelplan.table_qr_cancel, name="table_qr_cancel"),
    path(
        "api/tables/bitcoin/start/",
        views_tafelplan.table_bitcoin_start,
        name="table_bitcoin_start",
    ),
    path(
        "api/tables/bitcoin/cancel/",
        views_tafelplan.table_bitcoin_cancel,
        name="table_bitcoin_cancel",
    ),
    path(
        "api/tables/pin/cancel/",
        views_tafelplan.table_pin_cancel,
        name="table_pin_cancel",
    ),
    path("api/tables/split-pay/", views_tafelplan.table_split_pay, name="table_split_pay"),
    path("api/tables/tip/", views_tafelplan.table_tip, name="table_tip"),
    path("api/tables/receipt/", views_tafelplan.table_receipt_view, name="table_receipt"),
    path(
        "api/tables/open/overview/",
        views_tafelplan.tables_open_overview,
        name="tables_open_overview",
    ),
    # Uitverkocht-tik (nee-verkopen dag-teller, cashier-gated in de view).
    path("api/lost-sale/", views.lost_sale_register, name="lost_sale_register"),
    path("api/lost-sale/undo/", views.lost_sale_undo, name="lost_sale_undo"),
    # Retour van een directe kassa-verkoop (COMMIT_4, cashier-gated in de view).
    path("api/retour/", views.retour, name="retour"),
    # Factuur sturen vanuit Geschiedenis (cashier-gated in de view).
    path("api/factuur/", views_factuur.factuur_sturen, name="factuur_sturen"),
    path("api/factuur/<int:order_id>/", views_factuur.factuur_info, name="factuur_info"),
    # Online (QR) betaling: start + status-poll + publieke bedankpagina, plus de
    # bestaande Mollie-webhook gemount op de kassa-host (Mollie callt kassa.<tenant>).
    path("api/qr/start/", views.qr_start, name="qr_start"),
    path("api/qr/status/", views.qr_status, name="qr_status"),
    path("api/qr/cancel/", views.qr_cancel, name="qr_cancel"),
    # Bitcoin (Lightning) aan de toonbank. Status en annuleren lopen bewust via
    # de qr_-endpoints hierboven: die zijn methode-neutraal.
    path("api/bitcoin/start/", views_bitcoin.bitcoin_start, name="bitcoin_start"),
    # Pinterminal: dit iPad onthoudt welke terminal het aanstuurt (mollie-pinterminal C6).
    path("api/pin/terminal/set/", views_pin_terminal.set_device_terminal, name="pin_terminal_set"),
    # Pinterminal-betaling (mollie-pinterminal C8): start (terminal loeit) + status-poll
    # + annuleren (stopt de terminal). Spiegelt de QR-endpoints; cashier-gated in de view.
    path("api/pin/start/", views_pin_terminal.pin_start, name="pin_start"),
    path("api/pin/status/", views_pin_terminal.pin_status, name="pin_status"),
    path("api/pin/cancel/", views_pin_terminal.pin_cancel, name="pin_cancel"),
    path("api/pin/receipt/", views_pin_receipt.pin_receipt, name="pin_receipt"),
    path(
        "api/pin/receipt/reprint/",
        views_pin_receipt.pin_receipt_reprint,
        name="pin_receipt_reprint",
    ),
    # Afhaal-afrekenen (COMMIT_6): markeer afgehaald / contant-pin / QR.
    path("api/pickup/settle/", views.pickup_settle, name="pickup_settle"),
    # Upsell: extra artikelen op een afhaal-order (cashier-gated in de view).
    path("api/pickup/upsell/", views.pickup_upsell, name="pickup_upsell"),
    # Regels wijzigen (aantal/verwijderen) van een afhaal-order aan de balie
    # (COMMIT_3, cashier-gated in de view; hergebruikt OrderEditService).
    path("api/pickup/edit-lines/", pickup_edit_lines, name="pickup_edit_lines"),
    path("api/pickup/korting/", views_korting.pickup_korting, name="pickup_korting"),
    # Contant terug na een verlaging van een vooruitbetaalde afhaal-order
    # (COMMIT_4, cashier-gated in de view; legt een Refund-record vast).
    path("api/pickup/refund/", pickup_refund, name="pickup_refund"),
    path("api/pickup/qr/start/", views.pickup_qr_start, name="pickup_qr_start"),
    path("api/pickup/qr/cancel/", views.pickup_qr_cancel, name="pickup_qr_cancel"),
    path(
        "api/pickup/bitcoin/start/",
        views_bitcoin.pickup_bitcoin_start,
        name="pickup_bitcoin_start",
    ),
    # Afhaal-pinbetaling op de terminal (saldo); status-poll via pin_status. Afbreken
    # via een eigen endpoint dat de order BEHOUDT (i.t.t. counter pin_cancel).
    path("api/pickup/pin/start/", views_pin_terminal.pickup_pin_start, name="pickup_pin_start"),
    path("api/pickup/pin/cancel/", views_pin_terminal.pickup_pin_cancel, name="pickup_pin_cancel"),
    path("api/payments/webhook/", webhook_view, name="payments-webhook"),
    # Notificaties van CCV (statuswijziging, terminalmelding); bewijs is de handtekening.
    path(CCV_NOTIFICATION_PATH.lstrip("/"), ccv_notification, name="payments-ccv-notification"),
    # Callback van Pin Vandaag (niet ondertekend): bewijs is het geheim per betaling.
    path(
        f"{PINVANDAAG_CALLBACK_PATH.lstrip('/')}<str:secret>/",
        pinvandaag_callback,
        name="payments-pinvandaag-callback",
    ),
    # Terugkeer uit de CCV SoftPOS-app (Tap to Pay, C17); leest de uitkomst bij de server.
    path("softpos/terug/", views_softpos.softpos_terug, name="softpos_terug"),
    path("betaald/", views.qr_thanks, name="qr_thanks"),
    path("betaald/<uuid:token>/", views.qr_thanks, name="qr_thanks_token"),
    path("", views.kassa_landing, name="landing"),
]

# Devserver: productfoto's ook op de kassa-host (in productie serveert Caddy /media/ voor elke host).
if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)

# role_required raist PermissionDenied; deze handler rendert de kassa-403
# (standalone, geen backoffice-base.html).
handler403 = "kassa.views.permission_denied"
