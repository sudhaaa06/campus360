"""DRF API URL routes for Campus360 Phase 7 Fee Management."""
from django.urls import path

from . import api_views

app_name = "fees_api"

urlpatterns = [
    path("accounts/", api_views.APIFeeAccountListView.as_view(), name="account_list"),
    path("accounts/<uuid:pk>/record-payment/", api_views.APIRecordFeePaymentView.as_view(), name="record_payment"),
]
