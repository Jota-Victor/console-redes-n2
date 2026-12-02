"""Identificador de correlação: um por requisição, gerado no servidor (nunca aceito do cliente)."""

import uuid
from contextvars import ContextVar

# Permite que tarefas e auditoria compartilhem o mesmo identificador sem receber o request.
correlacao_atual = ContextVar("correlacao_atual", default="")


class CorrelacaoMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        request.correlacao = uuid.uuid4().hex
        marca = correlacao_atual.set(request.correlacao)
        try:
            resposta = self.get_response(request)
        finally:
            correlacao_atual.reset(marca)
        resposta["X-Correlation-ID"] = request.correlacao
        return resposta
