"""Automated Phase 9 tests: WebSockets, Celery tasks/retries, Preferences, Deduplication, Parent Portal, PWA & Performance."""
from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

from asgiref.sync import async_to_sync
from channels.testing import WebsocketCommunicator
from django.core.cache import cache
from django.core.management import call_command
from django.test import TestCase, TransactionTestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient

from apps.academics.models import Subject
from apps.accounts.models import User
from apps.assignments.models import Assignment
from apps.fees.models import StudentFeeAccount
from apps.notifications.models import (
    Notification,
    NotificationDeliveryLog,
    NotificationPreference,
)
from apps.notifications.services import create_user_notification
from apps.notifications.tasks import (
    deliver_notification_email_task,
    send_scheduled_assignment_deadline_reminders_task,
    send_scheduled_attendance_shortage_reminders_task,
    send_scheduled_fee_due_reminders_task,
)
from apps.students.models import StudentEnrollment, StudentProfile
from campus360.asgi import application


class Phase9NotificationCeleryPWATests(TestCase):
    """Verify Phase 9 notifications, Celery tasks/retries, Parent Portal, PWA, and caching."""

    @classmethod
    def setUpTestData(cls):
        call_command("seed_demo", verbosity=0)
        cls.admin_user = User.objects.get(email="admin@campus360.edu")
        cls.student_it1 = User.objects.get(email="student.ita1@campus360.edu")
        cls.student_it2 = User.objects.get(email="student.ita2@campus360.edu")
        cls.student_cse1 = User.objects.get(email="student.cse1@campus360.edu")
        cls.parent_it = User.objects.get(email="parent.it@campus360.edu")
        cls.faculty_it = User.objects.get(email="faculty.it1@campus360.edu")
        cls.stu_prof_it1 = StudentProfile.objects.get(user=cls.student_it1)
        cls.stu_prof_cse1 = StudentProfile.objects.get(user=cls.student_cse1)

    def setUp(self):
        cache.clear()

    def test_all_thirteen_notification_events_and_deduplication(self):
        """All 13 required notification event choices exist and duplicate event_key creation is blocked."""
        required = {
            "ATTENDANCE_SHORTAGE",
            "NEW_ASSIGNMENT",
            "ASSIGNMENT_DEADLINE",
            "EXAM_ANNOUNCEMENT",
            "RESULT_PUBLICATION",
            "LEAVE_STATUS",
            "FEE_DUE",
            "PAYMENT_CONFIRMATION",
            "PLACEMENT_OPPORTUNITY",
            "INTERVIEW_SCHEDULE",
            "COMPLAINT_UPDATE",
            "TIMETABLE_CHANGE",
            "COLLEGE_ANNOUNCEMENT",
        }
        defined = {choice[0] for choice in Notification.EventType.choices}
        self.assertTrue(required.issubset(defined))

        n1 = create_user_notification(
            recipient=self.student_it1,
            title="Test Event Once",
            message="Unique event payload.",
            event_type=Notification.EventType.FEE_DUE,
            event_key="test_dedup:2026-12-17",
        )
        n2 = create_user_notification(
            recipient=self.student_it1,
            title="Test Event Twice",
            message="Duplicate must be suppressed.",
            event_type=Notification.EventType.FEE_DUE,
            event_key="test_dedup:2026-12-17",
        )
        self.assertIsNotNone(n1)
        self.assertIsNone(n2)
        self.assertEqual(
            Notification.objects.filter(recipient=self.student_it1, event_key="test_dedup:2026-12-17").count(),
            1,
        )

    def test_preferences_muting_and_drf_api(self):
        """Users can manage preferences via web UI/API and muted events suppress channel delivery."""
        self.client.force_login(self.student_it1)
        resp = self.client.post(
            reverse("notifications:preferences"),
            data={
                "in_app_enabled": "on",
                "websocket_enabled": "on",
                "email_enabled": "",
                "muted_events": [Notification.EventType.TIMETABLE_CHANGE],
            },
        )
        self.assertRedirects(resp, reverse("notifications:preferences"))
        pref = NotificationPreference.objects.get(user=self.student_it1)
        self.assertTrue(pref.in_app_enabled)
        self.assertFalse(pref.email_enabled)
        self.assertIn(Notification.EventType.TIMETABLE_CHANGE, pref.muted_events)

        # Muted event must not dispatch
        muted_notif = create_user_notification(
            recipient=self.student_it1,
            title="Muted Timetable Change",
            message="Should be skipped.",
            event_type=Notification.EventType.TIMETABLE_CHANGE,
        )
        self.assertIsNone(muted_notif)

        # DRF preference endpoint (browser push removed cleanly)
        api = APIClient()
        api.force_authenticate(user=self.student_it1)
        api_resp = api.get(reverse("notifications_api:preferences"))
        self.assertEqual(api_resp.status_code, 200)
        self.assertTrue(api_resp.json()["in_app_enabled"])
        self.assertNotIn("browser_push_enabled", api_resp.json())

    @override_settings(CELERY_TASK_ALWAYS_EAGER=True, CELERY_TASK_EAGER_PROPAGATES=False)
    def test_celery_email_delivery_and_retry_failure_logging(self):
        """Email delivery logs SENT on success and records RETRYING/FAILED on exceptions."""
        notif = create_user_notification(
            recipient=self.student_it1,
            title="Urgent Academic Notice",
            message="Email delivery verification.",
            event_type=Notification.EventType.EXAM_ANNOUNCEMENT,
            event_key="email_test:1",
            send_email=False,
        )
        with patch("apps.notifications.tasks.send_mail", return_value=1):
            res_ok = deliver_notification_email_task.apply(args=[str(notif.pk)]).get()
            self.assertEqual(res_ok["status"], "sent")
        log_ok = NotificationDeliveryLog.objects.get(
            notification=notif, channel=NotificationDeliveryLog.Channel.EMAIL
        )
        self.assertEqual(log_ok.status, NotificationDeliveryLog.Status.SENT)
        self.assertIsNotNone(log_ok.dispatched_at)

        # Simulate exhausted SMTP retry failure
        notif_fail = create_user_notification(
            recipient=self.student_it2,
            title="Retry Test Notice",
            message="Email retry verification.",
            event_type=Notification.EventType.EXAM_ANNOUNCEMENT,
            event_key="email_test:2",
            send_email=False,
        )
        with patch("apps.notifications.tasks.send_mail", side_effect=RuntimeError("SMTP down")):
            # When retries=3 matches max_retries=3, task cleanly records FAILED status
            result = deliver_notification_email_task.apply(
                args=[str(notif_fail.pk)], retries=3
            ).get()
            self.assertEqual(result["status"], "failed")
        log_fail = NotificationDeliveryLog.objects.get(
            notification=notif_fail, channel=NotificationDeliveryLog.Channel.EMAIL
        )
        self.assertEqual(log_fail.status, NotificationDeliveryLog.Status.FAILED)
        self.assertIn("SMTP down", log_fail.last_error)

    def test_celery_beat_scheduled_reminder_tasks_are_idempotent(self):
        """Scheduled fee due, assignment deadline, and attendance shortage Beat jobs run cleanly without duplicates."""
        # Create an unpaid fee account due tomorrow
        acct = StudentFeeAccount.objects.filter(student=self.stu_prof_it1).first()
        acct.due_date = timezone.localdate() + timedelta(days=1)
        acct.status = StudentFeeAccount.Status.UNPAID
        acct.save(update_fields=["due_date", "status"])

        # Create an assignment due in 6 hours for IT-A
        enr = StudentEnrollment.objects.filter(student=self.stu_prof_it1, status=StudentEnrollment.Status.ENROLLED).first()
        subj = Subject.objects.get(code="IT701")
        Assignment.objects.create(
            department=enr.section.course.department,
            academic_year=enr.section.academic_year,
            semester=enr.section.semester,
            section=enr.section,
            subject=subj,
            created_by=self.faculty_it,
            title="Phase 9 Urgent Assignment",
            description="Submit before midnight.",
            max_marks=Decimal("20.00"),
            due_at=timezone.now() + timedelta(hours=6),
            is_published=True,
        )

        fee_r1 = send_scheduled_fee_due_reminders_task()
        fee_r2 = send_scheduled_fee_due_reminders_task()
        self.assertGreaterEqual(fee_r1["notifications_sent"], 1)
        self.assertEqual(fee_r2["notifications_sent"], 0)

        asg_r1 = send_scheduled_assignment_deadline_reminders_task()
        asg_r2 = send_scheduled_assignment_deadline_reminders_task()
        self.assertGreaterEqual(asg_r1["notifications_sent"], 1)
        self.assertEqual(asg_r2["notifications_sent"], 0)

        att_r1 = send_scheduled_attendance_shortage_reminders_task()
        att_r2 = send_scheduled_attendance_shortage_reminders_task()
        self.assertGreaterEqual(att_r1["notifications_sent"], 1)
        self.assertEqual(att_r2["notifications_sent"], 0)

    def test_parent_portal_disabled_while_student_guardian_links_preserved(self):
        """Separate Parent portal returns 404 while parent-student relationships remain intact in student profiles."""
        self.client.force_login(self.parent_it)
        resp = self.client.get(reverse("accounts:dashboard_role", kwargs={"role_slug": "parent"}))
        self.assertEqual(resp.status_code, 404)

        # Linked student detail remains accessible & preserves parent relationship data; unlinked CSE student blocked
        stu_detail = self.client.get(reverse("students:detail", kwargs={"pk": self.stu_prof_it1.pk}))
        self.assertEqual(stu_detail.status_code, 200)
        self.assertIn(self.parent_it.full_name, stu_detail.content.decode("utf-8"))
        self.assertEqual(
            self.client.get(reverse("students:detail", kwargs={"pk": self.stu_prof_cse1.pk})).status_code,
            403,
        )

    def test_offline_pwa_safely_retired_and_mobile_bottom_nav_preserved(self):
        """Offline routes return 404, SW retires legacy caches cleanly, and responsive mobile bottom nav works."""
        self.assertEqual(self.client.get("/manifest.webmanifest").status_code, 404)
        self.assertEqual(self.client.get("/offline/").status_code, 404)

        sw = self.client.get(reverse("pwa_sw"))
        self.assertEqual(sw.status_code, 200)
        self.assertEqual(sw["Service-Worker-Allowed"], "/")
        self.assertIn("self.registration.unregister()", sw.content.decode("utf-8"))

        self.client.force_login(self.student_it1)
        dash = self.client.get(reverse("accounts:dashboard_role", kwargs={"role_slug": "student"}))
        self.assertEqual(dash.status_code, 200)
        dash_html = dash.content.decode("utf-8")
        self.assertIn('aria-label="Mobile quick navigation"', dash_html)
        self.assertNotIn('rel="manifest"', dash_html)

    def test_non_sensitive_term_cache_reduces_queries(self):
        """Context processor caches non-sensitive active academic year & semester in Django cache."""
        self.client.force_login(self.student_it1)
        self.assertIsNone(cache.get("campus360:nav:active_term"))
        self.client.get(reverse("notifications:index"))
        cached = cache.get("campus360:nav:active_term")
        self.assertIsNotNone(cached)
        self.assertIsNotNone(cached["current_academic_year"])


class Phase9WebSocketRealtimeTests(TransactionTestCase):
    """Verify Django Channels WebSocket authentication, authorization isolation, and live notification pushes."""

    def setUp(self):
        call_command("seed_demo", verbosity=0)
        self.user_a = User.objects.get(email="student.ita1@campus360.edu")
        self.user_b = User.objects.get(email="student.ita2@campus360.edu")

    def test_websocket_auth_authorization_and_live_delivery(self):
        # Authenticate cleanly in sync context before entering async event loop
        self.client.force_login(self.user_a)
        session_cookie = self.client.cookies["sessionid"].value
        headers = [
            (b"cookie", f"sessionid={session_cookie}".encode("ascii")),
            (b"host", b"127.0.0.1:8000"),
            (b"origin", b"http://127.0.0.1:8000"),
        ]
        anon_headers = [
            (b"host", b"127.0.0.1:8000"),
            (b"origin", b"http://127.0.0.1:8000"),
        ]

        async def _run():
            # 1. Anonymous WebSocket connection is rejected when authentication is required (4401)
            anon_comm = WebsocketCommunicator(application, "/ws/notifications/", headers=anon_headers)
            connected_anon, _ = await anon_comm.connect()
            self.assertFalse(connected_anon)

            # 2. Explicit User A trying to subscribe to User B's channel MUST be rejected (4403)
            unauth_comm = WebsocketCommunicator(
                application,
                f"/ws/notifications/{self.user_b.pk}/",
                headers=headers,
            )
            connected_other, _ = await unauth_comm.connect()
            self.assertFalse(connected_other)

            # 3. Authenticated User A connecting to own channel connects & receives live push
            own_comm = WebsocketCommunicator(
                application,
                f"/ws/notifications/{self.user_a.pk}/",
                headers=headers,
            )
            connected_own, _ = await own_comm.connect()
            self.assertTrue(connected_own)
            snap = await own_comm.receive_json_from()
            self.assertEqual(snap["type"], "notification.snapshot")

            # Dispatch real notification in sync thread -> pushed live over WebSocket!
            from asgiref.sync import sync_to_async

            notif = await sync_to_async(create_user_notification)(
                recipient=self.user_a,
                title="Live WebSocket Alert",
                message="Real-time delivery verified.",
                event_type=Notification.EventType.TIMETABLE_CHANGE,
                event_key="ws_test:1",
            )
            self.assertIsNotNone(notif)
            pushed = await own_comm.receive_json_from()
            self.assertEqual(pushed["type"], "notification.new")
            self.assertEqual(pushed["notification"]["title"], "Live WebSocket Alert")

            # Client marks read over WebSocket
            await own_comm.send_json_to({"action": "mark_read", "notification_id": str(notif.pk)})
            ack = await own_comm.receive_json_from()
            self.assertEqual(ack["type"], "notification.unread")
            await own_comm.disconnect()

        async_to_sync(_run)()


class FirebaseFirestoreIntegrationTests(TestCase):
    """Verify Firebase config status, safe local fallback, and Cloud Firestore document serialization."""

    def test_firebase_status_and_disabled_fallback(self):
        from django.test import override_settings
        from campus360.firebase_client import get_firebase_status, get_firestore_client

        get_firestore_client.cache_clear()
        with override_settings(FIREBASE_ENABLED=False, FIREBASE_PROJECT_ID=""):
            status = get_firebase_status()
            self.assertFalse(status["enabled"])
            self.assertTrue(status["sdk_installed"])
            self.assertIsNone(get_firestore_client())
        get_firestore_client.cache_clear()

    def test_firestore_sync_announcement_and_notification_payloads(self):
        from types import SimpleNamespace
        from unittest.mock import MagicMock, patch
        from campus360.firebase_client import sync_announcement_to_firestore, sync_notification_to_firestore

        mock_db = MagicMock()
        mock_doc = MagicMock()
        mock_db.collection.return_value.document.return_value = mock_doc
        mock_doc.collection.return_value.document.return_value = mock_doc

        ann = SimpleNamespace(
            pk="ann-123",
            title="Exam Schedule Released",
            content="Semester VII timetable published.",
            category="EXAM",
            target_role="",
            is_published=True,
            created_at=timezone.now(),
        )
        notif = SimpleNamespace(
            pk="notif-456",
            recipient_id="user-789",
            title="New Announcement",
            message="Please review the schedule.",
            event_type="COLLEGE_ANNOUNCEMENT",
            is_read=False,
            created_at=timezone.now(),
        )
        with patch("campus360.firebase_client.get_firestore_client", return_value=mock_db):
            self.assertTrue(sync_announcement_to_firestore(ann))
            ann_call_args = mock_doc.set.call_args_list[0][0][0]
            self.assertEqual(ann_call_args["id"], "ann-123")
            self.assertTrue(ann_call_args["is_active"])
            self.assertEqual(ann_call_args["category"], "EXAM")

            self.assertTrue(sync_notification_to_firestore(notif))
            notif_call_args = mock_doc.set.call_args_list[1][0][0]
            self.assertEqual(notif_call_args["id"], "notif-456")
            self.assertEqual(notif_call_args["event_type"], "COLLEGE_ANNOUNCEMENT")
