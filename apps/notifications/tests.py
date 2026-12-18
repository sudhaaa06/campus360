"""Automated Phase 2 tests for Announcements, Notifications, Profile, Global Search, and Dashboards."""
from datetime import date

from django.test import TestCase
from django.urls import reverse
from rest_framework import status
from rest_framework.test import APIClient

from apps.academics.models import AcademicYear, Course, Department, Section, Semester
from apps.accounts.models import User
from apps.faculty.models import FacultyProfile
from apps.notifications.models import Announcement, Notification
from apps.notifications.services import publish_announcement_notifications
from apps.students.models import ParentProfile, StudentEnrollment, StudentProfile


class Campus360Phase2TestSuite(TestCase):
    """Verify Phase 2 enterprise UI, notifications, announcements, profile, search, and sorting."""

    @classmethod
    def setUpTestData(cls):
        cls.pw = "Campus360!Phase2#2026"
        cls.admin = User.objects.create_user(
            email="p2admin@test.edu",
            password=cls.pw,
            full_name="Phase2 Admin",
            role=User.Role.COLLEGE_ADMIN,
        )
        cls.hod_it = User.objects.create_user(
            email="p2hod.it@test.edu",
            password=cls.pw,
            full_name="Phase2 IT HOD",
            role=User.Role.HOD,
        )
        cls.faculty_it = User.objects.create_user(
            email="p2fac.it@test.edu",
            password=cls.pw,
            full_name="Phase2 IT Faculty",
            role=User.Role.FACULTY,
        )
        cls.student_it = User.objects.create_user(
            email="p2stu.it@test.edu",
            password=cls.pw,
            full_name="Phase2 IT Student",
            role=User.Role.STUDENT,
        )
        cls.student_cse = User.objects.create_user(
            email="p2stu.cse@test.edu",
            password=cls.pw,
            full_name="Phase2 CSE Student",
            role=User.Role.STUDENT,
        )
        cls.parent_it = User.objects.create_user(
            email="p2par.it@test.edu",
            password=cls.pw,
            full_name="Phase2 IT Parent",
            role=User.Role.PARENT,
        )

        cls.dept_it = Department.objects.create(code="IT", name="Information Technology", hod=cls.hod_it)
        cls.dept_cse = Department.objects.create(code="CSE", name="Computer Science")

        cls.acad_year = AcademicYear.objects.create(
            label="2026-2027",
            start_date=date(2026, 7, 1),
            end_date=date(2027, 5, 31),
            is_current=True,
        )
        cls.sem = Semester.objects.create(
            academic_year=cls.acad_year,
            number=7,
            name="Semester 7",
            term_type=Semester.TermType.ODD,
            start_date=date(2026, 7, 15),
            end_date=date(2026, 12, 20),
            is_current=True,
        )
        cls.course_it = Course.objects.create(department=cls.dept_it, code="BTECH-IT", name="B.Tech IT")
        cls.course_cse = Course.objects.create(department=cls.dept_cse, code="BTECH-CSE", name="B.Tech CSE")

        cls.fac_prof = FacultyProfile.objects.create(
            user=cls.faculty_it,
            employee_id="P2-FAC-01",
            department=cls.dept_it,
            designation="Associate Professor",
        )
        cls.sec_it = Section.objects.create(
            course=cls.course_it,
            academic_year=cls.acad_year,
            semester=cls.sem,
            name="IT-A",
            class_advisor=cls.fac_prof,
        )
        cls.sec_cse = Section.objects.create(
            course=cls.course_cse,
            academic_year=cls.acad_year,
            semester=cls.sem,
            name="CSE-A",
        )

        cls.parent_prof = ParentProfile.objects.create(user=cls.parent_it, relationship=ParentProfile.Relationship.FATHER)

        cls.stu_it_prof = StudentProfile.objects.create(
            user=cls.student_it,
            register_number="23IT901",
            roll_number="901",
            department=cls.dept_it,
            course=cls.course_it,
            admission_year=2023,
            current_semester_number=7,
        )
        cls.stu_it_prof.parents.add(cls.parent_prof)

        cls.stu_cse_prof = StudentProfile.objects.create(
            user=cls.student_cse,
            register_number="23CS901",
            roll_number="901",
            department=cls.dept_cse,
            course=cls.course_cse,
            admission_year=2024,
            current_semester_number=7,
        )
        StudentEnrollment.objects.create(student=cls.stu_it_prof, section=cls.sec_it, academic_year=cls.acad_year, semester=cls.sem)
        StudentEnrollment.objects.create(student=cls.stu_cse_prof, section=cls.sec_cse, academic_year=cls.acad_year, semester=cls.sem)

    def test_announcement_creation_rbac_and_notification_dispatch(self):
        # Student and Parent cannot publish announcements
        for reader in [self.student_it, self.parent_it]:
            self.client.force_login(reader)
            self.assertEqual(self.client.get(reverse("notifications:announcement_create")).status_code, 403)
            self.assertEqual(
                self.client.post(
                    reverse("notifications:announcement_create"),
                    {"title": "Illegal", "content": "Nope", "category": "GENERAL", "priority": "NORMAL"},
                ).status_code,
                403,
            )

        # HOD of IT publishes an IT-only announcement
        self.client.force_login(self.hod_it)
        resp = self.client.post(
            reverse("notifications:announcement_create"),
            {
                "title": "IT Department Seminar",
                "content": "Mandatory seminar for IT students.",
                "category": "ACADEMIC",
                "priority": "HIGH",
                "department": str(self.dept_it.pk),
                "target_role": User.Role.STUDENT,
                "is_published": "on",
            },
        )
        self.assertRedirects(resp, reverse("notifications:index"))
        ann = Announcement.objects.get(title="IT Department Seminar")

        # IT student receives notification; CSE student does NOT
        self.assertTrue(Notification.objects.filter(recipient=self.student_it, announcement=ann).exists())
        self.assertFalse(Notification.objects.filter(recipient=self.student_cse, announcement=ann).exists())

        # CSE student cannot see IT-only announcement in hub
        self.client.force_login(self.student_cse)
        hub_cse = self.client.get(reverse("notifications:index"))
        self.assertNotContains(hub_cse, "IT Department Seminar")

        # IT student sees IT announcement and can mark notification read
        self.client.force_login(self.student_it)
        hub_it = self.client.get(reverse("notifications:index"))
        self.assertContains(hub_it, "IT Department Seminar")

        it_notif = Notification.objects.get(recipient=self.student_it, announcement=ann)
        # Another user cannot mark it read (403)
        self.client.force_login(self.student_cse)
        self.assertEqual(self.client.post(reverse("notifications:mark_read", args=[it_notif.pk])).status_code, 403)

        # Owner marks it read cleanly
        self.client.force_login(self.student_it)
        mark_resp = self.client.post(reverse("notifications:mark_read", args=[it_notif.pk]))
        self.assertRedirects(mark_resp, reverse("notifications:index"))
        it_notif.refresh_from_db()
        self.assertTrue(it_notif.is_read)

    def test_announcement_edit_delete_ownership(self):
        ann = Announcement.objects.create(
            title="Admin Circular",
            content="Global institutional update",
            author=self.admin,
            is_published=True,
        )
        publish_announcement_notifications(ann)

        # Faculty cannot edit/delete admin's announcement
        self.client.force_login(self.faculty_it)
        self.assertEqual(self.client.get(reverse("notifications:announcement_edit", args=[ann.pk])).status_code, 403)
        self.assertEqual(self.client.post(reverse("notifications:announcement_delete", args=[ann.pk])).status_code, 403)

        # Admin can delete own announcement
        self.client.force_login(self.admin)
        del_resp = self.client.post(reverse("notifications:announcement_delete", args=[ann.pk]))
        self.assertRedirects(del_resp, reverse("notifications:index"))
        self.assertFalse(Announcement.objects.filter(pk=ann.pk).exists())

    def test_profile_management_across_roles(self):
        # Student updates contact & personal fields; institutional keys remain immutable
        self.client.force_login(self.student_it)
        resp = self.client.post(
            reverse("accounts:profile"),
            {
                "full_name": "Phase2 IT Student Updated",
                "phone_number": "+91-9000011111",
                "guardian_phone": "+91-9000022222",
                "gender": "Female",
            },
        )
        self.assertRedirects(resp, reverse("accounts:profile"))
        self.student_it.refresh_from_db()
        self.stu_it_prof.refresh_from_db()
        self.assertEqual(self.student_it.full_name, "Phase2 IT Student Updated")
        self.assertEqual(self.stu_it_prof.guardian_phone, "+91-9000022222")
        self.assertEqual(self.stu_it_prof.register_number, "23IT901")

        # Faculty updates specialization and office room
        self.client.force_login(self.faculty_it)
        f_resp = self.client.post(
            reverse("accounts:profile"),
            {
                "full_name": "Phase2 IT Faculty",
                "phone_number": "+91-9000033333",
                "specialization": "Cloud Native Architecture",
                "qualification": "Ph.D.",
                "office_room": "IT-301",
            },
        )
        self.assertRedirects(f_resp, reverse("accounts:profile"))
        self.fac_prof.refresh_from_db()
        self.assertEqual(self.fac_prof.specialization, "Cloud Native Architecture")
        self.assertEqual(self.fac_prof.office_room, "IT-301")

    def test_global_search_strictly_filters_by_permission(self):
        # Student IT searches for CSE student '23CS901' -> 0 results
        api = APIClient()
        api.force_authenticate(user=self.student_it)
        r_forbidden = api.get("/api/v1/auth/search/?q=23CS901")
        self.assertEqual(r_forbidden.status_code, status.HTTP_200_OK)
        self.assertEqual(r_forbidden.data["total"], 0)

        # Student IT searches for self '23IT901' -> 1 result, no Institutional Users leak
        r_own = api.get("/api/v1/auth/search/?q=23IT901")
        self.assertEqual(r_own.data["total"], 1)
        self.assertEqual(r_own.data["flat_results"][0]["category"], "Student")

        # Admin searches '23CS901' -> sees CSE student
        api.force_authenticate(user=self.admin)
        r_admin = api.get("/api/v1/auth/search/?q=23CS901")
        self.assertGreaterEqual(r_admin.data["total"], 1)

        # HTML Global search page renders empty state with 0 authorized matches
        self.client.force_login(self.hod_it)
        html_resp = self.client.get(reverse("accounts:search"), {"q": "23CS901"})
        self.assertEqual(html_resp.status_code, 200)
        self.assertEqual(html_resp.context["total"], 0)
        self.assertContains(html_resp, "No authorized records matched")

    def test_sortable_tables_and_enrollment_trend_analytics(self):
        self.client.force_login(self.admin)
        stu_sorted = self.client.get(reverse("students:list"), {"sort": "register_number", "dir": "desc"})
        self.assertEqual(stu_sorted.status_code, 200)
        students_in_page = list(stu_sorted.context["students"])
        self.assertEqual(students_in_page[0].register_number, "23IT901")

        # Analytics summary includes enrollment trend line chart values from DB
        api = APIClient()
        api.force_authenticate(user=self.admin)
        analytics = api.get("/api/v1/analytics/summary/")
        self.assertEqual(analytics.status_code, status.HTTP_200_OK)
        self.assertEqual(analytics.data["enrollment_trend_chart"]["labels"], ["2023", "2024"])
        self.assertEqual(analytics.data["enrollment_trend_chart"]["data"], [1, 1])

    def test_all_modular_endpoints_redirect_to_live_phase_workspaces(self):
        self.client.force_login(self.student_it)
        for url_name in ["attendance:index", "examinations:index", "assignments:index", "complaints:index", "fees:index", "placements:index"]:
            resp = self.client.get(reverse(url_name))
            self.assertEqual(resp.status_code, 302)
