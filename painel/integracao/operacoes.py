"""Operações do usuário: cada uma é uma tarefa persistente (solicitada → ... → estado final).

Interface mantida para as views: `with registrar(usuario, tipo, descricao) as op:`.
"""

import logging
import time
from contextlib import contextmanager

from .. import tarefas
from ..models import Tarefa
from .erros import ErroConsole, ResultadoDesconhecido

log = logging.getLogger("painel.operacoes")


class Operacao:
    def __init__(self, tarefa):
        self.tarefa = tarefa
        self._ultima_gravacao = 0.0

    @property
    def id(self):
        return self.tarefa.id

    @property
    def estado(self):
        return self.tarefa.estado

    def atualizar(self, progresso=None, detalhe=None):
        """Progresso muda muitas vezes por segundo (envio de arquivo): grava no máximo a cada 0,5 s."""
        t = self.tarefa
        if progresso is not None:
            t.progresso = round(progresso)
        if detalhe is not None:
            t.detalhe = detalhe[:255]
        agora = time.monotonic()
        if detalhe is not None or progresso in (0, 100) or agora - self._ultima_gravacao >= 0.5:
            t.save(update_fields=["progresso", "detalhe"])
            self._ultima_gravacao = agora

    def finalizar(self, estado, detalhe=""):
        tarefas.encerrar(self.tarefa, estado, detalhe)


@contextmanager
def registrar(usuario, tipo, descricao, recurso=None, exclusivo=False):
    """Grava a tarefa antes de executar. `exclusivo=True` recusa operação concorrente no recurso."""
    t, _ = tarefas.criar(usuario, tipo, recurso or tipo, descricao, exclusivo=exclusivo)
    tarefas.iniciar(t)
    op = Operacao(t)
    try:
        yield op
    except ResultadoDesconhecido as e:
        if t.estado == "em_execucao":
            tarefas.encerrar(t, "resultado_desconhecido", e.mensagem)
        raise
    except ErroConsole as e:
        if t.estado == "em_execucao":
            tarefas.encerrar(t, "falha", e.mensagem)
        raise
    except Exception:
        log.exception("erro inesperado em %s", tipo)
        if t.estado == "em_execucao":
            tarefas.encerrar(t, "falha", "erro interno (consulte o log do serviço)")
        raise
    else:
        if t.estado == "em_execucao":
            tarefas.encerrar(t, "concluida")


def recentes(usuario, limite=15):
    return [tarefas.como_dict(t) for t in Tarefa.objects.filter(usuario=usuario)[:limite]]
