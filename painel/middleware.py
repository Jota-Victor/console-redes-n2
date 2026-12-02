"""Identificador de correlação: um por requisição, gerado no servidor (nunca aceito do cliente)."""

import uuid


class CorrelacaoMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        request.correlacao = uuid.uuid4().hex
        resposta = self.get_response(request)
        resposta["X-Correlation-ID"] = request.correlacao
        return resposta
