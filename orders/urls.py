"""
Order URL configuration.
"""

from django.urls import path
from django.views.generic import RedirectView

from payments.views_payout import uitbetalingen as payout_uitbetalingen

from . import views
from .api.order_email_views import ResendOrderEmailView
from .views import pos_api
from .views.accounting_export import accounting_export_page
from .views.accounting_home_list import accounting_home_list
from .views.accounting_oauth import (
    accounting_oauth_finish,
    exact_oauth_callback,
    exact_oauth_start,
    moneybird_oauth_callback,
    moneybird_oauth_start,
)
from .views.accounting_settings_api import (
    accounting_disconnect,
    accounting_exact_choose_division,
    accounting_refresh_financial_accounts,
    accounting_refresh_ledger,
    accounting_save_auto_book_invoices,
    accounting_save_ledger_mapping,
    accounting_save_sync_frequency,
    accounting_snelstart_activate,
    accounting_snelstart_connect,
    accounting_snelstart_retry,
    accounting_snelstart_select_admin,
    accounting_test_connection,
)
from .views.accounting_setup import (
    accounting_readback_accept,
    accounting_reconnect_gap,
    accounting_setup_refresh,
)
from .views.betaalverzoek_opnieuw import betaalverzoek_opnieuw
from .views.bulk_status_api import BulkStatusView
from .views.dashboard_api import (
    dashboard_action_required_partial,
    dashboard_contact_partial,
    dashboard_new_orders_partial,
)
from .views.herroeping import herroeping_verwerken
from .views.ingepakt import ingepakt
from .views.interne_over import interne_over, interne_over_dag
from .views.interne_voorstel_api import interne_voorstel
from .views.invoice_download import InvoiceDownloadView, InvoicePdfView
from .views.klantnaam import bestelling_klantnaam
from .views.mislukte_pogingen import mislukte_bestelpogingen
from .views.no_revenue_reasons import no_revenue_reason_save
from .views.order_delete import bestelling_verwijderen
from .views.order_settlement_api import SettleOrderView
from .views.picker_api import free_line_config, picker_categories, picker_products
from .views.pin_niet_bevestigd import pin_niet_bevestigd, pin_niet_bevestigd_afhandelen
from .views.retour_ontvangen import (
    retour_gratis_maken,
    retour_ontvangen,
    retourcode_sturen,
    retourlabel_opnieuw,
)
from .views.setup_wizard import (
    setup_wizard,
    setup_wizard_activate,
    setup_wizard_checklist,
    setup_wizard_confirm,
    setup_wizard_invite,
    setup_wizard_money,
    setup_wizard_oauth_start,
    setup_wizard_revoke,
    setup_wizard_rights,
    setup_wizard_rights_request,
)
from .views.setup_wizard_accountant import accountant_page
from .views.setup_wizard_accountant_connect import (
    accountant_choose,
    accountant_connect_finish,
    accountant_connect_start,
)
from .views.setup_wizard_route import (
    setup_wizard_approve,
    setup_wizard_login_request,
    setup_wizard_route,
)
from .views.verzend_acties import (
    verzend_actie,
    verzend_adres,
    verzend_print,
    verzend_status,
    verzend_verzonden,
)
from .views_boekhouding_controle import boekhouding_controle
from .views_settings_winkel_dicht import winkel_dicht

app_name = "orders"

urlpatterns = [
    path("dashboard/", views.dashboard, name="dashboard"),
    path(
        "dashboard/api/new-orders/",
        dashboard_new_orders_partial,
        name="dashboard_new_orders_partial",
    ),
    path(
        "dashboard/api/action-required/",
        dashboard_action_required_partial,
        name="dashboard_action_required_partial",
    ),
    path("dashboard/api/contact/", dashboard_contact_partial, name="dashboard_contact_partial"),
    path("", views.order_list, name="list"),
    path("post/", views.order_list_post, name="post"),
    # Oude tab "Klaar om te versturen" (bladwijzers): nu de tab Post.
    path(
        "verzenden/",
        RedirectView.as_view(url="/orders/post/", query_string=False),
        name="klaar_om_te_versturen",
    ),
    path("ingepakt/", ingepakt, name="ingepakt"),
    path("verzenden/actie/", verzend_actie, name="verzend_actie"),
    path("verzenden/print/", verzend_print, name="verzend_print"),
    path("verzenden/adres/", verzend_adres, name="verzend_adres"),
    path("verzenden/status/", verzend_status, name="verzend_status"),
    path("verzenden/verzonden/", verzend_verzonden, name="verzend_verzonden"),
    path("mislukte-pogingen/", mislukte_bestelpogingen, name="mislukte_pogingen"),
    path("pin-niet-bevestigd/", pin_niet_bevestigd, name="pin_niet_bevestigd"),
    path(
        "pin-niet-bevestigd/<int:pk>/afhandelen/",
        pin_niet_bevestigd_afhandelen,
        name="pin_niet_bevestigd_afhandelen",
    ),
    path("api/list/", views.order_list_api, name="api_list"),
    path(
        "openstaand/",
        RedirectView.as_view(url="/orders/facturen/?tab=open", permanent=True),
        name="openstaande_rekeningen",
    ),
    # Invoice (facturen) endpoints
    path("facturen/<int:invoice_id>/", views.invoice_detail, name="invoice_detail"),
    path("facturen/<int:invoice_id>/pdf/", InvoicePdfView.as_view(), name="invoice_pdf"),
    path("facturen/", views.invoice_list, name="invoice_list"),
    path("facturen/api/list/", views.invoice_list_api, name="invoice_list_api"),
    path("facturen/api/generate-all/", views.invoice_generate_all, name="invoice_generate_all"),
    path("facturen/api/pending/", views.invoice_pending_api, name="invoice_pending_api"),
    path(
        "facturen/api/<int:invoice_id>/detail/",
        views.invoice_detail_api,
        name="invoice_detail_api",
    ),
    path(
        "facturen/api/<int:invoice_id>/mark-paid/",
        views.invoice_mark_paid,
        name="invoice_mark_paid",
    ),
    path(
        "facturen/api/<int:invoice_id>/delete-draft/",
        views.invoice_delete_draft,
        name="invoice_delete_draft",
    ),
    path(
        "facturen/api/<int:invoice_id>/send/",
        views.invoice_send,
        name="invoice_send",
    ),
    path(
        "facturen/api/<int:invoice_id>/send-reminder/",
        views.invoice_send_reminder,
        name="invoice_send_reminder",
    ),
    path(
        "facturen/api/<int:invoice_id>/send-dunning/",
        views.invoice_send_dunning,
        name="invoice_send_dunning",
    ),
    path(
        "facturen/api/<int:invoice_id>/retry-sync/",
        views.invoice_retry_sync,
        name="invoice_retry_sync",
    ),
    path(
        "facturen/api/<int:invoice_id>/create-credit-note/",
        views.credit_note_create,
        name="invoice_create_credit_note",
    ),
    path(
        "facturen/api/<int:invoice_id>/credit-route/",
        views.credit_note_route_preview,
        name="credit_note_route_preview",
    ),
    path(
        "facturen/api/<int:invoice_id>/credit-refund/",
        views.credit_refund_action,
        name="credit_refund_action",
    ),
    path(
        "facturen/api/<int:invoice_id>/credit-refund/refresh/",
        views.credit_refund_refresh,
        name="credit_refund_refresh",
    ),
    path("create/", views.order_create, name="create"),
    path("<int:order_id>/", views.order_detail, name="detail"),
    path("<int:order_id>/verwijderen/", bestelling_verwijderen, name="verwijderen"),
    path(
        "<int:order_id>/pickup-slot-options/",
        views.pickup_slot_options,
        name="pickup_slot_options",
    ),
    path("<int:order_id>/update-status/", views.update_order_status, name="update_status"),
    path("bulk-update-status/", views.bulk_update_status, name="bulk_update_status"),
    path("<int:order_id>/packing-slip/", views.packing_slip, name="packing_slip"),
    path("<int:order_id>/invoice/", InvoiceDownloadView.as_view(), name="order_invoice"),
    path("packing-slips/batch/", views.batch_packing_slips, name="batch_packing_slips"),
    path("laadlijst/", views.laadlijst_dag, name="laadlijst_dag"),
    path("<int:order_id>/over/", interne_over, name="interne_over"),
    path("over/", interne_over_dag, name="interne_over_dag"),
    path("<int:order_id>/print-preview/", views.packing_slip_print_preview, name="print_preview"),
    path("<int:order_id>/cancel/", views.cancel_order, name="cancel_order"),
    path(
        "<int:order_id>/retour/<int:retour_id>/ontvangen/",
        retour_ontvangen,
        name="retour_ontvangen",
    ),
    path("<int:order_id>/retourcode/", retourcode_sturen, name="retourcode_sturen"),
    path(
        "<int:order_id>/retour/<int:retour_id>/gratis/",
        retour_gratis_maken,
        name="retour_gratis_maken",
    ),
    path(
        "<int:order_id>/herroeping/<int:herroeping_id>/verwerken/",
        herroeping_verwerken,
        name="herroeping_verwerken",
    ),
    path(
        "<int:order_id>/retour/<int:retour_id>/label-opnieuw/",
        retourlabel_opnieuw,
        name="retourlabel_opnieuw",
    ),
    path("<int:order_id>/refund/retry/", views.retry_refund, name="retry_refund"),
    path("<int:order_id>/refund/sync/", views.refund_sync, name="refund_sync"),
    path(
        "<int:order_id>/refund/verschil/",
        views.verschil_terugstorten,
        name="refund_difference",
    ),
    path("<int:order_id>/markeer-betaald/", views.markeer_betaald, name="markeer_betaald"),
    path(
        "<int:order_id>/betaalverzoek-opnieuw/",
        betaalverzoek_opnieuw,
        name="betaalverzoek_opnieuw",
    ),
    path("<int:order_id>/invoice/create/", views.create_invoice_view, name="create_invoice"),
    # API endpoints for order editing
    path("<int:order_id>/lines/update/", views.api_update_order_lines, name="api_update_lines"),
    path("<int:order_id>/lines/add/", views.api_add_order_line, name="api_add_line"),
    path("<int:order_id>/remarks/update/", views.api_update_remarks, name="api_update_remarks"),
    path("<int:order_id>/klantnaam/", bestelling_klantnaam, name="klantnaam"),
    path(
        "<int:order_id>/notify-modified/",
        views.api_notify_order_modified,
        name="api_notify_modified",
    ),
    path(
        "<int:order_id>/resend-email/",
        ResendOrderEmailView.as_view(),
        name="api_resend_email",
    ),
    # Order split endpoints
    path("<int:order_id>/split/preview/", views.api_split_preview, name="api_split_preview"),
    path("<int:order_id>/split/execute/", views.api_split_execute, name="api_split_execute"),
    # Bulk status API endpoint
    path("api/bulk-status/", BulkStatusView.as_view(), name="bulk_status_api"),
    path("api/settle/", SettleOrderView.as_view(), name="settle_api"),
    path("settings/redenen-geen-omzet/", no_revenue_reason_save, name="no_revenue_reason_save"),
    # POS API endpoints
    path("api/pos-products/", pos_api.pos_products, name="pos_products"),
    path("api/pos-categories/", pos_api.pos_categories, name="pos_categories"),
    path("api/interne-voorstel/", interne_voorstel, name="interne_voorstel"),
    path(
        "api/picker-products/",
        picker_products,
        name="picker_products",
    ),
    path(
        "api/picker-categories/",
        picker_categories,
        name="picker_categories",
    ),
    path(
        "api/free-line-config/",
        free_line_config,
        name="free_line_config",
    ),
    # QuickView AJAX endpoint
    path("<int:pk>/quickview/", views.order_quickview, name="order_quickview"),
    # Boekhoudexport
    path("facturen/export/csv/", accounting_export_page, name="accounting_export"),
    path("settings/winkel-dicht/", winkel_dicht, name="winkel_dicht"),
    # Accounting settings API
    path("settings/api/accounting/test/", accounting_test_connection, name="accounting_test"),
    path(
        "settings/api/accounting/disconnect/", accounting_disconnect, name="accounting_disconnect"
    ),
    path(
        "settings/api/accounting/inrichting/verversen/",
        accounting_setup_refresh,
        name="accounting_setup_refresh",
    ),
    path(
        "settings/api/accounting/klopt-zo/",
        accounting_readback_accept,
        name="accounting_readback_accept",
    ),
    path(
        "settings/api/accounting/tussendoor/",
        accounting_reconnect_gap,
        name="accounting_reconnect_gap",
    ),
    path("settings/boekhouding/inrichten/", setup_wizard, name="setup_wizard"),
    path(
        "settings/boekhouding/inrichten/lijst/",
        setup_wizard_checklist,
        name="setup_wizard_checklist",
    ),
    path(
        "settings/boekhouding/inrichten/geld/",
        setup_wizard_money,
        name="setup_wizard_money",
    ),
    path(
        "settings/boekhouding/inrichten/inloggen/",
        setup_wizard_oauth_start,
        name="setup_wizard_oauth_start",
    ),
    path(
        "settings/boekhouding/inrichten/activeren/",
        setup_wizard_activate,
        name="setup_wizard_activate",
    ),
    path(
        "settings/boekhouding/inrichten/wie/",
        setup_wizard_route,
        name="setup_wizard_route",
    ),
    path(
        "settings/boekhouding/inrichten/login/vraag/",
        setup_wizard_login_request,
        name="setup_wizard_login_request",
    ),
    path(
        "settings/boekhouding/inrichten/rechten/",
        setup_wizard_rights,
        name="setup_wizard_rights",
    ),
    path(
        "settings/boekhouding/inrichten/rechten/vraag/",
        setup_wizard_rights_request,
        name="setup_wizard_rights_request",
    ),
    path(
        "settings/boekhouding/inrichten/opslaan/",
        setup_wizard_confirm,
        name="setup_wizard_confirm",
    ),
    path(
        "settings/boekhouding/inrichten/boekhouder/",
        setup_wizard_invite,
        name="setup_wizard_invite",
    ),
    path(
        "settings/boekhouding/inrichten/administratie-bevestigen/",
        setup_wizard_approve,
        name="setup_wizard_approve",
    ),
    path(
        "settings/boekhouding/inrichten/boekhouder/intrekken/",
        setup_wizard_revoke,
        name="setup_wizard_revoke",
    ),
    # Openbaar, alleen met de link (W9b); pad = invite.ACCOUNTANT_PATH.
    path("boekhouder/<str:token>/", accountant_page, name="setup_wizard_accountant"),
    # V6c: de boekhouder koppelt zelf; afronden zonder code in het adres (die zit in de cookie).
    path(
        "boekhouder/koppelen/klaar/",
        accountant_connect_finish,
        name="setup_wizard_accountant_connect_finish",
    ),
    path(
        "boekhouder/<str:token>/koppelen/",
        accountant_connect_start,
        name="setup_wizard_accountant_connect",
    ),
    path(
        "boekhouder/<str:token>/administratie/",
        accountant_choose,
        name="setup_wizard_accountant_choose",
    ),
    path(
        "settings/api/accounting/exact/administratie/",
        accounting_exact_choose_division,
        name="accounting_exact_choose_division",
    ),
    path(
        "settings/api/accounting/snelstart-connect/",
        accounting_snelstart_connect,
        name="accounting_snelstart_connect",
    ),
    path(
        "settings/api/accounting/snelstart-select-admin/",
        accounting_snelstart_select_admin,
        name="accounting_snelstart_select_admin",
    ),
    path(
        "settings/api/accounting/snelstart-activate/",
        accounting_snelstart_activate,
        name="accounting_snelstart_activate",
    ),
    path(
        "settings/api/accounting/snelstart-retry/",
        accounting_snelstart_retry,
        name="accounting_snelstart_retry",
    ),
    path(
        "settings/api/accounting/sync-frequency/",
        accounting_save_sync_frequency,
        name="accounting_save_sync_frequency",
    ),
    path(
        "settings/api/accounting/ledger-mapping/",
        accounting_save_ledger_mapping,
        name="accounting_save_ledger_mapping",
    ),
    path(
        "settings/api/accounting/refresh-ledger/",
        accounting_refresh_ledger,
        name="accounting_refresh_ledger",
    ),
    path(
        "settings/api/accounting/refresh-financial-accounts/",
        accounting_refresh_financial_accounts,
        name="accounting_refresh_financial_accounts",
    ),
    path(
        "settings/api/accounting/auto-book/",
        accounting_save_auto_book_invoices,
        name="accounting_save_auto_book_invoices",
    ),
    # OAuth callbacks
    path("oauth/start/moneybird/", moneybird_oauth_start, name="moneybird_oauth_start"),
    path("oauth/callback/moneybird/", moneybird_oauth_callback, name="moneybird_oauth_callback"),
    path("oauth/start/exact/", exact_oauth_start, name="exact_oauth_start"),
    path("oauth/callback/exact/", exact_oauth_callback, name="exact_oauth_callback"),
    path(
        "oauth/finish/<str:provider>/",
        accounting_oauth_finish,
        name="accounting_oauth_finish",
    ),
    # Rapportage
    path("rapportage/", views.reports_page, name="reports"),
    path("rapportage/zonder-boeking/", accounting_home_list, name="accounting_home_list"),
    path("rapportage/api/products/", views.reports_product_api, name="reports_product_api"),
    path(
        "rapportage/api/keuzelijst/",
        views.reports_keuzelijst_api,
        name="reports_keuzelijst_api",
    ),
    path("rapportage/api/kpi/", views.reports_kpi_api, name="reports_kpi_api"),
    path("rapportage/api/chart/", views.reports_chart_api, name="reports_chart_api"),
    path("rapportage/api/categories/", views.reports_category_api, name="reports_category_api"),
    path("rapportage/api/debtors/", views.reports_debtors_api, name="reports_debtors_api"),
    path("rapportage/export/csv/", views.reports_export_csv, name="reports_export_csv"),
    path(
        "rapportage/export/boekhouding/",
        views.reports_accounting_export,
        name="reports_accounting_export",
    ),
    path("rapportage/sync/", views.reports_sync_to_accounting, name="reports_sync"),
    path(
        "rapportage/api/boekhouding/",
        views.reports_boekhouding_api,
        name="reports_boekhouding_api",
    ),
    path("rapportage/integriteit/", views.reports_integrity, name="reports_integrity"),
    path("rapportage/integriteit/run/", views.reports_integrity_run, name="reports_integrity_run"),
    path(
        "rapportage/integriteit/status/",
        views.reports_integrity_status,
        name="reports_integrity_status",
    ),
    path("rapportage/uitbetalingen/", payout_uitbetalingen, name="payout_uitbetalingen"),
    path(
        "rapportage/boekhouding-controle/",
        boekhouding_controle,
        name="boekhouding_controle",
    ),
]
