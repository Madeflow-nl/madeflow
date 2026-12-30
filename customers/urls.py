"""
Customer URL configuration.
"""

from django.urls import path

from . import views
from .api.email_actions_views import ReactivateCustomerEmailView
from .views.merge import customer_merge
from .views.timeline import beoordeling_verwijderen, customer_timeline

app_name = "customers"

urlpatterns = [
    path("", views.customer_list, name="list"),
    path("nieuw/", views.customer_create, name="create"),
    path("<int:customer_id>/", views.customer_detail, name="detail"),
    path("<int:customer_id>/edit/", views.customer_edit, name="customer_edit"),
    path("<int:customer_id>/samenvoegen/", customer_merge, name="merge"),
    path("<int:customer_id>/tijdlijn/", customer_timeline, name="timeline"),
    path(
        "<int:customer_id>/tijdlijn/beoordeling-verwijderen/",
        beoordeling_verwijderen,
        name="beoordeling_verwijderen",
    ),
    path(
        "<int:customer_id>/account/aanmaken/",
        views.customer_account_create,
        name="customer_account_create",
    ),
    path(
        "<int:customer_id>/account/toggle/",
        views.customer_account_toggle,
        name="customer_account_toggle",
    ),
    path(
        "<int:customer_id>/account/setting/<str:field_name>/set/",
        views.update_account_setting,
        name="update_account_setting",
    ),
    path(
        "<int:customer_id>/account/facturatie-mode/",
        views.update_facturatie_mode,
        name="update_facturatie_mode",
    ),
    path(
        "<int:customer_id>/notitie/",
        views.update_note,
        name="update_note",
    ),
    path(
        "<int:customer_id>/mailvoorkeuren/",
        views.update_mail_preferences,
        name="update_mail_preferences",
    ),
    path(
        "<int:customer_id>/account/setting/<str:field_name>/reset/",
        views.reset_account_setting,
        name="reset_account_setting",
    ),
    path(
        "<int:customer_id>/account/wachtwoord-reset/",
        views.customer_account_send_password_reset,
        name="customer_account_password_reset",
    ),
    path(
        "<int:customer_id>/account/welkomstmail/",
        views.customer_account_send_welcome,
        name="customer_account_send_welcome",
    ),
    path(
        "<int:customer_id>/factureer/preview/",
        views.customer_invoice_preview,
        name="customer_invoice_preview",
    ),
    path(
        "<int:customer_id>/factureer/",
        views.customer_generate_invoice,
        name="customer_generate_invoice",
    ),
    path(
        "<int:customer_id>/export-statement.pdf",
        views.customer_statement_matrix,
        name="export_statement_matrix",
    ),
    path("api/search/", views.customer_search, name="customer_search"),
    path("api/list/", views.customer_list_api, name="customer_list_api"),
    path("api/<int:customer_id>/detail/", views.customer_detail_api, name="customer_detail_api"),
    path("api/<int:customer_id>/delete/", views.customer_delete_api, name="customer_delete_api"),
    path("api/<int:customer_id>/archive/", views.customer_archive_api, name="customer_archive_api"),
    path(
        "api/<int:customer_id>/set-category/",
        views.customer_set_category_api,
        name="customer_set_category_api",
    ),
    path(
        "api/<int:customer_id>/reactivate-email/",
        ReactivateCustomerEmailView.as_view(),
        name="api_reactivate_email",
    ),
]
