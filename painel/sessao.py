"""Expiração de sessão: por inatividade e absoluta.

Atualizações automáticas da tela (a cada poucos segundos) NÃO contam como atividade; senão uma
tela esquecida aberta manteria a sessão viva para sempre.
"""

import time

from django.conf import settings
from django.contrib.auth.models import AnonymousUser
from django.contrib.auth.signals import user_logged_in
from django.dispatch import receiver

from . import auditoria

ATUALIZACAO_AUTOMATICA = {"/api/visao-geral/", "/api/operacoes/", "/api/agente/", "/api/tarefas/"}


@receiver(user_logged_in)
def _iniciar(sender, request, user, **kwargs):
    if request is not None and hasattr(request, "session"):
        agora = time.time()
        request.session["sessao_inicio"] = agora
        request.session["sessao_atividade"] = agora


class ExpiracaoSessaoMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.user.is_authenticated:
            agora, s = time.time(), request.session
            inicio = s.get("sessao_inicio")
            if inicio is None:  # sessão anterior a este recurso: conta a partir de agora
                s["sessao_inicio"] = s["sessao_atividade"] = inicio = agora
            motivo = None
            if agora - inicio > settings.SESSAO_ABSOLUTA_S:
                motivo = "tempo máximo da sessão"
            elif agora - s.get("sessao_atividade", inicio) > settings.SESSAO_OCIOSA_S:
                motivo = "inatividade"
            if motivo:
                auditoria.registrar(request, "sessao", "expirar", "sucesso", f"sessão expirada por {motivo}")
                s.flush()
                request.user = AnonymousUser()  # a ação pendente NÃO é executada: o decorador manda ao login
            elif not (request.method == "GET" and request.path in ATUALIZACAO_AUTOMATICA):
                s["sessao_atividade"] = agora
        return self.get_response(request)
