"""Authorized Campus360 Assistant context retrieval & deterministic intent router (no AI SQL)."""
import re
from datetime import timedelta
from decimal import Decimal

from django.db import transaction
from django.utils import timezone

from apps.academics.timetable_models import WEEKDAY_LABELS
from apps.academics.timetable_services import scope_timetable_entries_queryset
from apps.accounts.models import User
from apps.accounts.scoping import scope_students_queryset
from apps.ai_assistant.gemini_client import (
    check_and_consume_rate_limit,
    generate_gemini_reply,
    is_gemini_configured,
)
from apps.ai_assistant.models import AIChatMessage, AIConversationSession
from apps.ai_assistant.rag import answer_document_question
from apps.ai_assistant.recommendations import build_personalized_recommendations
from apps.assignments.models import AssignmentSubmission
from apps.assignments.services import scope_assignments_queryset_p5
from apps.attendance.calculator import compute_student_attendance_summary
from apps.examinations.services import scope_examinations_queryset
from apps.fees.services import compute_account_financials, scope_fee_accounts_queryset
from apps.placements.eligibility import evaluate_student_eligibility
from apps.placements.models import PlacementDrive
from apps.students.models import StudentEnrollment, StudentProfile

PERSONAL_INTENTS = {
    "attendance_recovery",
    "attendance_percentage",
    "next_exam",
    "pending_assignments",
    "fee_balance",
    "eligible_placements",
    "tomorrow_timetable",
    "recommendations",
}


def resolve_authorized_student(user: User, student_id: str | None = None) -> StudentProfile | None:
    """Resolve at most the authenticated student's own profile (or Parent's linked ward)."""
    if not user.is_authenticated:
        return None
    if user.role == User.Role.STUDENT:
        # Strictly lock students to their own record regardless of any query parameters.
        return StudentProfile.objects.filter(user=user, is_archived=False).select_related("department", "course", "user").first()
    if user.role == User.Role.PARENT:
        qs = scope_students_queryset(user).select_related("department", "course", "user")
        if student_id:
            chosen = qs.filter(pk=student_id).first()
            if chosen:
                return chosen
        return qs.first()
    return None


def _contains_cross_student_probe(question: str, authorized_student: StudentProfile | None) -> bool:
    """Detect obvious attempts to query another student's register number or records."""
    q_lower = (question or "").lower()
    if any(phrase in q_lower for phrase in ("another student", "other student", "friend's ", "classmate")):
        return True
    # Detect explicit institutional register numbers (e.g., 23IT102 or CS2024IT01) that do not belong to the caller
    reg_tokens = re.findall(r"\b(?:\d{2}[A-Z]{2,4}\d{2,5}|[A-Z]{2,4}\d{2,4}[A-Z]{1,6}\d{2,4})\b", question or "", flags=re.IGNORECASE)
    if reg_tokens and authorized_student is not None:
        own_reg = (authorized_student.register_number or "").lower()
        for tok in reg_tokens:
            if tok.lower() != own_reg:
                return True
    return False


def detect_intent(question: str) -> str:
    """Classify the user's question cleanly without external API calls or SQL generation."""
    q = (question or "").lower().strip()

    if any(k in q for k in ("reach 75", "75%", "how many classes", "consecutive class", "recover attendance", "miss class", "can i miss")):
        return "attendance_recovery"
    if any(k in q for k in ("attendance", "present", "absent", "shortage")):
        return "attendance_percentage"
    if any(k in q for k in ("next exam", "next examination", "upcoming exam", "exam date", "when is my exam")):
        return "next_exam"
    if any(k in q for k in ("pending assignment", "assignments are pending", "assignment", "submission", "homework", "due task")):
        return "pending_assignments"
    if any(k in q for k in ("fee", "balance", "remaining fee", "tuition", "overdue", "due amount", "payment due")):
        return "fee_balance"
    if any(k in q for k in ("placement", "eligible", "company", "companies", "drive", "recruit", "job")):
        return "eligible_placements"
    if any(k in q for k in ("tomorrow", "timetable", "class schedule", "today's class", "periods")):
        return "tomorrow_timetable"
    if any(k in q for k in ("recommend", "suggestion", "study schedule", "weak subject", "improve", "prepare", "advice")):
        return "recommendations"
    if any(k in q for k in ("regulation", "rule", "policy", "circular", "notice", "guideline", "handbook", "syllabus", "calendar", "holiday", "passing", "minimum")):
        return "document_qa"
    return "document_qa"


def _compute_student_answer(user: User, student: StudentProfile, intent: str, question: str) -> dict:
    """Execute deterministic authorized Django service calculations for personal student intents."""
    today = timezone.localdate()
    now = timezone.now()

    if intent == "attendance_percentage":
        summary = compute_student_attendance_summary(student)
        ov = summary["overall"]
        lines = [
            f"Your overall attendance is {ov['percentage']}% ({ov['attended']} out of {ov['total']} counted classes).",
            f"Configured threshold: {ov['threshold']}% — Status: {ov['status_label']}.",
        ]
        if ov["total"] > 0:
            if ov["is_eligible"]:
                lines.append(f"You can miss up to {ov['max_missable']} future class(es) and still stay above {ov['threshold']}%.")
            else:
                lines.append(f"You need {ov['required_consecutive']} consecutive attended class(es) to reach {ov['threshold']}%.")
        if summary["subjects"]:
            lines.append("Subject breakdown:")
            for s in summary["subjects"][:6]:
                lines.append(f"- {s['subject'].code} ({s['subject'].name}): {s['percentage']}% ({s['attended']}/{s['total']})")
        return {"intent": intent, "answer": "\n".join(lines), "citations": []}

    if intent == "attendance_recovery":
        summary = compute_student_attendance_summary(student)
        ov = summary["overall"]
        if ov["total"] == 0:
            ans = (
                f"No counted attendance sessions have been recorded for you yet. "
                f"The required threshold is {ov['threshold']}%."
            )
        elif ov["is_eligible"]:
            ans = (
                f"You already meet the {ov['threshold']}% threshold with {ov['percentage']}% attendance "
                f"({ov['attended']}/{ov['total']} classes). You have a buffer of {ov['max_missable']} class(es)."
            )
        else:
            ans = (
                f"Your current attendance is {ov['percentage']}% ({ov['attended']}/{ov['total']} classes). "
                f"You need to attend {ov['required_consecutive']} consecutive class(es) without absence to reach {ov['threshold']}%."
            )
        low_subjects = [s for s in summary["subjects"] if s["total"] > 0 and not s["is_eligible"]]
        if low_subjects:
            ans += "\nSubjects currently below threshold:"
            for s in low_subjects[:5]:
                ans += f"\n- {s['subject'].code}: {s['percentage']}% (need {s['required_consecutive']} consecutive class(es))"
        return {"intent": intent, "answer": ans, "citations": []}

    if intent == "next_exam":
        upcoming = list(
            scope_examinations_queryset(user)
            .filter(exam_date__gte=today)
            .order_by("exam_date", "start_time")[:5]
        )
        if not upcoming:
            return {
                "intent": intent,
                "answer": "No upcoming examinations are currently scheduled for your enrolled sections from today onward.",
                "citations": [],
            }
        nxt = upcoming[0]
        time_txt = f" at {nxt.start_time.strftime('%I:%M %p')}" if nxt.start_time else ""
        venue_txt = f" | Venue: {nxt.venue}" if nxt.venue else ""
        lines = [
            f"Your next examination is {nxt.title} ({nxt.subject.code} - {nxt.subject.name}) on {nxt.exam_date.strftime('%d %b %Y')}{time_txt}{venue_txt}."
        ]
        if len(upcoming) > 1:
            lines.append("Other upcoming exams:")
            for ex in upcoming[1:]:
                lines.append(f"- {ex.exam_date.strftime('%d %b %Y')}: {ex.subject.code} - {ex.title}")
        return {"intent": intent, "answer": "\n".join(lines), "citations": []}

    if intent == "pending_assignments":
        enrolled_section_ids = list(
            StudentEnrollment.objects.filter(
                student=student, status=StudentEnrollment.Status.ENROLLED
            ).values_list("section_id", flat=True)
        )
        published = list(
            scope_assignments_queryset_p5(user)
            .filter(is_published=True, section_id__in=enrolled_section_ids)
            .order_by("due_at")
        )
        subs = {
            s.assignment_id: s
            for s in AssignmentSubmission.objects.filter(student=student, assignment__in=published)
        }
        pending = [
            a for a in published
            if a.id not in subs or subs[a.id].status == AssignmentSubmission.Status.RESUBMIT_REQUESTED
        ]
        if not pending:
            return {
                "intent": intent,
                "answer": "You have 0 pending assignments right now. All published assignments for your enrolled sections have been submitted.",
                "citations": [],
            }
        lines = [f"You have {len(pending)} pending assignment(s):"]
        for a in pending[:6]:
            due_str = timezone.localtime(a.due_at).strftime("%d %b %Y, %I:%M %p")
            tag = "Overdue" if a.due_at < now else "Due"
            lines.append(f"- {a.subject.code}: {a.title} ({tag}: {due_str})")
        return {"intent": intent, "answer": "\n".join(lines), "citations": []}

    if intent == "fee_balance":
        accounts = list(scope_fee_accounts_queryset(user).filter(student=student))
        if not accounts:
            return {
                "intent": intent,
                "answer": "No student fee accounts have been billed to your profile yet.",
                "citations": [],
            }
        total_net = Decimal("0.00")
        total_paid = Decimal("0.00")
        total_outstanding = Decimal("0.00")
        overdue_count = 0
        details = []
        for acc in accounts:
            fin = compute_account_financials(acc)
            total_net += fin["net_payable"]
            total_paid += fin["net_paid"]
            total_outstanding += fin["outstanding"]
            if fin["is_overdue"]:
                overdue_count += 1
            sem_label = f"Semester {acc.fee_structure.semester.number}"
            details.append(
                f"- {sem_label}: Net Payable INR {fin['net_payable']}, Paid INR {fin['net_paid']}, Balance INR {fin['outstanding']} (Due {acc.due_date.strftime('%d %b %Y')})"
            )
        header = (
            f"Your remaining fee balance across {len(accounts)} semester account(s) is INR {total_outstanding:.2f} "
            f"(Total Payable: INR {total_net:.2f}, Paid: INR {total_paid:.2f})."
        )
        if overdue_count:
            header += f" Note: {overdue_count} account(s) are past the due date."
        return {"intent": intent, "answer": "\n".join([header] + details), "citations": []}

    if intent == "eligible_placements":
        active_drives = list(
            PlacementDrive.objects.filter(is_active=True, application_deadline__gte=now)
            .select_related("company")
            .prefetch_related("eligible_departments")
            .order_by("application_deadline")
        )
        if not active_drives:
            return {
                "intent": intent,
                "answer": "There are no active placement drives open for applications right now.",
                "citations": [],
            }
        perf_cache: dict = {}
        eligible_list = []
        incomplete_list = []
        not_eligible_list = []
        for drive in active_drives:
            ev = evaluate_student_eligibility(student, drive, perf_cache=perf_cache)
            title = f"{drive.company.name} — {drive.job_title} ({drive.salary_package_lpa} LPA)"
            if ev["status"] == "ELIGIBLE":
                eligible_list.append(title)
            elif ev["status"] == "INCOMPLETE_PROFILE":
                incomplete_list.append(f"{title}: {'; '.join(ev['reasons'][:2])}")
            else:
                not_eligible_list.append(f"{title}: {'; '.join(ev['reasons'][:2])}")

        lines = [f"Evaluated {len(active_drives)} active placement drive(s):"]
        if eligible_list:
            lines.append(f"Eligible ({len(eligible_list)}):")
            for item in eligible_list[:6]:
                lines.append(f"- {item}")
        else:
            lines.append("Eligible drives: None matched cleanly right now.")
        if incomplete_list:
            lines.append("Incomplete Profile blocks:")
            for item in incomplete_list[:3]:
                lines.append(f"- {item}")
        if not_eligible_list:
            lines.append("Not Eligible:")
            for item in not_eligible_list[:3]:
                lines.append(f"- {item}")
        return {"intent": intent, "answer": "\n".join(lines), "citations": []}

    if intent == "tomorrow_timetable":
        target_date = today + timedelta(days=1)
        weekday = target_date.weekday()
        day_name = WEEKDAY_LABELS.get(weekday, target_date.strftime("%A"))
        if weekday == 6:
            return {
                "intent": intent,
                "answer": f"Tomorrow ({target_date.strftime('%d %b %Y')}) is Sunday — no regular classes are scheduled.",
                "citations": [],
            }
        entries = list(
            scope_timetable_entries_queryset(user)
            .filter(day_of_week=weekday)
            .order_by("period_number")
        )
        if not entries:
            return {
                "intent": intent,
                "answer": f"No timetable classes are scheduled for tomorrow ({day_name}, {target_date.strftime('%d %b %Y')}).",
                "citations": [],
            }
        lines = [f"Tomorrow's timetable ({day_name}, {target_date.strftime('%d %b %Y')}):"]
        for e in entries:
            fac_name = e.faculty.user.full_name or e.faculty.employee_id
            lines.append(f"- Period {e.period_number}: {e.subject.code} ({e.subject.name}) | Room {e.room.code} | {fac_name}")
        return {"intent": intent, "answer": "\n".join(lines), "citations": []}

    # recommendations
    rec = build_personalized_recommendations(student)
    lines = ["Personalized Academic & Career Recommendations:"]
    for tip in rec["attendance_tips"][:2]:
        lines.append(f"- [Attendance] {tip['title']}: {tip['detail']}")
    if rec["weak_subjects"]:
        for w in rec["weak_subjects"][:3]:
            lines.append(f"- [Focus Subject] {w['subject_code']} ({w['subject_name']}): {w['reasons']}")
    if rec["schedule_recommendations"]:
        lines.append("Recommended Study Slots:")
        for slot in rec["schedule_recommendations"][:3]:
            lines.append(f"  * {slot['slot']} -> {slot['activity']}")
    if rec["assignment_reminders"]:
        lines.append(f"Pending Assignments: {len(rec['assignment_reminders'])} awaiting submission.")
    for pt in rec["placement_tips"][:2]:
        lines.append(f"- [Placement] {pt['title']}: {pt['detail']}")
    return {"intent": "recommendations", "answer": "\n".join(lines), "citations": []}


def process_assistant_query(
    user: User,
    question: str,
    *,
    session: AIConversationSession | None = None,
    student_id: str | None = None,
    use_gemini_polish: bool = True,
) -> dict:
    """Process a user query with rate limiting, strict scoping, deterministic lookups, and Gemini polish."""
    clean_q = (question or "").strip()
    if not clean_q:
        raise ValueError("Please enter a question.")

    # Enforce per-user API rate limit before touching external services
    remaining_rl, limit_rl = check_and_consume_rate_limit(user)

    intent = detect_intent(clean_q)
    student = resolve_authorized_student(user, student_id=student_id)

    # Guard against cross-student probing
    if _contains_cross_student_probe(clean_q, student):
        answer_text = (
            "Access restricted: for student privacy and authorization rules, I can only retrieve your own "
            "records (or linked wards for parent accounts) and cannot look up another student's data."
        )
        result = {
            "intent": "access_denied",
            "answer": answer_text,
            "citations": [],
            "used_gemini": False,
            "rate_limit_remaining": remaining_rl,
            "rate_limit_total": limit_rl,
        }
    elif intent in PERSONAL_INTENTS and student is not None:
        res = _compute_student_answer(user, student, intent, clean_q)
        used_gemini = False
        final_answer = res["answer"]
        if use_gemini_polish and is_gemini_configured():
            sys_inst = (
                "You are Campus360 Assistant. Rewrite the provided verified institutional figures cleanly and "
                "supportively in 3-6 concise lines. You MUST keep every percentage, number, class count, INR amount, "
                "date, and subject code exact. Never invent any numbers."
            )
            polished, _ = generate_gemini_reply(
                system_instruction=sys_inst,
                user_prompt=f"User question: {clean_q}\n\nVerified records:\n{final_answer}",
                user=user,
            )
            if polished:
                final_answer = polished
                used_gemini = True
        result = {
            "intent": res["intent"],
            "answer": final_answer,
            "citations": res["citations"],
            "used_gemini": used_gemini,
            "rate_limit_remaining": remaining_rl,
            "rate_limit_total": limit_rl,
        }
    elif intent in PERSONAL_INTENTS and student is None:
        # Non-student/non-parent roles asking personal queries (e.g., timetable for faculty, or document Q&A fallback)
        if intent == "tomorrow_timetable" and user.role == User.Role.FACULTY:
            target_date = timezone.localdate() + timedelta(days=1)
            weekday = target_date.weekday()
            entries = list(scope_timetable_entries_queryset(user).filter(day_of_week=weekday).order_by("period_number"))
            if not entries:
                ans = f"No teaching sessions found on your timetable for tomorrow ({target_date.strftime('%A, %d %b %Y')})."
            else:
                lines = [f"Your teaching schedule for tomorrow ({target_date.strftime('%A, %d %b %Y')}):"]
                for e in entries:
                    lines.append(f"- Period {e.period_number}: {e.section.name} • {e.subject.code} in Room {e.room.code}")
                ans = "\n".join(lines)
        elif intent == "next_exam":
            upcoming = list(scope_examinations_queryset(user).filter(exam_date__gte=timezone.localdate()).order_by("exam_date")[:5])
            if not upcoming:
                ans = "No upcoming examinations found within your department/class scope."
            else:
                lines = ["Upcoming scoped examinations:"] + [
                    f"- {ex.exam_date.strftime('%d %b %Y')}: {ex.section.name} • {ex.subject.code} ({ex.title})"
                    for ex in upcoming
                ]
                ans = "\n".join(lines)
        else:
            ans = (
                "Your account role does not hold a personal student academic record. "
                "You can ask questions about uploaded College Regulations, Academic Calendars, Examination Circulars, "
                "or open Academic Support Analytics & Knowledge Documents from the AI Workspace."
            )
        result = {
            "intent": intent,
            "answer": ans,
            "citations": [],
            "used_gemini": False,
            "rate_limit_remaining": remaining_rl,
            "rate_limit_total": limit_rl,
        }
    else:
        rag_res = answer_document_question(clean_q, user)
        result = {
            "intent": "document_qa",
            "answer": rag_res["answer"],
            "citations": rag_res["citations"],
            "used_gemini": rag_res["used_gemini"],
            "rate_limit_remaining": remaining_rl,
            "rate_limit_total": limit_rl,
        }

    # Persist conversation turns atomically when a session is provided
    if session is not None:
        with transaction.atomic():
            AIChatMessage.objects.create(
                session=session,
                role=AIChatMessage.Role.USER,
                content=clean_q,
                intent=result["intent"],
            )
            AIChatMessage.objects.create(
                session=session,
                role=AIChatMessage.Role.ASSISTANT,
                content=result["answer"],
                citations=result["citations"],
                intent=result["intent"],
                used_gemini=result["used_gemini"],
            )
            if session.title == "Campus360 Assistant":
                session.title = clean_q[:80]
            session.save(update_fields=["title", "updated_at"])

    return result
