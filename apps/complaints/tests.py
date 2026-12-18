"""Automated tests for Phase 6 Campus Complaint Management (Tickets, Privacy, Workflow & Feedback)."""
from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse

from apps.academics.models import Department
from apps.complaints.models import Complaint, ComplaintActivity
from apps.complaints.services import assign_complaint, escalate_complaint, transition_complaint_status

User = get_user_model()
VALID_PNG = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR" + b"\x00" * 32


class CampusComplaintWorkflowTests(TestCase):
    """Verify complaint registration, private image attachments, privacy scoping, invalid transitions & feedback."""

    @classmethod
    def setUpTestData(cls):
        cls.password = "Campus360!Phase6CMP"
        cls.admin = User.objects.create_user(email="cm.admin@campus360.edu", full_name="Admin", role=User.Role.COLLEGE_ADMIN, password=cls.password)
        cls.hod_it = User.objects.create_user(email="cm.hod.it@campus360.edu", full_name="HOD IT", role=User.Role.HOD, password=cls.password)
        cls.hod_cse = User.objects.create_user(email="cm.hod.cse@campus360.edu", full_name="HOD CSE", role=User.Role.HOD, password=cls.password)
        cls.dept_it = Department.objects.create(code="IT10", name="IT Complaints", hod=cls.hod_it)
        cls.dept_cse = Department.objects.create(code="CS10", name="CSE Complaints", hod=cls.hod_cse)

        cls.staff_it = User.objects.create_user(email="cm.staff@campus360.edu", full_name="Lab Staff", role=User.Role.FACULTY, password=cls.password)
        cls.stu1 = User.objects.create_user(email="cm.stu1@campus360.edu", full_name="Stu One", role=User.Role.STUDENT, password=cls.password)
        cls.stu2 = User.objects.create_user(email="cm.stu2@campus360.edu", full_name="Stu Two", role=User.Role.STUDENT, password=cls.password)

    def test_complaint_lifecycle_privacy_invalid_transitions_and_feedback(self):
        self.client.force_login(self.stu1)
        # Non-image file rejected cleanly (400)
        bad_resp = self.client.post(
            reverse("complaints:create"),
            {
                "category": Complaint.Category.ELECTRICAL,
                "priority": Complaint.Priority.HIGH,
                "department": self.dept_it.pk,
                "title": "Broken fan switch",
                "description": "Sparking switch in IT classroom.",
                "attachment": SimpleUploadedFile("bad.pdf", b"%PDF-1.4...", content_type="application/pdf"),
            },
        )
        self.assertEqual(bad_resp.status_code, 400)

        # Valid PNG image attachment succeeds
        ok_resp = self.client.post(
            reverse("complaints:create"),
            {
                "category": Complaint.Category.ELECTRICAL,
                "priority": Complaint.Priority.HIGH,
                "department": self.dept_it.pk,
                "location_detail": "IT Room 302",
                "title": "Broken fan switch",
                "description": "Sparking switch near board.",
                "attachment": SimpleUploadedFile("switch.png", VALID_PNG, content_type="image/png"),
            },
        )
        self.assertEqual(ok_resp.status_code, 302)
        ticket = Complaint.objects.get(title="Broken fan switch")
        self.assertTrue(ticket.ticket_id.startswith("CMP-"))
        self.assertEqual(ticket.status, Complaint.Status.OPEN)
        self.assertEqual(ticket.attachment.storage.location, str(settings.PRIVATE_STORAGE_ROOT))

        # Privacy enforcement: another student & unrelated CSE HOD get 403 on ticket & attachment!
        self.client.force_login(self.stu2)
        self.assertEqual(self.client.get(reverse("complaints:detail", kwargs={"pk": ticket.pk})).status_code, 403)
        self.assertEqual(self.client.get(reverse("complaints:attachment_download", kwargs={"pk": ticket.pk})).status_code, 403)
        self.assertNotContains(self.client.get(reverse("complaints:list")), ticket.ticket_id)

        self.client.force_login(self.hod_cse)
        self.assertEqual(self.client.get(reverse("complaints:detail", kwargs={"pk": ticket.pk})).status_code, 403)

        # Invalid status transitions blocked: OPEN -> CLOSED directly invalid; Feedback before RESOLVED invalid!
        with self.assertRaises(ValidationError):
            transition_complaint_status(complaint=ticket, target_status=Complaint.Status.CLOSED, actor=self.hod_it)
        self.client.force_login(self.stu1)
        fb_early = self.client.post(
            reverse("complaints:detail", kwargs={"pk": ticket.pk}),
            {"action_kind": "feedback", "student_rating": 5, "student_feedback": "Too early"},
        )
        self.assertEqual(fb_early.status_code, 400)

        # Unassigned staff cannot transition ticket
        with self.assertRaises(PermissionDenied):
            transition_complaint_status(complaint=ticket, target_status=Complaint.Status.IN_PROGRESS, actor=self.staff_it)

        # IT HOD assigns ticket to staff_it -> moves OPEN -> ASSIGNED
        assign_complaint(complaint=ticket, department=self.dept_it, assigned_to=self.staff_it, actor=self.hod_it)
        ticket.refresh_from_db()
        self.assertEqual(ticket.status, Complaint.Status.ASSIGNED)

        # Escalation bumps escalation level & logs activity
        escalate_complaint(complaint=ticket, actor=self.stu1, reason="Urgent electrical safety issue")
        ticket.refresh_from_db()
        self.assertEqual(ticket.escalation_level, 1)

        # Assigned staff resolves -> student submits rating/feedback -> closes -> reopens!
        transition_complaint_status(complaint=ticket, target_status=Complaint.Status.IN_PROGRESS, actor=self.staff_it, comment="Inspecting MCB")
        transition_complaint_status(complaint=ticket, target_status=Complaint.Status.RESOLVED, actor=self.staff_it, comment="Switch replaced")

        self.client.force_login(self.stu1)
        self.client.post(
            reverse("complaints:detail", kwargs={"pk": ticket.pk}),
            {"action_kind": "feedback", "student_rating": 4, "student_feedback": "Fixed same day"},
        )
        ticket.refresh_from_db()
        self.assertEqual(ticket.student_rating, 4)

        transition_complaint_status(complaint=ticket, target_status=Complaint.Status.CLOSED, actor=self.stu1)
        transition_complaint_status(complaint=ticket, target_status=Complaint.Status.REOPENED, actor=self.stu1, comment="Issue recurred")
        ticket.refresh_from_db()
        self.assertEqual(ticket.status, Complaint.Status.REOPENED)
        self.assertGreaterEqual(ComplaintActivity.objects.filter(complaint=ticket).count(), 6)
