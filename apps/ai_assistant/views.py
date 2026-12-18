"""Web and JSON API views for Campus360 Phase 8 AI Assistant, Document Q&A, and Support Analytics."""
import json
import os

from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.http import FileResponse, Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect
from django.utils.decorators import method_decorator
from django.views import View
from django.views.decorators.http import require_GET, require_POST
from django.views.generic import TemplateView

from apps.accounts.models import AdminAuditLog, User
from apps.accounts.scoping import get_hod_department
from apps.accounts.services import record_admin_audit
from apps.ai_assistant.context_tools import process_assistant_query, resolve_authorized_student
from apps.ai_assistant.forms import CollegeDocumentForm
from apps.ai_assistant.gemini_client import (
    AIRateLimitExceeded,
    check_and_consume_rate_limit,
    is_gemini_configured,
)
from apps.ai_assistant.models import AIChatMessage, AIConversationSession, CollegeDocument
from apps.ai_assistant.rag import (
    answer_document_question,
    index_college_document,
    scope_college_documents_queryset,
)
from apps.ai_assistant.recommendations import build_personalized_recommendations
from apps.ai_assistant.risk_ml import build_academic_support_analytics

SUGGESTED_QUESTIONS_BY_ROLE = {
    User.Role.STUDENT: [
        "What is my attendance percentage?",
        "How many classes should I attend to reach 75%?",
        "What is my next examination?",
        "What assignments are pending?",
        "What is my remaining fee balance?",
        "Which placement opportunities am I eligible for?",
        "What is tomorrow's timetable?",
        "What are my personalized study recommendations?",
    ],
    User.Role.PARENT: [
        "What is my ward's attendance percentage?",
        "How many classes should they attend to reach 75%?",
        "What is the remaining fee balance?",
        "What is tomorrow's timetable?",
    ],
    User.Role.FACULTY: [
        "What is tomorrow's timetable?",
        "What is my next examination?",
        "What are the attendance eligibility rules in regulations?",
        "What is the grading passing rule in the exam circular?",
    ],
    User.Role.HOD: [
        "What are the attendance eligibility rules in regulations?",
        "What is the grading passing rule in the exam circular?",
        "What are the placement eligibility guidelines?",
    ],
}

DEFAULT_ADMIN_SUGGESTIONS = [
    "What are the attendance eligibility rules in regulations?",
    "What is the grading passing rule in the exam circular?",
    "What are the placement eligibility guidelines?",
]


def _can_upload_documents(user: User) -> bool:
    return bool(
        user.is_authenticated
        and (user.is_institutional_admin or user.role in {User.Role.HOD, User.Role.PLACEMENT_OFFICER})
    )


def _can_view_support_analytics(user: User) -> bool:
    return bool(
        user.is_authenticated
        and (user.is_institutional_admin or user.role in {User.Role.HOD, User.Role.FACULTY})
    )


def _get_or_create_active_session(user: User, session_id: str | None = None) -> AIConversationSession:
    if session_id:
        existing = AIConversationSession.objects.filter(pk=session_id, user=user, is_active=True).first()
        if existing:
            return existing
    active = AIConversationSession.objects.filter(user=user, is_active=True).order_by("-updated_at").first()
    if active:
        return active
    return AIConversationSession.objects.create(user=user, title="Campus360 Assistant", is_active=True)


class AIWorkspaceView(TemplateView):
    """Main AI Workspace showing Campus360 Assistant, suggested prompts, and personalized recommendations."""

    template_name = "ai_assistant/workspace.html"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        user = self.request.user
        student = resolve_authorized_student(user)
        session = _get_or_create_active_session(user)
        messages_list = list(session.messages.all().order_by("created_at")[:50])

        recommendations = build_personalized_recommendations(student) if student else None
        ctx.update(
            {
                "active_session": session,
                "chat_messages": messages_list,
                "suggested_questions": SUGGESTED_QUESTIONS_BY_ROLE.get(user.role, DEFAULT_ADMIN_SUGGESTIONS),
                "authorized_student": student,
                "recommendations": recommendations,
                "gemini_configured": is_gemini_configured(),
                "can_upload_documents": _can_upload_documents(user),
                "can_view_support_analytics": _can_view_support_analytics(user),
                "document_count": scope_college_documents_queryset(user).filter(is_published=True).count(),
            }
        )
        return ctx


class DocumentQAListUploadView(TemplateView):
    """Institutional Knowledge Documents repository & RAG Question Answering console."""

    template_name = "ai_assistant/documents.html"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        user = self.request.user
        category_filter = self.request.GET.get("category", "").strip()
        docs_qs = scope_college_documents_queryset(user)
        if category_filter:
            docs_qs = docs_qs.filter(category=category_filter)
        form = kwargs.get("form")
        if form is None and _can_upload_documents(user):
            form = CollegeDocumentForm()
            if user.role == User.Role.HOD:
                dept = get_hod_department(user)
                if dept:
                    form.fields["department"].initial = dept
            elif user.role == User.Role.PLACEMENT_OFFICER:
                form.fields["category"].initial = CollegeDocument.Category.PLACEMENT_GUIDE
        ctx.update(
            {
                "documents": list(docs_qs),
                "categories": CollegeDocument.Category.choices,
                "selected_category": category_filter,
                "form": form,
                "can_upload_documents": _can_upload_documents(user),
                "gemini_configured": is_gemini_configured(),
                "qa_result": kwargs.get("qa_result"),
                "qa_question": kwargs.get("qa_question", ""),
            }
        )
        return ctx

    def post(self, request, *args, **kwargs):
        user = request.user
        action = request.POST.get("action", "upload")

        if action == "ask_doc":
            question = (request.POST.get("question") or "").strip()
            category = (request.POST.get("qa_category") or "").strip() or None
            if not question:
                messages.error(request, "Please enter a question to search the uploaded documents.")
                return self.render_to_response(self.get_context_data())
            try:
                check_and_consume_rate_limit(user)
                qa_result = answer_document_question(question, user, category=category)
            except AIRateLimitExceeded as exc:
                messages.warning(request, str(exc))
                qa_result = None
            return self.render_to_response(self.get_context_data(qa_result=qa_result, qa_question=question))

        if not _can_upload_documents(user):
            raise PermissionDenied("Only authorized administrators, HODs, or placement officers can upload institutional documents.")

        form = CollegeDocumentForm(request.POST, request.FILES)
        if form.is_valid():
            with transaction.atomic():
                doc = form.save(commit=False)
                doc.uploaded_by = user
                meta = getattr(form, "_validated_meta", {})
                doc.original_filename = meta.get("original_filename", "")
                doc.file_size_bytes = meta.get("file_size_bytes", 0)
                doc.content_type = meta.get("content_type", "")
                if user.role == User.Role.HOD:
                    doc.department = get_hod_department(user)
                elif user.role == User.Role.PLACEMENT_OFFICER:
                    doc.category = CollegeDocument.Category.PLACEMENT_GUIDE
                    doc.department = None
                doc.save()
                chunk_count = index_college_document(doc)
                record_admin_audit(
                    request,
                    actor=user,
                    action=AdminAuditLog.Action.CREATE,
                    target_model="CollegeDocument",
                    target_id=str(doc.pk),
                    summary=f"Uploaded institutional document '{doc.title}' ({doc.extracted_pages_count} page(s), {chunk_count} chunk(s)).",
                )
            messages.success(
                request,
                f"Indexed '{doc.title}' across {doc.extracted_pages_count} page(s) ({chunk_count} searchable chunks).",
            )
            return redirect("ai_assistant:documents")

        messages.error(request, "Please correct the document upload errors below.")
        return self.render_to_response(self.get_context_data(form=form))


class DocumentDownloadView(View):
    """Protected download endpoint validating user scope before serving private institutional PDFs."""

    def get(self, request, pk):
        doc = get_object_or_404(scope_college_documents_queryset(request.user), pk=pk)
        if not doc.file or not doc.file.name or not os.path.exists(doc.file.path):
            raise Http404("Document file not found on disk.")
        response = FileResponse(
            open(doc.file.path, "rb"),
            content_type=doc.content_type or "application/octet-stream",
        )
        filename = doc.original_filename or f"{doc.title}{doc.extension or '.txt'}"
        response["Content-Disposition"] = f'inline; filename="{filename}"'
        return response


class DocumentTogglePublishView(View):
    """Authorized toggle for publishing/archiving a CollegeDocument."""

    def post(self, request, pk):
        if not _can_upload_documents(request.user):
            raise PermissionDenied("Not authorized to manage institutional documents.")
        doc = get_object_or_404(scope_college_documents_queryset(request.user), pk=pk)
        if request.user.role == User.Role.HOD and doc.department != get_hod_department(request.user):
            raise PermissionDenied("HODs can only modify documents belonging to their own department.")
        doc.is_published = not doc.is_published
        doc.save(update_fields=["is_published", "updated_at"])
        messages.success(
            request,
            f"Document '{doc.title}' is now {'Published' if doc.is_published else 'Unpublished'}.",
        )
        return redirect("ai_assistant:documents")


class SupportAnalyticsView(TemplateView):
    """Human-reviewed Academic Support Analytics + Scikit-learn baseline model metrics."""

    template_name = "ai_assistant/support_analytics.html"

    def dispatch(self, request, *args, **kwargs):
        if request.user.is_authenticated and not _can_view_support_analytics(request.user):
            raise PermissionDenied("Academic support cohort analytics are restricted to Faculty, HODs, and Admins.")
        return super().dispatch(request, *args, **kwargs)

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        report = build_academic_support_analytics(self.request.user)
        summary = report["summary"]
        ctx.update(
            {
                "support_report": report,
                "ml_report": report["ml_report"],
                "tier_chart_spec": {
                    "type": "doughnut",
                    "labels": ["Priority Support", "Advisor Check-in", "On Track"],
                    "data": [summary["high_priority"], summary["watchlist"], summary["on_track"]],
                    "colors": ["#EF4444", "#F59E0B", "#10B981"],
                },
            }
        )
        return ctx


# ---- JSON API Endpoints for Floating & Workspace Chatbot ----

@require_GET
def chat_history_api(request):
    """Return active conversation history and suggested questions for active workspace user."""
    if not getattr(request.user, "is_authenticated", False):
        return JsonResponse({"session_id": "", "messages": [], "suggested_questions": DEFAULT_ADMIN_SUGGESTIONS, "gemini_configured": is_gemini_configured()})
    session = _get_or_create_active_session(request.user)
    msgs = [
        {
            "id": str(m.pk),
            "role": m.role,
            "content": m.content,
            "citations": m.citations,
            "intent": m.intent,
            "used_gemini": m.used_gemini,
            "created_at": m.created_at.strftime("%H:%M"),
        }
        for m in session.messages.all().order_by("created_at")[:50]
    ]
    return JsonResponse(
        {
            "session_id": str(session.pk),
            "messages": msgs,
            "suggested_questions": SUGGESTED_QUESTIONS_BY_ROLE.get(request.user.role, DEFAULT_ADMIN_SUGGESTIONS),
            "gemini_configured": is_gemini_configured(),
        }
    )


@require_POST
def chat_ask_api(request):
    """Handle interactive Campus360 Assistant chat prompts cleanly via JSON."""
    if not getattr(request.user, "is_authenticated", False):
        return JsonResponse({"error": "No workspace user seeded yet."}, status=400)
    try:
        payload = json.loads(request.body.decode("utf-8")) if request.body else {}
    except json.JSONDecodeError:
        return JsonResponse({"error": "Invalid JSON payload."}, status=400)

    question = (payload.get("question") or "").strip()
    session_id = payload.get("session_id")
    if not question:
        return JsonResponse({"error": "Please enter a question."}, status=400)
    if len(question) > 600:
        return JsonResponse({"error": "Question must be 600 characters or fewer."}, status=400)

    session = _get_or_create_active_session(request.user, session_id=session_id)
    try:
        res = process_assistant_query(
            request.user,
            question,
            session=session,
            student_id=payload.get("student_id"),
        )
    except AIRateLimitExceeded as exc:
        return JsonResponse({"error": str(exc), "retry_after": exc.retry_after_seconds}, status=429)
    except ValueError as exc:
        return JsonResponse({"error": str(exc)}, status=400)

    return JsonResponse(
        {
            "session_id": str(session.pk),
            "intent": res["intent"],
            "answer": res["answer"],
            "citations": res["citations"],
            "used_gemini": res["used_gemini"],
            "rate_limit_remaining": res["rate_limit_remaining"],
            "rate_limit_total": res["rate_limit_total"],
        }
    )


@require_POST
def chat_clear_api(request):
    """Clear active conversation and create a fresh user-owned AIConversationSession."""
    if not getattr(request.user, "is_authenticated", False):
        return JsonResponse({"ok": True, "session_id": ""})
    AIConversationSession.objects.filter(user=request.user, is_active=True).update(is_active=False)
    fresh = AIConversationSession.objects.create(user=request.user, title="Campus360 Assistant", is_active=True)
    return JsonResponse({"ok": True, "session_id": str(fresh.pk)})


@require_POST
def doc_ask_api(request):
    """JSON endpoint for source-grounded Document Q&A."""
    if not getattr(request.user, "is_authenticated", False):
        return JsonResponse({"error": "No workspace user seeded yet."}, status=400)
    try:
        payload = json.loads(request.body.decode("utf-8")) if request.body else {}
    except json.JSONDecodeError:
        return JsonResponse({"error": "Invalid JSON payload."}, status=400)

    question = (payload.get("question") or "").strip()
    category = (payload.get("category") or "").strip() or None
    if not question:
        return JsonResponse({"error": "Please enter a question."}, status=400)

    try:
        check_and_consume_rate_limit(request.user)
        result = answer_document_question(question, request.user, category=category)
    except AIRateLimitExceeded as exc:
        return JsonResponse({"error": str(exc), "retry_after": exc.retry_after_seconds}, status=429)

    return JsonResponse(result)
