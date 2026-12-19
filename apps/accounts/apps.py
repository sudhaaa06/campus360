from django.apps import AppConfig


class AccountsConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.accounts"
    label = "accounts"
    verbose_name = "Accounts & Authentication"

    def ready(self):
        try:
            from campus360.firebase_client import validate_firebase_config

            validate_firebase_config(log_warnings=True)
        except Exception:
            # Startup diagnostics must never block management commands or app boot.
            pass
