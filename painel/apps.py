from django.apps import AppConfig


class PainelConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "painel"

    def ready(self):
        from . import auditoria, configuracoes, operacao_servicos  # noqa: F401  (sinais e executores de tarefas)
