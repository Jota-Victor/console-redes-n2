from django.apps import AppConfig


class PainelConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "painel"

    def ready(self):
        from . import (auditoria, configuracoes, dhcp_gestao, dns_gestao, lab_gestao, limite_login,  # noqa: F401  (sinais e executores)
                       operacao_servicos, qos_gestao, sessao)
