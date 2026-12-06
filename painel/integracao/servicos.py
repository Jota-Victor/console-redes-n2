"""Estado dos serviços (systemd), teste de banner por protocolo e teste HTTP."""

import socket
import subprocess
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone

ESTADOS = {"active": "ativo", "inactive": "inativo", "failed": "falha"}
BANNER_ESPERADO = {"http": "HTTP/1.", "ftp": "220", "smtp": "220", "imap": "* OK", "ssh": "SSH-2.0"}


def agora_iso():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _consultar_unidade(unidade):
    """Chama `systemctl show` com argumentos fixos (sem shell, sem entrada do usuário)."""
    r = subprocess.run(
        [
            "systemctl",
            "show",
            unidade,
            "-p",
            "LoadState",
            "-p",
            "ActiveState",
            "-p",
            "SubState",
            "--no-pager",
        ],
        capture_output=True,
        text=True,
        timeout=5,
        check=False,
    )
    if r.returncode != 0:
        raise OSError("systemctl retornou erro")
    return dict(l.split("=", 1) for l in r.stdout.splitlines() if "=" in l)


def estado_servico(unidades):
    """Retorna ativo | inativo | falha | desconhecido. Falha na consulta = desconhecido."""
    try:
        for unidade in unidades:
            dados = _consultar_unidade(unidade)
            if dados.get("LoadState") != "loaded":
                continue  # tenta a próxima unidade (ex.: postfix@- e postfix)
            ativo = dados.get("ActiveState", "")
            return {
                "unidade": unidade,
                "estado": ESTADOS.get(ativo, "desconhecido"),
                "detalhe": f'{ativo} ({dados.get("SubState", "?")})',
            }
        return {"unidade": unidades[0], "estado": "desconhecido", "detalhe": "unidade não encontrada"}
    except (OSError, subprocess.SubprocessError):
        return {"unidade": unidades[0], "estado": "desconhecido", "detalhe": "falha ao consultar o systemd"}


def _teste_dns(host, porta, timeout):
    """DNS não tem banner: o teste é uma consulta SOA da zona do laboratório, por UDP."""
    from django.conf import settings

    from . import dns
    from .erros import ErroConsole

    resultado = {"porta": porta, "instante": agora_iso(), "ok": False, "ms": None, "banner": ""}
    try:
        r = dns.consultar(settings.DNS["zona"], "SOA", host, porta, "udp", timeout)
    except ErroConsole as e:
        resultado["erro"] = e.codigo
        return resultado
    resultado["ms"] = r["ms"]
    resultado["ok"] = r["rcode"] == "NOERROR" and any(i["tipo"] == "SOA" for i in r["respostas"])
    resultado["banner"] = f"SOA {settings.DNS['zona']} {r['rcode']}"
    return resultado


def _teste_dhcp(porta):
    """DHCP não aceita conexão TCP e responder de verdade exigiria um cliente na mesma rede: o teste pergunta ao
    agente se o Kea está ativo e escutando UDP/67 (o teste ponta a ponta é feito pelo cliente, na demonstração)."""
    from .erros import ErroConsole

    resultado = {"porta": porta, "instante": agora_iso(), "ok": False, "ms": None, "banner": ""}
    t0 = time.perf_counter()
    try:
        from . import agente

        e = agente.chamar("dhcp_estado")
    except ErroConsole as err:
        resultado["erro"] = err.codigo
        return resultado
    resultado["ms"] = round((time.perf_counter() - t0) * 1000, 1)
    resultado["ok"] = bool(e.get("ativo") and e.get("escutando_udp67"))
    resultado["banner"] = f"Kea {e.get('estado')} · UDP/67 {'escutando' if e.get('escutando_udp67') else 'sem socket'}"
    return resultado


def teste_protocolo(host, porta, proto, timeout=3):
    """Conecta, mede o tempo e confere o banner. Não autentica nem envia dados úteis."""
    if proto == "dns":
        return _teste_dns(host, porta, timeout)
    if proto == "dhcp":
        return _teste_dhcp(porta)
    t0 = time.perf_counter()
    resultado = {"porta": porta, "instante": agora_iso(), "ok": False, "ms": None, "banner": ""}
    try:
        with socket.create_connection((host, porta), timeout=timeout) as s:
            s.settimeout(timeout)
            if proto == "http":
                s.sendall(f"HEAD / HTTP/1.0\r\nHost: {host}\r\n\r\n".encode())
            banner = s.recv(512).decode("latin-1", "replace").strip().splitlines()
            resultado["ms"] = round((time.perf_counter() - t0) * 1000, 1)
            resultado["banner"] = (banner[0] if banner else "")[:120]
            resultado["ok"] = resultado["banner"].startswith(BANNER_ESPERADO[proto])
            if proto in ("ftp", "smtp"):
                s.sendall(b"QUIT\r\n")
            elif proto == "imap":
                s.sendall(b"a1 LOGOUT\r\n")
    except OSError as e:
        resultado["erro"] = e.__class__.__name__
    return resultado


def medir_http(url, timeout=5):
    """GET simples medindo a duração total (DNS + conexão + resposta)."""
    t0 = time.perf_counter()
    resp = {"url": url, "instante": agora_iso(), "codigo": None, "duracao_ms": None, "erro": None}
    try:
        with urllib.request.urlopen(urllib.request.Request(url), timeout=timeout) as r:
            r.read()
            resp["codigo"] = r.status
    except urllib.error.HTTPError as e:  # 4xx/5xx: houve resposta, só não foi sucesso
        resp["codigo"] = e.code
    except (urllib.error.URLError, OSError) as e:
        resp["erro"] = getattr(e, "reason", e).__class__.__name__
    resp["duracao_ms"] = round((time.perf_counter() - t0) * 1000, 1)
    return resp
