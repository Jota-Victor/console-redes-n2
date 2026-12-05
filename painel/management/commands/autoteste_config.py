"""Autoteste somente-leitura: lê, pelo agente, o valor em vigor de cada configuração gerenciada."""

from django.core.management.base import BaseCommand, CommandError

from painel import configuracoes
from painel.integracao import agente
from painel.integracao.erros import ErroConsole


class Command(BaseCommand):
    help = "Mostra o valor em vigor de cada configuração gerenciada (nada é alterado)."

    def handle(self, *args, **opcoes):
        falhas = 0
        for parametro, c in configuracoes.CATALOGO.items():
            try:
                valor = agente.chamar("config_ler", parametro=parametro)["valor"]
                self.stdout.write(f"PASS {parametro:38} = {valor} {c['unidade']} (faixa {c['min']}–{c['max']})")
            except ErroConsole as e:
                falhas += 1
                self.stdout.write(self.style.ERROR(f"FALHA {parametro:38} {e.mensagem} [{e.codigo}]"))
        if falhas:
            raise CommandError(f"{falhas} parâmetro(s) sem leitura pelo agente")
