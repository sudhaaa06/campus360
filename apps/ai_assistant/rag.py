"""Document text extraction, page-aware chunking, TF-IDF retrieval, and source-grounded Q&A."""
import math
import os
import re
from typing import Iterable

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from apps.accounts.models import User
from apps.accounts.scoping import get_hod_department
from apps.ai_assistant.gemini_client import generate_gemini_reply, is_gemini_configured
from apps.ai_assistant.models import CollegeDocument, DocumentChunk

STOPWORDS = {
    "a", "an", "and", "are", "as", "at", "be", "by", "can", "do", "does", "for",
    "from", "how", "i", "in", "is", "it", "may", "my", "of", "on", "or", "should",
    "that", "the", "this", "to", "what", "when", "where", "which", "who", "will", "with",
}


def extract_pages_from_file(file_path: str, extension: str) -> list[tuple[int, str]]:
    """Extract clean text per 1-based page from a PDF or plain-text/Markdown file."""
    ext = (extension or os.path.splitext(file_path)[1]).lower()
    pages: list[tuple[int, str]] = []
    if ext == ".pdf":
        from pypdf import PdfReader

        reader = PdfReader(file_path)
        for idx, page in enumerate(reader.pages, start=1):
            raw = page.extract_text() or ""
            cleaned = re.sub(r"[ \t]+", " ", raw).strip()
            if cleaned:
                pages.append((idx, cleaned))
        return pages

    # Plain text / Markdown / CSV fallback
    with open(file_path, "r", encoding="utf-8", errors="ignore") as handle:
        text = handle.read()
    # Split on form feed if present, otherwise treat as single page (or ~2400-char virtual pages)
    if "\f" in text:
        for idx, section in enumerate(text.split("\f"), start=1):
            cleaned = re.sub(r"[ \t]+", " ", section).strip()
            if cleaned:
                pages.append((idx, cleaned))
    else:
        cleaned = re.sub(r"[ \t]+", " ", text).strip()
        if cleaned:
            pages.append((1, cleaned))
    return pages


def chunk_page_text(text: str, *, chunk_size: int = 650, overlap: int = 120) -> list[str]:
    """Split page text into overlapping chunks preserving word boundaries."""
    normalized = re.sub(r"\s+", " ", (text or "")).strip()
    if not normalized:
        return []
    if len(normalized) <= chunk_size:
        return [normalized]

    chunks: list[str] = []
    start = 0
    total = len(normalized)
    while start < total:
        end = min(total, start + chunk_size)
        if end < total:
            # Step back to a whitespace boundary so words are not split awkwardly
            space_idx = normalized.rfind(" ", start + int(chunk_size * 0.6), end)
            if space_idx > start:
                end = space_idx
        piece = normalized[start:end].strip()
        if piece:
            chunks.append(piece)
        if end >= total:
            break
        start = max(start + 1, end - overlap)
    return chunks


@transaction.atomic
def index_college_document(document: CollegeDocument, *, raw_pages: list[tuple[int, str]] | None = None) -> int:
    """Extract text from a CollegeDocument and replace its indexed DocumentChunk rows."""
    pages = raw_pages
    if pages is None and document.file and document.file.name:
        file_path = document.file.path
        pages = extract_pages_from_file(file_path, document.extension)
    pages = pages or []

    DocumentChunk.objects.filter(document=document).delete()
    to_create: list[DocumentChunk] = []
    for page_num, page_text in pages:
        for idx, chunk_str in enumerate(chunk_page_text(page_text)):
            tokens = len(re.findall(r"\w+", chunk_str))
            to_create.append(
                DocumentChunk(
                    document=document,
                    page_number=page_num,
                    chunk_index=idx,
                    content=chunk_str,
                    token_count=tokens,
                )
            )
    if to_create:
        DocumentChunk.objects.bulk_create(to_create)

    document.extracted_pages_count = len(pages)
    document.save(update_fields=["extracted_pages_count", "updated_at"])
    return len(to_create)


def scope_college_documents_queryset(user: User):
    """Return CollegeDocument records visible to the authenticated user."""
    base = CollegeDocument.objects.select_related("department", "uploaded_by")
    if not user.is_authenticated:
        return base.none()
    if user.is_institutional_admin:
        return base
    if user.role == User.Role.HOD:
        dept = get_hod_department(user)
        if dept:
            return base.filter(Q(department__isnull=True, is_published=True) | Q(department=dept))
        return base.filter(department__isnull=True, is_published=True)

    # Students, Faculty, Parents, Placement Officers see published institution docs + their dept docs
    dept_ids: set = set()
    if hasattr(user, "student_profile"):
        dept_ids.add(user.student_profile.department_id)
    if hasattr(user, "faculty_profile"):
        dept_ids.add(user.faculty_profile.department_id)
    if user.role == User.Role.PARENT:
        from apps.students.models import StudentProfile

        dept_ids.update(
            StudentProfile.objects.filter(parents__user=user).values_list("department_id", flat=True)
        )
    q_filter = Q(department__isnull=True)
    if dept_ids:
        q_filter |= Q(department_id__in=list(dept_ids))
    return base.filter(is_published=True).filter(q_filter).distinct()


def _tokenize_keywords(text: str) -> set[str]:
    words = re.findall(r"[a-z0-9]{2,}", (text or "").lower())
    return {w for w in words if w not in STOPWORDS}


def retrieve_relevant_chunks(
    query: str,
    user: User,
    *,
    top_k: int = 4,
    min_score: float = 0.08,
    category: str | None = None,
) -> list[dict]:
    """Rank scoped DocumentChunk rows using TF-IDF cosine similarity + keyword overlap."""
    docs_qs = scope_college_documents_queryset(user).filter(is_published=True)
    if category:
        docs_qs = docs_qs.filter(category=category)
    chunks = list(
        DocumentChunk.objects.filter(document__in=docs_qs)
        .select_related("document", "document__department")
        .order_by("document_id", "page_number", "chunk_index")
    )
    if not chunks or not (query or "").strip():
        return []

    query_tokens = _tokenize_keywords(query)
    corpus = [f"{c.document.title} {c.content}" for c in chunks]

    tfidf_scores: list[float] = [0.0] * len(chunks)
    doc_token_sets = [_tokenize_keywords(text) for text in corpus]
    for i, d_tokens in enumerate(doc_token_sets):
        if not d_tokens or not query_tokens:
            continue
        overlap_cnt = len(query_tokens & d_tokens)
        tfidf_scores[i] = overlap_cnt / math.sqrt(len(query_tokens) * len(d_tokens))

    scored: list[dict] = []
    for chunk, sim in zip(chunks, tfidf_scores):
        chunk_tokens = _tokenize_keywords(f"{chunk.document.title} {chunk.content}")
        kw_overlap = (len(query_tokens & chunk_tokens) / max(1, len(query_tokens))) if query_tokens else 0.0
        combined = round(0.75 * sim + 0.25 * kw_overlap, 4)
        if sim >= min_score or (kw_overlap >= 0.34 and combined >= min_score):
            scored.append(
                {
                    "chunk": chunk,
                    "document_id": str(chunk.document_id),
                    "document_title": chunk.document.title,
                    "category": chunk.document.get_category_display(),
                    "page_number": chunk.page_number,
                    "score": combined,
                    "excerpt": chunk.content,
                }
            )

    scored.sort(key=lambda item: item["score"], reverse=True)
    return scored[:top_k]


def answer_document_question(question: str, user: User, *, category: str | None = None) -> dict:
    """Answer an institutional policy/document question strictly grounded in retrieved chunks."""
    matches = retrieve_relevant_chunks(question, user, top_k=4, category=category)
    if not matches:
        return {
            "found": False,
            "answer": (
                "The requested information could not be found in the uploaded college documents. "
                "Please verify the wording or ask an authorized administrator to upload the relevant circular or regulation."
            ),
            "citations": [],
            "used_gemini": False,
            "fallback_reason": "no_evidence",
        }

    citations = [
        {
            "document_id": m["document_id"],
            "document_title": m["document_title"],
            "category": m["category"],
            "page_number": m["page_number"],
            "score": m["score"],
            "excerpt": m["excerpt"][:240] + ("..." if len(m["excerpt"]) > 240 else ""),
        }
        for m in matches
    ]

    # Build deterministic verbatim summary first so answers work cleanly without Gemini API key
    deterministic_lines = ["Based on the uploaded college documents:"]
    seen_citations: set[tuple[str, int]] = set()
    for m in matches[:3]:
        key = (m["document_title"], m["page_number"])
        if key in seen_citations:
            continue
        seen_citations.add(key)
        deterministic_lines.append(
            f"- {m['excerpt']} (Source: {m['document_title']}, Page {m['page_number']})"
        )
    deterministic_answer = "\n".join(deterministic_lines)

    if not is_gemini_configured():
        return {
            "found": True,
            "answer": deterministic_answer,
            "citations": citations,
            "used_gemini": False,
            "fallback_reason": "api_key_not_configured",
        }

    context_blocks = "\n\n".join(
        f"[Source: {m['document_title']} | Page {m['page_number']}]\n{m['excerpt']}"
        for m in matches
    )
    sys_prompt = (
        "You are Campus360 Document Q&A Assistant. Answer the user's question strictly and ONLY using the "
        "provided document excerpts. Cite each fact inline as [Document Title, Page X]. "
        "If the excerpts do not contain the answer, state explicitly that the information could not be found in the uploaded documents."
    )
    user_prompt = f"Question: {question}\n\nRetrieved Excerpts:\n{context_blocks}"
    ai_text, err = generate_gemini_reply(system_instruction=sys_prompt, user_prompt=user_prompt, user=user)
    if ai_text:
        return {
            "found": True,
            "answer": ai_text,
            "citations": citations,
            "used_gemini": True,
            "fallback_reason": None,
        }
    return {
        "found": True,
        "answer": deterministic_answer,
        "citations": citations,
        "used_gemini": False,
        "fallback_reason": err,
    }
