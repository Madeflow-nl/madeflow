"""
Orders views package.

Split uit orders/views.py voor onderhoudbaarheid.
Alle public views worden hier geëxporteerd zodat bestaande
imports (urls.py, bakery_backoffice/urls.py) blijven werken.
"""

from .cancel import cancel_order, refund_sync, retry_refund, verschil_terugstorten
from .credit_note_api import (
    credit_note_create,
    credit_note_route_preview,
    credit_refund_action,
    credit_refund_refresh,
)
from .dashboard import dashboard, get_dashboard_context
from .helpers import _build_order_queryset, _get_order_customer_label
from .inbox import get_inbox_count, get_inbox_items
from .invoice_detail import invoice_delete_draft, invoice_detail
from .invoice_list import invoice_list
from .invoice_list_api import (
    invoice_detail_api,
    invoice_generate_all,
    invoice_list_api,
    invoice_mark_paid,
    invoice_pending_api,
    invoice_retry_sync,
    invoice_send,
    invoice_send_dunning,
    invoice_send_reminder,
)
from .openstaande_rekeningen import markeer_betaald
from .order_api import (
    api_add_order_line,
    api_notify_order_modified,
    api_products,
    api_split_execute,
    api_split_preview,
    api_update_order_lines,
    api_update_remarks,
    create_invoice_view,
)
from .order_create import order_create
from .order_detail import (
    bulk_update_status,
    order_detail,
    pickup_slot_options,
    update_order_status,
)
from .order_list import order_list, order_list_post
from .order_list_api import order_list_api
from .pdf_views import (
    batch_packing_slips,
    laadlijst_dag,
    packing_slip,
    packing_slip_print_preview,
)
from .quickview import order_quickview
from .reports_accounting import (
    reports_accounting_export,
    reports_boekhouding_api,
    reports_sync_to_accounting,
)
from .reports_data_api import (
    reports_category_api,
    reports_debtors_api,
    reports_keuzelijst_api,
    reports_product_api,
)
from .reports_export import reports_export_csv
from .reports_integrity import (
    reports_integrity,
    reports_integrity_run,
    reports_integrity_status,
)
from .reports_kpi_api import reports_chart_api, reports_kpi_api
from .reports_page import reports_page

__all__ = [
    "_build_order_queryset",
    "_get_order_customer_label",
    "api_add_order_line",
    "api_notify_order_modified",
    "api_products",
    "cancel_order",
    "create_invoice_view",
    "api_split_execute",
    "api_split_preview",
    "api_update_order_lines",
    "api_update_remarks",
    "batch_packing_slips",
    "bulk_update_status",
    "dashboard",
    "get_dashboard_context",
    "get_inbox_count",
    "get_inbox_items",
    "credit_note_create",
    "credit_note_route_preview",
    "credit_refund_action",
    "credit_refund_refresh",
    "invoice_delete_draft",
    "invoice_detail",
    "invoice_detail_api",
    "invoice_generate_all",
    "invoice_list",
    "invoice_list_api",
    "invoice_mark_paid",
    "invoice_pending_api",
    "invoice_retry_sync",
    "invoice_send",
    "invoice_send_dunning",
    "invoice_send_reminder",
    "markeer_betaald",
    "order_create",
    "order_detail",
    "order_list",
    "order_list_post",
    "order_list_api",
    "order_quickview",
    "pickup_slot_options",
    "packing_slip",
    "laadlijst_dag",
    "packing_slip_print_preview",
    "reports_accounting_export",
    "reports_boekhouding_api",
    "reports_category_api",
    "reports_chart_api",
    "reports_debtors_api",
    "reports_export_csv",
    "reports_integrity",
    "reports_integrity_run",
    "reports_integrity_status",
    "reports_kpi_api",
    "reports_page",
    "reports_keuzelijst_api",
    "reports_product_api",
    "reports_sync_to_accounting",
    "retry_refund",
    "verschil_terugstorten",
    "refund_sync",
    "update_order_status",
]
