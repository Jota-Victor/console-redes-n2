from django.core.management.base import BaseCommand, CommandError

from painel import lab_gestao
from painel.integracao.erros import ErroConsole


class Command(BaseCommand):
    help = "Compara o banco com o host (VM sumiu, desligou por fora) e marca instâncias órfãs após reinício."

    def handle(self, *args, **opcoes):
        try:
            n = lab_gestao.sincronizar(forcar=True)
        except ErroConsole as e:
            raise CommandError(f"[{e.codigo}] {e.mensagem}") from e
        o = lab_gestao.reconciliar_orfas()
        self.stdout.write(f"{n} instância(s) divergente(s) do host; {o} órfã(s) marcada(s).")
