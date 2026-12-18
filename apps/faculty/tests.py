"""Phase 3 automated tests for Faculty CRUD, availability, archival, and APIs."""
from django.test import TestCase
from django.urls import reverse
from rest_framework import status
from rest_framework.test import APIClient

from apps.academics.models import Department
from apps.accounts.models import AdminAuditLog, User
from apps.faculty.models import FacultyProfile


class FacultyManagementPhase3Tests(TestCase):
    """Verify Faculty create, update, duplicate employee ID prevention, archival, and RBAC."""

    @classmethod
    def setUpTestData(cls):
        cls.pw = "Campus360!Phase3#Fac"
        cls.admin = User.objects.create_user(email="f3admin@test.edu", password=cls.pw, full_name="Admin", role=User.Role.COLLEGE_ADMIN)
        cls.student = User.objects.create_user(email="f3stu@test.edu", password=cls.pw, full_name="Student", role=User.Role.STUDENT)
        cls.dept_it = Department.objects.create(code="IT", name="Information Technology")

    def test_faculty_crud_duplicate_guard_and_archival(self):
        # Student cannot create faculty
        self.client.force_login(self.student)
        self.assertEqual(self.client.get(reverse("faculty:create")).status_code, 403)

        # Admin creates faculty
        self.client.force_login(self.admin)
        resp = self.client.post(
            reverse("faculty:create"),
            {
                "email": "prof.x@test.edu",
                "full_name": "Dr. Xavier",
                "role": User.Role.FACULTY,
                "employee_id": "EMP-901",
                "department": str(self.dept_it.pk),
                "designation": "Professor",
                "qualification": "Ph.D.",
                "experience_years": "12.5",
                "specialization": "Distributed Systems",
                "office_room": "IT-105",
                "availability_status": FacultyProfile.AvailabilityStatus.AVAILABLE,
                "is_active": "on",
            },
        )
        fac = FacultyProfile.objects.get(employee_id="EMP-901")
        self.assertRedirects(resp, reverse("faculty:detail", args=[fac.pk]))
        self.assertTrue(AdminAuditLog.objects.filter(action="CREATE", target_model="FacultyProfile", target_id=str(fac.pk)).exists())

        # Duplicate employee ID blocked
        dup = self.client.post(
            reverse("faculty:create"),
            {
                "email": "prof.y@test.edu",
                "full_name": "Dr. Y",
                "role": User.Role.FACULTY,
                "employee_id": "EMP-901",
                "department": str(self.dept_it.pk),
                "designation": "Assistant Professor",
                "experience_years": "2.0",
                "availability_status": FacultyProfile.AvailabilityStatus.AVAILABLE,
            },
        )
        self.assertEqual(dup.status_code, 400)
        self.assertFalse(User.objects.filter(email="prof.y@test.edu").exists())

        # Update availability & experience
        upd = self.client.post(
            reverse("faculty:edit", args=[fac.pk]),
            {
                "full_name": "Dr. Xavier Updated",
                "employee_id": "EMP-901",
                "department": str(self.dept_it.pk),
                "designation": "Senior Professor",
                "experience_years": "13.0",
                "availability_status": FacultyProfile.AvailabilityStatus.IN_CLASS,
                "is_active": "on",
            },
        )
        self.assertRedirects(upd, reverse("faculty:detail", args=[fac.pk]))
        fac.refresh_from_db()
        self.assertEqual(fac.availability_status, FacultyProfile.AvailabilityStatus.IN_CLASS)

        # Archive & restore
        self.client.post(reverse("faculty:archive", args=[fac.pk]))
        fac.refresh_from_db()
        self.assertTrue(fac.is_archived)
        self.assertFalse(fac.user.is_active)

    def test_faculty_drf_api_crud(self):
        api = APIClient()
        api.force_authenticate(user=self.admin)
        resp = api.post(
            "/api/v1/faculty/",
            {
                "email": "apifac@test.edu",
                "full_name": "API Faculty",
                "employee_id": "EMP-API-1",
                "department": str(self.dept_it.pk),
                "designation": "Lecturer",
                "experience_years": "4.0",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)
        fac_id = resp.data["id"]

        arch = api.post(f"/api/v1/faculty/{fac_id}/archive/")
        self.assertEqual(arch.status_code, status.HTTP_200_OK)
        self.assertTrue(arch.data["is_archived"])
