"""Iniciar, parar e reiniciar serviços: tarefa com verificação posterior e reconciliação.

Fluxo: lê o estado antes → pede a ação ao agente → consulta de novo o estado (e a porta) antes de
declarar sucesso. Se a resposta do agente se perder, a tarefa fica como "resultado desconhecido".
"""

import re
import time

from django.conf import settings

from . import auditoria, tarefas
from .integracao import agente, servicos
from .integracao.erros import ErroConsole, ResultadoDesconhecido

ACOES = {
    "iniciar": {"op": "start", "esperado": "active"},
    "parar": {"op": "stop", "esperado": "inactive"},
    "reiniciar": {"op": "restart", "esperado": "active"},
}
CHAVE_IDEM = re.compile(r"^[A-Za-z0-9_-]{8,64}$")
PRAZO_ESTADO_S = 15
PRAZO_PORTA_S = 10


def configuracao(chave):
    return next((s for s in settings.SERVICOS if s["chave"] == chave), None)


def solicitar(usuario, perfil, chave, acao, idem=""):
    cfg = configuracao(chave)
    if cfg is None:
        raise ErroConsole("Serviço desconhecido.", "nao_encontrado_servico")
    if acao not in ACOES:
        raise ErroConsole("Ação inválida: use iniciar, parar ou reiniciar.", "acao_invalida")
    t, criada = tarefas.solicitar(
        usuario.get_username(), f"servico.{acao}", f"servico:{chave}", f"{acao} {cfg['rotulo']}",
        {"servico": chave, "acao": acao, "esperado": ACOES[acao]["esperado"], "perfil": perfil},
        exclusivo=True, chave=idem if CHAVE_IDEM.match(idem or "") else "",
    )
    return t, criada


def _aguardar_estado(chave, esperado):
    """Consulta o estado real até ele ser o esperado ou o prazo acabar. Retorna o último lido."""
    limite, ultimo = time.monotonic() + PRAZO_ESTADO_S, None
    while True:
        try:
            ultimo = agente.chamar("status", chave)["estado"]
        except ErroConsole as e:
            raise ResultadoDesconhecido(
                f"A ação foi enviada, mas não foi possível verificar o estado depois ({e.codigo}). Reconcilie antes de repetir."
            ) from e
        if ultimo == esperado or time.monotonic() >= limite:
            return ultimo
        time.sleep(1)


def _testar_porta(cfg, deve_responder):
    limite = time.monotonic() + (PRAZO_PORTA_S if deve_responder else 0)
    while True:
        r = servicos.teste_protocolo(settings.SERVIDOR["ip"], cfg["porta"], cfg["proto"])
        if r["ok"] == deve_responder or time.monotonic() >= limite:
            return r
        time.sleep(1)


def _rodar(t, acao):
    p = t.parametros
    chave, esperado, cfg = p["servico"], p["esperado"], configuracao(p["servico"])
    antes = agente.chamar("status", chave)["estado"]
    tarefas.atualizar(t, 20, f"estado antes: {antes}")
    agente.chamar(ACOES[acao]["op"], chave, mutante=True)
    tarefas.atualizar(t, 60, "ação executada; verificando o estado real")
    depois = _aguardar_estado(chave, esperado)
    if depois != esperado:
        raise ErroConsole(f"A ação foi enviada, mas o serviço está '{depois}' (esperado '{esperado}').", "verificacao")
    porta = _testar_porta(cfg, deve_responder=(esperado == "active"))
    if esperado == "active" and not porta["ok"]:
        raise ErroConsole(
            f"O serviço está ativo no systemd, mas a porta {cfg['porta']} não respondeu como {cfg['proto'].upper()}.",
            "saude",
        )
    aviso = " (a porta ainda responde: confira outro processo)" if esperado == "inactive" and porta["ok"] else ""
    return {
        "detalhe": f"{antes} → {depois}; porta {cfg['porta']} {'responde' if porta['ok'] else 'não responde'}{aviso}",
        "antes": antes, "depois": depois, "porta": porta["ok"], "banner": porta.get("banner", ""),
    }


def _auditar(t, resultado, detalhe, diferenca=None):
    """Segundo evento de auditoria, gravado quando a tarefa termina (o primeiro é o pedido)."""
    auditoria.registrar(
        None, "servico", t.parametros["acao"], resultado, detalhe, diferenca,
        usuario=t.usuario, perfil=t.parametros.get("perfil", "-"), correlacao=t.correlacao,
    )


def _executor(acao):
    def executar(t):
        try:
            r = _rodar(t, acao)
        except ResultadoDesconhecido as e:
            _auditar(t, "falha", f"tarefa #{t.id}: resultado desconhecido")
            raise e
        except ErroConsole as e:
            _auditar(t, "falha", f"tarefa #{t.id} [{e.codigo}]")
            raise
        _auditar(t, "sucesso", f"tarefa #{t.id}", {"estado": {"de": r["antes"], "para": r["depois"]}})
        return r

    return executar


for _acao in ACOES:
    tarefas.EXECUTORES[f"servico.{_acao}"] = _executor(_acao)


def reconciliar(t):
    """Confere o estado real de uma tarefa 'resultado desconhecido' antes de qualquer nova tentativa."""
    if t.estado != "resultado_desconhecido" or not t.tipo.startswith(("servico.", "config.", "dns.", "dhcp.", "qos.", "lab.")):
        raise ErroConsole("Só tarefas de serviço, configuração, DNS, DHCP, QoS ou laboratório com resultado desconhecido podem ser reconciliadas.", "estado_invalido")
    if t.tipo.startswith(("dns.", "dhcp.", "qos.", "lab.")):
        import importlib  # import tardio, como configuracoes

        modulo = {"dns": "dns_gestao", "dhcp": "dhcp_gestao", "qos": "qos_gestao", "lab": "lab_gestao"}[t.tipo.split(".")[0]]
        return importlib.import_module(f"painel.{modulo}").reconciliar(t)
    if t.tipo.startswith("config."):
        from . import configuracoes  # import tardio: configuracoes também importa este módulo

        return configuracoes.reconciliar(t)
    p = t.parametros
    real = agente.chamar("status", p["servico"])["estado"]
    if real == p["esperado"]:
        tarefas.encerrar(t, "concluida", f"reconciliado: o estado real ({real}) é o esperado")
        _auditar(t, "sucesso", f"tarefa #{t.id} reconciliada", {"estado": {"real": real, "esperado": p["esperado"]}})
    else:
        tarefas.encerrar(t, "falha", f"reconciliado: o estado real é '{real}', esperado '{p['esperado']}'; pode repetir")
        _auditar(t, "falha", f"tarefa #{t.id} reconciliada [estado_diferente]", {"estado": {"real": real, "esperado": p["esperado"]}})
    return t
