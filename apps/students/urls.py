"""Web URL routes for Student Management, ID cards, CSV import, and exports."""
from django.urls import path

from . import views

app_name = "students"

urlpatterns = [
    path("", views.StudentListView.as_view(), name="list"),
    path("create/", views.StudentCreateView.as_view(), name="create"),
    path("import/", views.StudentBulkImportView.as_view(), name="import"),
    path("import/template/", views.StudentImportTemplateView.as_view(), name="import_template"),
    path("export/csv/", views.StudentExportCSVView.as_view(), name="export_csv"),
    path("export/pdf/", views.StudentExportPDFView.as_view(), name="export_pdf"),
    path("<uuid:pk>/", views.StudentDetailView.as_view(), name="detail"),
    path("<uuid:pk>/edit/", views.StudentUpdateView.as_view(), name="edit"),
    path("<uuid:pk>/archive/", views.StudentArchiveToggleView.as_view(), name="archive"),
    path("<uuid:pk>/id-card/", views.StudentIDCardView.as_view(), name="id_card"),
    path("<uuid:pk>/id-card/pdf/", views.StudentIDCardPDFView.as_view(), name="id_card_pdf"),
]
