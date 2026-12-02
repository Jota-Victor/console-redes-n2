"""Verifica, no banco real, o ciclo de uma tarefa em segundo plano e a recusa de concorrência."""

import time

from django.core.management.base import BaseCommand, CommandError

from painel import tarefas
from painel.integracao.erros import ErroConsole


def _executor_lento(t):
    for pct in (25, 50, 75):
        time.sleep(0.4)
        tarefas.atualizar(t, progresso=pct, detalhe=f"passo {pct}%")
    return {"detalhe": "autoteste concluído"}


class Command(BaseCommand):
    help = "Autoteste do executor de tarefas (usa o banco configurado; deixa o registro como evidência)."

    def handle(self, *args, **opcoes):
        tarefas.EXECUTORES["teste.autoteste"] = _executor_lento
        t, _ = tarefas.solicitar("autoteste", "teste.autoteste", "autoteste", "Autoteste do executor")
        self.stdout.write(f"tarefa #{t.id} solicitada (estado: {t.estado})")
        try:
            tarefas.solicitar("autoteste", "teste.autoteste", "autoteste", "Segunda, concorrente")
            raise CommandError("FALHA: a segunda tarefa no mesmo recurso deveria ser recusada")
        except ErroConsole as e:
            self.stdout.write(f"PASS concorrência recusada ({e.codigo})")
        limite = time.time() + 20
        while time.time() < limite:
            t.refresh_from_db()
            if t.estado in tarefas.FINAIS:
                break
            time.sleep(0.2)
        if t.estado != "concluida" or (t.duracao_ms or 0) < 1000:
            raise CommandError(f"FALHA: estado={t.estado} duracao={t.duracao_ms} ms")
        self.stdout.write(self.style.SUCCESS(f"PASS tarefa #{t.id} concluída em {t.duracao_ms} ms"))
