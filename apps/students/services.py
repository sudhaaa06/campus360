"""Transactional services for Student CRUD, Bulk CSV Import, CSV/PDF Exports, and ID Cards."""
import csv
import io
import secrets
from datetime import date

from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import transaction
from django.http import HttpResponse
from django.utils import timezone
from fpdf import FPDF

from apps.academics.models import AcademicYear, Course, Department, Section, Semester
from apps.accounts.models import AdminAuditLog, User
from apps.accounts.services import record_admin_audit
from apps.students.models import ParentProfile, StudentEnrollment, StudentProfile

CSV_REQUIRED_HEADERS = [
    "email",
    "full_name",
    "register_number",
    "roll_number",
    "department_code",
    "course_code",
    "admission_year",
    "semester_number",
]

CSV_TEMPLATE_HEADERS = CSV_REQUIRED_HEADERS + [
    "section_name",
    "phone_number",
    "guardian_phone",
    "date_of_birth",
    "gender",
    "blood_group",
    "admission_type",
    "parent_email",
    "parent_name",
]


def _sanitize_csv_cell(value) -> str:
    text = "" if value is None else str(value)
    if text and text[0] in ("=", "+", "-", "@"):
        return f"'{text}"
    return text


def _safe_pdf_text(value) -> str:
    return ("" if value is None else str(value)).encode("latin-1", "replace").decode("latin-1")


@transaction.atomic
def create_student_record(data: dict, *, actor: User, request=None) -> tuple[StudentProfile, str]:
    """Atomically create User, StudentProfile, optional ParentProfile, and optional Enrollment."""
    raw_password = data.get("initial_password") or f"C360!{secrets.token_urlsafe(10)}"
    user = User.objects.create_user(
        email=data["email"],
        password=raw_password,
        full_name=data["full_name"],
        phone_number=data.get("phone_number", ""),
        role=User.Role.STUDENT,
        must_change_password=not bool(data.get("initial_password")),
    )

    student = StudentProfile.objects.create(
        user=user,
        register_number=data["register_number"],
        roll_number=data["roll_number"].strip(),
        department=data["department"],
        course=data["course"],
        admission_year=data["admission_year"],
        admission_date=data.get("admission_date"),
        admission_type=data.get("admission_type") or StudentProfile.AdmissionType.REGULAR,
        current_semester_number=data["current_semester_number"],
        date_of_birth=data.get("date_of_birth"),
        gender=data.get("gender", "").strip(),
        blood_group=data.get("blood_group", "").strip().upper(),
        guardian_phone=data.get("guardian_phone", "").strip(),
        address=data.get("address", "").strip(),
        profile_photo=data.get("profile_photo"),
        academic_status=data.get("academic_status") or StudentProfile.AcademicStatus.ACTIVE,
        is_placement_eligible=bool(data.get("is_placement_eligible")),
    )

    section = data.get("section")
    if section is not None:
        StudentEnrollment.objects.create(
            student=student,
            section=section,
            academic_year=data.get("academic_year") or section.academic_year,
            semester=data.get("semester") or section.semester,
            status=StudentEnrollment.Status.ENROLLED,
        )

    parent_email = (data.get("parent_email") or "").strip().lower()
    if parent_email:
        parent_user, p_created = User.objects.get_or_create(
            email=parent_email,
            defaults={
                "full_name": (data.get("parent_name") or f"Parent of {user.full_name}").strip(),
                "role": User.Role.PARENT,
                "must_change_password": True,
            },
        )
        if p_created:
            parent_user.set_password(f"C360!{secrets.token_urlsafe(10)}")
            parent_user.save()
        if parent_user.role == User.Role.PARENT:
            parent_prof, _ = ParentProfile.objects.get_or_create(
                user=parent_user,
                defaults={
                    "relationship": data.get("parent_relationship") or ParentProfile.Relationship.GUARDIAN,
                    "emergency_contact": data.get("guardian_phone", "").strip(),
                },
            )
            student.parents.add(parent_prof)

    record_admin_audit(
        request,
        actor=actor,
        action=AdminAuditLog.Action.CREATE,
        target_model="StudentProfile",
        target_id=str(student.pk),
        summary=f"Created student {student.register_number} ({user.full_name})",
        details={"department": student.department.code, "course": student.course.code},
    )
    return student, raw_password


@transaction.atomic
def update_student_record(student: StudentProfile, data: dict, *, actor: User, request=None) -> StudentProfile:
    """Atomically update StudentProfile, User contact details, photo, and section enrollment."""
    user = student.user
    user.full_name = data["full_name"].strip()
    user.phone_number = data.get("phone_number", "").strip()
    user.save(update_fields=["full_name", "phone_number", "updated_at"])

    student.register_number = data["register_number"]
    student.roll_number = data["roll_number"].strip()
    student.department = data["department"]
    student.course = data["course"]
    student.admission_year = data["admission_year"]
    student.admission_date = data.get("admission_date")
    student.admission_type = data["admission_type"]
    student.current_semester_number = data["current_semester_number"]
    student.date_of_birth = data.get("date_of_birth")
    student.gender = data.get("gender", "").strip()
    student.blood_group = data.get("blood_group", "").strip().upper()
    student.guardian_phone = data.get("guardian_phone", "").strip()
    student.address = data.get("address", "").strip()
    student.academic_status = data["academic_status"]
    student.is_placement_eligible = bool(data.get("is_placement_eligible"))
    if data.get("profile_photo"):
        student.profile_photo = data["profile_photo"]
    student.save()

    section = data.get("section")
    if section is not None:
        StudentEnrollment.objects.update_or_create(
            student=student,
            semester=section.semester,
            defaults={
                "section": section,
                "academic_year": section.academic_year,
                "status": StudentEnrollment.Status.ENROLLED,
            },
        )

    record_admin_audit(
        request,
        actor=actor,
        action=AdminAuditLog.Action.UPDATE,
        target_model="StudentProfile",
        target_id=str(student.pk),
        summary=f"Updated student {student.register_number} ({user.full_name})",
    )
    return student


@transaction.atomic
def set_student_archive_state(student: StudentProfile, *, archive: bool, actor: User, request=None) -> StudentProfile:
    """Soft-archive or restore a StudentProfile and synchronize user login status."""
    student.is_archived = archive
    student.archived_at = timezone.now() if archive else None
    student.archived_by = actor if archive else None
    student.save(update_fields=["is_archived", "archived_at", "archived_by", "updated_at"])

    student.user.is_active = not archive
    student.user.save(update_fields=["is_active", "updated_at"])

    record_admin_audit(
        request,
        actor=actor,
        action=AdminAuditLog.Action.ARCHIVE if archive else AdminAuditLog.Action.RESTORE,
        target_model="StudentProfile",
        target_id=str(student.pk),
        summary=f"{'Archived' if archive else 'Restored'} student {student.register_number}",
    )
    return student


def validate_student_csv(csv_bytes: bytes) -> dict:
    """Parse and validate a student CSV upload without mutating the database."""
    try:
        decoded = csv_bytes.decode("utf-8-sig")
    except UnicodeDecodeError:
        return {
            "header_errors": ["File must be UTF-8 encoded CSV."],
            "total_rows": 0,
            "valid_count": 0,
            "error_count": 1,
            "rows": [],
            "valid_payloads": [],
        }

    reader = csv.DictReader(io.StringIO(decoded))
    headers = [h.strip() for h in (reader.fieldnames or []) if h]
    missing_headers = [req for req in CSV_REQUIRED_HEADERS if req not in headers]
    if missing_headers:
        return {
            "header_errors": [f"Missing required CSV column(s): {', '.join(missing_headers)}"],
            "total_rows": 0,
            "valid_count": 0,
            "error_count": 1,
            "rows": [],
            "valid_payloads": [],
        }

    departments = {d.code.upper(): d for d in Department.objects.filter(is_archived=False, is_active=True)}
    courses = {c.code.upper(): c for c in Course.objects.select_related("department").filter(is_archived=False, is_active=True)}
    sections_by_key = {}
    for sec in Section.objects.select_related("course", "semester", "academic_year").filter(is_archived=False, is_active=True):
        sections_by_key[(sec.course.code.upper(), sec.name.upper(), sec.semester.number)] = sec
        sections_by_key.setdefault((sec.course.code.upper(), sec.name.upper(), None), sec)

    existing_emails = {e.lower() for e in User.objects.values_list("email", flat=True)}
    existing_regs = {r.upper() for r in StudentProfile.objects.values_list("register_number", flat=True)}

    seen_emails: set[str] = set()
    seen_regs: set[str] = set()
    preview_rows: list[dict] = []
    valid_payloads: list[dict] = []

    for row_num, raw_row in enumerate(reader, start=2):
        row = {k.strip(): (v or "").strip() for k, v in raw_row.items() if k}
        errors: list[str] = []

        email = row.get("email", "").lower()
        full_name = row.get("full_name", "")
        reg_no = row.get("register_number", "").upper()
        roll_no = row.get("roll_number", "")
        dept_code = row.get("department_code", "").upper()
        course_code = row.get("course_code", "").upper()
        adm_year_raw = row.get("admission_year", "")
        sem_raw = row.get("semester_number", "")
        sec_name = row.get("section_name", "").upper()
        dob_raw = row.get("date_of_birth", "")
        adm_type = (row.get("admission_type", "") or StudentProfile.AdmissionType.REGULAR).upper()

        if not email:
            errors.append("Email is required.")
        else:
            try:
                validate_email(email)
            except ValidationError:
                errors.append(f"Invalid email '{email}'.")
            if email in existing_emails:
                errors.append(f"Email '{email}' already exists in database.")
            if email in seen_emails:
                errors.append(f"Duplicate email '{email}' in CSV.")

        if not full_name:
            errors.append("Full name is required.")

        if not reg_no:
            errors.append("Registration number is required.")
        else:
            if reg_no in existing_regs:
                errors.append(f"Registration number '{reg_no}' already exists.")
            if reg_no in seen_regs:
                errors.append(f"Duplicate registration number '{reg_no}' in CSV.")

        if not roll_no:
            errors.append("Roll number is required.")

        dept = departments.get(dept_code)
        if not dept:
            errors.append(f"Unknown or archived department '{dept_code}'.")

        course = courses.get(course_code)
        if not course:
            errors.append(f"Unknown or archived course '{course_code}'.")
        elif dept and course.department_id != dept.id:
            errors.append(f"Course '{course_code}' does not belong to department '{dept_code}'.")

        adm_year = None
        try:
            adm_year = int(adm_year_raw)
            if not (2000 <= adm_year <= 2100):
                errors.append("Admission year must be between 2000 and 2100.")
        except ValueError:
            errors.append(f"Invalid admission year '{adm_year_raw}'.")

        sem_num = None
        try:
            sem_num = int(sem_raw)
            if not (1 <= sem_num <= 12):
                errors.append("Semester number must be between 1 and 12.")
        except ValueError:
            errors.append(f"Invalid semester number '{sem_raw}'.")

        dob_val = None
        if dob_raw:
            try:
                dob_val = date.fromisoformat(dob_raw)
            except ValueError:
                errors.append(f"Invalid date_of_birth '{dob_raw}' (expected YYYY-MM-DD).")

        if adm_type not in dict(StudentProfile.AdmissionType.choices):
            errors.append(f"Invalid admission_type '{adm_type}'.")

        section_obj = None
        if sec_name:
            section_obj = sections_by_key.get((course_code, sec_name, sem_num)) or sections_by_key.get((course_code, sec_name, None))
            if not section_obj:
                errors.append(f"Section '{sec_name}' not found for course '{course_code}'.")

        if email:
            seen_emails.add(email)
        if reg_no:
            seen_regs.add(reg_no)

        preview_rows.append({
            "row_num": row_num,
            "email": email,
            "full_name": full_name,
            "register_number": reg_no,
            "department_code": dept_code,
            "course_code": course_code,
            "section_name": sec_name or "—",
            "valid": len(errors) == 0,
            "errors": errors,
        })

        if not errors:
            valid_payloads.append({
                "email": email,
                "full_name": full_name,
                "register_number": reg_no,
                "roll_number": roll_no,
                "department_id": str(dept.id),
                "course_id": str(course.id),
                "admission_year": adm_year,
                "semester_number": sem_num,
                "section_id": str(section_obj.id) if section_obj else "",
                "phone_number": row.get("phone_number", ""),
                "guardian_phone": row.get("guardian_phone", ""),
                "date_of_birth": dob_val.isoformat() if dob_val else "",
                "gender": row.get("gender", ""),
                "blood_group": row.get("blood_group", ""),
                "admission_type": adm_type,
                "parent_email": row.get("parent_email", "").lower(),
                "parent_name": row.get("parent_name", ""),
            })

    return {
        "header_errors": [],
        "total_rows": len(preview_rows),
        "valid_count": len(valid_payloads),
        "error_count": len(preview_rows) - len(valid_payloads),
        "rows": preview_rows,
        "valid_payloads": valid_payloads,
    }


@transaction.atomic
def commit_student_csv_import(valid_payloads: list[dict], *, actor: User, request=None) -> int:
    """Persist validated CSV student records inside a single atomic database transaction."""
    if not valid_payloads:
        return 0

    created_count = 0
    for item in valid_payloads:
        if User.objects.filter(email__iexact=item["email"]).exists():
            raise ValidationError(f"Duplicate email encountered during commit: {item['email']}")
        if StudentProfile.objects.filter(register_number__iexact=item["register_number"]).exists():
            raise ValidationError(f"Duplicate registration number encountered during commit: {item['register_number']}")

        dept = Department.objects.get(pk=item["department_id"])
        course = Course.objects.get(pk=item["course_id"])
        section = Section.objects.get(pk=item["section_id"]) if item.get("section_id") else None
        dob = date.fromisoformat(item["date_of_birth"]) if item.get("date_of_birth") else None

        create_student_record(
            {
                "email": item["email"],
                "full_name": item["full_name"],
                "phone_number": item.get("phone_number", ""),
                "register_number": item["register_number"],
                "roll_number": item["roll_number"],
                "department": dept,
                "course": course,
                "admission_year": item["admission_year"],
                "admission_type": item.get("admission_type") or StudentProfile.AdmissionType.REGULAR,
                "current_semester_number": item["semester_number"],
                "date_of_birth": dob,
                "gender": item.get("gender", ""),
                "blood_group": item.get("blood_group", ""),
                "guardian_phone": item.get("guardian_phone", ""),
                "section": section,
                "parent_email": item.get("parent_email", ""),
                "parent_name": item.get("parent_name", ""),
            },
            actor=actor,
            request=None,
        )
        created_count += 1

    record_admin_audit(
        request,
        actor=actor,
        action=AdminAuditLog.Action.IMPORT,
        target_model="StudentProfile",
        summary=f"Bulk CSV imported {created_count} student records",
        details={"count": created_count},
    )
    return created_count


def build_students_csv_response(students_qs, *, filename: str = "campus360_students.csv") -> HttpResponse:
    """Build a formula-safe CSV HTTP response for an authorized student queryset."""
    response = HttpResponse(content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    writer = csv.writer(response)
    writer.writerow([
        "Register Number",
        "Roll Number",
        "Full Name",
        "Email",
        "Department",
        "Course",
        "Admission Year",
        "Current Semester",
        "Academic Status",
        "Placement Eligible",
        "Guardian Phone",
    ])
    for stu in students_qs:
        writer.writerow([
            _sanitize_csv_cell(stu.register_number),
            _sanitize_csv_cell(stu.roll_number),
            _sanitize_csv_cell(stu.user.full_name),
            _sanitize_csv_cell(stu.user.email),
            _sanitize_csv_cell(stu.department.code),
            _sanitize_csv_cell(stu.course.code),
            _sanitize_csv_cell(stu.admission_year),
            _sanitize_csv_cell(stu.current_semester_number),
            _sanitize_csv_cell(stu.get_academic_status_display()),
            _sanitize_csv_cell("Yes" if stu.is_placement_eligible else "No"),
            _sanitize_csv_cell(stu.guardian_phone),
        ])
    return response


def build_students_pdf_bytes(students_qs, *, exported_by: User) -> bytes:
    """Render an institutional student roster PDF using fpdf2."""
    pdf = FPDF(orientation="L", unit="mm", format="A4")
    pdf.set_auto_page_break(auto=True, margin=14)
    pdf.add_page()

    pdf.set_fill_color(15, 23, 42)
    pdf.rect(0, 0, 297, 22, style="F")
    pdf.set_text_color(255, 255, 255)
    pdf.set_font("Helvetica", "B", 14)
    pdf.set_xy(12, 6)
    pdf.cell(0, 7, "Campus360 - Institutional Student Roster")
    pdf.set_font("Helvetica", "", 9)
    pdf.set_xy(12, 13)
    pdf.cell(0, 5, _safe_pdf_text(f"Exported by: {exported_by.full_name} ({exported_by.get_role_display()}) | {timezone.now():%Y-%m-%d %H:%M}"))

    pdf.set_y(28)
    pdf.set_text_color(15, 23, 42)
    col_widths = [32, 20, 52, 62, 20, 28, 16, 26, 20]
    headers = ["Reg No.", "Roll", "Student Name", "Email", "Dept", "Course", "Sem", "Status", "Intake"]

    pdf.set_fill_color(79, 70, 229)
    pdf.set_text_color(255, 255, 255)
    pdf.set_font("Helvetica", "B", 9)
    for w, h in zip(col_widths, headers):
        pdf.cell(w, 8, h, border=1, fill=True)
    pdf.ln()

    pdf.set_text_color(30, 41, 59)
    pdf.set_font("Helvetica", "", 8.5)
    for stu in students_qs:
        row_vals = [
            stu.register_number,
            stu.roll_number,
            stu.user.full_name[:28],
            stu.user.email[:34],
            stu.department.code,
            stu.course.code[:14],
            f"Sem {stu.current_semester_number}",
            stu.get_academic_status_display(),
            str(stu.admission_year),
        ]
        for w, val in zip(col_widths, row_vals):
            pdf.cell(w, 7, _safe_pdf_text(val), border=1)
        pdf.ln()

    return bytes(pdf.output())


def build_student_id_card_pdf_bytes(student: StudentProfile, *, active_section: str = "Unassigned") -> bytes:
    """Render a printable Digital Student ID Card PDF."""
    pdf = FPDF(orientation="L", unit="mm", format=(95, 145))
    pdf.set_auto_page_break(auto=False)
    pdf.add_page()

    # Header band
    pdf.set_fill_color(15, 23, 42)
    pdf.rect(0, 0, 145, 20, style="F")
    pdf.set_fill_color(79, 70, 229)
    pdf.rect(0, 20, 145, 2.5, style="F")

    pdf.set_text_color(255, 255, 255)
    pdf.set_font("Helvetica", "B", 12)
    pdf.set_xy(8, 5)
    pdf.cell(90, 6, "CAMPUS360 INSTITUTIONAL ID")
    pdf.set_font("Helvetica", "", 8)
    pdf.set_xy(8, 11.5)
    pdf.cell(90, 4, _safe_pdf_text(f"{student.department.name} | Academic Identity Card"))

    # Photo or initials placeholder
    photo_rendered = False
    if student.profile_photo:
        try:
            pdf.image(student.profile_photo.path, x=8, y=28, w=28, h=34)
            photo_rendered = True
        except Exception:
            photo_rendered = False

    if not photo_rendered:
        pdf.set_fill_color(238, 242, 255)
        pdf.set_draw_color(79, 70, 229)
        pdf.rect(8, 28, 28, 34, style="DF")
        pdf.set_text_color(79, 70, 229)
        pdf.set_font("Helvetica", "B", 16)
        pdf.set_xy(8, 40)
        pdf.cell(28, 10, _safe_pdf_text(student.user.avatar_initials), align="C")

    # Details block
    pdf.set_text_color(15, 23, 42)
    pdf.set_xy(42, 28)
    pdf.set_font("Helvetica", "B", 12)
    pdf.cell(95, 6, _safe_pdf_text(student.user.full_name))

    details = [
        ("Reg. No.", student.register_number),
        ("Roll / Sec", f"{student.roll_number}  |  {active_section}"),
        ("Program", f"{student.course.code} (Sem {student.current_semester_number})"),
        ("Batch", f"{student.admission_year} ({student.get_admission_type_display()})"),
        ("Blood / DOB", f"{student.blood_group or 'N/A'}  |  {student.date_of_birth or 'N/A'}"),
        ("Guardian", student.guardian_phone or student.user.phone_number or "N/A"),
    ]
    y_pos = 36
    for lbl, val in details:
        pdf.set_xy(42, y_pos)
        pdf.set_font("Helvetica", "B", 8)
        pdf.set_text_color(100, 116, 139)
        pdf.cell(22, 5, lbl)
        pdf.set_font("Helvetica", "", 8.5)
        pdf.set_text_color(15, 23, 42)
        pdf.cell(72, 5, _safe_pdf_text(val))
        y_pos += 5.5

    # Footer bar
    pdf.set_fill_color(248, 250, 252)
    pdf.rect(0, 81, 145, 14, style="F")
    pdf.set_xy(8, 84.5)
    pdf.set_font("Helvetica", "B", 8)
    pdf.set_text_color(16, 185, 129)
    pdf.cell(60, 5, _safe_pdf_text(f"STATUS: {student.get_academic_status_display().upper()}"))
    pdf.set_text_color(100, 116, 139)
    pdf.set_font("Helvetica", "", 7.5)
    pdf.cell(70, 5, _safe_pdf_text(f"ID: {str(student.pk)[:13].upper()}"), align="R")

    return bytes(pdf.output())
