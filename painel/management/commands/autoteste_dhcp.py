"""Autoteste do DHCP contra o Kea real: estado do servidor e, com --alterar, o ciclo reserva/parâmetros/restauração."""

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from painel import dhcp_gestao
from painel.integracao import agente
from painel.integracao.erros import ErroConsole
from painel.models import Tarefa

MAC_TESTE = "02:00:00:aa:bb:01"


class _Usuario:
    def __init__(self, nome):
        self.nome = nome

    def get_username(self):
        return self.nome


class Command(BaseCommand):
    help = "Confere o Kea (ativo, UDP/67, arquivo = versão em vigor). Com --alterar, cria/altera/remove uma reserva de teste."

    def add_arguments(self, parser):
        parser.add_argument("--alterar", action="store_true", help="executa o ciclo que MUDA a configuração (cria versões)")

    def passo(self, ok, texto):
        self.falhas += 0 if ok else 1
        self.stdout.write(self.style.SUCCESS(f"PASS  {texto}") if ok else self.style.ERROR(f"FALHA {texto}"))
        return ok

    def pedir(self, acao, entrada=None, **kw):
        t, _ = dhcp_gestao.solicitar(_Usuario("autoteste"), "administrador", acao, entrada, **kw)
        return Tarefa.objects.get(pk=t.pk)

    def handle(self, *args, alterar=False, **opcoes):
        self.falhas = 0
        v = dhcp_gestao.atual()
        if v is None:
            raise CommandError("DHCP não inicializado: execute 'manage.py dhcp_inicializar'")
        try:
            e = agente.chamar("dhcp_estado")
            self.passo(e["ativo"], f"Kea {e['estado']}")
            self.passo(e["escutando_udp67"], "UDP/67 escutando")
            self.passo(e["interface"] is not None, f"interface da rede interna: {e['interface']} (IP {e['servidor']})")
            self.passo(dhcp_gestao._comparavel(e["config"]) == dhcp_gestao._comparavel(v.config),
                       f"arquivo em uso confere com a versão {v.versao}")
            if alterar:
                self.ciclo(v)
        except ErroConsole as err:
            raise CommandError(f"[{err.codigo}] {err.mensagem}") from err
        if self.falhas:
            raise CommandError(f"{self.falhas} verificação(ões) do DHCP falharam")

    def ciclo(self, v):
        settings.TAREFAS_EM_SEGUNDO_PLANO = False
        base = v.versao
        t = self.pedir("criar_reserva", {"mac": MAC_TESTE, "ip": "192.168.100.60", "hostname": "autoteste"})
        self.passo(t.estado == "concluida", f"criar reserva → tarefa #{t.id} {t.estado}: {t.detalhe}")
        r = next(x for x in dhcp_gestao.atual().config["reservas"] if x["mac"] == MAC_TESTE)
        t = self.pedir("alterar_reserva", {"mac": MAC_TESTE, "ip": "192.168.100.61", "hostname": "autoteste"}, id_=r["id"])
        self.passo(t.estado == "concluida", f"alterar reserva → 192.168.100.61: {t.detalhe}")
        for entrada, rotulo in (({"mac": "zz", "ip": "192.168.100.62"}, "MAC inválido"),
                                ({"mac": "02:00:00:aa:bb:02", "ip": "192.168.100.61"}, "IP duplicado"),
                                ({"mac": "02:00:00:aa:bb:03", "ip": "192.168.100.120"}, "IP dentro da faixa dinâmica"),
                                ({"mac": "02:00:00:aa:bb:04", "ip": "192.168.100.10"}, "IP do servidor")):
            try:
                self.pedir("criar_reserva", entrada)
                self.passo(False, f"entrada inválida aceita ({rotulo})")
            except ErroConsole as err:
                self.passo(True, f"recusada antes de aplicar ({rotulo}): [{err.codigo}]")
        r = next(x for x in dhcp_gestao.atual().config["reservas"] if x["mac"] == MAC_TESTE)
        t = self.pedir("remover_reserva", id_=r["id"])
        self.passo(t.estado == "concluida", f"remover reserva: {t.detalhe}")
        t = self.pedir("restaurar", versao=base)
        self.passo(t.estado == "concluida", f"restaurar v{base}: {t.detalhe}")
        self.stdout.write(f"Versão em vigor: v{dhcp_gestao.atual().versao}.")
