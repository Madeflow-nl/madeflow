"""Accounts views package.

Split uit accounts/views.py voor onderhoudbaarheid:
- backoffice_list.py: account-listing/API/detail (read-only)
- backoffice_crud.py: account-CRUD + password-set voor backoffice-staff
- shop_auth.py: webshop login/logout/password-forgot/set
- shop_signup.py: account aanmaken zonder bestelling (aanvraag + activeren)
- shop_self_service.py: bestellingen, profiel, herinnering-instellingen, unsubscribe
- tokens.py: axes lockout response, reminder-activate-link, demo + shop auto-login

Alle publieke views worden hier ge-exporteerd zodat URL-configs en de
AXES_LOCKOUT_CALLABLE-setting blijven werken zonder caller-aanpassing.
"""

from __future__ import annotations

from .backoffice_crud import (
    account_edit,
    account_send_password_link,
    account_toggle,
    backoffice_password_set,
)
from .backoffice_list import (
    account_detail_api,
    account_list,
    account_list_api,
)
from .email_preferences import email_preferences_update, mail_unsubscribe
from .shop_auth import (
    shop_account_setup,
    shop_login,
    shop_logout,
    shop_magic_link_request,
    shop_password_forgot,
    shop_password_set,
)
from .shop_self_service import (
    shop_orders,
    shop_profile,
    shop_reminder_disable,
    shop_reminder_dismiss,
    shop_reminder_set,
    shop_reminder_update,
    shop_settings,
    shop_unsubscribe,
)
from .shop_signup import shop_signup_activate, shop_signup_request, shop_welcome
from .tokens import (
    axes_lockout_response,
    demo_auto_login,
    magic_login,
    make_magic_login_token,
    make_shop_auto_login_token,
    reminder_activate_view,
    shop_auto_login,
)

__all__ = [
    "account_detail_api",
    "account_edit",
    "account_list",
    "account_list_api",
    "account_send_password_link",
    "account_toggle",
    "axes_lockout_response",
    "backoffice_password_set",
    "demo_auto_login",
    "email_preferences_update",
    "magic_login",
    "mail_unsubscribe",
    "make_magic_login_token",
    "make_shop_auto_login_token",
    "reminder_activate_view",
    "shop_account_setup",
    "shop_auto_login",
    "shop_login",
    "shop_logout",
    "shop_magic_link_request",
    "shop_orders",
    "shop_password_forgot",
    "shop_password_set",
    "shop_profile",
    "shop_reminder_disable",
    "shop_reminder_dismiss",
    "shop_reminder_set",
    "shop_reminder_update",
    "shop_settings",
    "shop_signup_activate",
    "shop_signup_request",
    "shop_welcome",
    "shop_unsubscribe",
]
