"""DRF API URL routes for Campus360 Examinations."""
from django.urls import path

from . import api_views

app_name = "examinations_api"

urlpatterns = [
    path("exams/", api_views.APIExaminationListView.as_view(), name="exam_list"),
    path("marks/", api_views.APIStudentMarkListView.as_view(), name="mark_list"),
    path("performance/", api_views.APIStudentAcademicPerformanceView.as_view(), name="performance_self"),
    path("performance/<uuid:pk>/", api_views.APIStudentAcademicPerformanceView.as_view(), name="performance_student"),
    path("gpa-calculate/", api_views.APIGPACalculatorView.as_view(), name="gpa_calculate"),
]
