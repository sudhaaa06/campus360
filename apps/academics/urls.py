"""Web URL routes for Academic Management, Enrollments, Allocations, and Calendar."""
from django.urls import path

from apps.academics.forms import (
    AcademicEventForm,
    AcademicYearForm,
    CourseForm,
    DepartmentForm,
    SectionForm,
    SemesterForm,
    SubjectForm,
)
from apps.academics.models import (
    AcademicEvent,
    AcademicYear,
    Course,
    Department,
    Section,
    Semester,
    Subject,
)
from . import timetable_views, views

app_name = "academics"

urlpatterns = [
    path("", views.AcademicsOverviewView.as_view(), name="overview"),
    # Dedicated Navigation Pages
    path("departments/", views.DepartmentListView.as_view(), name="departments"),
    path("courses/", views.CourseListView.as_view(), name="courses"),
    path("courses/import/", views.CurriculumCSVImportView.as_view(), name="curriculum_csv_import"),
    path("courses/<uuid:pk>/", views.CourseDetailView.as_view(), name="course_detail"),
    path(
        "courses/<uuid:pk>/semesters/<int:semester_number>/",
        views.CourseSemesterSubjectsView.as_view(),
        name="course_semester_subjects",
    ),
    path("subjects/", views.SubjectListView.as_view(), name="subjects"),
    path("subjects/<uuid:pk>/", views.SubjectDetailView.as_view(), name="subject_detail"),
    path("subjects/<uuid:pk>/syllabus/", views.SubjectSyllabusDownloadView.as_view(), name="subject_syllabus_download"),
    path("semesters/", views.SemesterListView.as_view(), name="semesters"),
    # Departments CRUD
    path(
        "departments/create/",
        views.BaseAcademicEntityFormView.as_view(model_cls=Department, form_cls=DepartmentForm, entity_label="Department"),
        name="department_create",
    ),
    path("departments/<uuid:pk>/", views.DepartmentDetailView.as_view(), name="department_detail"),
    path(
        "departments/<uuid:pk>/edit/",
        views.BaseAcademicEntityFormView.as_view(model_cls=Department, form_cls=DepartmentForm, entity_label="Department"),
        name="department_edit",
    ),
    path(
        "departments/<uuid:pk>/archive/",
        views.BaseAcademicArchiveToggleView.as_view(model_cls=Department, entity_label="Department"),
        name="department_archive",
    ),
    # Academic Years
    path(
        "years/create/",
        views.BaseAcademicEntityFormView.as_view(model_cls=AcademicYear, form_cls=AcademicYearForm, entity_label="Academic Year"),
        name="year_create",
    ),
    path(
        "years/<uuid:pk>/edit/",
        views.BaseAcademicEntityFormView.as_view(model_cls=AcademicYear, form_cls=AcademicYearForm, entity_label="Academic Year"),
        name="year_edit",
    ),
    path(
        "years/<uuid:pk>/archive/",
        views.BaseAcademicArchiveToggleView.as_view(model_cls=AcademicYear, entity_label="Academic Year"),
        name="year_archive",
    ),
    # Semesters
    path(
        "semesters/create/",
        views.BaseAcademicEntityFormView.as_view(model_cls=Semester, form_cls=SemesterForm, entity_label="Semester"),
        name="semester_create",
    ),
    path(
        "semesters/<uuid:pk>/edit/",
        views.BaseAcademicEntityFormView.as_view(model_cls=Semester, form_cls=SemesterForm, entity_label="Semester"),
        name="semester_edit",
    ),
    path("semesters/<uuid:pk>/set-current/", views.SemesterSetCurrentView.as_view(), name="semester_set_current"),
    path(
        "semesters/<uuid:pk>/archive/",
        views.BaseAcademicArchiveToggleView.as_view(model_cls=Semester, entity_label="Semester"),
        name="semester_archive",
    ),
    # Courses
    path(
        "courses/create/",
        views.BaseAcademicEntityFormView.as_view(model_cls=Course, form_cls=CourseForm, entity_label="Course"),
        name="course_create",
    ),
    path(
        "courses/<uuid:pk>/edit/",
        views.BaseAcademicEntityFormView.as_view(model_cls=Course, form_cls=CourseForm, entity_label="Course"),
        name="course_edit",
    ),
    path(
        "courses/<uuid:pk>/archive/",
        views.BaseAcademicArchiveToggleView.as_view(model_cls=Course, entity_label="Course"),
        name="course_archive",
    ),
    # Subjects
    path(
        "subjects/create/",
        views.BaseAcademicEntityFormView.as_view(model_cls=Subject, form_cls=SubjectForm, entity_label="Subject"),
        name="subject_create",
    ),
    path(
        "subjects/<uuid:pk>/edit/",
        views.BaseAcademicEntityFormView.as_view(model_cls=Subject, form_cls=SubjectForm, entity_label="Subject"),
        name="subject_edit",
    ),
    path(
        "subjects/<uuid:pk>/archive/",
        views.BaseAcademicArchiveToggleView.as_view(model_cls=Subject, entity_label="Subject"),
        name="subject_archive",
    ),
    # Sections & Class Advisor Assignment
    path(
        "sections/create/",
        views.BaseAcademicEntityFormView.as_view(model_cls=Section, form_cls=SectionForm, entity_label="Section"),
        name="section_create",
    ),
    path("sections/<uuid:pk>/", views.SectionDetailView.as_view(), name="section_detail"),
    path(
        "sections/<uuid:pk>/edit/",
        views.BaseAcademicEntityFormView.as_view(model_cls=Section, form_cls=SectionForm, entity_label="Section"),
        name="section_edit",
    ),
    path(
        "sections/<uuid:pk>/archive/",
        views.BaseAcademicArchiveToggleView.as_view(model_cls=Section, entity_label="Section"),
        name="section_archive",
    ),
    # Enrollments, Faculty Allocations, Academic Calendar
    path("enrollments/", views.EnrollmentManageView.as_view(), name="enrollments"),
    path("allocations/", views.AllocationManageView.as_view(), name="allocations"),
    path("calendar/", views.AcademicCalendarView.as_view(), name="calendar"),
    path(
        "calendar/<uuid:pk>/edit/",
        views.BaseAcademicEntityFormView.as_view(
            model_cls=AcademicEvent,
            form_cls=AcademicEventForm,
            entity_label="Calendar Event",
            redirect_url_name="academics:calendar",
        ),
        name="calendar_edit",
    ),
    path(
        "calendar/<uuid:pk>/archive/",
        views.BaseAcademicArchiveToggleView.as_view(
            model_cls=AcademicEvent,
            entity_label="Calendar Event",
            redirect_url_name="academics:calendar",
        ),
        name="calendar_archive",
    ),
    # Phase 6 Smart Timetable Generator & Management
    path("timetable/", timetable_views.TimetableWeeklyView.as_view(), name="timetable"),
    path("timetable/generate/", timetable_views.TimetableGenerateView.as_view(), name="timetable_generate"),
    path("timetable/slot/", timetable_views.TimetableManualSlotView.as_view(), name="timetable_manual_slot"),
    path("timetable/setup/", timetable_views.TimetableSetupView.as_view(), name="timetable_setup"),
    path("timetable/pdf/", timetable_views.TimetablePDFExportView.as_view(), name="timetable_pdf"),
]
