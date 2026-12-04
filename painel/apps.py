from django.apps import AppConfig


class PainelConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "painel"

    def ready(self):
        from . import auditoria, operacao_servicos  # noqa: F401  (sinais de login e executores de serviço)
