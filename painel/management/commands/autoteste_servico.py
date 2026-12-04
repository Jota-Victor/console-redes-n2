"""Executa UMA ação de serviço pelo caminho completo (tarefa, agente, verificação) e mostra o resultado."""

import time

from django.core.management.base import BaseCommand, CommandError

from painel import operacao_servicos, tarefas
from painel.integracao.erros import ErroConsole


class _Usuario:  # só precisa do nome: o autoteste não passa por login
    def get_username(self):
        return "autoteste"


class Command(BaseCommand):
    help = "Uso: autoteste_servico <chave> <iniciar|parar|reiniciar>"

    def add_arguments(self, parser):
        parser.add_argument("chave")
        parser.add_argument("acao", choices=list(operacao_servicos.ACOES))

    def handle(self, *args, chave, acao, **opcoes):
        try:
            t, _ = operacao_servicos.solicitar(_Usuario(), "autoteste", chave, acao)
        except ErroConsole as e:
            raise CommandError(f"recusada: {e.mensagem} [{e.codigo}]")
        self.stdout.write(f"tarefa #{t.id} solicitada: {acao} {chave}")
        limite, visto = time.time() + 90, None
        while time.time() < limite:
            t.refresh_from_db()
            if (t.estado, t.progresso) != visto:
                visto = (t.estado, t.progresso)
                self.stdout.write(f"  {t.estado:24} {t.progresso if t.progresso is not None else '-':>4}%  {t.detalhe}")
            if t.estado in tarefas.FINAIS:
                break
            time.sleep(0.5)
        if t.estado != "concluida":
            raise CommandError(f"FALHA: {t.estado}: {t.detalhe}")
        self.stdout.write(self.style.SUCCESS(f"PASS #{t.id} concluída em {t.duracao_ms} ms: {t.detalhe}"))
