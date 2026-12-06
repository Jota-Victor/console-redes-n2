"""Cliente DNS mínimo (só biblioteca padrão): consulta o servidor por UDP ou TCP e interpreta a resposta.

Serve para provar o que o servidor RESPONDE de fato (e não o que está no arquivo da zona): a
verificação depois de cada alteração, o teste de porta do serviço e a consulta feita pela tela.
"""

import ipaddress
import random
import re
import socket
import struct
import time

from .erros import ErroConsole

TIPOS = {"A": 1, "NS": 2, "CNAME": 5, "SOA": 6, "PTR": 12, "MX": 15, "TXT": 16, "AAAA": 28}
TIPO_NOME = {v: k for k, v in TIPOS.items()}
RCODES = {0: "NOERROR", 1: "FORMERR", 2: "SERVFAIL", 3: "NXDOMAIN", 4: "NOTIMP", 5: "REFUSED"}
RE_NOME_CONSULTA = re.compile(r"^(?:[A-Za-z0-9_](?:[A-Za-z0-9_-]{0,61}[A-Za-z0-9_])?\.)*[A-Za-z0-9_](?:[A-Za-z0-9_-]{0,61}[A-Za-z0-9_])?\.?$")


def normalizar_nome_consulta(nome):
    nome = (nome or "").strip()
    if not nome or len(nome) > 253 or not RE_NOME_CONSULTA.fullmatch(nome):
        raise ErroConsole("Nome de consulta inválido.", "entrada_invalida")
    return nome.rstrip(".").lower()


def _codificar_nome(nome):
    saida = b""
    for rotulo in nome.rstrip(".").split("."):
        b = rotulo.encode("ascii")
        if not 1 <= len(b) <= 63:
            raise ErroConsole("Rótulo de nome inválido.", "entrada_invalida")
        saida += bytes([len(b)]) + b
    return saida + b"\x00"


def _ler_nome(msg, pos):
    """Lê um nome (com compressão). Retorna (nome, posição_após_o_nome)."""
    partes, seguiu, fim, saltos = [], False, pos, 0
    while True:
        if pos >= len(msg):
            raise ValueError("nome truncado")
        n = msg[pos]
        if n == 0:
            pos += 1
            break
        if n & 0xC0 == 0xC0:
            if pos + 1 >= len(msg):
                raise ValueError("ponteiro truncado")
            if not seguiu:
                fim = pos + 2
            pos, seguiu, saltos = ((n & 0x3F) << 8) | msg[pos + 1], True, saltos + 1
            if saltos > 20:
                raise ValueError("laço de compressão")
            continue
        partes.append(msg[pos + 1:pos + 1 + n].decode("ascii", "replace"))
        pos += 1 + n
    return ".".join(partes) + ".", (fim if seguiu else pos)


def _rdata(tipo, msg, pos, tam):
    bruto = msg[pos:pos + tam]
    if tipo == 1 and tam == 4:
        return str(ipaddress.IPv4Address(bruto))
    if tipo == 28 and tam == 16:
        return str(ipaddress.IPv6Address(bruto))
    if tipo in (2, 5, 12):
        return _ler_nome(msg, pos)[0]
    if tipo == 15:
        return f"{struct.unpack('!H', bruto[:2])[0]} {_ler_nome(msg, pos + 2)[0]}"
    if tipo == 16:
        textos, i = [], 0
        while i < len(bruto):
            n = bruto[i]
            textos.append(bruto[i + 1:i + 1 + n].decode("latin-1"))
            i += 1 + n
        return "".join(textos)
    if tipo == 6:
        mname, p = _ler_nome(msg, pos)
        rname, p = _ler_nome(msg, p)
        serial, refresh, retry, expire, minimo = struct.unpack("!IIIII", msg[p:p + 20])
        return f"{mname} {rname} {serial} {refresh} {retry} {expire} {minimo}"
    return bruto.hex()


def interpretar(msg, id_esperado):
    if len(msg) < 12:
        raise ValueError("resposta curta")
    id_, flags, qd, an, _ns, _ar = struct.unpack("!HHHHHH", msg[:12])
    if id_ != id_esperado:
        raise ValueError("identificador diferente")
    pos = 12
    for _ in range(qd):
        _, pos = _ler_nome(msg, pos)
        pos += 4
    respostas = []
    for _ in range(an):
        nome, pos = _ler_nome(msg, pos)
        tipo, _cls, ttl, tam = struct.unpack("!HHIH", msg[pos:pos + 10])
        pos += 10
        respostas.append({"nome": nome, "tipo": TIPO_NOME.get(tipo, str(tipo)), "ttl": ttl,
                          "valor": _rdata(tipo, msg, pos, tam)})
        pos += tam
    rcode = flags & 0x0F
    return {"rcode": RCODES.get(rcode, str(rcode)), "autoritativa": bool(flags & 0x0400),
            "truncada": bool(flags & 0x0200), "respostas": respostas}


def consultar(nome, tipo="A", servidor="127.0.0.1", porta=53, proto="udp", timeout=3):
    """Faz UMA consulta. Retorna rcode, respostas e o tempo; falha de rede vira ErroConsole('dns_indisponivel')."""
    if tipo not in TIPOS:
        raise ErroConsole("Tipo de consulta não suportado.", "entrada_invalida")
    if proto not in ("udp", "tcp"):
        raise ErroConsole("Protocolo inválido (udp ou tcp).", "entrada_invalida")
    nome = normalizar_nome_consulta(nome)
    id_ = random.randrange(1, 65536)
    pergunta = struct.pack("!HHHHHH", id_, 0x0100, 1, 0, 0, 0) + _codificar_nome(nome) + struct.pack("!HH", TIPOS[tipo], 1)
    t0 = time.perf_counter()
    try:
        if proto == "udp":
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                s.settimeout(timeout)
                s.sendto(pergunta, (servidor, porta))
                msg, _ = s.recvfrom(4096)
        else:
            with socket.create_connection((servidor, porta), timeout=timeout) as s:
                s.settimeout(timeout)
                s.sendall(struct.pack("!H", len(pergunta)) + pergunta)
                cab = b""
                while len(cab) < 2:
                    bloco = s.recv(2 - len(cab))
                    if not bloco:
                        raise OSError("conexão encerrada")
                    cab += bloco
                tam, msg = struct.unpack("!H", cab)[0], b""
                while len(msg) < tam:
                    bloco = s.recv(tam - len(msg))
                    if not bloco:
                        raise OSError("resposta incompleta")
                    msg += bloco
        resposta = interpretar(msg, id_)
    except OSError as e:
        raise ErroConsole(f"O servidor DNS não respondeu ({e.__class__.__name__}).", "dns_indisponivel") from e
    except (ValueError, struct.error, UnicodeError) as e:
        raise ErroConsole("Resposta DNS ilegível.", "dns_resposta") from e
    resposta.update(nome=nome, tipo=tipo, proto=proto, servidor=servidor, porta=porta,
                    ms=round((time.perf_counter() - t0) * 1000, 1))
    return resposta


def serial_soa(zona, servidor, porta, proto="udp", timeout=3):
    """Serial que o servidor está servindo para a zona (None se não respondeu com SOA)."""
    r = consultar(zona, "SOA", servidor, porta, proto, timeout)
    for item in r["respostas"]:
        if item["tipo"] == "SOA":
            return int(item["valor"].split()[2])
    return None
