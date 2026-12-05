"""Cliente do agente de controle (socket Unix local, independente do SSH).

Erros: se nem conectou, nada foi executado (`agente_indisponivel`). Se a ação foi enviada e a
resposta não veio, a ação PODE ter ocorrido: `ResultadoDesconhecido`.
"""

import json
import socket
import time

from django.conf import settings

from .erros import ErroConsole, ResultadoDesconhecido

LIMITE_RESPOSTA = 65536


def chamar(operacao, servico=None, mutante=False, **campos):
    cfg = settings.AGENTE
    pedido = {"op": operacao}
    if servico:
        pedido["servico"] = servico
    pedido.update(campos)  # parametro, valor, id (operações de configuração)
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        s.settimeout(cfg["timeout"])
        try:
            s.connect(cfg["socket"])
        except OSError as e:
            raise ErroConsole("O agente de controle não está disponível (nada foi executado).", "agente_indisponivel") from e
        try:
            s.settimeout(cfg["timeout_acao"] if mutante else cfg["timeout"])
            s.sendall(json.dumps(pedido).encode("utf-8") + b"\n")
            bruto = b""
            while not bruto.endswith(b"\n") and len(bruto) < LIMITE_RESPOSTA:
                bloco = s.recv(4096)
                if not bloco:
                    break
                bruto += bloco
        except OSError as e:  # inclui timeout: a ação pode ter sido executada
            if mutante:
                raise ResultadoDesconhecido(
                    "O agente não respondeu a tempo; a ação pode ter sido executada. Reconcilie antes de repetir."
                ) from e
            raise ErroConsole("O agente de controle não respondeu a tempo.", "agente_indisponivel") from e
    finally:
        s.close()
    try:
        resposta = json.loads(bruto.decode("utf-8"))
        ok = resposta["ok"]
    except (ValueError, KeyError, TypeError) as e:
        if mutante:
            raise ResultadoDesconhecido("Resposta ilegível do agente; a ação pode ter sido executada.") from e
        raise ErroConsole("Resposta inválida do agente de controle.", "agente_resposta") from e
    if not ok:
        codigo = str(resposta.get("erro", "erro"))[:30]
        if mutante and codigo == "timeout":
            raise ResultadoDesconhecido("O systemd não concluiu a ação no prazo; o resultado é desconhecido.")
        raise ErroConsole(str(resposta.get("mensagem", "Falha no agente de controle."))[:200], f"agente_{codigo}")
    return resposta.get("dados", {})


def ping():
    """Saúde do agente. Mede o tempo de ida e volta do socket local, e só isso."""
    t0 = time.perf_counter()
    try:
        dados = chamar("ping")
        return {"disponivel": True, "ms": round((time.perf_counter() - t0) * 1000, 1), "versao": dados.get("versao")}
    except ErroConsole as e:
        return {"disponivel": False, "ms": None, "erro": e.codigo}
