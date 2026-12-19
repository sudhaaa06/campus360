"""Comprehensive authentication, session, RBAC, and scoping tests for Campus360 Phase 1."""
from datetime import date
from decimal import Decimal
from io import StringIO

from django.conf import settings
from django.core import mail
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse
from rest_framework import status
from rest_framework.test import APIClient

from apps.academics.models import (
    AcademicYear,
    Course,
    Department,
    Section,
    Semester,
    Subject,
)
from apps.accounts.models import LoginActivity, User
from apps.faculty.models import FacultyProfile, FacultySubjectAssignment
from apps.students.models import ParentProfile, StudentEnrollment, StudentProfile


@override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
class Campus360Phase1TestSuite(TestCase):
    """Test suite verifying Phase 1 authentication, permissions, and RBAC data scoping."""

    @classmethod
    def setUpTestData(cls):
        cls.test_secret = "Campus360!TestPass#2026"

        cls.super_admin = User.objects.create_superuser(
            email="superadmin@test.edu",
            password=cls.test_secret,
            full_name="Super Admin",
        )
        cls.college_admin = User.objects.create_user(
            email="admin@test.edu",
            password=cls.test_secret,
            full_name="College Admin",
            role=User.Role.COLLEGE_ADMIN,
        )
        cls.hod_it_user = User.objects.create_user(
            email="hod.it@test.edu",
            password=cls.test_secret,
            full_name="IT HOD",
            role=User.Role.HOD,
        )
        cls.hod_cse_user = User.objects.create_user(
            email="hod.cse@test.edu",
            password=cls.test_secret,
            full_name="CSE HOD",
            role=User.Role.HOD,
        )
        cls.faculty_ita_user = User.objects.create_user(
            email="fac.ita@test.edu",
            password=cls.test_secret,
            full_name="Faculty ITA",
            role=User.Role.FACULTY,
        )
        cls.faculty_cse_user = User.objects.create_user(
            email="fac.cse@test.edu",
            password=cls.test_secret,
            full_name="Faculty CSE",
            role=User.Role.FACULTY,
        )
        cls.student_ita_user = User.objects.create_user(
            email="stu.ita@test.edu",
            password=cls.test_secret,
            full_name="Student ITA",
            role=User.Role.STUDENT,
        )
        cls.student_itb_user = User.objects.create_user(
            email="stu.itb@test.edu",
            password=cls.test_secret,
            full_name="Student ITB",
            role=User.Role.STUDENT,
        )
        cls.student_cse_user = User.objects.create_user(
            email="stu.cse@test.edu",
            password=cls.test_secret,
            full_name="Student CSE",
            role=User.Role.STUDENT,
        )
        cls.parent_ita_user = User.objects.create_user(
            email="parent.ita@test.edu",
            password=cls.test_secret,
            full_name="Parent ITA",
            role=User.Role.PARENT,
        )
        cls.placement_user = User.objects.create_user(
            email="placement@test.edu",
            password=cls.test_secret,
            full_name="Placement Officer",
            role=User.Role.PLACEMENT_OFFICER,
        )

        # Departments
        cls.dept_it = Department.objects.create(code="IT", name="Information Technology", hod=cls.hod_it_user)
        cls.dept_cse = Department.objects.create(code="CSE", name="Computer Science", hod=cls.hod_cse_user)

        # Calendar
        cls.acad_year = AcademicYear.objects.create(
            label="2026-2027",
            start_date=date(2026, 7, 1),
            end_date=date(2027, 5, 31),
            is_current=True,
        )
        cls.sem_7 = Semester.objects.create(
            academic_year=cls.acad_year,
            number=7,
            name="Semester 7",
            term_type=Semester.TermType.ODD,
            start_date=date(2026, 7, 15),
            end_date=date(2026, 12, 20),
            is_current=True,
        )

        # Courses & Subjects
        cls.course_it = Course.objects.create(department=cls.dept_it, code="BTECH-IT", name="B.Tech IT")
        cls.course_cse = Course.objects.create(department=cls.dept_cse, code="BTECH-CSE", name="B.Tech CSE")

        cls.subj_it = Subject.objects.create(
            department=cls.dept_it,
            course=cls.course_it,
            code="IT701",
            name="Software Engineering",
            semester_number=7,
            credits=Decimal("4.0"),
        )
        cls.subj_cse = Subject.objects.create(
            department=cls.dept_cse,
            course=cls.course_cse,
            code="CS701",
            name="Machine Learning",
            semester_number=7,
            credits=Decimal("4.0"),
        )

        # Faculty profiles
        cls.fac_ita = FacultyProfile.objects.create(
            user=cls.faculty_ita_user,
            employee_id="EMP-IT-01",
            department=cls.dept_it,
            designation="Associate Professor",
        )
        cls.fac_cse = FacultyProfile.objects.create(
            user=cls.faculty_cse_user,
            employee_id="EMP-CS-01",
            department=cls.dept_cse,
            designation="Professor",
        )

        # Sections
        cls.sec_ita = Section.objects.create(
            course=cls.course_it,
            academic_year=cls.acad_year,
            semester=cls.sem_7,
            name="IT-A",
            class_advisor=cls.fac_ita,
        )
        cls.sec_itb = Section.objects.create(
            course=cls.course_it,
            academic_year=cls.acad_year,
            semester=cls.sem_7,
            name="IT-B",
        )
        cls.sec_cse = Section.objects.create(
            course=cls.course_cse,
            academic_year=cls.acad_year,
            semester=cls.sem_7,
            name="CSE-A",
            class_advisor=cls.fac_cse,
        )

        # Subject Assignments
        FacultySubjectAssignment.objects.create(
            faculty=cls.fac_ita,
            subject=cls.subj_it,
            section=cls.sec_ita,
            academic_year=cls.acad_year,
            semester=cls.sem_7,
        )
        FacultySubjectAssignment.objects.create(
            faculty=cls.fac_cse,
            subject=cls.subj_cse,
            section=cls.sec_cse,
            academic_year=cls.acad_year,
            semester=cls.sem_7,
        )

        # Parent & Student profiles
        cls.parent_ita = ParentProfile.objects.create(user=cls.parent_ita_user, relationship=ParentProfile.Relationship.FATHER)

        cls.student_ita = StudentProfile.objects.create(
            user=cls.student_ita_user,
            register_number="23IT001",
            roll_number="01",
            department=cls.dept_it,
            course=cls.course_it,
            admission_year=2023,
            current_semester_number=7,
            is_placement_eligible=True,
        )
        cls.student_ita.parents.add(cls.parent_ita)

        cls.student_itb = StudentProfile.objects.create(
            user=cls.student_itb_user,
            register_number="23IT051",
            roll_number="51",
            department=cls.dept_it,
            course=cls.course_it,
            admission_year=2023,
            current_semester_number=7,
            is_placement_eligible=False,
        )
        cls.student_cse = StudentProfile.objects.create(
            user=cls.student_cse_user,
            register_number="23CS001",
            roll_number="01",
            department=cls.dept_cse,
            course=cls.course_cse,
            admission_year=2023,
            current_semester_number=7,
            is_placement_eligible=True,
        )

        # Enrollments
        StudentEnrollment.objects.create(student=cls.student_ita, section=cls.sec_ita, academic_year=cls.acad_year, semester=cls.sem_7)
        StudentEnrollment.objects.create(student=cls.student_itb, section=cls.sec_itb, academic_year=cls.acad_year, semester=cls.sem_7)
        StudentEnrollment.objects.create(student=cls.student_cse, section=cls.sec_cse, academic_year=cls.acad_year, semester=cls.sem_7)

    # --- Authentication, Google Sign-In & Password Management Tests ---

    @override_settings(OPEN_ACCESS_MODE=False)
    def test_login_logout_rate_limit_and_google_firebase_signin(self):
        from unittest.mock import patch
        from django.core.cache import cache

        cache.clear()
        # 1. Unauthenticated requests redirect to /auth/login/
        root_resp = self.client.get("/")
        self.assertEqual(root_resp.status_code, 302)
        self.assertIn("/auth/login/", root_resp["Location"])

        dash_resp = self.client.get(reverse("accounts:dashboard_role", kwargs={"role_slug": "super-admin"}))
        self.assertEqual(dash_resp.status_code, 302)
        self.assertIn("/auth/login/", dash_resp["Location"])

        login_page = self.client.get(reverse("accounts:login"))
        self.assertEqual(login_page.status_code, 200)
        self.assertIn("Sign in to Campus360", login_page.content.decode("utf-8"))
        self.assertEqual(login_page.get("Cross-Origin-Opener-Policy"), "same-origin-allow-popups")

        with override_settings(DEBUG=True, ALLOWED_HOSTS=["127.0.0.1", "localhost", "testserver"]):
            ip_resp = self.client.get("/auth/login/", HTTP_HOST="127.0.0.1:8000")
            self.assertEqual(ip_resp.status_code, 302)
            self.assertEqual(ip_resp["Location"], "http://localhost:8000/auth/login/")

        # 2. Failed logins increment counter and trigger 429 lockout
        with override_settings(LOGIN_MAX_ATTEMPTS=2, LOGIN_LOCKOUT_SECONDS=60):
            r1 = self.client.post(reverse("accounts:login"), {"email": self.super_admin.email, "password": "wrong"})
            r2 = self.client.post(reverse("accounts:login"), {"email": self.super_admin.email, "password": "wrong"})
            r3 = self.client.post(reverse("accounts:login"), {"email": self.super_admin.email, "password": "wrong"})
            self.assertEqual(r1.status_code, 400)
            self.assertEqual(r2.status_code, 400)
            self.assertEqual(r3.status_code, 429)
            self.assertTrue(
                LoginActivity.objects.filter(
                    attempted_email=self.super_admin.email, status=LoginActivity.Status.LOCKED
                ).exists()
            )
        cache.clear()

        # 3. Valid Email & Password login redirects to role dashboard and logs SUCCESS
        ok_resp = self.client.post(
            reverse("accounts:login"),
            {"email": self.student_ita_user.email, "password": self.test_secret, "remember_me": "on"},
            follow=True,
        )
        self.assertRedirects(ok_resp, reverse("accounts:dashboard_role", kwargs={"role_slug": "student"}))
        self.assertTrue(
            LoginActivity.objects.filter(
                user=self.student_ita_user, status=LoginActivity.Status.SUCCESS
            ).exists()
        )

        # 4. Secure POST logout clears session and records LOGOUT
        out_resp = self.client.post(reverse("accounts:logout"), follow=True)
        self.assertRedirects(out_resp, reverse("accounts:login"))
        self.assertTrue(
            LoginActivity.objects.filter(
                user=self.student_ita_user, status=LoginActivity.Status.LOGOUT
            ).exists()
        )

        # 5. Firebase Google Sign-In verifies ID token and authenticates registered institutional account
        with override_settings(FIREBASE_ENABLED=True, FIREBASE_PROJECT_ID="campus360-test"):
            with patch(
                "campus360.firebase_client.verify_firebase_id_token",
                return_value={"uid": "g-uid-1", "email": self.faculty_ita_user.email, "email_verified": True},
            ):
                g_ok = self.client.post(
                    reverse("accounts:google_login"),
                    data='{"idToken":"mock-token","remember_me":true}',
                    content_type="application/json",
                )
                self.assertEqual(g_ok.status_code, 200)
                self.assertEqual(g_ok.json()["redirect_url"], reverse("accounts:dashboard_redirect"))

            # Unregistered Google email is rejected cleanly when auto-provisioning is disabled
            with override_settings(FIREBASE_GOOGLE_AUTO_PROVISION=False):
                with patch(
                    "campus360.firebase_client.verify_firebase_id_token",
                    return_value={"uid": "g-uid-2", "email": "stranger@gmail.com", "email_verified": True},
                ):
                    g_unknown = self.client.post(
                        reverse("accounts:google_login"),
                        data='{"idToken":"mock-token-2"}',
                        content_type="application/json",
                    )
                    self.assertEqual(g_unknown.status_code, 403)

            # Empty top-level email in Firebase claims falls back to Google userinfo + auto-provision creates Student
            with override_settings(FIREBASE_GOOGLE_AUTO_PROVISION=True):
                with patch(
                    "campus360.firebase_client.verify_firebase_id_token",
                    return_value={"uid": "g-uid-3", "firebase": {"sign_in_provider": "google.com"}},
                ), patch(
                    "campus360.firebase_client.fetch_google_userinfo",
                    return_value={"email": "new.google.user@gmail.com", "name": "New Google User", "email_verified": True},
                ):
                    g_auto = self.client.post(
                        reverse("accounts:google_login"),
                        data='{"idToken":"mock-token-3","accessToken":"g-access-tok"}',
                        content_type="application/json",
                    )
                    self.assertEqual(g_auto.status_code, 200)
                    new_u = User.objects.get(email="new.google.user@gmail.com")
                    self.assertEqual(new_u.role, User.Role.STUDENT)
                    dash_new = self.client.get(reverse("accounts:dashboard_role", kwargs={"role_slug": "student"}))
                    self.assertEqual(dash_new.status_code, 200)

            # Invalid token rejected with 401
            with patch("campus360.firebase_client.verify_firebase_id_token", side_effect=ValueError("bad token")):
                g_bad = self.client.post(
                    reverse("accounts:google_login"),
                    data='{"idToken":"bad-token"}',
                    content_type="application/json",
                )
                self.assertEqual(g_bad.status_code, 401)

        # 6. Direct verify_firebase_id_token uses google.oauth2.id_token (works without ADC JSON) & validates issuer
        from campus360.firebase_client import verify_firebase_id_token

        with override_settings(FIREBASE_PROJECT_ID="campus360-portal-e41fe9"):
            with patch(
                "google.oauth2.id_token.verify_firebase_token",
                return_value={
                    "iss": "https://securetoken.google.com/campus360-portal-e41fe9",
                    "sub": "firebase-uid-123",
                    "email": "sudhagarmurugan25@gmail.com",
                    "email_verified": True,
                },
            ) as mock_verify:
                claims = verify_firebase_id_token("header.payload.sig")
                self.assertEqual(claims["email"], "sudhagarmurugan25@gmail.com")
                self.assertEqual(mock_verify.call_args.kwargs["audience"], "campus360-portal-e41fe9")
                self.assertGreaterEqual(mock_verify.call_args.kwargs["clock_skew_in_seconds"], 60)

            with patch(
                "google.oauth2.id_token.verify_firebase_token",
                return_value={"iss": "https://wrong-issuer", "sub": "u1"},
            ):
                with self.assertRaises(ValueError):
                    verify_firebase_id_token("header.payload.sig")

    def test_password_change_updates_credentials(self):
        user = User.objects.create_user(
            email="temp@test.edu",
            password=self.test_secret,
            full_name="Temp Password User",
            role=User.Role.FACULTY,
            must_change_password=True,
        )
        self.client.force_login(user)

        new_pw = "NewStrong!Pass#2026"
        change_resp = self.client.post(
            reverse("accounts:password_change"),
            {"old_password": self.test_secret, "new_password1": new_pw, "new_password2": new_pw},
        )
        self.assertEqual(change_resp.status_code, 302)
        user.refresh_from_db()
        self.assertFalse(user.must_change_password)
        self.assertTrue(user.check_password(new_pw))

    @override_settings(OPEN_ACCESS_MODE=False)
    def test_password_reset_email_flow(self):
        resp = self.client.post(reverse("accounts:password_reset"), {"email": self.student_ita_user.email})
        self.assertRedirects(resp, reverse("accounts:password_reset_done"))
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn(self.student_ita_user.email, mail.outbox[0].to)

    # --- Admin Account Provisioning & Privilege Boundary Tests ---

    def test_only_admins_can_create_and_toggle_institutional_accounts(self):
        for non_admin in [self.hod_it_user, self.faculty_ita_user, self.student_ita_user, self.parent_ita_user, self.placement_user]:
            self.client.force_login(non_admin)
            resp = self.client.get(reverse("accounts:user_create"))
            self.assertEqual(resp.status_code, 403, f"Expected 403 for {non_admin.role}")

        self.client.force_login(self.college_admin)
        # College Admin cannot create Super Admin
        escalate_resp = self.client.post(
            reverse("accounts:user_create"),
            {
                "email": "evilsuper@test.edu",
                "full_name": "Escalation Attempt",
                "role": User.Role.SUPER_ADMIN,
                "is_active": True,
                "password": "StrongPassword!123",
                "confirm_password": "StrongPassword!123",
            },
        )
        self.assertEqual(escalate_resp.status_code, 400)
        self.assertFalse(User.objects.filter(email="evilsuper@test.edu").exists())

        # College Admin CAN create Faculty
        ok_resp = self.client.post(
            reverse("accounts:user_create"),
            {
                "email": "newfaculty@test.edu",
                "full_name": "New Faculty",
                "role": User.Role.FACULTY,
                "is_active": True,
                "password": "StrongPassword!123",
                "confirm_password": "StrongPassword!123",
            },
        )
        self.assertRedirects(ok_resp, reverse("accounts:user_list"))
        created_user = User.objects.get(email="newfaculty@test.edu")
        self.assertTrue(created_user.is_active)

        # College Admin CAN toggle new faculty, CANNOT toggle Super Admin
        toggle_ok = self.client.post(reverse("accounts:user_toggle_active", args=[created_user.pk]))
        self.assertRedirects(toggle_ok, reverse("accounts:user_list"))
        created_user.refresh_from_db()
        self.assertFalse(created_user.is_active)

        toggle_super = self.client.post(reverse("accounts:user_toggle_active", args=[self.super_admin.pk]))
        self.assertEqual(toggle_super.status_code, 403)

    # --- Cross-Role Dashboard & Strict Data Scoping Tests ---

    def test_cross_role_dashboard_access_returns_403_and_parent_disabled_404(self):
        self.client.force_login(self.student_ita_user)
        for forbidden_slug in ["super-admin", "college-admin", "hod", "faculty", "placement"]:
            resp = self.client.get(reverse("accounts:dashboard_role", kwargs={"role_slug": forbidden_slug}))
            self.assertEqual(resp.status_code, 403, f"Student should not access {forbidden_slug}")

        # Disabled Parent Portal returns 404
        self.assertEqual(
            self.client.get(reverse("accounts:dashboard_role", kwargs={"role_slug": "parent"})).status_code,
            404,
        )

        self.client.force_login(self.hod_it_user)
        self.assertEqual(
            self.client.get(reverse("accounts:dashboard_role", kwargs={"role_slug": "college-admin"})).status_code,
            403,
        )

    def test_active_role_dashboards_and_core_pages_render_200(self):
        role_users = [
            self.super_admin,
            self.college_admin,
            self.hod_it_user,
            self.faculty_ita_user,
            self.student_ita_user,
            self.placement_user,
        ]
        for user in role_users:
            self.client.force_login(user)
            dash_resp = self.client.get(reverse("accounts:dashboard_role", kwargs={"role_slug": user.dashboard_slug}))
            self.assertEqual(dash_resp.status_code, 200, f"Dashboard failed for {user.role}")
            self.assertEqual(self.client.get(reverse("academics:overview")).status_code, 200)
            self.assertEqual(self.client.get(reverse("students:list")).status_code, 200)
            self.assertEqual(self.client.get(reverse("faculty:list")).status_code, 200)
            self.assertEqual(self.client.get(reverse("analytics:overview")).status_code, 200)
            self.assertEqual(self.client.get(reverse("accounts:permissions")).status_code, 200)
            self.assertEqual(self.client.get(reverse("accounts:login_activity")).status_code, 200)

        self.client.force_login(self.super_admin)
        self.assertEqual(self.client.get(reverse("accounts:system_settings")).status_code, 200)
        self.client.force_login(self.student_ita_user)
        self.assertEqual(self.client.get(reverse("accounts:system_settings")).status_code, 403)

    def test_student_accesses_only_own_records(self):
        self.client.force_login(self.student_ita_user)
        own_resp = self.client.get(reverse("students:detail", args=[self.student_ita.pk]))
        self.assertEqual(own_resp.status_code, 200)

        other_resp = self.client.get(reverse("students:detail", args=[self.student_itb.pk]))
        self.assertEqual(other_resp.status_code, 403)

        api = APIClient()
        api.force_authenticate(user=self.student_ita_user)
        list_resp = api.get("/api/v1/students/")
        self.assertEqual(list_resp.status_code, status.HTTP_200_OK)
        self.assertEqual(list_resp.data["count"], 1)
        self.assertEqual(list_resp.data["results"][0]["register_number"], "23IT001")

        api_other = api.get(f"/api/v1/students/{self.student_itb.pk}/")
        self.assertEqual(api_other.status_code, status.HTTP_403_FORBIDDEN)

    def test_parent_accesses_only_linked_students(self):
        self.client.force_login(self.parent_ita_user)
        self.assertEqual(self.client.get(reverse("students:detail", args=[self.student_ita.pk])).status_code, 200)
        self.assertEqual(self.client.get(reverse("students:detail", args=[self.student_itb.pk])).status_code, 403)
        self.assertEqual(self.client.get(reverse("students:detail", args=[self.student_cse.pk])).status_code, 403)

        api = APIClient()
        api.force_authenticate(user=self.parent_ita_user)
        list_resp = api.get("/api/v1/students/")
        self.assertEqual(list_resp.data["count"], 1)
        self.assertEqual(list_resp.data["results"][0]["register_number"], "23IT001")

    def test_faculty_accesses_only_assigned_classes_and_students(self):
        self.client.force_login(self.faculty_ita_user)
        # Assigned section IT-A student -> allowed
        self.assertEqual(self.client.get(reverse("students:detail", args=[self.student_ita.pk])).status_code, 200)
        self.assertEqual(self.client.get(reverse("academics:section_detail", args=[self.sec_ita.pk])).status_code, 200)

        # Unassigned section IT-B & CSE-A -> forbidden
        self.assertEqual(self.client.get(reverse("students:detail", args=[self.student_itb.pk])).status_code, 403)
        self.assertEqual(self.client.get(reverse("students:detail", args=[self.student_cse.pk])).status_code, 403)
        self.assertEqual(self.client.get(reverse("academics:section_detail", args=[self.sec_itb.pk])).status_code, 403)

    def test_hod_accesses_only_own_department(self):
        self.client.force_login(self.hod_it_user)
        # Own department IT -> allowed
        self.assertEqual(self.client.get(reverse("academics:department_detail", args=[self.dept_it.pk])).status_code, 200)
        self.assertEqual(self.client.get(reverse("students:detail", args=[self.student_ita.pk])).status_code, 200)
        self.assertEqual(self.client.get(reverse("students:detail", args=[self.student_itb.pk])).status_code, 200)
        self.assertEqual(self.client.get(reverse("faculty:detail", args=[self.fac_ita.pk])).status_code, 200)

        # Other department CSE -> forbidden
        self.assertEqual(self.client.get(reverse("academics:department_detail", args=[self.dept_cse.pk])).status_code, 403)
        self.assertEqual(self.client.get(reverse("students:detail", args=[self.student_cse.pk])).status_code, 403)
        self.assertEqual(self.client.get(reverse("faculty:detail", args=[self.fac_cse.pk])).status_code, 403)

    @override_settings(OPEN_ACCESS_MODE=False)
    def test_api_authentication_and_analytics_endpoint(self):
        api = APIClient()
        unauth_resp = api.get("/api/v1/auth/me/")
        self.assertIn(unauth_resp.status_code, (status.HTTP_401_UNAUTHORIZED, status.HTTP_403_FORBIDDEN))

        api.force_authenticate(user=self.super_admin)
        me_resp = api.get("/api/v1/auth/me/")
        self.assertEqual(me_resp.status_code, status.HTTP_200_OK)
        self.assertEqual(me_resp.data["email"], self.super_admin.email)
        self.assertEqual(me_resp.data["role"], User.Role.SUPER_ADMIN)

        analytics_resp = api.get("/api/v1/analytics/summary/")
        self.assertEqual(analytics_resp.status_code, status.HTTP_200_OK)
        self.assertEqual(analytics_resp.data["counts"]["departments"], 2)
        self.assertEqual(analytics_resp.data["counts"]["students"], 3)

    def test_seed_demo_command_is_idempotent(self):
        out = StringIO()
        call_command("seed_demo", stdout=out)
        output_text = out.getvalue()
        self.assertIn("Seeded Campus360 Phase 1 demonstration dataset successfully.", output_text)
        # Re-run to verify idempotency
        call_command("seed_demo", stdout=StringIO())
        for role_value, _ in User.Role.choices:
            self.assertTrue(User.objects.filter(role=role_value).exists(), f"Missing demo user for {role_value}")

    @override_settings(OPEN_ACCESS_MODE=False)
    def test_firebase_vercel_google_signin_scenarios(self):
        from unittest.mock import patch
        from django.test import Client
        from campus360.firebase_client import get_firebase_status, get_firebase_web_config, validate_firebase_config
        from campus360.settings import _env_bool, _env_str

        valid_web_cfg = {
            "apiKey": "test-api-key",
            "authDomain": "campus360-test.firebaseapp.com",
            "projectId": "campus360-test",
            "storageBucket": "campus360-test.firebasestorage.app",
            "messagingSenderId": "1234567890",
            "appId": "1:1234567890:web:abc123",
        }

        # Env helpers strip accidental whitespace and surrounding quotes (e.g. from Vercel UI copy-paste)
        with patch.dict("os.environ", {"FIREBASE_ENABLED": ' "True" ', "FIREBASE_PROJECT_ID": " 'campus360-test' "}):
            self.assertTrue(_env_bool("FIREBASE_ENABLED", default=False))
            self.assertEqual(_env_str("FIREBASE_PROJECT_ID"), "campus360-test")

        # 1. Firebase enabled with valid configuration
        with override_settings(FIREBASE_ENABLED=True, FIREBASE_PROJECT_ID="campus360-test", FIREBASE_WEB_CONFIG=valid_web_cfg):
            diag = validate_firebase_config()
            self.assertTrue(diag["enabled"])
            self.assertTrue(diag["web_configured"])
            self.assertTrue(diag["google_signin_enabled"])
            self.assertEqual(diag["missing_variables"], [])
            self.assertIsNotNone(get_firebase_web_config())

        # 2. Firebase disabled -> Google Sign-In disabled & missing from login page
        with override_settings(FIREBASE_ENABLED=False, FIREBASE_PROJECT_ID="campus360-test", FIREBASE_WEB_CONFIG=valid_web_cfg):
            self.assertFalse(validate_firebase_config()["google_signin_enabled"])
            self.assertIsNone(get_firebase_web_config())
            resp_disabled = self.client.get(reverse("accounts:login"))
            self.assertEqual(resp_disabled.status_code, 200)
            self.assertNotContains(resp_disabled, "campus-google-signin-btn")
            post_disabled = self.client.post(reverse("accounts:google_login"), data='{"idToken":"tok"}', content_type="application/json")
            self.assertEqual(post_disabled.status_code, 503)

        # 3. Missing Firebase configuration -> identifies exact missing var names without exposing secrets
        partial_cfg = {**valid_web_cfg, "apiKey": "", "authDomain": ""}
        with override_settings(FIREBASE_ENABLED=True, FIREBASE_PROJECT_ID="campus360-test", FIREBASE_WEB_CONFIG=partial_cfg):
            status_partial = get_firebase_status()
            self.assertFalse(status_partial["google_signin_enabled"])
            self.assertEqual(status_partial["missing_web_variables"], ["FIREBASE_API_KEY", "FIREBASE_AUTH_DOMAIN"])
            resp_partial = self.client.get(reverse("accounts:login"))
            self.assertNotContains(resp_partial, "campus-google-signin-btn")
            self.assertContains(resp_partial, "campus-google-signin-unavailable")
            self.assertContains(resp_partial, "FIREBASE_API_KEY, FIREBASE_AUTH_DOMAIN")

        # 4. Google login button renders in production mode (DEBUG=False, IS_VERCEL=True) over HTTPS
        with override_settings(
            DEBUG=False,
            IS_VERCEL=True,
            ALLOWED_HOSTS=[".vercel.app", "campus360-ruddy.vercel.app", "testserver"],
            CSRF_TRUSTED_ORIGINS=["https://*.vercel.app", "https://campus360-ruddy.vercel.app"],
            FIREBASE_ENABLED=True,
            FIREBASE_PROJECT_ID="campus360-test",
            FIREBASE_WEB_CONFIG=valid_web_cfg,
        ):
            prod_client = Client(enforce_csrf_checks=True)
            prod_login = prod_client.get(
                reverse("accounts:login"),
                HTTP_HOST="campus360-ruddy.vercel.app",
                secure=True,
            )
            self.assertEqual(prod_login.status_code, 200)
            self.assertContains(prod_login, "campus-google-signin-btn")
            self.assertContains(prod_login, "campus-firebase-web-config")
            self.assertIn("csrfmiddlewaretoken", prod_login.content.decode("utf-8"))

            csrf_token = prod_client.cookies["csrftoken"].value

            # 5 & 6. CSRF-protected POST: invalid/expired token rejected with 401
            with patch("campus360.firebase_client.verify_firebase_id_token", side_effect=ValueError("Token expired")):
                bad_tok = prod_client.post(
                    reverse("accounts:google_login"),
                    data='{"idToken":"expired-token"}',
                    content_type="application/json",
                    HTTP_X_CSRFTOKEN=csrf_token,
                    HTTP_HOST="campus360-ruddy.vercel.app",
                    HTTP_ORIGIN="https://campus360-ruddy.vercel.app",
                    secure=True,
                )
                self.assertEqual(bad_tok.status_code, 401)

            # 10. Unregistered Google account rejected cleanly with 403 (never auto-creates admin)
            with override_settings(FIREBASE_GOOGLE_AUTO_PROVISION=False):
                with patch(
                    "campus360.firebase_client.verify_firebase_id_token",
                    return_value={"uid": "unreg-1", "email": "unregistered.user@gmail.com", "email_verified": True},
                ):
                    unreg = prod_client.post(
                        reverse("accounts:google_login"),
                        data='{"idToken":"valid-tok-unreg"}',
                        content_type="application/json",
                        HTTP_X_CSRFTOKEN=csrf_token,
                        HTTP_HOST="campus360-ruddy.vercel.app",
                        HTTP_ORIGIN="https://campus360-ruddy.vercel.app",
                        secure=True,
                    )
                    self.assertEqual(unreg.status_code, 403)
                    self.assertFalse(User.objects.filter(email="unregistered.user@gmail.com").exists())

            # 7, 11, 12. Registered Student Google login, session persistence on refresh, logout, and login again
            with patch(
                "campus360.firebase_client.verify_firebase_id_token",
                return_value={"uid": "stu-uid-1", "email": self.student_ita_user.email, "email_verified": True},
            ):
                stu_ok = prod_client.post(
                    reverse("accounts:google_login"),
                    data='{"idToken":"valid-stu-tok","remember_me":true}',
                    content_type="application/json",
                    HTTP_X_CSRFTOKEN=csrf_token,
                    HTTP_HOST="campus360-ruddy.vercel.app",
                    HTTP_ORIGIN="https://campus360-ruddy.vercel.app",
                    secure=True,
                )
                self.assertEqual(stu_ok.status_code, 200)
                dash_stu = prod_client.get(reverse("accounts:dashboard_redirect"), follow=True, HTTP_HOST="campus360-ruddy.vercel.app", secure=True)
                self.assertRedirects(dash_stu, reverse("accounts:dashboard_role", kwargs={"role_slug": "student"}))
                # Refresh persists session
                refresh_stu = prod_client.get(reverse("accounts:dashboard_role", kwargs={"role_slug": "student"}), HTTP_HOST="campus360-ruddy.vercel.app", secure=True)
                self.assertEqual(refresh_stu.status_code, 200)

                # Logout clears session
                csrf_authed = prod_client.cookies["csrftoken"].value
                out = prod_client.post(
                    reverse("accounts:logout"),
                    HTTP_X_CSRFTOKEN=csrf_authed,
                    HTTP_HOST="campus360-ruddy.vercel.app",
                    HTTP_ORIGIN="https://campus360-ruddy.vercel.app",
                    secure=True,
                )
                self.assertEqual(out.status_code, 302)
                after_out = prod_client.get(reverse("accounts:dashboard_role", kwargs={"role_slug": "student"}), HTTP_HOST="campus360-ruddy.vercel.app", secure=True)
                self.assertEqual(after_out.status_code, 302)

                # Re-fetch CSRF token and log in again
                prod_client.get(reverse("accounts:login"), HTTP_HOST="campus360-ruddy.vercel.app", secure=True)
                csrf_relogin = prod_client.cookies["csrftoken"].value
                stu_relogin = prod_client.post(
                    reverse("accounts:google_login"),
                    data='{"idToken":"valid-stu-tok-2","remember_me":true}',
                    content_type="application/json",
                    HTTP_X_CSRFTOKEN=csrf_relogin,
                    HTTP_HOST="campus360-ruddy.vercel.app",
                    HTTP_ORIGIN="https://campus360-ruddy.vercel.app",
                    secure=True,
                )
                self.assertEqual(stu_relogin.status_code, 200)

            # 8 & 9. Registered Faculty and Registered Administrator Google login redirect to correct role dashboards
            for target_user, expected_slug in (
                (self.faculty_ita_user, "faculty"),
                (self.super_admin, "super-admin"),
            ):
                role_client = Client(enforce_csrf_checks=True)
                role_client.get(reverse("accounts:login"), HTTP_HOST="campus360-ruddy.vercel.app", secure=True)
                role_csrf = role_client.cookies["csrftoken"].value
                with patch(
                    "campus360.firebase_client.verify_firebase_id_token",
                    return_value={"uid": f"uid-{expected_slug}", "email": target_user.email, "email_verified": True},
                ):
                    r_login = role_client.post(
                        reverse("accounts:google_login"),
                        data='{"idToken":"role-tok"}',
                        content_type="application/json",
                        HTTP_X_CSRFTOKEN=role_csrf,
                        HTTP_HOST="campus360-ruddy.vercel.app",
                        HTTP_ORIGIN="https://campus360-ruddy.vercel.app",
                        secure=True,
                    )
                    self.assertEqual(r_login.status_code, 200)
                    r_dash = role_client.get(reverse("accounts:dashboard_redirect"), follow=True, HTTP_HOST="campus360-ruddy.vercel.app", secure=True)
                    self.assertRedirects(r_dash, reverse("accounts:dashboard_role", kwargs={"role_slug": expected_slug}))

    @override_settings(OPEN_ACCESS_MODE=True)
    def test_open_access_removes_login_gate(self):
        # Optional OPEN_ACCESS_MODE=True sends visitors directly to dashboard without any login prompt
        root_resp = self.client.get("/", follow=True)
        self.assertRedirects(root_resp, reverse("accounts:dashboard_role", kwargs={"role_slug": "super-admin"}))
        self.assertEqual(root_resp.status_code, 200)
        html = root_resp.content.decode("utf-8")
        self.assertNotIn("Sign Out", html)
        self.assertNotIn("Change Password", html)

        login_resp = self.client.get(reverse("accounts:login"))
        self.assertRedirects(login_resp, reverse("accounts:dashboard_redirect"), fetch_redirect_response=False)

        logout_resp = self.client.post(reverse("accounts:logout"))
        self.assertRedirects(logout_resp, reverse("accounts:dashboard_redirect"), fetch_redirect_response=False)

        api_resp = APIClient().get("/api/v1/auth/me/")
        self.assertEqual(api_resp.status_code, 200)

    @override_settings(OPEN_ACCESS_MODE=False, FIREBASE_ENABLED=True, FIREBASE_PROJECT_ID="campus360-test")
    def test_auth_edge_cases_inactive_expired_db_and_csrf(self):
        from unittest.mock import patch
        from django.db import DatabaseError
        from django.test import Client, RequestFactory
        from apps.accounts.views import csrf_failure_view
        from campus360.firebase_client import verify_firebase_id_token

        # Deactivated user rejected cleanly via Email/Password and Google Sign-In with LoginActivity.Status.INACTIVE
        disabled_user = User.objects.create_user(
            email="disabled.student@test.edu",
            password=self.test_secret,
            full_name="Disabled Student",
            role=User.Role.STUDENT,
            is_active=False,
        )
        r_disabled_pw = self.client.post(
            reverse("accounts:login"),
            {"email": disabled_user.email, "password": self.test_secret},
        )
        self.assertEqual(r_disabled_pw.status_code, 403)
        self.assertTrue(
            LoginActivity.objects.filter(
                attempted_email=disabled_user.email, status=LoginActivity.Status.INACTIVE
            ).exists()
        )

        with patch(
            "campus360.firebase_client.verify_firebase_id_token",
            return_value={
                "uid": "disabled-uid",
                "email": disabled_user.email,
                "email_verified": True,
                "firebase": {"sign_in_provider": "google.com"},
            },
        ):
            r_disabled_g = self.client.post(
                reverse("accounts:google_login"),
                data='{"idToken":"disabled-tok"}',
                content_type="application/json",
            )
            self.assertEqual(r_disabled_g.status_code, 403)

        # Non-Google sign-in provider rejected with 403
        with patch(
            "campus360.firebase_client.verify_firebase_id_token",
            return_value={
                "uid": "anon-uid",
                "email": self.student_ita_user.email,
                "email_verified": True,
                "firebase": {"sign_in_provider": "anonymous"},
            },
        ):
            r_non_google = self.client.post(
                reverse("accounts:google_login"),
                data='{"idToken":"anon-tok"}',
                content_type="application/json",
            )
            self.assertEqual(r_non_google.status_code, 403)

        # Expired token and wrong audience rejected inside verify_firebase_id_token
        with patch(
            "google.oauth2.id_token.verify_firebase_token",
            return_value={
                "iss": "https://securetoken.google.com/campus360-test",
                "aud": "campus360-test",
                "sub": "u1",
                "exp": 1000,
            },
        ):
            with self.assertRaises(ValueError):
                verify_firebase_id_token("expired.jwt.tok")

        with patch(
            "google.oauth2.id_token.verify_firebase_token",
            return_value={
                "iss": "https://securetoken.google.com/campus360-test",
                "aud": "wrong-project",
                "sub": "u1",
            },
        ):
            with self.assertRaises(ValueError):
                verify_firebase_id_token("wrong-aud.jwt.tok")

        # Expired token rejected cleanly by GoogleFirebaseLoginView with friendly 401
        with patch(
            "campus360.firebase_client.verify_firebase_id_token",
            side_effect=ValueError("Firebase authentication token has expired."),
        ):
            r_exp = self.client.post(
                reverse("accounts:google_login"),
                data='{"idToken":"exp-tok"}',
                content_type="application/json",
            )
            self.assertEqual(r_exp.status_code, 401)
            self.assertIn("expired", r_exp.json()["error"].lower())

        # Database connection failure handled gracefully without traceback (503)
        with patch.object(User.objects, "filter", side_effect=DatabaseError("db down")):
            r_db_pw = self.client.post(
                reverse("accounts:login"),
                {"email": self.student_ita_user.email, "password": self.test_secret},
            )
            self.assertEqual(r_db_pw.status_code, 503)
            with patch(
                "campus360.firebase_client.verify_firebase_id_token",
                return_value={
                    "uid": "stu-uid",
                    "email": self.student_ita_user.email,
                    "email_verified": True,
                    "firebase": {"sign_in_provider": "google.com"},
                },
            ):
                r_db_g = self.client.post(
                    reverse("accounts:google_login"),
                    data='{"idToken":"db-err-tok"}',
                    content_type="application/json",
                )
                self.assertEqual(r_db_g.status_code, 503)

        # CSRF failure view returns JSON 403 for JSON/Google login requests and clean 403 for HTML
        csrf_client = Client(enforce_csrf_checks=True)
        r_csrf_blocked = csrf_client.post(
            reverse("accounts:google_login"),
            data='{"idToken":"no-csrf"}',
            content_type="application/json",
        )
        self.assertEqual(r_csrf_blocked.status_code, 403)

        rf = RequestFactory()
        json_req = rf.post("/auth/google-login/", HTTP_ACCEPT="application/json")
        json_resp = csrf_failure_view(json_req, reason="CSRF cookie not set.")
        self.assertEqual(json_resp.status_code, 403)
        self.assertIn(b"Security verification failed", json_resp.content)

    @override_settings(OPEN_ACCESS_MODE=False)
    def test_self_service_student_registration_flow(self):
        # Login page exposes Register CTA link cleanly
        login_resp = self.client.get(reverse("accounts:login"))
        self.assertEqual(login_resp.status_code, 200)
        self.assertContains(login_resp, reverse("accounts:register"))
        self.assertContains(login_resp, "Register")

        # Unauthenticated GET /auth/register/ renders cleanly
        reg_get = self.client.get(reverse("accounts:register"))
        self.assertEqual(reg_get.status_code, 200)
        self.assertContains(reg_get, "Register")
        self.assertContains(reg_get, reverse("accounts:login"))

        # Valid registration forces STUDENT role (even if client injects role=SUPER_ADMIN) & logs in
        reg_pw = "FreshStudent!2026#"
        reg_ok = self.client.post(
            reverse("accounts:register"),
            {
                "full_name": "Meera Nair",
                "email": "meera.signup@test.edu",
                "password": reg_pw,
                "confirm_password": reg_pw,
                "role": User.Role.SUPER_ADMIN,
            },
            follow=True,
        )
        self.assertRedirects(reg_ok, reverse("accounts:dashboard_role", kwargs={"role_slug": "student"}))
        created = User.objects.get(email="meera.signup@test.edu")
        self.assertEqual(created.role, User.Role.STUDENT)
        self.assertFalse(created.is_staff)
        self.assertFalse(created.is_superuser)

        # Logout and reject duplicate email or mismatched password
        self.client.post(reverse("accounts:logout"))
        dup_resp = self.client.post(
            reverse("accounts:register"),
            {
                "full_name": "Duplicate User",
                "email": "meera.signup@test.edu",
                "password": reg_pw,
                "confirm_password": reg_pw,
            },
        )
        self.assertEqual(dup_resp.status_code, 400)
        self.assertContains(dup_resp, "already exists", status_code=400)

        mismatch_resp = self.client.post(
            reverse("accounts:register"),
            {
                "full_name": "Mismatch User",
                "email": "mismatch@test.edu",
                "password": reg_pw,
                "confirm_password": "Different!Password99",
            },
        )
        self.assertEqual(mismatch_resp.status_code, 400)
        self.assertContains(mismatch_resp, "Passwords do not match", status_code=400)
