"""Template context processors for the unified 12-group Campus360 sidebar navigation & notifications."""
from django.conf import settings
from django.core.cache import cache
from django.urls import reverse

from apps.academics.models import AcademicYear, Semester
from apps.accounts.models import User
from apps.notifications.models import Notification


def _mark_active(items: list[dict], path: str, full_path: str) -> tuple[list[dict], bool]:
    """Attach active state onto sub-items, matching query-specific links first."""
    group_active = False
    for item in items:
        match_full = item.get("match_full")
        match_prefix = item.get("match", "")
        if match_full:
            is_item_active = match_full in full_path
        else:
            is_item_active = bool(match_prefix and path.startswith(match_prefix))
            # Avoid marking plain URL active when a sibling claims a specific query variant
            if is_item_active and item.get("exclude_query") and item["exclude_query"] in full_path:
                is_item_active = False
        item["active"] = is_item_active
        if is_item_active:
            group_active = True
    return items, group_active


def campus360_navigation(request) -> dict:
    """Provide the permission-filtered 12-group expandable sidebar, notifications, and active term."""
    user = getattr(request, "user", None)
    open_access_mode = bool(getattr(settings, "OPEN_ACCESS_MODE", False))
    if not user or not user.is_authenticated:
        return {
            "nav_groups": [],
            "nav_sections": [],
            "current_academic_year": None,
            "current_semester": None,
            "unread_notifications_count": 0,
            "header_notifications": [],
            "open_access_mode": open_access_mode,
        }

    path = request.path or ""
    full_path = request.get_full_path() or path

    is_admin = bool(user.is_institutional_admin)
    is_hod = user.role == User.Role.HOD
    is_faculty = user.role == User.Role.FACULTY
    is_student = user.role == User.Role.STUDENT
    is_placement = user.role == User.Role.PLACEMENT_OFFICER
    is_staff = is_admin or is_hod or is_faculty

    if user.role == User.Role.PARENT:
        dashboard_url = reverse("students:list")
    else:
        dashboard_url = reverse("accounts:dashboard_role", kwargs={"role_slug": user.dashboard_slug})

    unread_count = Notification.objects.filter(recipient=user, is_read=False).count()
    header_notifications = list(Notification.objects.filter(recipient=user).order_by("-created_at")[:5])

    nav_groups: list[dict] = []

    def add_group(key: str, label: str, icon: str, items: list[dict], *, direct_url: str | None = None, count_badge: int = 0):
        if direct_url:
            active = path.startswith(direct_url)
            nav_groups.append({
                "key": key,
                "label": label,
                "icon": icon,
                "direct_url": direct_url,
                "items": [],
                "is_active": active,
                "count_badge": count_badge,
            })
            return
        if not items:
            return
        marked_items, active = _mark_active(items, path, full_path)
        nav_groups.append({
            "key": key,
            "label": label,
            "icon": icon,
            "direct_url": None,
            "items": marked_items,
            "is_active": active,
            "count_badge": count_badge,
        })

    # 1. Dashboard
    add_group(
        "dashboard",
        "Dashboard",
        "layout-dashboard",
        [
            {"label": "Overview", "url": dashboard_url, "match": "/auth/dashboard/"},
            {"label": "Analytics", "url": reverse("analytics:overview"), "match": "/analytics/"},
        ],
    )

    # 2. People
    people_items = []
    if is_admin or is_hod or is_faculty or is_placement:
        people_items.append({"label": "Students", "url": reverse("students:list"), "match": "/students/"})
    if not is_placement:
        people_items.append({"label": "Faculty", "url": reverse("faculty:list"), "match": "/faculty/"})
    add_group("people", "People", "users", people_items)

    # 3. Academics
    acad_overview = reverse("academics:overview")
    add_group(
        "academics",
        "Academics",
        "building-2",
        [
            {"label": "Departments", "url": f"{acad_overview}#departments", "match": "/academics/", "match_full": "/academics/#departments"},
            {"label": "Courses", "url": f"{acad_overview}#courses", "match": "/academics/", "match_full": "/academics/#courses"},
            {"label": "Subjects", "url": f"{acad_overview}#subjects", "match": "/academics/", "match_full": "/academics/#subjects"},
            {"label": "Semester", "url": f"{acad_overview}#semester", "match": "/academics/", "match_full": "/academics/#semester"},
            {"label": "Timetable", "url": reverse("academics:timetable"), "match": "/academics/timetable/"},
        ],
    )
    # Mark Academics active on /academics/ root or detail routes even without hash
    if path.startswith("/academics/") and not path.startswith("/academics/timetable/"):
        for g in nav_groups:
            if g["key"] == "academics":
                g["is_active"] = True
                if g["items"]:
                    g["items"][0]["active"] = True

    # 4. Attendance
    att_items = []
    if is_staff:
        att_items.append({"label": "Mark Attendance", "url": reverse("attendance:take"), "match": "/attendance/take/"})
        att_items.append({"label": "QR Attendance", "url": reverse("attendance:qr_start"), "match": "/attendance/qr/"})
        att_items.append({
            "label": "Attendance Reports",
            "url": reverse("attendance:admin_dashboard") if (is_admin or is_hod) else reverse("attendance:history"),
            "match": "/attendance/admin/" if (is_admin or is_hod) else "/attendance/history/",
        })
    elif is_student:
        att_items.append({"label": "Attendance Reports", "url": reverse("attendance:student_dashboard"), "match": "/attendance/my/"})
        att_items.append({"label": "QR Attendance", "url": reverse("attendance:qr_scan"), "match": "/attendance/qr/"})
    if is_admin or is_hod or is_placement:
        att_items.append({"label": "Attendance Shortage", "url": reverse("attendance:shortage"), "match": "/attendance/shortage/"})
    elif is_student or is_faculty:
        att_items.append({"label": "Attendance Shortage", "url": reverse("attendance:calculator"), "match": "/attendance/calculator/"})
    add_group("attendance", "Attendance", "calendar-check", att_items)

    # 5. Examinations
    exam_items = []
    if is_staff:
        exam_items.append({"label": "Internal Marks", "url": reverse("examinations:list"), "match": "/examinations/list/"})
        exam_items.append({
            "label": "Semester Results",
            "url": reverse("examinations:hod_dashboard") if (is_admin or is_hod) else reverse("examinations:list"),
            "match": "/examinations/hod/" if (is_admin or is_hod) else "/examinations/list/",
        })
        exam_items.append({"label": "GPA and CGPA", "url": reverse("examinations:gpa_calculator"), "match": "/examinations/gpa-calculator/"})
    elif is_student:
        exam_items.append({"label": "Internal Marks", "url": reverse("examinations:student_results"), "match": "/examinations/my-results/"})
        exam_items.append({"label": "Semester Results", "url": reverse("examinations:student_results"), "match": "/examinations/student/"})
        exam_items.append({"label": "GPA and CGPA", "url": reverse("examinations:gpa_calculator"), "match": "/examinations/gpa-calculator/"})
    add_group("examinations", "Examinations", "file-spreadsheet", exam_items)

    # 6. Assignments
    if not is_placement:
        add_group(
            "assignments",
            "Assignments",
            "clipboard-list",
            [
                {"label": "Assignments", "url": reverse("assignments:list"), "match": "/assignments/list/"},
                {"label": "Study Materials", "url": reverse("assignments:materials"), "match": "/assignments/materials/"},
                {"label": "Submissions", "url": reverse("assignments:list"), "match": "/assignments/"},
            ],
        )

    # 7. Requests
    if not is_placement:
        add_group(
            "requests",
            "Requests",
            "inbox",
            [
                {"label": "Leave Management", "url": reverse("attendance:leave_list"), "match": "/attendance/leaves/"},
                {"label": "Campus Complaints", "url": reverse("complaints:list"), "match": "/complaints/"},
            ],
        )

    # 8. Finance
    if is_admin or is_hod or is_student:
        fees_accounts_url = reverse("fees:accounts")
        fee_items = []
        if is_admin:
            fee_items.append({"label": "Fee Structure", "url": reverse("fees:structures"), "match": "/fees/structures/"})
        elif is_student:
            fee_items.append({"label": "Fee Structure", "url": fees_accounts_url, "match": "/fees/accounts/", "exclude_query": "status=OVERDUE"})
        fee_items.append({
            "label": "Payment History",
            "url": reverse("fees:admin_dashboard") if (is_admin or is_hod) else fees_accounts_url,
            "match": "/fees/admin/" if (is_admin or is_hod) else "/fees/accounts/",
            "exclude_query": "status=OVERDUE",
        })
        fee_items.append({
            "label": "Outstanding Fees",
            "url": f"{fees_accounts_url}?status=OVERDUE",
            "match_full": "status=OVERDUE",
        })
        add_group("finance", "Finance", "wallet", fee_items)

    # 9. Placements
    if is_admin or is_hod or is_placement or is_student:
        if is_student:
            plc_url = reverse("placements:student_portal")
            add_group(
                "placements",
                "Placements",
                "briefcase",
                [
                    {"label": "Companies", "url": plc_url, "match": "/placements/student/"},
                    {"label": "Eligibility Checker", "url": f"{plc_url}#eligibility", "match_full": "/placements/student/#eligibility"},
                    {"label": "Applications", "url": f"{plc_url}#applications", "match_full": "/placements/student/#applications"},
                ],
            )
            if path.startswith("/placements/"):
                for g in nav_groups:
                    if g["key"] == "placements":
                        g["is_active"] = True
        else:
            companies_url = reverse("placements:companies") if (is_admin or is_placement) else reverse("placements:officer_dashboard")
            add_group(
                "placements",
                "Placements",
                "briefcase",
                [
                    {"label": "Companies", "url": companies_url, "match": "/placements/companies/" if (is_admin or is_placement) else "/placements/officer/"},
                    {"label": "Eligibility Checker", "url": reverse("placements:officer_dashboard"), "match": "/placements/officer/"},
                    {"label": "Applications", "url": reverse("placements:officer_dashboard"), "match": "/placements/drives/"},
                ],
            )

    # 10. Communication
    notif_url = reverse("notifications:index")
    add_group(
        "communication",
        "Communication",
        "megaphone",
        [
            {"label": "Announcements", "url": notif_url, "match": "/notifications/", "exclude_query": "tab=notifications"},
            {"label": "Notifications", "url": f"{notif_url}?tab=notifications", "match_full": "tab=notifications"},
        ],
        count_badge=unread_count,
    )

    # 11. AI Assistant (Centralized Workspace)
    add_group("ai_assistant", "AI Assistant", "sparkles", [], direct_url=reverse("ai_assistant:workspace"))

    # 12. Settings
    settings_items = [
        {"label": "My Profile", "url": reverse("accounts:profile"), "match": "/auth/profile/"},
    ]
    if is_admin:
        settings_items.append({"label": "User Management", "url": reverse("accounts:user_list"), "match": "/auth/users/"})
    settings_items.append({"label": "Permissions", "url": reverse("accounts:permissions"), "match": "/auth/permissions/"})
    if is_admin:
        settings_items.append({"label": "Audit Logs", "url": reverse("accounts:audit_logs"), "match": "/auth/audit-logs/"})
        settings_items.append({"label": "System Settings", "url": reverse("accounts:system_settings"), "match": "/auth/system-settings/"})
    else:
        settings_items.append({"label": "Audit Logs", "url": reverse("accounts:login_activity"), "match": "/auth/activity/"})
    add_group("settings", "Settings", "settings", settings_items)

    term_ctx = cache.get("campus360:nav:active_term")
    if term_ctx is None:
        term_ctx = {
            "current_academic_year": AcademicYear.objects.filter(is_current=True).first(),
            "current_semester": Semester.objects.select_related("academic_year").filter(is_current=True).first(),
        }
        cache.set("campus360:nav:active_term", term_ctx, timeout=180)

    # Preserve nav_sections alias for compatibility with existing navigation audit tests
    nav_sections = [
        {
            "title": grp["label"],
            "items": [{"label": grp["label"], "url": grp["direct_url"], "icon": grp["icon"], "match": grp["direct_url"]}]
            if grp["direct_url"]
            else grp["items"],
        }
        for grp in nav_groups
    ]

    return {
        "nav_groups": nav_groups,
        "nav_sections": nav_sections,
        "current_academic_year": term_ctx["current_academic_year"],
        "current_semester": term_ctx["current_semester"],
        "unread_notifications_count": unread_count,
        "header_notifications": header_notifications,
        "open_access_mode": open_access_mode,
    }
