"""Autoteste do DNS contra o BIND real: consultas por UDP e TCP e, com --alterar, o ciclo completo T-DNS-01/02."""

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from painel import dns_gestao
from painel.integracao import dns
from painel.integracao.erros import ErroConsole
from painel.models import Tarefa

NOME = "autoteste"


class _Usuario:
    def __init__(self, nome):
        self.nome = nome

    def get_username(self):
        return self.nome


class Command(BaseCommand):
    help = "Consulta o servidor DNS (UDP e TCP). Com --alterar, cria, altera, restaura e remove um registro de teste."

    def add_arguments(self, parser):
        parser.add_argument("--alterar", action="store_true", help="executa o ciclo que MUDA a zona (cria versões)")

    def passo(self, ok, texto):
        self.falhas += 0 if ok else 1
        self.stdout.write(self.style.SUCCESS(f"PASS  {texto}") if ok else self.style.ERROR(f"FALHA {texto}"))
        return ok

    def consulta(self, nome, tipo, proto="udp"):
        c = settings.DNS
        return dns.consultar(nome, tipo, c["servidor"], c["porta"], proto, c["timeout"])

    def valores(self, nome, tipo, proto="udp"):
        return [i["valor"] for i in self.consulta(nome, tipo, proto)["respostas"]]

    def pedir(self, acao, entrada=None, **kw):
        t, _ = dns_gestao.solicitar(_Usuario("autoteste"), "administrador", acao, entrada, **kw)
        return Tarefa.objects.get(pk=t.pk)

    def handle(self, *args, alterar=False, **opcoes):
        self.falhas = 0
        z = settings.DNS["zona"]
        v = dns_gestao.atual()
        if v is None:
            raise CommandError("DNS não inicializado: execute 'manage.py dns_inicializar'")
        try:
            for proto in ("udp", "tcp"):
                serial = dns.serial_soa(z, settings.DNS["servidor"], settings.DNS["porta"], proto, settings.DNS["timeout"])
                self.passo(serial == v.serial, f"SOA {z} por {proto.upper()}: serial servido {serial}, versão {v.versao} = {v.serial}")
                self.passo(self.valores(f"site.{z}", "A", proto) == ["192.168.100.10"], f"site.{z} A por {proto.upper()}")
            self.passo(bool(self.valores(z, "MX")), f"{z} MX: {', '.join(self.valores(z, 'MX')) or '—'}")
            self.passo(bool(self.valores(f"10.{settings.DNS['reversa']}", "PTR")),
                       f"PTR de 192.168.100.10: {', '.join(self.valores(f'10.{settings.DNS['reversa']}', 'PTR')) or '—'}")
            r = self.consulta(f"inexistente-{NOME}.{z}", "A")
            self.passo(r["rcode"] == "NXDOMAIN" and not r["respostas"], f"nome inexistente → {r['rcode']}")
            if alterar:
                self.ciclo(z)
        except ErroConsole as e:
            raise CommandError(f"[{e.codigo}] {e.mensagem}") from e
        if self.falhas:
            raise CommandError(f"{self.falhas} verificação(ões) do DNS falharam")

    def ciclo(self, z):
        settings.TAREFAS_EM_SEGUNDO_PLANO = False  # espera cada tarefa terminar antes de seguir
        nome, fq = NOME, f"{NOME}.{z}"
        t = self.pedir("criar", {"nome": nome, "tipo": "A", "valor": "192.168.100.90"})
        self.passo(t.estado == "concluida", f"criar {fq} → tarefa #{t.id} {t.estado}: {t.detalhe}")
        self.passo(self.valores(fq, "A") == ["192.168.100.90"] and self.valores(fq, "A", "tcp") == ["192.168.100.90"],
                   f"{fq} responde 192.168.100.90 por UDP e TCP")
        versao_com_90 = dns_gestao.atual().versao
        reg = next(r for r in dns_gestao.atual().registros if r["nome"] == nome)
        t = self.pedir("alterar", {"nome": nome, "tipo": "A", "valor": "192.168.100.91"}, id_=reg["id"])
        self.passo(t.estado == "concluida" and self.valores(fq, "A") == ["192.168.100.91"],
                   f"alterar → {fq} responde {', '.join(self.valores(fq, 'A'))}")
        for entrada, rotulo in (({"nome": nome, "tipo": "A", "valor": "999.1.1.1"}, "IP inválido"),
                                ({"nome": nome, "tipo": "A", "valor": "8.8.8.8"}, "IP fora da rede"),
                                ({"nome": "x y", "tipo": "A", "valor": "192.168.100.92"}, "nome inválido"),
                                ({"nome": "site", "tipo": "A", "valor": "192.168.100.93"}, "nome duplicado")):
            try:
                self.pedir("criar", entrada)
                self.passo(False, f"entrada inválida aceita ({rotulo})")
            except ErroConsole as e:
                self.passo(True, f"entrada recusada antes de aplicar ({rotulo}): [{e.codigo}]")
        t = self.pedir("restaurar", versao=versao_com_90)
        self.passo(t.estado == "concluida" and self.valores(fq, "A") == ["192.168.100.90"],
                   f"restaurar v{versao_com_90} → {fq} volta a {', '.join(self.valores(fq, 'A'))}")
        reg = next(r for r in dns_gestao.atual().registros if r["nome"] == nome)
        t = self.pedir("remover", id_=reg["id"])
        r = self.consulta(fq, "A")
        self.passo(t.estado == "concluida" and r["rcode"] == "NXDOMAIN", f"remover → {fq} {r['rcode']}")
        atual = dns_gestao.atual()
        self.stdout.write(f"Versão em vigor: v{atual.versao}, serial {atual.serial} (o histórico guarda todas as versões).")
