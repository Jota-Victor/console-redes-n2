from django.apps import AppConfig


class PainelConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "painel"

    def ready(self):
        from . import auditoria  # noqa: F401  (registra os sinais de login/logout)
