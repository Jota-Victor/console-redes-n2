from django.core.management.base import BaseCommand, CommandError

from painel import dns_gestao
from painel.integracao.erros import ErroConsole


class Command(BaseCommand):
    help = "Aplica a zona inicial do laboratório (versão 1 do DNS) e confirma por consulta ao servidor."

    def handle(self, *args, **opcoes):
        try:
            v = dns_gestao.inicializar()
        except ErroConsole as e:
            raise CommandError(f"[{e.codigo}] {e.mensagem}") from e
        if v is None:
            self.stdout.write("DNS já inicializado: nada a fazer.")
        else:
            self.stdout.write(f"DNS inicializado: versão {v.versao}, serial {v.serial}, {len(v.registros)} registros.")
