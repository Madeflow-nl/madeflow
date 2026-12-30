"""Customers views package.

Split uit customers/views.py voor onderhoudbaarheid:
- crud.py: customer_list / customer_create / customer_edit
- detail.py: customer_detail / customer_statement_matrix / customer_search
- account.py: 6 customer_account_* views + _customer_edit_url helper
- invoice.py: customer_invoice_preview / customer_generate_invoice
- api.py: _customer_base_queryset + 5 *_api endpoints

Re-exports laten URL-config en bestaande tests onveranderd werken.
"""

from __future__ import annotations

from .account import (
    customer_account_create,
    customer_account_send_password_reset,
    customer_account_send_welcome,
    customer_account_toggle,
    reset_account_setting,
    update_account_setting,
    update_facturatie_mode,
    update_mail_preferences,
    update_note,
)
from .api import (
    _customer_base_queryset,
    customer_archive_api,
    customer_delete_api,
    customer_detail_api,
    customer_list_api,
    customer_set_category_api,
)
from .crud import (
    customer_create,
    customer_edit,
    customer_list,
)
from .detail import (
    customer_detail,
    customer_search,
    customer_statement_matrix,
)
from .invoice import (
    customer_generate_invoice,
    customer_invoice_preview,
)

__all__ = [
    "_customer_base_queryset",
    "customer_account_create",
    "customer_account_send_password_reset",
    "customer_account_send_welcome",
    "customer_account_toggle",
    "customer_archive_api",
    "customer_create",
    "customer_delete_api",
    "customer_detail",
    "customer_detail_api",
    "customer_edit",
    "customer_generate_invoice",
    "customer_invoice_preview",
    "customer_list",
    "customer_list_api",
    "customer_search",
    "customer_set_category_api",
    "customer_statement_matrix",
    "reset_account_setting",
    "update_account_setting",
    "update_facturatie_mode",
    "update_mail_preferences",
    "update_note",
]
