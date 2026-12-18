"""DRF API view returning live role-scoped analytics counts and chart series."""
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.analytics.views import build_analytics_payload


class APIAnalyticsSummaryView(APIView):
    """Return live role-scoped institutional metrics."""

    permission_classes = [IsAuthenticated]

    def get(self, request):
        return Response(build_analytics_payload(request.user))
