"""
URL configuration for payments app.
"""

from django.urls import path

from payments.views import create_payment_view, payment_return_view, payment_test_view
from payments.views_btcpay import btcpay_test_connection
from payments.views_mollie_oauth import (
    mollie_disconnect,
    mollie_oauth_finish,
    mollie_oauth_start,
    mollie_test_connection,
)

app_name = "payments"

urlpatterns = [
    path("create/<int:order_id>/", create_payment_view, name="create"),
    path("return/<int:order_id>/", payment_return_view, name="return"),
    path("test/", payment_test_view, name="test"),
    path("oauth/start/mollie/", mollie_oauth_start, name="mollie_oauth_start"),
    path("oauth/finish/mollie/", mollie_oauth_finish, name="mollie_oauth_finish"),
    path("settings/api/mollie/test/", mollie_test_connection, name="mollie_test"),
    path("settings/api/mollie/disconnect/", mollie_disconnect, name="mollie_disconnect"),
    path("settings/api/btcpay/test/", btcpay_test_connection, name="btcpay_test"),
]
