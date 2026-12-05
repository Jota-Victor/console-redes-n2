from django.apps import AppConfig


class PainelConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "painel"

    def ready(self):
        from . import auditoria, configuracoes, limite_login, operacao_servicos, sessao  # noqa: F401  (sinais e executores)
