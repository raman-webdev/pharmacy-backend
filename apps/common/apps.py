from django.apps import AppConfig


class CommonConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.common"

    def ready(self):
        # Importing registers the OpenAPI auth extension with drf-spectacular.
        from . import schema  # noqa: F401
