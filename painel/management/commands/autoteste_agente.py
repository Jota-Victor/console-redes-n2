"""Autoteste somente-leitura do agente de controle: ping e estado de cada serviço (nada é alterado)."""

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from painel.integracao import agente
from painel.integracao.erros import ErroConsole


class Command(BaseCommand):
    help = "Verifica se o agente responde e lê o estado real de cada serviço pelo agente."

    def handle(self, *args, **opcoes):
        p = agente.ping()
        if not p["disponivel"]:
            raise CommandError(f"FALHA: agente indisponível ({p.get('erro')}). Veja: systemctl status console-agente")
        self.stdout.write(f"PASS agente v{p['versao']} respondeu em {p['ms']} ms")
        falhas = 0
        for cfg in settings.SERVICOS:
            try:
                d = agente.chamar("status", cfg["chave"])
                self.stdout.write(f"PASS {cfg['chave']:8} {d['unidade']:20} {d['estado']} ({d['subestado']})")
            except ErroConsole as e:
                falhas += 1
                self.stdout.write(self.style.ERROR(f"FALHA {cfg['chave']:8} {e.mensagem} [{e.codigo}]"))
        if falhas:
            raise CommandError(f"{falhas} serviço(s) sem leitura pelo agente")
