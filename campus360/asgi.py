"""ASGI & Django Channels configuration supporting HTTP and authenticated WebSocket connections."""
import os

from django.core.asgi import get_asgi_application

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "campus360.settings")

django_asgi_app = get_asgi_application()

try:
    from channels.auth import AuthMiddlewareStack  # noqa: E402
    from channels.routing import ProtocolTypeRouter, URLRouter  # noqa: E402
    from channels.security.websocket import AllowedHostsOriginValidator  # noqa: E402

    from apps.notifications.routing import websocket_urlpatterns  # noqa: E402

    application = ProtocolTypeRouter(
        {
            "http": django_asgi_app,
            "websocket": AllowedHostsOriginValidator(
                AuthMiddlewareStack(URLRouter(websocket_urlpatterns))
            ),
        }
    )
except ImportError:
    application = django_asgi_app

app = application
