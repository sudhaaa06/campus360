"""Web views for Campus360 Announcements and Notifications (Phase 2)."""
from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db.models import Q
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views import View

from apps.notifications.forms import AnnouncementForm, NotificationPreferenceForm
from apps.notifications.models import (
    Announcement,
    Notification,
    NotificationDeliveryLog,
)
from apps.notifications.services import (
    can_create_announcement,
    can_manage_announcement,
    get_or_create_notification_preference,
    publish_announcement_notifications,
    scope_announcements_queryset,
)


class NotificationHubView(View):
    """Unified Announcements & Personal Notifications center with search, sort, and pagination."""

    template_name = "notifications/hub.html"

    def get(self, request):
        user = request.user
        tab = request.GET.get("tab", "announcements")
        query = request.GET.get("q", "").strip()
        category = request.GET.get("category", "").strip()
        sort = request.GET.get("sort", "created_at")
        direction = request.GET.get("dir", "desc")

        # Scoped announcements with search & sorting
        ann_qs = scope_announcements_queryset(user)
        if query:
            ann_qs = ann_qs.filter(Q(title__icontains=query) | Q(content__icontains=query))
        if category:
            ann_qs = ann_qs.filter(category=category)

        sort_map = {
            "title": "title",
            "category": "category",
            "priority": "priority",
            "created_at": "created_at",
        }
        order_field = sort_map.get(sort, "created_at")
        if direction == "asc":
            ann_qs = ann_qs.order_by("-is_pinned", order_field)
        else:
            ann_qs = ann_qs.order_by("-is_pinned", f"-{order_field}")

        ann_paginator = Paginator(ann_qs, 8)
        ann_page = ann_paginator.get_page(request.GET.get("page"))

        # Personal notifications (optimized with delivery log prefetch & event filter)
        notif_filter = request.GET.get("nfilter", "all")
        event_filter = request.GET.get("event_type", "").strip()
        notif_qs = (
            Notification.objects.filter(recipient=user)
            .select_related("announcement")
            .prefetch_related("delivery_logs")
            .order_by("is_read", "-created_at")
        )
        if notif_filter == "unread":
            notif_qs = notif_qs.filter(is_read=False)
        if event_filter:
            notif_qs = notif_qs.filter(event_type=event_filter)
        notif_paginator = Paginator(notif_qs, 10)
        notif_page = notif_paginator.get_page(request.GET.get("npage"))

        # Delivery logs scoped strictly to request.user (or institution-wide for institutional admins)
        logs_qs = NotificationDeliveryLog.objects.select_related("notification", "notification__recipient")
        if not user.is_institutional_admin:
            logs_qs = logs_qs.filter(notification__recipient=user)
        logs_paginator = Paginator(logs_qs, 15)
        logs_page = logs_paginator.get_page(request.GET.get("lpage"))

        return render(
            request,
            self.template_name,
            {
                "active_tab": tab,
                "announcements_page": ann_page,
                "notifications_page": notif_page,
                "delivery_logs_page": logs_page,
                "unread_count": Notification.objects.filter(recipient=user, is_read=False).count(),
                "can_publish": can_create_announcement(user),
                "category_choices": Announcement.Category.choices,
                "event_type_choices": Notification.EventType.choices,
                "selected_category": category,
                "selected_event_type": event_filter,
                "search_query": query,
                "current_sort": sort,
                "current_dir": direction,
                "notif_filter": notif_filter,
            },
        )


class AnnouncementCreateView(View):
    """Create a new announcement and automatically dispatch notifications."""

    template_name = "notifications/announcement_form.html"

    def dispatch(self, request, *args, **kwargs):
        if request.user.is_authenticated and not can_create_announcement(request.user):
            raise PermissionDenied("Your role is not permitted to publish announcements.")
        return super().dispatch(request, *args, **kwargs)

    def get(self, request):
        form = AnnouncementForm(actor=request.user)
        return render(request, self.template_name, {"form": form, "is_edit": False})

    def post(self, request):
        form = AnnouncementForm(request.POST, actor=request.user)
        if not form.is_valid():
            messages.error(request, "Please review the highlighted announcement fields.")
            return render(request, self.template_name, {"form": form, "is_edit": False}, status=400)

        announcement = form.save(commit=False)
        announcement.author = request.user
        announcement.save()
        dispatched = publish_announcement_notifications(announcement)
        messages.success(
            request,
            f"Announcement published ({dispatched} recipient notification{'s' if dispatched != 1 else ''} dispatched).",
        )
        return redirect("notifications:index")


class AnnouncementUpdateView(View):
    """Update an announcement owned by the author or managed by an institutional admin."""

    template_name = "notifications/announcement_form.html"

    def get_announcement(self, request, pk):
        announcement = get_object_or_404(Announcement, pk=pk)
        if not can_manage_announcement(request.user, announcement):
            raise PermissionDenied("You do not have permission to edit this announcement.")
        return announcement

    def get(self, request, pk):
        announcement = self.get_announcement(request, pk)
        form = AnnouncementForm(instance=announcement, actor=request.user)
        return render(request, self.template_name, {"form": form, "announcement": announcement, "is_edit": True})

    def post(self, request, pk):
        announcement = self.get_announcement(request, pk)
        form = AnnouncementForm(request.POST, instance=announcement, actor=request.user)
        if not form.is_valid():
            messages.error(request, "Please correct the highlighted announcement fields.")
            return render(
                request,
                self.template_name,
                {"form": form, "announcement": announcement, "is_edit": True},
                status=400,
            )
        updated = form.save()
        publish_announcement_notifications(updated)
        messages.success(request, "Announcement updated successfully.")
        return redirect("notifications:index")


class AnnouncementDeleteView(View):
    """POST-only announcement deletion (paired with UI confirmation dialog)."""

    http_method_names = ["post"]

    def post(self, request, pk):
        announcement = get_object_or_404(Announcement, pk=pk)
        if not can_manage_announcement(request.user, announcement):
            raise PermissionDenied("You do not have permission to delete this announcement.")
        title = announcement.title
        announcement.delete()
        messages.info(request, f"Announcement '{title}' has been deleted.")
        return redirect("notifications:index")


class NotificationMarkReadView(View):
    """POST-only endpoint to mark a single notification owned by request.user as read."""

    http_method_names = ["post"]

    def post(self, request, pk):
        notification = get_object_or_404(Notification, pk=pk)
        if notification.recipient_id != request.user.pk:
            raise PermissionDenied("You cannot modify another user's notification.")
        notification.mark_as_read()
        if request.headers.get("x-requested-with") == "XMLHttpRequest":
            unread_count = Notification.objects.filter(recipient=request.user, is_read=False).count()
            return JsonResponse({"ok": True, "unread_count": unread_count})
        messages.success(request, "Notification marked as read.")
        next_url = request.POST.get("next") or ""
        if next_url.startswith("/"):
            return redirect(next_url)
        return redirect("notifications:index")


class NotificationMarkAllReadView(View):
    """POST-only endpoint to mark all unread notifications for request.user as read."""

    http_method_names = ["post"]

    def post(self, request):
        updated = Notification.objects.filter(recipient=request.user, is_read=False).update(
            is_read=True,
            read_at=timezone.now(),
        )
        if request.headers.get("x-requested-with") == "XMLHttpRequest":
            return JsonResponse({"ok": True, "updated": updated, "unread_count": 0})
        messages.success(request, f"Marked {updated} notification{'s' if updated != 1 else ''} as read.")
        next_url = request.POST.get("next") or ""
        if next_url.startswith("/"):
            return redirect(next_url)
        return redirect("notifications:index")


class NotificationPreferencesView(View):
    """Manage multi-channel notification delivery and muted event preferences."""

    template_name = "notifications/preferences.html"

    def get(self, request):
        pref = get_or_create_notification_preference(request.user)
        form = NotificationPreferenceForm(instance=pref)
        return render(request, self.template_name, {"form": form, "preference": pref})

    def post(self, request):
        pref = get_or_create_notification_preference(request.user)
        form = NotificationPreferenceForm(request.POST, instance=pref)
        if form.is_valid():
            form.save()
            messages.success(request, "Notification preferences saved successfully.")
            return redirect("notifications:preferences")
        messages.error(request, "Please review the highlighted preference fields.")
        return render(request, self.template_name, {"form": form, "preference": pref}, status=400)

