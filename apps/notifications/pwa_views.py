"""Public Progressive Web App views serving manifest, root Service Worker, and offline shell."""
from pathlib import Path

from django.conf import settings
from django.http import HttpResponse
from django.shortcuts import render
from django.views.decorators.cache import cache_control


@cache_control(max_age=3600, public=True)
def pwa_manifest_view(request):
    """Serve the Web App Manifest cleanly with standard MIME type."""
    manifest_path = Path(settings.BASE_DIR) / "static" / "manifest.webmanifest"
    content = manifest_path.read_text(encoding="utf-8")
    return HttpResponse(content, content_type="application/manifest+json")


@cache_control(no_cache=True, max_age=0)
def service_worker_view(request):
    """Serve static/sw.js at root scope /sw.js with strict root Service-Worker-Allowed header."""
    sw_path = Path(settings.BASE_DIR) / "static" / "sw.js"
    content = sw_path.read_text(encoding="utf-8")
    resp = HttpResponse(content, content_type="application/javascript")
    resp["Service-Worker-Allowed"] = "/"
    return resp


@cache_control(max_age=3600, public=True)
def offline_fallback_view(request):
    """Render static non-sensitive offline fallback screen."""
    return render(request, "pwa/offline.html")
