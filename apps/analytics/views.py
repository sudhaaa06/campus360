"""Role-scoped live analytics views for Campus360 Phase 1."""
from django.db.models import Count
from django.views.generic import TemplateView

from apps.accounts.models import LoginActivity
from apps.accounts.scoping import (
    scope_assignments_queryset,
    scope_courses_queryset,
    scope_departments_queryset,
    scope_enrollments_queryset,
    scope_faculty_queryset,
    scope_login_activity_queryset,
    scope_sections_queryset,
    scope_students_queryset,
    scope_subjects_queryset,
)


from apps.analytics.academic_analytics import build_smart_academic_analytics


def build_analytics_payload(user) -> dict:
    """Compute live role-scoped analytics directly from PostgreSQL/ORM queries."""
    departments = scope_departments_queryset(user)
    courses = scope_courses_queryset(user)
    subjects = scope_subjects_queryset(user)
    sections = scope_sections_queryset(user)
    students = scope_students_queryset(user)
    faculty = scope_faculty_queryset(user)
    enrollments = scope_enrollments_queryset(user)
    assignments = scope_assignments_queryset(user)
    logins = scope_login_activity_queryset(user)

    login_status_raw = list(logins.values("status").annotate(total=Count("id")).order_by("status"))
    dept_students_raw = list(
        students.values("department__code").annotate(total=Count("id")).order_by("department__code")
    )
    enrollment_trend_raw = list(
        students.values("admission_year").annotate(total=Count("id")).order_by("admission_year")
    )
    academic_smart = build_smart_academic_analytics(user)

    return {
        "counts": {
            "departments": departments.count(),
            "courses": courses.count(),
            "subjects": subjects.count(),
            "sections": sections.count(),
            "students": students.count(),
            "faculty": faculty.count(),
            "enrollments": enrollments.count(),
            "assignments": assignments.count(),
        },
        "login_status_chart": {
            "labels": [LoginActivity.Status(row["status"]).label for row in login_status_raw],
            "data": [row["total"] for row in login_status_raw],
        },
        "department_students_chart": {
            "labels": [row["department__code"] or "N/A" for row in dept_students_raw],
            "data": [row["total"] for row in dept_students_raw],
        },
        "enrollment_trend_chart": {
            "labels": [str(row["admission_year"]) for row in enrollment_trend_raw],
            "data": [row["total"] for row in enrollment_trend_raw],
        },
        "smart_academic": {
            "assignment_completion_pct": academic_smart["assignment_completion_pct"],
            "improvement_delta": academic_smart["improvement_delta"],
            "improvement_status": academic_smart["improvement_status"],
            "semester_comparison": academic_smart["semester_comparison"],
            "subject_trends": academic_smart["subject_trends"],
            "attendance_vs_marks": academic_smart["attendance_vs_marks"],
        },
    }


class AnalyticsOverviewView(TemplateView):
    """Render live role-scoped analytics charts and database telemetry."""

    template_name = "analytics/overview.html"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        payload = build_analytics_payload(self.request.user)
        smart = payload["smart_academic"]
        ctx["analytics_data"] = payload
        ctx["dept_chart_spec"] = {
            "type": "bar",
            "labels": payload["department_students_chart"]["labels"],
            "datasets": [{"label": "Students", "data": payload["department_students_chart"]["data"]}],
        }
        ctx["login_chart_spec"] = {
            "type": "doughnut",
            "labels": payload["login_status_chart"]["labels"],
            "datasets": [{"label": "Events", "data": payload["login_status_chart"]["data"]}],
        }
        ctx["trend_chart_spec"] = {
            "type": "line",
            "labels": payload["enrollment_trend_chart"]["labels"],
            "datasets": [{"label": "Admitted Students", "data": payload["enrollment_trend_chart"]["data"]}],
        }
        ctx["semester_comp_chart"] = {
            "type": "line",
            "labels": [x["label"] for x in smart["semester_comparison"]],
            "datasets": [{"label": "Average %", "data": [x["avg_pct"] for x in smart["semester_comparison"]]}],
        }
        ctx["att_marks_chart"] = {
            "type": "bar",
            "labels": [x["label"] for x in smart["attendance_vs_marks"]],
            "datasets": [
                {"label": "Attendance %", "data": [x["attendance_pct"] for x in smart["attendance_vs_marks"]]},
                {"label": "Marks %", "data": [x["marks_pct"] for x in smart["attendance_vs_marks"]]},
            ],
        }
        ctx["subject_perf_chart"] = {
            "type": "bar",
            "labels": [x["subject_code"] for x in smart["subject_trends"]],
            "datasets": [
                {"label": "Your Avg %" if self.request.user.role in {"STUDENT", "PARENT"} else "Class Avg %", "data": [x["student_pct"] for x in smart["subject_trends"]]},
                {"label": "Class Avg %", "data": [x["class_avg_pct"] for x in smart["subject_trends"]]},
            ],
        }
        return ctx
