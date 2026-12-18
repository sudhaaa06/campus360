"""DRF API URL routes for academics."""
from django.urls import path

from . import api_views, timetable_api

app_name = "academics_api"

urlpatterns = [
    path("departments/", api_views.APIDepartmentListCreateView.as_view(), name="department_list"),
    path("departments/<uuid:pk>/", api_views.APIDepartmentDetailView.as_view(), name="department_detail"),
    path("years/", api_views.APIAcademicYearListCreateView.as_view(), name="year_list"),
    path("semesters/", api_views.APISemesterListCreateView.as_view(), name="semester_list"),
    path("courses/", api_views.APICourseListCreateView.as_view(), name="course_list"),
    path("subjects/", api_views.APISubjectListCreateView.as_view(), name="subject_list"),
    path("sections/", api_views.APISectionListCreateView.as_view(), name="section_list"),
    path("sections/<uuid:pk>/", api_views.APISectionDetailView.as_view(), name="section_detail"),
    path("calendar/", api_views.APIAcademicEventListCreateView.as_view(), name="calendar_list"),
    path("enrollments/", api_views.APIAcademicEnrollmentListCreateView.as_view(), name="enrollment_list"),
    path("allocations/", api_views.APIAcademicAllocationListCreateView.as_view(), name="allocation_list"),
    path("timetable/", timetable_api.APITimetableEntryListView.as_view(), name="timetable_list"),
    path("rooms/", timetable_api.APICampusRoomListView.as_view(), name="room_list"),
]
