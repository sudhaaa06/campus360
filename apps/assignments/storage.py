"""Private non-public file storage and strict upload validation for Campus360."""
import mimetypes
import os
import re
import uuid

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.files.storage import FileSystemStorage

BLOCKED_DANGEROUS_EXTENSIONS = {
    ".exe",
    ".bat",
    ".cmd",
    ".sh",
    ".ps1",
    ".js",
    ".mjs",
    ".html",
    ".htm",
    ".svg",
    ".php",
    ".py",
    ".rb",
    ".pl",
    ".jar",
    ".msi",
    ".dll",
    ".vbs",
    ".scr",
}


def get_private_storage() -> FileSystemStorage:
    """Return private filesystem storage outside MEDIA_ROOT for academic uploads."""
    root = settings.PRIVATE_STORAGE_ROOT
    os.makedirs(root, exist_ok=True)
    return FileSystemStorage(location=root, base_url=None)


def sanitize_filename(filename: str) -> str:
    """Strip directory traversal components and unsafe characters from uploaded filenames."""
    base = os.path.basename(filename or "upload.bin")
    stem, ext = os.path.splitext(base)
    clean_stem = re.sub(r"[^A-Za-z0-9._-]+", "_", stem).strip("._") or "document"
    clean_ext = re.sub(r"[^A-Za-z0-9.]", "", ext.lower())[:12]
    return f"{clean_stem[:80]}{clean_ext}"


def validate_uploaded_academic_file(uploaded_file, *, allowed_extensions: set[str], max_bytes: int | None = None) -> tuple[str, int, str]:
    """Validate file size, extension, dangerous types, and basic file signature.

    Returns (original_filename, file_size, guessed_content_type).
    """
    if uploaded_file is None:
        raise ValidationError("No file was supplied.")

    limit = max_bytes or getattr(settings, "MAX_ACADEMIC_UPLOAD_SIZE_BYTES", 10 * 1024 * 1024)
    size = int(getattr(uploaded_file, "size", 0) or 0)
    if size <= 0:
        raise ValidationError("Uploaded file cannot be empty.")
    if size > limit:
        max_mb = round(limit / (1024 * 1024), 1)
        raise ValidationError(f"File exceeds maximum allowed size of {max_mb} MB.")

    original_name = os.path.basename(getattr(uploaded_file, "name", "") or "file")
    _, ext = os.path.splitext(original_name)
    ext_lower = ext.lower()

    if ext_lower in BLOCKED_DANGEROUS_EXTENSIONS:
        raise ValidationError(f"Executable or script file type '{ext_lower}' is strictly prohibited.")
    if ext_lower not in allowed_extensions:
        allowed_str = ", ".join(sorted(allowed_extensions))
        raise ValidationError(f"Unsupported file type '{ext_lower or 'none'}'. Allowed: {allowed_str}.")

    # Inspect leading header bytes safely without consuming the stream
    head = b""
    try:
        pos = uploaded_file.tell() if hasattr(uploaded_file, "tell") else None
        head = uploaded_file.read(16)
        if hasattr(uploaded_file, "seek"):
            uploaded_file.seek(pos or 0)
    except Exception:
        head = b""

    if ext_lower == ".pdf" and head and not head.startswith(b"%PDF"):
        raise ValidationError("Invalid PDF file signature (%PDF header missing).")
    if ext_lower == ".png" and head and not head.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ValidationError("Invalid PNG image signature.")
    if ext_lower in {".jpg", ".jpeg"} and head and not head.startswith(b"\xff\xd8\xff"):
        raise ValidationError("Invalid JPEG image signature.")

    content_type = getattr(uploaded_file, "content_type", "") or mimetypes.guess_type(original_name)[0] or "application/octet-stream"
    return original_name[:220], size, content_type[:120]


def material_upload_path(instance, filename: str) -> str:
    safe = sanitize_filename(filename)
    dept_code = getattr(getattr(instance, "department", None), "code", "GEN")
    return f"materials/{dept_code}/{uuid.uuid4().hex}_{safe}"


def assignment_attachment_path(instance, filename: str) -> str:
    safe = sanitize_filename(filename)
    dept_code = getattr(getattr(instance, "department", None), "code", "GEN")
    return f"assignments/{dept_code}/{uuid.uuid4().hex}_{safe}"


def submission_upload_path(instance, filename: str) -> str:
    safe = sanitize_filename(filename)
    assign_id = str(getattr(instance, "assignment_id", "unassigned"))
    stu_id = str(getattr(instance, "student_id", "unknown"))
    return f"submissions/{assign_id}/{stu_id}/{uuid.uuid4().hex}_{safe}"
