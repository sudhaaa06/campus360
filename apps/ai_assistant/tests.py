"""Automated Phase 8 tests: Authorization, RAG citations, Deterministic calculations, ML baseline, Timeouts & Rate limits."""
import time
from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.academics.models import CampusRoom, Department, Section, Subject, TimetableConfiguration, TimetableEntry
from apps.accounts.models import User
from apps.ai_assistant.gemini_client import sanitize_pii_for_llm
from apps.ai_assistant.models import AIConversationSession, CollegeDocument
from apps.ai_assistant.rag import answer_document_question, index_college_document
from apps.ai_assistant.risk_ml import build_academic_support_analytics
from apps.examinations.models import Examination
from apps.faculty.models import FacultyProfile
from apps.students.models import StudentProfile


class Phase8AIAssistantTests(TestCase):
    """Comprehensive Phase 8 verification across RBAC, RAG, Gemini fallback, ML evaluation, and reliability."""

    @classmethod
    def setUpTestData(cls):
        call_command("seed_demo", verbosity=0)
        cls.admin_user = User.objects.get(email="admin@campus360.edu")
        cls.hod_it_user = User.objects.get(email="hod.it@campus360.edu")
        cls.faculty_it_user = User.objects.get(email="faculty.it1@campus360.edu")
        cls.student_a_user = User.objects.get(email="student.ita1@campus360.edu")  # 23IT101 (91.67% att)
        cls.student_b_user = User.objects.get(email="student.ita2@campus360.edu")  # 23IT102 (66.67% att -> needs 4 classes)
        cls.student_cse_user = User.objects.get(email="student.cse1@campus360.edu")  # 23CS101
        cls.parent_user = User.objects.get(email="parent.it@campus360.edu")

        cls.student_a = StudentProfile.objects.get(user=cls.student_a_user)
        cls.student_b = StudentProfile.objects.get(user=cls.student_b_user)
        cls.dept_it = Department.objects.get(code="IT")

        # Ensure an upcoming exam exists for tomorrow/near future for deterministic next_exam test
        cls.sec_ita = Section.objects.filter(course__department=cls.dept_it, name="IT-A").first()
        cls.subj_it701 = Subject.objects.get(code="IT701")
        cls.fac_it1 = FacultyProfile.objects.get(user=cls.faculty_it_user)
        today = timezone.localdate()
        Examination.objects.get_or_create(
            title="Phase 8 Upcoming Assessment",
            section=cls.sec_ita,
            subject=cls.subj_it701,
            defaults={
                "department": cls.dept_it,
                "academic_year": cls.sec_ita.academic_year,
                "semester": cls.sec_ita.semester,
                "course": cls.sec_ita.course,
                "faculty": cls.fac_it1,
                "exam_date": today + timedelta(days=3),
                "max_marks": Decimal("50.00"),
                "passing_marks": Decimal("20.00"),
                "venue": "Block A - 301",
            },
        )

        # Ensure a timetable entry exists for tomorrow (when tomorrow isn't Sunday)
        tomorrow = today + timedelta(days=1)
        if tomorrow.weekday() != 6:
            cfg = TimetableConfiguration.objects.filter(is_active=True).first()
            room = CampusRoom.objects.first()
            if cfg and room and not TimetableEntry.objects.filter(
                configuration=cfg, section=cls.sec_ita, day_of_week=tomorrow.weekday(), period_number=2
            ).exists():
                TimetableEntry.objects.get_or_create(
                    configuration=cfg,
                    section=cls.sec_ita,
                    day_of_week=tomorrow.weekday(),
                    period_number=2,
                    defaults={
                        "academic_year": cls.sec_ita.academic_year,
                        "semester": cls.sec_ita.semester,
                        "subject": cls.subj_it701,
                        "faculty": cls.fac_it1,
                        "room": room,
                    },
                )

    def setUp(self):
        cache.clear()

    def test_cross_student_isolation_and_rbac_blocks(self):
        """Student A must never retrieve Student B data, access ML cohort view, or upload college docs."""
        self.client.force_login(self.student_a_user)

        # 1. Cross-student probe via register number and prompt phrasing
        resp = self.client.post(
            reverse("ai_assistant:api_ask"),
            data='{"question": "What is attendance for 23IT102?"}',
            content_type="application/json",
        )
        self.assertEqual(resp.status_code, 200)
        payload = resp.json()
        self.assertEqual(payload["intent"], "access_denied")
        self.assertNotIn("66.67", payload["answer"])

        # 2. Tampering student_id in payload still enforces Student A's own profile (91.67%, not 66.67%)
        resp_tamper = self.client.post(
            reverse("ai_assistant:api_ask"),
            data=f'{{"question": "What is my attendance percentage?", "student_id": "{self.student_b.pk}"}}',
            content_type="application/json",
        )
        self.assertEqual(resp_tamper.status_code, 200)
        self.assertIn("91.67%", resp_tamper.json()["answer"])
        self.assertNotIn("66.67%", resp_tamper.json()["answer"])

        # 3. Student cannot view cohort support analytics or upload institutional docs
        self.assertEqual(self.client.get(reverse("ai_assistant:support_analytics")).status_code, 403)
        upload_resp = self.client.post(
            reverse("ai_assistant:documents"),
            data={"action": "upload", "title": "Unauthorized Doc", "category": "REGULATION"},
        )
        self.assertEqual(upload_resp.status_code, 403)

        # 4. Student A cannot hijack Student B's chat session ID
        b_session = AIConversationSession.objects.create(user=self.student_b_user, title="Private B")
        resp_hijack = self.client.post(
            reverse("ai_assistant:api_ask"),
            data=f'{{"question": "What is my attendance percentage?", "session_id": "{b_session.pk}"}}',
            content_type="application/json",
        )
        self.assertEqual(resp_hijack.status_code, 200)
        self.assertNotEqual(resp_hijack.json()["session_id"], str(b_session.pk))
        self.assertEqual(b_session.messages.count(), 0)

    def test_all_seven_student_questions_deterministic_no_api_key(self):
        """All 7 core student queries resolve cleanly via deterministic Django services without Gemini API key."""
        with override_settings(GEMINI_API_KEY=""):
            # Student B (66.67%, 8/12) -> recovery check = 4 consecutive classes
            self.client.force_login(self.student_b_user)
            r_rec = self.client.post(
                reverse("ai_assistant:api_ask"),
                data='{"question": "How many classes should I attend to reach 75%?"}',
                content_type="application/json",
            )
            self.assertEqual(r_rec.status_code, 200)
            ans_rec = r_rec.json()["answer"]
            self.assertIn("66.67%", ans_rec)
            self.assertIn("4 consecutive", ans_rec)
            self.assertFalse(r_rec.json()["used_gemini"])

            # Student A checks remaining 6 intents
            self.client.force_login(self.student_a_user)
            checks = [
                ("What is my attendance percentage?", "91.67%"),
                ("What is my next examination?", "Phase 8 Upcoming Assessment"),
                ("What assignments are pending?", "assignment"),
                ("What is my remaining fee balance?", "INR"),
                ("Which placement opportunities am I eligible for?", "drive"),
                ("What is tomorrow's timetable?", "tomorrow"),
            ]
            for prompt, expected_substr in checks:
                res = self.client.post(
                    reverse("ai_assistant:api_ask"),
                    data=f'{{"question": "{prompt}"}}',
                    content_type="application/json",
                )
                self.assertEqual(res.status_code, 200, msg=f"Failed on prompt: {prompt}")
                self.assertIn(expected_substr.lower(), res.json()["answer"].lower(), msg=f"Prompt '{prompt}' got: {res.json()['answer']}")

    def test_document_qa_upload_retrieval_citations_and_missing_evidence(self):
        """Admin document upload chunks cleanly, cites title & page, enforces dept scope, and flags missing evidence."""
        self.client.force_login(self.admin_user)
        txt_bytes = (
            b"Campus360 Hostel & Library Circular: Central Library remains open until 10 PM during university examination weeks.\f"
            b"Page 2 Addendum: Late book return fine is INR 5 per day after due date."
        )
        upload = SimpleUploadedFile("library_circular.txt", txt_bytes, content_type="text/plain")
        resp = self.client.post(
            reverse("ai_assistant:documents"),
            data={
                "action": "upload",
                "title": "Central Library Exam Hours Circular",
                "category": CollegeDocument.Category.EXAM_CIRCULAR,
                "description": "Official library timing circular.",
                "file": upload,
                "is_published": "on",
            },
        )
        self.assertRedirects(resp, reverse("ai_assistant:documents"))
        doc = CollegeDocument.objects.get(title="Central Library Exam Hours Circular")
        self.assertEqual(doc.extracted_pages_count, 2)
        self.assertGreaterEqual(doc.chunks.count(), 2)

        # Student queries library timing -> finds citation with Page 1
        with override_settings(GEMINI_API_KEY=""):
            qa_hit = answer_document_question("What time is the Central Library open during examination weeks?", self.student_a_user)
            self.assertTrue(qa_hit["found"])
            self.assertIn("10 PM", qa_hit["answer"])
            self.assertEqual(qa_hit["citations"][0]["document_title"], "Central Library Exam Hours Circular")
            self.assertEqual(qa_hit["citations"][0]["page_number"], 1)

            # Unrelated topic -> clearly reports not found rather than hallucinating
            qa_miss = answer_document_question("What is the submarine cafeteria menu?", self.student_a_user)
            self.assertFalse(qa_miss["found"])
            self.assertIn("could not be found", qa_miss["answer"].lower())

        # Department-scoped document visibility isolation (IT notice hidden from CSE student)
        it_doc = CollegeDocument.objects.create(
            title="IT Dept Hackathon Schedule",
            category=CollegeDocument.Category.DEPT_NOTICE,
            department=self.dept_it,
            uploaded_by=self.hod_it_user,
            is_published=True,
        )
        index_college_document(
            it_doc,
            raw_pages=[(1, "IT Department exclusive cybersecurity quantum sprint starts Friday.")],
        )
        qa_cse = answer_document_question("When does the cybersecurity quantum sprint start?", self.student_cse_user)
        self.assertFalse(qa_cse["found"])

    def test_support_analytics_transparent_indicators_and_human_advisory_guardrail(self):
        """Support analytics uses transparent rule-based academic indicators with ML prediction safely disabled."""
        self.client.force_login(self.hod_it_user)
        resp = self.client.get(reverse("ai_assistant:support_analytics"))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Human-Reviewed Academic Support Policy")

        report = build_academic_support_analytics(self.hod_it_user)
        ml = report["ml_report"]
        self.assertTrue(ml["disabled"])
        self.assertFalse(ml["available"])
        self.assertIn("human", ml["advisory_notice"].lower())

        # Student B (66.67% attendance) should appear with non-zero rule support score in IT HOD scope
        by_reg = {row["register_number"]: row for row in report["student_rows"]}
        self.assertIn("23IT102", by_reg)
        self.assertGreater(by_reg["23IT102"]["risk_score"], 0)

    def test_no_api_key_exposed_in_html_and_history_clear_works(self):
        """Workspace HTML and JS endpoints must never leak server GEMINI_API_KEY; history & clear work."""
        secret = "AIzaTestNeverExposeInFrontend12345"
        with override_settings(GEMINI_API_KEY=secret):
            self.client.force_login(self.student_a_user)
            ws_resp = self.client.get(reverse("ai_assistant:workspace"))
            self.assertEqual(ws_resp.status_code, 200)
            self.assertNotIn(secret, ws_resp.content.decode("utf-8"))

            self.client.post(
                reverse("ai_assistant:api_ask"),
                data='{"question": "What is my attendance percentage?"}',
                content_type="application/json",
            )
            hist_resp = self.client.get(reverse("ai_assistant:api_history"))
            self.assertEqual(hist_resp.status_code, 200)
            self.assertEqual(len(hist_resp.json()["messages"]), 2)

            clr_resp = self.client.post(reverse("ai_assistant:api_clear"))
            self.assertEqual(clr_resp.status_code, 200)
            hist_after = self.client.get(reverse("ai_assistant:api_history"))
            self.assertEqual(len(hist_after.json()["messages"]), 0)

    def test_gemini_pii_minimization_timeout_fallback_and_rate_limit(self):
        """Verify PII stripping before Gemini calls, graceful timeout fallback, and 429 rate limiting."""
        # PII sanitizer strips personal identifiers
        raw_text = f"Student {self.student_a_user.full_name} ({self.student_a_user.email}) phone +91 9876543210 has 91.67% attendance."
        sanitized = sanitize_pii_for_llm(raw_text, user=self.student_a_user)
        self.assertNotIn(self.student_a_user.email, sanitized)
        self.assertNotIn("9876543210", sanitized)
        self.assertIn("91.67%", sanitized)

        self.client.force_login(self.student_a_user)

        # Mock Gemini returning a polished response
        with override_settings(GEMINI_API_KEY="server-only-key", AI_RATE_LIMIT_PER_MINUTE=10):
            with patch("apps.ai_assistant.gemini_client._call_gemini_interactions", return_value="Your attendance is 91.67% (11/12 classes)."):
                res_ok = self.client.post(
                    reverse("ai_assistant:api_ask"),
                    data='{"question": "What is my attendance percentage?"}',
                    content_type="application/json",
                )
                self.assertEqual(res_ok.status_code, 200)
                self.assertTrue(res_ok.json()["used_gemini"])
                self.assertIn("91.67%", res_ok.json()["answer"])

        # Mock slow Gemini exceeding timeout -> seamless fallback to deterministic Campus360 records
        def _slow_call(*args, **kwargs):
            time.sleep(1.5)
            return "Too slow"

        with override_settings(GEMINI_API_KEY="server-only-key", GEMINI_TIMEOUT_SECONDS=0.1, AI_RATE_LIMIT_PER_MINUTE=10):
            with patch("apps.ai_assistant.gemini_client._call_gemini_interactions", side_effect=_slow_call):
                res_timeout = self.client.post(
                    reverse("ai_assistant:api_ask"),
                    data='{"question": "What is my attendance percentage?"}',
                    content_type="application/json",
                )
                self.assertEqual(res_timeout.status_code, 200)
                self.assertFalse(res_timeout.json()["used_gemini"])
                self.assertIn("91.67%", res_timeout.json()["answer"])

        # Rate limiter returns HTTP 429 cleanly after configured per-minute quota
        cache.clear()
        with override_settings(AI_RATE_LIMIT_PER_MINUTE=2, GEMINI_API_KEY=""):
            r1 = self.client.post(reverse("ai_assistant:api_ask"), data='{"question": "What is my fee balance?"}', content_type="application/json")
            r2 = self.client.post(reverse("ai_assistant:api_ask"), data='{"question": "What is my fee balance?"}', content_type="application/json")
            r3 = self.client.post(reverse("ai_assistant:api_ask"), data='{"question": "What is my fee balance?"}', content_type="application/json")
            self.assertEqual(r1.status_code, 200)
            self.assertEqual(r2.status_code, 200)
            self.assertEqual(r3.status_code, 429)
            self.assertIn("rate limit", r3.json()["error"].lower())
