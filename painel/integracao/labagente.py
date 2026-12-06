"""Cliente do agente do host físico (laboratório virtual).

Cada pedido é assinado com HMAC-SHA256 (segredo compartilhado + carimbo de tempo + nonce). Como em `agente.py`:
se nem conectou, nada foi executado (`lab_agente_indisponivel`); se a ação foi enviada e a resposta não veio,
ela PODE ter ocorrido (`ResultadoDesconhecido`) e a tarefa precisa ser reconciliada antes de qualquer repetição.
"""

import hashlib
import hmac
import http.client
import json
import secrets
import socket
import time
from urllib.parse import urlsplit

from django.conf import settings

from .erros import ErroConsole, ResultadoDesconhecido

LIMITE_RESPOSTA = 262144


def assinar(segredo, ts, nonce, metodo, caminho, corpo):
    msg = f"{ts}\n{nonce}\n{metodo}\n{caminho}\n{hashlib.sha256(corpo).hexdigest()}".encode()
    return hmac.new(segredo, msg, hashlib.sha256).hexdigest()


def chamar(metodo, caminho, dados=None, mutante=False):
    cfg = settings.LAB
    if len(cfg["segredo"]) < 32:
        raise ErroConsole("O segredo do agente do laboratório não está configurado (CONSOLE_LAB_SEGREDO).", "lab_agente_indisponivel")
    url = urlsplit(cfg["agente_url"])
    corpo = json.dumps(dados, ensure_ascii=False).encode("utf-8") if dados is not None else b""
    ts, nonce = str(int(time.time())), secrets.token_hex(16)
    cab = {"X-Lab-Ts": ts, "X-Lab-Nonce": nonce, "Content-Type": "application/json",
           "X-Lab-Assinatura": assinar(cfg["segredo"].encode("utf-8"), ts, nonce, metodo, caminho, corpo)}
    timeout = cfg["timeout_acao_s"] if mutante else cfg["timeout_s"]
    con = http.client.HTTPConnection(url.hostname, url.port or 80, timeout=cfg["timeout_s"])
    enviado = False
    try:
        try:
            con.connect()
        except OSError as e:
            raise ErroConsole("O agente do host físico não está acessível (nada foi executado).", "lab_agente_indisponivel") from e
        try:
            con.sock.settimeout(timeout)
            con.request(metodo, caminho, body=corpo or None, headers=cab)
            enviado = True
            r = con.getresponse()
            bruto = r.read(LIMITE_RESPOSTA + 1)
            http_status = r.status
        except (OSError, http.client.HTTPException, socket.timeout) as e:
            if mutante and enviado:
                raise ResultadoDesconhecido(
                    "O agente do host não respondeu a tempo; a ação pode ter sido executada. Reconcilie antes de repetir.") from e
            raise ErroConsole("O agente do host físico não respondeu a tempo.", "lab_agente_indisponivel") from e
    finally:
        con.close()
    try:
        resposta = json.loads(bruto.decode("utf-8"))
        ok = resposta["ok"]
    except (ValueError, KeyError, TypeError) as e:
        if mutante:
            raise ResultadoDesconhecido("Resposta ilegível do agente do host; a ação pode ter sido executada.") from e
        raise ErroConsole("Resposta inválida do agente do host.", "lab_agente_resposta") from e
    if not ok:
        codigo = str(resposta.get("erro", "erro"))[:30]
        # `vbox_erro` (o VBoxManage respondeu com erro) e `vbox_ausente` são falhas DEFINITIVAS: o comando terminou e disse que não fez.
        # Só o que impede de saber se a ação ocorreu (tempo esgotado, erro interno do agente) vira "resultado desconhecido".
        if mutante and (codigo in ("timeout", "erro_interno") or http_status in (500, 504)):
            raise ResultadoDesconhecido("O agente do host não concluiu a operação; o resultado é desconhecido.")
        raise ErroConsole(str(resposta.get("mensagem", "Falha no agente do host."))[:200], f"lab_{codigo}")
    return resposta.get("dados", {})


# Operações nomeadas: o console só conhece estas; nada de caminho livre vindo da interface.
def estado():
    return chamar("GET", "/v1/estado")


def inventario():
    return chamar("GET", "/v1/inventario")


def metricas():
    return chamar("GET", "/v1/metricas")


def consultar(nome):
    return chamar("POST", "/v1/vm/consultar", {"nome": nome})


def buscar(operacao_id):
    return chamar("POST", "/v1/vm/buscar", {"operacao_id": operacao_id})


def clonar(**campos):
    return chamar("POST", "/v1/vm/clonar", campos, mutante=True)


def configurar(**campos):
    return chamar("POST", "/v1/vm/configurar", campos, mutante=True)


def iniciar(nome):
    return chamar("POST", "/v1/vm/iniciar", {"nome": nome}, mutante=True)


def desligar(nome, forcar=False):
    return chamar("POST", "/v1/vm/desligar", {"nome": nome, "forcar": bool(forcar)}, mutante=True)


def limpar_identidade(nome):
    return chamar("POST", "/v1/vm/limpar-identidade", {"nome": nome}, mutante=True)


def excluir(nome, uuid, dono, forcar=False):
    return chamar("POST", "/v1/vm/excluir", {"nome": nome, "uuid": uuid, "dono": dono, "forcar": bool(forcar)}, mutante=True)


def checksum_base(base):
    return chamar("POST", "/v1/imagem/checksum", {"base": base}, mutante=True)


# --- Prontidão do desktop remoto: roda no console (Debian), que está no mesmo segmento do cliente e das VMs -----
# TPKT(19 bytes) + X.224 Connection Request pedindo o protocolo RDP padrão (RFC 1006 / MS-RDPBCGR 2.2.1.1)
_RDP_CR = bytes([0x03, 0x00, 0x00, 0x13, 0x0E, 0xE0, 0x00, 0x00, 0x00, 0x00, 0x00, 0x01, 0x00, 0x08, 0x00, 0x00, 0x00, 0x00, 0x00])


def sondar_rdp(ip, porta=3389, timeout=3):
    """True se há um servidor RDP respondendo: envia o Connection Request e espera um Connection Confirm (TPKT/X.224).
    Porta aberta não basta: VM ligada ou porta aberta não significam que o desktop está disponível."""
    try:
        with socket.create_connection((ip, porta), timeout=timeout) as s:
            s.settimeout(timeout)
            s.sendall(_RDP_CR)
            r = s.recv(64)
    except OSError:
        return False
    return len(r) >= 7 and r[0] == 0x03 and r[1] == 0x00 and r[5] == 0xD0  # 0xD0 = Connection Confirm
