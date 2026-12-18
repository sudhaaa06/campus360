"""DRF API views for Campus360 user management and activity audit (open access)."""
from django.shortcuts import get_object_or_404
from rest_framework import generics, status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.models import User
from apps.accounts.permissions import CanManageUserAccount, IsInstitutionalAdmin
from apps.accounts.scoping import can_manage_user, scope_login_activity_queryset
from apps.accounts.search import execute_scoped_search
from apps.accounts.serializers import (
    InstitutionalUserCreateSerializer,
    LoginActivitySerializer,
    UserSerializer,
)


class APICurrentUserView(APIView):
    """Return the authenticated institutional user profile."""

    permission_classes = [IsAuthenticated]

    def get(self, request):
        return Response(UserSerializer(request.user).data)


class APIUserListCreateView(generics.ListCreateAPIView):
    """Admin-only list and creation of institutional user accounts."""

    permission_classes = [IsInstitutionalAdmin]
    queryset = User.objects.all().order_by("-created_at")

    def get_serializer_class(self):
        if self.request.method == "POST":
            return InstitutionalUserCreateSerializer
        return UserSerializer


class APIUserDetailView(generics.RetrieveUpdateAPIView):
    """Admin-only user detail and activation/deactivation endpoint."""

    permission_classes = [CanManageUserAccount]
    queryset = User.objects.all()
    serializer_class = UserSerializer
    lookup_field = "pk"

    def patch(self, request, *args, **kwargs):
        target = self.get_object()
        if request.user and getattr(request.user, "is_authenticated", False) and not can_manage_user(request.user, target):
            return Response(
                {"detail": "Cannot modify your own account or a higher-privilege account."},
                status=status.HTTP_403_FORBIDDEN,
            )
        return super().patch(request, *args, **kwargs)


class APIUserToggleActiveView(APIView):
    """Toggle active status for a user account (Super Admin / College Admin only)."""

    permission_classes = [IsInstitutionalAdmin]

    def post(self, request, pk):
        target = get_object_or_404(User, pk=pk)
        if request.user and getattr(request.user, "is_authenticated", False) and not can_manage_user(request.user, target):
            return Response(
                {"detail": "Cannot modify your own account or a higher-privilege account."},
                status=status.HTTP_403_FORBIDDEN,
            )
        target.is_active = not target.is_active
        target.save(update_fields=["is_active", "updated_at"])
        return Response(UserSerializer(target).data, status=status.HTTP_200_OK)


class APILoginActivityListView(generics.ListAPIView):
    """Role-scoped LoginActivity audit log endpoint."""

    permission_classes = [IsAuthenticated]
    serializer_class = LoginActivitySerializer

    def get_queryset(self):
        return scope_login_activity_queryset(self.request.user)


class APIGlobalSearchView(APIView):
    """Permission-filtered live global search endpoint."""

    permission_classes = [IsAuthenticated]

    def get(self, request):
        query = request.query_params.get("q", "")
        return Response(execute_scoped_search(request.user, query, limit_per_group=5))
