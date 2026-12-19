"""Comprehensive automated tests for Academics navigation, Course Catalogue, Semesters, Subjects, CSV Import & Smart Timetable."""
from datetime import date, datetime, time
from decimal import Decimal
from zoneinfo import ZoneInfo

from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse

from apps.academics.models import AcademicYear, Course, Department, Section, Semester, Subject
from apps.academics.timetable_models import CampusRoom, TimetableConfiguration, TimetableEntry
from apps.academics.timetable_services import build_today_timetable_status
from apps.accounts.models import User
from apps.examinations.models import Examination, StudentMark
from apps.faculty.models import FacultyProfile, FacultySubjectAssignment
from apps.students.models import StudentEnrollment, StudentProfile


class AcademicsModuleCompleteTests(TestCase):
    """Verify Phase 1-11 Academics sidebar routing, courses, semesters, subjects, CSV import, and smart timetable."""

    @classmethod
    def setUpTestData(cls):
        cls.pw = "Campus360!Acad#2026"
        cls.admin = User.objects.create_user(email="acad.admin@test.edu", password=cls.pw, full_name="Admin User", role=User.Role.COLLEGE_ADMIN)
        cls.hod_it = User.objects.create_user(email="acad.hod@test.edu", password=cls.pw, full_name="IT HOD", role=User.Role.HOD)
        cls.fac_user = User.objects.create_user(email="acad.fac@test.edu", password=cls.pw, full_name="Dr. Priya", role=User.Role.FACULTY)
        cls.stu_user = User.objects.create_user(email="acad.stu@test.edu", password=cls.pw, full_name="Arjun Kumar", role=User.Role.STUDENT)

        cls.dept_it = Department.objects.create(code="IT", name="Information Technology", hod=cls.hod_it)
        cls.dept_cse = Department.objects.create(code="CSE", name="Computer Science and Engineering")
        cls.dept_mgmt = Department.objects.create(code="MGMT", name="Management Studies")

        cls.year = AcademicYear.objects.create(label="2026-2027", start_date=date(2026, 7, 1), end_date=date(2027, 5, 31), is_current=True)
        cls.sem5 = Semester.objects.create(academic_year=cls.year, number=5, name="Semester 5", term_type="ODD", start_date=date(2026, 7, 15), end_date=date(2026, 12, 15), is_current=True)
        cls.sem4 = Semester.objects.create(academic_year=cls.year, number=4, name="Semester 4", term_type="EVEN", start_date=date(2027, 1, 5), end_date=date(2027, 5, 20), is_current=False)

        cls.course_it = Course.objects.create(department=cls.dept_it, code="BTECH-IT", name="B.Tech Information Technology", degree_level="UG", duration_years=4, total_semesters=8)
        cls.course_bca = Course.objects.create(department=cls.dept_cse, code="BCA", name="BCA", degree_level="UG", duration_years=3, total_semesters=6)
        cls.course_mba = Course.objects.create(department=cls.dept_mgmt, code="MBA", name="MBA", degree_level="PG", duration_years=2, total_semesters=4)

        cls.subj_it5 = Subject.objects.create(
            department=cls.dept_it,
            course=cls.course_it,
            code="IT501",
            name="Artificial Intelligence",
            semester_number=5,
            credits=Decimal("4.0"),
            subject_type=Subject.SubjectType.CORE,
            syllabus_summary="Foundations of intelligent agents, search, and reasoning.",
            syllabus_units=[{"unit": 1, "title": "Unit 1", "topics": "Intelligent agents and state-space search"}],
        )
        cls.subj_it4 = Subject.objects.create(
            department=cls.dept_it,
            course=cls.course_it,
            code="IT401",
            name="Operating Systems",
            semester_number=4,
            credits=Decimal("4.0"),
            subject_type=Subject.SubjectType.CORE,
        )
        cls.subj_bca5 = Subject.objects.create(
            department=cls.dept_cse,
            course=cls.course_bca,
            code="BCA501",
            name="Python Web Frameworks",
            semester_number=5,
            credits=Decimal("3.0"),
            subject_type=Subject.SubjectType.LAB,
        )

        cls.fac = FacultyProfile.objects.create(user=cls.fac_user, employee_id="FAC-IT-501", department=cls.dept_it)
        # Two IT sections: student is ONLY enrolled in IT-B (must NOT accidentally load IT-A!)
        cls.sec_it_a = Section.objects.create(course=cls.course_it, academic_year=cls.year, semester=cls.sem5, name="IT-A")
        cls.sec_it_b = Section.objects.create(course=cls.course_it, academic_year=cls.year, semester=cls.sem5, name="IT-B")

        FacultySubjectAssignment.objects.create(faculty=cls.fac, subject=cls.subj_it5, section=cls.sec_it_b, academic_year=cls.year, semester=cls.sem5)

        cls.stu = StudentProfile.objects.create(
            user=cls.stu_user,
            register_number="24IT501",
            roll_number="501",
            department=cls.dept_it,
            course=cls.course_it,
            admission_year=2024,
            current_semester_number=5,
        )
        StudentEnrollment.objects.create(student=cls.stu, section=cls.sec_it_b, academic_year=cls.year, semester=cls.sem5, status=StudentEnrollment.Status.ENROLLED)

        # Published exam in Sem 4 to verify real GPA on Semester Navigator
        cls.exam_s4 = Examination.objects.create(
            department=cls.dept_it,
            academic_year=cls.year,
            semester=cls.sem4,
            course=cls.course_it,
            section=cls.sec_it_b,
            subject=cls.subj_it4,
            faculty=cls.fac,
            title="End Sem OS",
            exam_type=Examination.ExamType.SEMESTER,
            exam_date=date(2026, 5, 10),
            max_marks=Decimal("100.0"),
            passing_marks=Decimal("40.0"),
            result_status=Examination.ResultStatus.PUBLISHED,
        )
        StudentMark.objects.create(
            examination=cls.exam_s4,
            student=cls.stu,
            marks_obtained=Decimal("88.0"),
            letter_grade="A+",
            grade_point=Decimal("9.00"),
            is_pass=True,
        )

    def test_sidebar_urls_are_dedicated_routes_without_hashes(self):
        self.client.force_login(self.stu_user)
        dash = self.client.get(reverse("accounts:dashboard_role", kwargs={"role_slug": "student"}))
        html = dash.content.decode("utf-8")
        self.assertNotIn("/academics/#", html)
        for route_name in ("academics:departments", "academics:courses", "academics:subjects", "academics:semesters", "academics:timetable"):
            url = reverse(route_name)
            self.assertIn(url, html)
            resp = self.client.get(url)
            self.assertEqual(resp.status_code, 200, f"Failed route {url}")

    def test_course_catalogue_semester_selection_and_subject_isolation(self):
        self.client.force_login(self.stu_user)

        # Course catalogue shows UG/PG programmes and My Course badge
        courses_resp = self.client.get(reverse("academics:courses"))
        self.assertContains(courses_resp, "B.Tech Information Technology")
        self.assertContains(courses_resp, "My Course")
        self.assertContains(courses_resp, "MBA")

        # Level filter UG vs PG
        pg_resp = self.client.get(reverse("academics:courses"), {"level": "PG"})
        self.assertContains(pg_resp, "MBA")
        self.assertNotContains(pg_resp, "B.Tech Information Technology")

        # B.Tech IT has exact 8 semesters; BCA has 6; MBA has 4
        it_detail = self.client.get(reverse("academics:course_detail", args=[self.course_it.pk]))
        self.assertEqual(len(it_detail.context["semesters"]), 8)
        self.assertContains(it_detail, "Semester 8")

        bca_detail = self.client.get(reverse("academics:course_detail", args=[self.course_bca.pk]))
        self.assertEqual(len(bca_detail.context["semesters"]), 6)
        self.assertNotContains(bca_detail, "Semester 7")

        mba_detail = self.client.get(reverse("academics:course_detail", args=[self.course_mba.pk]))
        self.assertEqual(len(mba_detail.context["semesters"]), 4)
        self.assertNotContains(mba_detail, "Semester 5")

        # Semester 5 of B.Tech IT shows ONLY IT501 (not IT401 or BCA501)
        it_s5 = self.client.get(reverse("academics:course_semester_subjects", args=[self.course_it.pk, 5]))
        self.assertContains(it_s5, "IT501")
        self.assertContains(it_s5, "Artificial Intelligence")
        self.assertContains(it_s5, "Dr. Priya")
        self.assertNotContains(it_s5, "IT401")
        self.assertNotContains(it_s5, "BCA501")

        # Switching to BCA Sem 5 shows BCA501 and not IT501
        bca_s5 = self.client.get(reverse("academics:course_semester_subjects", args=[self.course_bca.pk, 5]))
        self.assertContains(bca_s5, "BCA501")
        self.assertNotContains(bca_s5, "IT501")

        # Browsing BCA did NOT alter student's enrollment or current semester
        self.stu.refresh_from_db()
        self.assertEqual(self.stu.course_id, self.course_it.pk)
        self.assertEqual(self.stu.current_semester_number, 5)

        # Subject Detail tabs load cleanly
        for tab in ("overview", "syllabus", "materials", "assignments", "attendance", "marks", "faculty", "exams"):
            sub_resp = self.client.get(reverse("academics:subject_detail", args=[self.subj_it5.pk]), {"tab": tab})
            self.assertEqual(sub_resp.status_code, 200)
        sub_syl = self.client.get(reverse("academics:subject_detail", args=[self.subj_it5.pk]), {"tab": "syllabus"})
        self.assertContains(sub_syl, "Intelligent agents and state-space search")

    def test_semester_sidebar_status_badges_and_published_gpa(self):
        self.client.force_login(self.stu_user)
        sem_page = self.client.get(reverse("academics:semesters"))
        self.assertEqual(sem_page.status_code, 200)
        self.assertContains(sem_page, "B.Tech Information Technology")
        self.assertContains(sem_page, "Completed")
        self.assertContains(sem_page, "Currently Studying")
        self.assertContains(sem_page, "Upcoming")
        self.assertContains(sem_page, "Published GPA: 9.00")

    def test_timetable_student_enrolled_section_resolution_today_view_and_pdf(self):
        # Unpublished or unconfigured timetable shows explicit empty message (no 500!)
        self.client.force_login(self.stu_user)
        empty_tt = self.client.get(reverse("academics:timetable"))
        self.assertEqual(empty_tt.status_code, 200)
        self.assertContains(empty_tt, "Timetable has not been published for this semester yet.")

        # Configure and publish timetable for IT-B (student's section), leaving IT-A distinct
        room = CampusRoom.objects.create(code="IT-301", name="AI Lecture Hall", room_type=CampusRoom.RoomType.CLASSROOM, department=self.dept_it)
        cfg = TimetableConfiguration.objects.create(
            name="IT Odd Week",
            department=self.dept_it,
            semester=self.sem5,
            working_days=[0, 1, 2, 3, 4, 5],
            periods_per_day=5,
            period_duration_minutes=50,
            start_time=time(9, 0),
            break_periods=[3],
            is_published=True,
        )
        TimetableEntry.objects.create(
            configuration=cfg,
            academic_year=self.year,
            semester=self.sem5,
            section=self.sec_it_b,
            subject=self.subj_it5,
            faculty=self.fac,
            room=room,
            day_of_week=0,
            period_number=1,
        )
        TimetableEntry.objects.create(
            configuration=cfg,
            academic_year=self.year,
            semester=self.sem5,
            section=self.sec_it_b,
            subject=self.subj_it5,
            faculty=self.fac,
            room=room,
            day_of_week=0,
            period_number=2,
        )

        tt_resp = self.client.get(reverse("academics:timetable"))
        self.assertEqual(tt_resp.status_code, 200)
        self.assertEqual(tt_resp.context["selected_section"], self.sec_it_b)
        self.assertContains(tt_resp, "Enrolled Section: IT-B")
        self.assertContains(tt_resp, "IT501")

        # Live Asia/Kolkata today calculator detects current class (Mon 09:15 IST) & next class countdown
        entries = list(TimetableEntry.objects.filter(section=self.sec_it_b))
        mon_0915_ist = datetime(2026, 7, 20, 9, 15, tzinfo=ZoneInfo("Asia/Kolkata"))
        today_ctx = build_today_timetable_status(cfg, entries, now_dt=mon_0915_ist)
        self.assertIsNotNone(today_ctx["current_class"])
        self.assertIsNotNone(today_ctx["next_class"])
        self.assertEqual(today_ctx["current_class"]["entry"].period_number, 1)
        self.assertEqual(today_ctx["next_class"]["entry"].period_number, 2)

        # PDF export preserves semester parameter cleanly
        pdf_resp = self.client.get(reverse("academics:timetable_pdf"), {"semester": str(self.sem5.pk)})
        self.assertEqual(pdf_resp.status_code, 200)
        self.assertTrue(pdf_resp.content.startswith(b"%PDF"))

    def test_csv_import_permissions_and_non_destructive_catalogue_seed(self):
        # Student cannot import CSV or create subjects
        self.client.force_login(self.stu_user)
        self.assertEqual(self.client.get(reverse("academics:curriculum_csv_import")).status_code, 403)
        self.assertEqual(self.client.post(reverse("academics:subject_create")).status_code, 403)

        # Admin CSV validation rejects invalid rows and commits valid rows atomically
        self.client.force_login(self.admin)
        bad_csv = "department_code,course_code,course_name,subject_code,subject_name,semester_number\nIT,BTECH-IT,B.Tech Information Technology,IT599,Bad Sem,99"
        bad_resp = self.client.post(reverse("academics:curriculum_csv_import"), {"csv_text": bad_csv, "confirm_import": "1"})
        self.assertEqual(bad_resp.status_code, 400)
        self.assertFalse(Subject.objects.filter(code="IT599").exists())

        good_csv = (
            "department_code,department_name,course_code,course_name,degree_level,duration_years,total_semesters,"
            "subject_code,subject_name,semester_number,credits,subject_type,syllabus_summary\n"
            "IT,Information Technology,BTECH-IT,B.Tech Information Technology,UG,4,8,"
            "IT502,Machine Learning,5,4.0,CORE,Supervised and unsupervised ML"
        )
        ok_resp = self.client.post(reverse("academics:curriculum_csv_import"), {"csv_text": good_csv, "confirm_import": "1"})
        self.assertRedirects(ok_resp, reverse("academics:courses"))
        self.assertTrue(Subject.objects.filter(code="IT502", course=self.course_it, semester_number=5).exists())

        # Optional seed_academics_catalogue never overwrites existing B.Tech IT IT501 title
        call_command("seed_academics_catalogue")
        self.subj_it5.refresh_from_db()
        self.assertEqual(self.subj_it5.name, "Artificial Intelligence")
        self.assertGreaterEqual(Course.objects.count(), 25)

class EmptyDatabaseAcademicsTests(TestCase):
    """Verify Academics routes render empty states cleanly with zero academic rows."""

    def test_empty_database_rendering_is_safe(self):
        admin = User.objects.create_user(
            email="empty.acad.admin@test.edu",
            password="Campus360!Empty#2026",
            full_name="Empty DB Admin",
            role=User.Role.COLLEGE_ADMIN,
        )
        self.client.force_login(admin)
        for route in ("academics:departments", "academics:courses", "academics:subjects", "academics:semesters", "academics:timetable"):
            resp = self.client.get(reverse(route))
            self.assertEqual(resp.status_code, 200)
