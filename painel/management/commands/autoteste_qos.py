"""Autoteste do QoS contra o tc real: aplica, confere, confirma, reverte sozinho e remove (T-QOS)."""

import time

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from painel import qos_gestao
from painel.integracao import agente
from painel.integracao.erros import ErroConsole
from painel.models import QosVersao, Tarefa


class _Usuario:
    def __init__(self, nome):
        self.nome = nome

    def get_username(self):
        return self.nome


class Command(BaseCommand):
    help = "Ciclo do QoS: aplicar com janela, confirmar, aplicar de novo e deixar REVERTER sozinho, remover. Muda o tc da rede interna."

    def passo(self, ok, texto):
        self.falhas += 0 if ok else 1
        self.stdout.write(self.style.SUCCESS(f"PASS  {texto}") if ok else self.style.ERROR(f"FALHA {texto}"))
        return ok

    def pedir(self, acao, entrada=None, **kw):
        t, _ = qos_gestao.solicitar(_Usuario("autoteste"), "administrador", acao, entrada, **kw)
        return Tarefa.objects.get(pk=t.pk)

    def handle(self, *args, **opcoes):
        self.falhas = 0
        settings.TAREFAS_EM_SEGUNDO_PLANO = False
        settings.QOS["janela_padrao_s"] = 8  # janela curta só para o teste
        try:
            qos_gestao.garantir_base()
            e = agente.chamar("qos_estado")
            self.passo(e["interface"] is not None, f"interface da rede interna: {e['interface']}")
            t = self.pedir("aplicar", {"preset": "classes", "link_kbit": "20000"})
            self.passo(t.estado == "concluida", f"aplicar 'classes' com janela → tarefa #{t.id} {t.estado}: {t.detalhe}")
            e = agente.chamar("qos_estado")
            self.passo(bool(e["tc"]["raiz_htb"]) and len(e["tc"]["classes"]) >= 4, f"tc: raiz HTB e {len(e['tc']['classes'])} classes instaladas")
            self.passo(e["pendente"] is not None, f"política pendente (restam {e['pendente']['restam_s'] if e['pendente'] else '—'} s)")
            v = qos_gestao.confirmar(_Usuario("autoteste"), "administrador")
            self.passo(v.estado == "atual", f"confirmada: v{v.versao} é a versão em vigor")
            t = self.pedir("aplicar", {"preset": "fila_unica", "link_kbit": "20000"})
            self.passo(t.estado == "concluida", f"aplicar 'fila_unica' (sem confirmar de propósito): {t.detalhe}")
            self.stdout.write("Aguardando a reversão automática (sem confirmação)…")
            time.sleep(settings.QOS["janela_padrao_s"] + 4)
            qos_gestao.sincronizar()
            ult = QosVersao.objects.order_by("-versao").first()
            self.passo(ult.estado == "revertida", f"v{ult.versao} → {ult.estado}: {ult.validacao}")
            atual = qos_gestao.atual()
            e = agente.chamar("qos_estado")
            self.passo(qos_gestao._essencial(e["aplicada"]) == qos_gestao._essencial(atual.config),
                       f"o tc voltou à política da v{atual.versao}")
            t = self.pedir("remover")
            e = agente.chamar("qos_estado")
            self.passo(t.estado == "concluida" and not e["tc"]["raiz_htb"], "remover: sem raiz HTB no tc")
        except ErroConsole as err:
            raise CommandError(f"[{err.codigo}] {err.mensagem}") from err
        if self.falhas:
            raise CommandError(f"{self.falhas} verificação(ões) do QoS falharam")
