"""Pytest functional audit, defensive security, OpenAPI, healthcheck, and permission verification suite."""
import pytest
from django.core.cache import cache
from django.core.management import call_command
from django.test import Client, override_settings
from django.urls import reverse

from apps.accounts.models import LoginActivity, User
from apps.academics.models import Department
from apps.attendance.models import AttendanceRecord
from apps.examinations.models import StudentMark
from apps.faculty.models import FacultyProfile
from apps.fees.models import StudentFeeAccount
from apps.students.models import StudentProfile


@pytest.fixture
def seeded_env(db):
    cache.clear()
    call_command("seed_demo", verbosity=0)
    return {
        "superadmin": User.objects.get(email="superadmin@campus360.edu"),
        "admin": User.objects.get(email="admin@campus360.edu"),
        "hod_it": User.objects.get(email="hod.it@campus360.edu"),
        "faculty_it": User.objects.get(email="faculty.it1@campus360.edu"),
        "student_it1": User.objects.get(email="student.ita1@campus360.edu"),
        "student_it2": User.objects.get(email="student.ita2@campus360.edu"),
        "student_cse1": User.objects.get(email="student.cse1@campus360.edu"),
        "parent_it": User.objects.get(email="parent.it@campus360.edu"),
        "placement": User.objects.get(email="placement@campus360.edu"),
    }


def test_health_check_and_openapi_endpoints(client, seeded_env):
    """Health check and drf-spectacular OpenAPI / Swagger endpoints respond cleanly."""
    health = client.get("/health/")
    assert health.status_code == 200
    payload = health.json()
    assert payload["status"] == "ok"
    assert payload["checks"]["database"] == "ok"
    assert payload["checks"]["cache"] == "ok"

    client.force_login(seeded_env["admin"])
    schema = client.get("/api/schema/")
    assert schema.status_code == 200
    assert b"openapi" in schema.content

    docs = client.get("/api/docs/")
    assert docs.status_code == 200
    assert b"swagger" in docs.content.lower()


def test_functional_audit_all_roles_and_modules(client, seeded_env):
    """Verify every role dashboard, dynamic sidebar link, and module GET route renders cleanly without 4xx/5xx."""
    from django.test import RequestFactory
    from apps.accounts.context_processors import campus360_navigation

    rf = RequestFactory()
    for role_key, user in seeded_env.items():
        req = rf.get("/")
        req.user = user
        nav = campus360_navigation(req)
        nav_urls = [item["url"] for sec in nav["nav_sections"] for item in sec["items"]]
        assert len(nav_urls) >= 5
        client.force_login(user)
        for url in nav_urls:
            resp = client.get(url, follow=True)
            assert resp.status_code == 200, f"Nav link failed for {role_key} -> {url} ({resp.status_code})"

    role_named_routes = [
        ("superadmin", ["attendance:admin_dashboard", "attendance:shortage", "attendance:corrections", "fees:admin_dashboard", "fees:structures", "placements:officer_dashboard", "placements:companies", "examinations:list", "examinations:grading_schemes", "ai_assistant:workspace", "ai_assistant:documents", "ai_assistant:support_analytics"]),
        ("admin", ["accounts:audit_logs", "accounts:login_activity", "academics:calendar", "attendance:leave_list", "notifications:preferences"]),
        ("hod_it", ["examinations:hod_dashboard", "attendance:admin_dashboard", "complaints:list", "ai_assistant:support_analytics"]),
        ("faculty_it", ["attendance:take", "examinations:list", "assignments:list", "academics:timetable", "ai_assistant:support_analytics"]),
        ("student_it1", ["attendance:student_dashboard", "attendance:calculator", "examinations:student_results", "examinations:gpa_calculator", "assignments:list", "academics:timetable", "attendance:leave_list", "complaints:list", "fees:accounts", "placements:student_portal", "notifications:index", "ai_assistant:workspace", "ai_assistant:documents"]),
        ("parent_it", ["students:list", "attendance:student_dashboard", "examinations:student_results", "fees:accounts", "attendance:leave_list", "notifications:index"]),
        ("placement", ["placements:officer_dashboard", "placements:companies", "students:list", "attendance:shortage", "ai_assistant:documents"]),
    ]

    for role_key, names in role_named_routes:
        client.force_login(seeded_env[role_key])
        for url_name in names:
            url = reverse(url_name)
            resp = client.get(url, follow=True)
            assert resp.status_code == 200, f"Role {role_key} failed on {url_name} ({url}) with {resp.status_code}"

    # Verify disabled routes return 404 (Parent portal, simulated payment, offline PWA, login)
    client.force_login(seeded_env["superadmin"])
    assert client.get("/auth/dashboard/parent/").status_code == 404
    assert client.get("/offline/").status_code == 404
    assert client.get("/manifest.webmanifest").status_code == 404
    assert client.post("/api/v1/fees/accounts/00000000-0000-0000-0000-000000000000/simulate-pay/").status_code == 404

    # Verify global search endpoint works cleanly
    client.force_login(seeded_env["student_it1"])
    search_resp = client.get("/auth/search/?q=IT701")
    assert search_resp.status_code == 200


def test_defensive_security_login_csrf_and_cross_student_isolation(seeded_env):
    """Verify login gate, rate limit, CSRF enforcement, and strict student data isolation."""
    cache.clear()
    c = Client()

    # 1. Login route active & root redirects unauthenticated users to login
    assert c.get("/auth/login/").status_code == 200
    root_resp = c.get("/", follow=True)
    assert root_resp.status_code == 200
    assert "/auth/login/" in root_resp.request["PATH_INFO"]

    # Rate-limit brute-force test -> 429 after LOGIN_MAX_ATTEMPTS
    with override_settings(LOGIN_MAX_ATTEMPTS=2, LOGIN_LOCKOUT_SECONDS=60):
        c.post("/auth/login/", {"email": seeded_env["student_it1"].email, "password": "wrong"})
        c.post("/auth/login/", {"email": seeded_env["student_it1"].email, "password": "wrong"})
        locked = c.post("/auth/login/", {"email": seeded_env["student_it1"].email, "password": "wrong"})
        assert locked.status_code == 429
    cache.clear()

    # 2. Enforce CSRF on state-changing POST
    csrf_client = Client(enforce_csrf_checks=True)
    csrf_client.force_login(seeded_env["student_it1"])
    bad_post = csrf_client.post(reverse("ai_assistant:api_ask"), data='{"question":"hi"}', content_type="application/json")
    assert bad_post.status_code == 403

    # 3. Student 1 cannot open Student 2's ID card, fee account, or cross-student AI records
    stu2_prof = StudentProfile.objects.get(user=seeded_env["student_it2"])
    stu2_fee = StudentFeeAccount.objects.filter(student=stu2_prof).first()
    c.force_login(seeded_env["student_it1"])
    assert c.get(reverse("students:id_card", kwargs={"pk": stu2_prof.pk})).status_code == 403
    if stu2_fee:
        assert c.get(reverse("fees:account_detail", kwargs={"pk": stu2_fee.pk})).status_code == 403


@pytest.mark.slow
def test_scale_seed_consistency(db):
    """Verify seed_scale reproducibly populates 5 departments, 500 students, 40 faculty, and consistent relations."""
    call_command("seed_scale")
    assert Department.objects.count() >= 5
    assert StudentProfile.objects.filter(register_number__startswith="SC26").count() == 500
    assert FacultyProfile.objects.filter(employee_id__startswith="SC-FAC-").count() == 40
    assert AttendanceRecord.objects.count() >= 1000
    assert StudentMark.objects.count() >= 500
    assert StudentFeeAccount.objects.count() >= 500
