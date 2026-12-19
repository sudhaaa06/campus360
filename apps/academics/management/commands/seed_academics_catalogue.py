"""Optional, non-destructive management command to seed starter Courses and illustrative Curriculum Subjects."""
from decimal import Decimal

from django.core.management.base import BaseCommand
from django.db import transaction

from apps.academics.models import Course, Department, Subject


class Command(BaseCommand):
    help = "Optionally seed starter institutional programmes (UG/PG) and illustrative curriculum without overwriting existing records."

    @transaction.atomic
    def handle(self, *args, **options):
        departments_spec = [
            ("IT", "Information Technology", "IT"),
            ("CSE", "Computer Science and Engineering", "CSE"),
            ("AIDS", "Artificial Intelligence and Data Science", "AI&DS"),
            ("AIML", "Artificial Intelligence and Machine Learning", "AI&ML"),
            ("ECE", "Electronics and Communication Engineering", "ECE"),
            ("EEE", "Electrical and Electronics Engineering", "EEE"),
            ("MECH", "Mechanical Engineering", "MECH"),
            ("CIVIL", "Civil Engineering", "CIVIL"),
            ("CYBER", "Cyber Security", "CYBER"),
            ("BIOTECH", "Biotechnology", "BIOTECH"),
            ("CSBS", "Computer Science and Business Systems", "CSBS"),
            ("ROBO", "Robotics and Automation", "ROBO"),
            ("AGRI", "Agricultural Engineering", "AGRI"),
            ("SCI", "School of Computing Sciences", "SCI"),
            ("MGMT", "School of Commerce and Management", "MGMT"),
            ("HUM", "School of Humanities and Basic Sciences", "HUM"),
        ]
        dept_map = {}
        for code, name, short_name in departments_spec:
            dept, _ = Department.objects.get_or_create(
                code=code,
                defaults={"name": name, "short_name": short_name},
            )
            dept_map[code] = dept

        courses_spec = [
            # Engineering & Technology (4-Year / 8 Semesters)
            ("IT", "BTECH-IT", "B.Tech Information Technology", Course.DegreeLevel.UG, 4, 8),
            ("CSE", "BE-CSE", "B.E Computer Science and Engineering", Course.DegreeLevel.UG, 4, 8),
            ("AIDS", "BTECH-AIDS", "B.Tech Artificial Intelligence and Data Science", Course.DegreeLevel.UG, 4, 8),
            ("AIML", "BTECH-AIML", "B.Tech Artificial Intelligence and Machine Learning", Course.DegreeLevel.UG, 4, 8),
            ("ECE", "BE-ECE", "B.E Electronics and Communication Engineering", Course.DegreeLevel.UG, 4, 8),
            ("EEE", "BE-EEE", "B.E Electrical and Electronics Engineering", Course.DegreeLevel.UG, 4, 8),
            ("MECH", "BE-MECH", "B.E Mechanical Engineering", Course.DegreeLevel.UG, 4, 8),
            ("CIVIL", "BE-CIVIL", "B.E Civil Engineering", Course.DegreeLevel.UG, 4, 8),
            ("CYBER", "BTECH-CS", "B.Tech Cyber Security", Course.DegreeLevel.UG, 4, 8),
            ("BIOTECH", "BTECH-BT", "B.Tech Biotechnology", Course.DegreeLevel.UG, 4, 8),
            ("CSBS", "BTECH-CSBS", "B.Tech Computer Science and Business Systems", Course.DegreeLevel.UG, 4, 8),
            ("ROBO", "BE-ROBO", "B.E Robotics and Automation", Course.DegreeLevel.UG, 4, 8),
            ("AGRI", "BTECH-AGRI", "B.Tech Agricultural Engineering", Course.DegreeLevel.UG, 4, 8),
            # Arts & Science (3-Year / 6 Semesters)
            ("SCI", "BSC-CS", "B.Sc Computer Science", Course.DegreeLevel.UG, 3, 6),
            ("SCI", "BSC-IT", "B.Sc Information Technology", Course.DegreeLevel.UG, 3, 6),
            ("SCI", "BSC-DS", "B.Sc Data Science", Course.DegreeLevel.UG, 3, 6),
            ("SCI", "BCA", "BCA", Course.DegreeLevel.UG, 3, 6),
            ("MGMT", "BCOM", "B.Com", Course.DegreeLevel.UG, 3, 6),
            ("MGMT", "BCOM-CA", "B.Com Computer Applications", Course.DegreeLevel.UG, 3, 6),
            ("MGMT", "BBA", "BBA", Course.DegreeLevel.UG, 3, 6),
            ("HUM", "BA-ENG", "BA English", Course.DegreeLevel.UG, 3, 6),
            ("HUM", "BSC-MATH", "B.Sc Mathematics", Course.DegreeLevel.UG, 3, 6),
            ("HUM", "BSC-PHY", "B.Sc Physics", Course.DegreeLevel.UG, 3, 6),
            ("HUM", "BSC-CHEM", "B.Sc Chemistry", Course.DegreeLevel.UG, 3, 6),
            # Postgraduate Programmes (2-Year / 4 Semesters)
            ("MGMT", "MBA", "MBA", Course.DegreeLevel.PG, 2, 4),
            ("SCI", "MCA", "MCA", Course.DegreeLevel.PG, 2, 4),
            ("IT", "MTECH", "M.Tech", Course.DegreeLevel.PG, 2, 4),
            ("CSE", "ME", "M.E", Course.DegreeLevel.PG, 2, 4),
            ("HUM", "MSC", "M.Sc", Course.DegreeLevel.PG, 2, 4),
            ("MGMT", "MCOM", "M.Com", Course.DegreeLevel.PG, 2, 4),
        ]

        created_courses = 0
        course_map = {}
        for dept_code, code, name, level, yrs, sems in courses_spec:
            existing = Course.objects.filter(code=code).first() or Course.objects.filter(name__iexact=name).first()
            if existing:
                course_map[code] = existing
                continue
            c = Course.objects.create(
                department=dept_map[dept_code],
                code=code,
                name=name,
                degree_level=level,
                duration_years=yrs,
                total_semesters=sems,
            )
            course_map[code] = c
            created_courses += 1

        # Illustrative 8-semester B.Tech Information Technology curriculum (demonstration only)
        it_course = course_map.get("BTECH-IT")
        btech_it_curriculum = [
            # Semester 1
            (1, "IT101", "Engineering Mathematics I", "4.0", Subject.SubjectType.CORE),
            (1, "IT102", "Engineering Physics", "3.0", Subject.SubjectType.THEORY),
            (1, "IT103", "Engineering Chemistry", "3.0", Subject.SubjectType.THEORY),
            (1, "IT104", "Professional English", "3.0", Subject.SubjectType.THEORY),
            (1, "IT105", "Programming Fundamentals", "3.0", Subject.SubjectType.CORE),
            (1, "IT106L", "Programming Laboratory", "2.0", Subject.SubjectType.LAB),
            # Semester 2
            (2, "IT201", "Engineering Mathematics II", "4.0", Subject.SubjectType.CORE),
            (2, "IT202", "Python Programming", "3.0", Subject.SubjectType.CORE),
            (2, "IT203", "Digital Principles", "3.0", Subject.SubjectType.THEORY),
            (2, "IT204", "Basic Electrical Engineering", "3.0", Subject.SubjectType.THEORY),
            (2, "IT205", "Environmental Science", "2.0", Subject.SubjectType.THEORY),
            (2, "IT206L", "Python Laboratory", "2.0", Subject.SubjectType.LAB),
            # Semester 3
            (3, "IT301", "Data Structures", "4.0", Subject.SubjectType.CORE),
            (3, "IT302", "Object-Oriented Programming", "3.0", Subject.SubjectType.CORE),
            (3, "IT303", "Computer Organization", "3.0", Subject.SubjectType.THEORY),
            (3, "IT304", "Discrete Mathematics", "4.0", Subject.SubjectType.THEORY),
            (3, "IT305", "Database Management Systems", "3.0", Subject.SubjectType.CORE),
            (3, "IT306L", "Data Structures Laboratory", "2.0", Subject.SubjectType.LAB),
            # Semester 4
            (4, "IT401", "Operating Systems", "4.0", Subject.SubjectType.CORE),
            (4, "IT402", "Design and Analysis of Algorithms", "4.0", Subject.SubjectType.CORE),
            (4, "IT403", "Software Engineering", "3.0", Subject.SubjectType.THEORY),
            (4, "IT404", "Computer Networks", "3.0", Subject.SubjectType.CORE),
            (4, "IT405", "Web Technologies", "3.0", Subject.SubjectType.CORE),
            (4, "IT406L", "Database Laboratory", "2.0", Subject.SubjectType.LAB),
            # Semester 5
            (5, "IT501", "Artificial Intelligence", "4.0", Subject.SubjectType.CORE),
            (5, "IT502", "Machine Learning", "4.0", Subject.SubjectType.CORE),
            (5, "IT503", "Software Testing", "3.0", Subject.SubjectType.THEORY),
            (5, "IT504", "Cloud Computing", "3.0", Subject.SubjectType.CORE),
            (5, "IT505", "Computer Forensics", "3.0", Subject.SubjectType.ELECTIVE),
            (5, "IT506L", "Full Stack Development Laboratory", "2.0", Subject.SubjectType.LAB),
            # Semester 6
            (6, "IT601", "Deep Learning", "4.0", Subject.SubjectType.CORE),
            (6, "IT602", "Internet of Things", "3.0", Subject.SubjectType.CORE),
            (6, "IT603", "Big Data Analytics", "3.0", Subject.SubjectType.THEORY),
            (6, "IT604", "Natural Language Processing", "3.0", Subject.SubjectType.ELECTIVE),
            (6, "IT605", "Mobile Application Development", "3.0", Subject.SubjectType.THEORY),
            (6, "IT606L", "Machine Learning Laboratory", "2.0", Subject.SubjectType.LAB),
            # Semester 7
            (7, "IT701", "Data Science", "4.0", Subject.SubjectType.CORE),
            (7, "IT702", "Distributed Computing", "3.0", Subject.SubjectType.CORE),
            (7, "IT703", "Professional Elective", "3.0", Subject.SubjectType.ELECTIVE),
            (7, "IT704", "Entrepreneurship Development", "3.0", Subject.SubjectType.THEORY),
            (7, "IT705", "Project Phase I", "3.0", Subject.SubjectType.PROJECT),
            (7, "IT706", "Internship", "2.0", Subject.SubjectType.INTERNSHIP),
            # Semester 8
            (8, "IT801", "Professional Elective II", "3.0", Subject.SubjectType.ELECTIVE),
            (8, "IT802", "Open Elective", "3.0", Subject.SubjectType.ELECTIVE),
            (8, "IT803", "Industrial Internship", "4.0", Subject.SubjectType.INTERNSHIP),
            (8, "IT804", "Final Year Project", "6.0", Subject.SubjectType.PROJECT),
            (8, "IT805", "Project Viva", "2.0", Subject.SubjectType.PROJECT),
        ]

        created_subjects = 0
        if it_course is not None:
            for sem_num, code, name, creds, s_type in btech_it_curriculum:
                if Subject.objects.filter(code=code).exists():
                    continue
                Subject.objects.create(
                    department=it_course.department,
                    course=it_course,
                    code=code,
                    name=name,
                    semester_number=sem_num,
                    credits=Decimal(creds),
                    subject_type=s_type,
                    syllabus_summary=f"Illustrative demonstration curriculum entry for {name} (Semester {sem_num}). Administrators may replace with official institution syllabus.",
                    syllabus_units=[
                        {"unit": u, "title": f"Unit {u}", "topics": f"{name} — Module {u} foundational concepts and applied problem solving."}
                        for u in range(1, 6)
                    ],
                )
                created_subjects += 1

        self.stdout.write(
            self.style.SUCCESS(
                f"Academics catalogue seed complete: {created_courses} new courses added, {created_subjects} new B.Tech IT subjects added (existing records preserved)."
            )
        )
