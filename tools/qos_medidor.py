#!/usr/bin/env python3
"""Medidor do experimento de QoS (serviço exclusivo, opção 1). Só biblioteca padrão do Python 3.

Mede o que a política de QoS promete: com o enlace cheio por uma transferência grande, o tráfego interativo
(pequeno, sensível a atraso) continua com latência baixa?

Três modos:

  servidor   (no Debian)   escuta 3 portas: volume TCP, interativo TCP (eco), interativo UDP (eco)
  cliente    (no Ubuntu)   baixa dados do servidor (enche o enlace) enquanto mede o atraso de ida e volta do interativo
  comparar   (em qualquer) lê dois resultados (.json) e imprime a tabela antes/depois

Por que a classificação do tc funciona: o gargalo (HTB) está na SAÍDA do Debian. As respostas do volume saem da
porta de origem 5301; os ecos interativos saem das portas 5302/5303. O console cria os filtros por porta de origem.

Portas (padrão, ver painel/qos_gestao.py::PORTAS_DEMO): volume 5301, interativo TCP 5302, interativo UDP 5303.
--porta-base muda as três juntas (base, base+1, base+2).

Este arquivo NÃO afirma resultado nenhum: ele só mede. Os números do relatório vêm das execuções reais.
"""

import argparse
import json
import socket
import statistics
import sys
import threading
import time
from datetime import datetime, timezone

PORTA_BASE = 5301
TAM_SONDA = 32          # bytes por sonda interativa (TCP e UDP)
BLOCO = 64 * 1024       # bytes por envio na transferência de volume
MAX_VOLUME_S = 180      # o servidor nunca transmite volume por mais tempo que isso (proteção)
MAX_CONEXOES_VOLUME = 8
INTERVALO_SONDA_S = 0.1
TIMEOUT_SONDA_S = 2.0


# --- estatística ----------------------------------------------------------------------------------------------
def percentil(valores, p):
    """Percentil por interpolação linear (p em 0..100). Lista vazia → None."""
    if not valores:
        return None
    v = sorted(valores)
    if len(v) == 1:
        return v[0]
    k = (len(v) - 1) * p / 100.0
    i = int(k)
    f = k - i
    return v[i] if i + 1 >= len(v) else v[i] + (v[i + 1] - v[i]) * f


def resumir(rtts_ms, enviadas):
    """Resumo de uma série de atrasos (ms). `enviadas` conta também as sondas sem resposta (perda)."""
    ok = len(rtts_ms)
    jitter = statistics.fmean(abs(b - a) for a, b in zip(rtts_ms, rtts_ms[1:])) if ok > 1 else None
    r = lambda x: None if x is None else round(x, 2)  # noqa: E731
    return {"enviadas": enviadas, "respondidas": ok,
            "perda_pct": round(100.0 * (enviadas - ok) / enviadas, 2) if enviadas else None,
            "min_ms": r(min(rtts_ms)) if ok else None, "p50_ms": r(percentil(rtts_ms, 50)), "p95_ms": r(percentil(rtts_ms, 95)),
            "p99_ms": r(percentil(rtts_ms, 99)), "max_ms": r(max(rtts_ms)) if ok else None,
            "media_ms": r(statistics.fmean(rtts_ms)) if ok else None, "jitter_ms": r(jitter)}


# --- servidor -------------------------------------------------------------------------------------------------
def _servir_volume(sock, parar):
    sock.listen(8)
    sock.settimeout(0.5)
    ativos = []
    lock = threading.Lock()

    def uma(con):
        try:
            con.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 0)
            fim = time.monotonic() + MAX_VOLUME_S
            dados = b"\x00" * BLOCO
            con.settimeout(5)
            while not parar.is_set() and time.monotonic() < fim:
                con.sendall(dados)
        except OSError:
            pass
        finally:
            con.close()
            with lock:
                ativos.remove(con)

    while not parar.is_set():
        try:
            con, _ = sock.accept()
        except socket.timeout:
            continue
        except OSError:
            break
        with lock:
            if len(ativos) >= MAX_CONEXOES_VOLUME:
                con.close()
                continue
            ativos.append(con)
        threading.Thread(target=uma, args=(con,), daemon=True).start()


def _servir_eco_tcp(sock, parar):
    sock.listen(16)
    sock.settimeout(0.5)

    def uma(con):
        try:
            con.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            con.settimeout(30)
            while not parar.is_set():
                b = _ler_exato(con, TAM_SONDA)
                if b is None:
                    break
                con.sendall(b)
        except OSError:
            pass
        finally:
            con.close()

    while not parar.is_set():
        try:
            con, _ = sock.accept()
        except socket.timeout:
            continue
        except OSError:
            break
        threading.Thread(target=uma, args=(con,), daemon=True).start()


def _servir_eco_udp(sock, parar):
    sock.settimeout(0.5)
    while not parar.is_set():
        try:
            dados, quem = sock.recvfrom(256)
        except socket.timeout:
            continue
        except OSError:
            break
        if len(dados) == TAM_SONDA:  # só ecoa sondas do tamanho esperado: nunca vira refletor de tráfego
            try:
                sock.sendto(dados, quem)
            except OSError:
                pass


def _ler_exato(con, n):
    buf = b""
    while len(buf) < n:
        parte = con.recv(n - len(buf))
        if not parte:
            return None
        buf += parte
    return buf


def _abrir(tipo, ip, porta):
    s = socket.socket(socket.AF_INET, tipo)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    s.bind((ip, porta))
    return s


def servidor(bind, base, parar=None, pronto=None):
    """Roda até Ctrl+C (ou até `parar` ser acionado). `pronto` é acionado quando as 3 portas estão abertas."""
    parar = parar or threading.Event()
    socks = [(_abrir(socket.SOCK_STREAM, bind, base), _servir_volume), (_abrir(socket.SOCK_STREAM, bind, base + 1), _servir_eco_tcp),
             (_abrir(socket.SOCK_DGRAM, bind, base + 2), _servir_eco_udp)]
    fios = [threading.Thread(target=f, args=(s, parar), daemon=True) for s, f in socks]
    for t in fios:
        t.start()
    print(f"servidor: volume tcp/{base}, interativo tcp/{base + 1}, interativo udp/{base + 2} em {bind} (Ctrl+C encerra)", flush=True)
    if pronto:
        pronto.set()
    try:
        while not parar.is_set():
            time.sleep(0.2)
    except KeyboardInterrupt:
        pass
    finally:
        parar.set()
        for s, _ in socks:
            s.close()
        for t in fios:
            t.join(2)


# --- cliente --------------------------------------------------------------------------------------------------
def _sondar_tcp(ip, porta, duracao, rtts, contagem, parar):
    seq = 0
    try:
        s = socket.create_connection((ip, porta), timeout=TIMEOUT_SONDA_S)
    except OSError:
        return
    s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    s.settimeout(TIMEOUT_SONDA_S)
    fim = time.monotonic() + duracao
    prox = time.monotonic()
    while time.monotonic() < fim and not parar.is_set():
        seq += 1
        msg = (b"%08d" % seq).ljust(TAM_SONDA, b".")
        t0 = time.perf_counter()
        contagem[0] += 1
        try:
            s.sendall(msg)
            resp = _ler_exato(s, TAM_SONDA)
            if resp == msg:
                rtts.append((time.perf_counter() - t0) * 1000)
        except OSError:
            break
        prox += INTERVALO_SONDA_S
        time.sleep(max(0.0, prox - time.monotonic()))
    s.close()


def _sondar_udp(ip, porta, duracao, rtts, contagem, parar):
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.settimeout(TIMEOUT_SONDA_S)
    s.connect((ip, porta))
    seq = 0
    fim = time.monotonic() + duracao
    prox = time.monotonic()
    while time.monotonic() < fim and not parar.is_set():
        seq += 1
        msg = (b"%08d" % seq).ljust(TAM_SONDA, b".")
        t0 = time.perf_counter()
        contagem[0] += 1
        try:
            s.send(msg)
            while True:  # descarta ecos atrasados de sondas anteriores
                resp = s.recv(256)
                if resp == msg:
                    rtts.append((time.perf_counter() - t0) * 1000)
                    break
        except (socket.timeout, OSError):
            pass
        prox += INTERVALO_SONDA_S
        time.sleep(max(0.0, prox - time.monotonic()))
    s.close()


def _baixar_volume(ip, porta, duracao, acumulado, parar):
    try:
        s = socket.create_connection((ip, porta), timeout=TIMEOUT_SONDA_S)
    except OSError:
        return
    s.settimeout(TIMEOUT_SONDA_S)
    fim = time.monotonic() + duracao
    try:
        while time.monotonic() < fim and not parar.is_set():
            dados = s.recv(BLOCO)
            if not dados:
                break
            acumulado[0] += len(dados)
    except OSError:
        pass
    finally:
        s.close()


def _fase(ip, base, duracao, com_volume, fluxos):
    parar = threading.Event()
    rt, ru, ct, cu, volume = [], [], [0], [0], [0]
    fios = [threading.Thread(target=_sondar_tcp, args=(ip, base + 1, duracao, rt, ct, parar), daemon=True),
            threading.Thread(target=_sondar_udp, args=(ip, base + 2, duracao, ru, cu, parar), daemon=True)]
    if com_volume:
        fios += [threading.Thread(target=_baixar_volume, args=(ip, base, duracao, volume, parar), daemon=True) for _ in range(fluxos)]
    t0 = time.monotonic()
    for t in fios:
        t.start()
    for t in fios:
        t.join(duracao + 10)
    decorrido = max(time.monotonic() - t0, 1e-9)
    return {"duracao_s": round(decorrido, 1), "interativo_tcp": resumir(rt, ct[0]), "interativo_udp": resumir(ru, cu[0]),
            "volume": {"fluxos": fluxos if com_volume else 0, "bytes": volume[0], "mbit_s": round(volume[0] * 8 / decorrido / 1e6, 2)}}


def cliente(ip, base, rotulo, duracao, fluxos, saida=None, ocioso_s=8):
    print(f"[{rotulo}] fase 1/2: sem carga ({ocioso_s} s) — referência do atraso com o enlace livre", flush=True)
    sem = _fase(ip, base, ocioso_s, False, 0)
    print(f"[{rotulo}] fase 2/2: com {fluxos} transferência(s) de volume enchendo o enlace ({duracao} s)", flush=True)
    com = _fase(ip, base, duracao, True, fluxos)
    r = {"rotulo": rotulo, "servidor": ip, "porta_base": base, "quando": datetime.now(timezone.utc).isoformat(timespec="seconds"),
         "fases": {"sem_carga": sem, "com_carga": com}}
    if saida:
        with open(saida, "w", encoding="utf-8") as f:
            json.dump(r, f, ensure_ascii=False, indent=2)
        print(f"[{rotulo}] resultado salvo em {saida}", flush=True)
    imprimir(r)
    return r


# --- apresentação ---------------------------------------------------------------------------------------------
def _f(x, suf=""):
    return "—" if x is None else f"{x}{suf}"


def imprimir(r):
    print(f"\nResultado «{r['rotulo']}» ({r['quando']})")
    print(f"{'fase':<10} {'canal':<14} {'enviadas':>8} {'perda%':>7} {'p50 ms':>8} {'p95 ms':>8} {'p99 ms':>8} {'máx ms':>8} {'jitter':>7}")
    for fase in ("sem_carga", "com_carga"):
        for canal in ("interativo_tcp", "interativo_udp"):
            m = r["fases"][fase][canal]
            print(f"{fase:<10} {canal:<14} {m['enviadas']:>8} {_f(m['perda_pct']):>7} {_f(m['p50_ms']):>8} {_f(m['p95_ms']):>8} "
                  f"{_f(m['p99_ms']):>8} {_f(m['max_ms']):>8} {_f(m['jitter_ms']):>7}")
    v = r["fases"]["com_carga"]["volume"]
    print(f"volume: {v['fluxos']} fluxo(s), {v['mbit_s']} Mbit/s no total\n")


def _razao(a, b):
    if a in (None, 0) or b is None:
        return "—"
    return f"{b / a:.2f}×"


def _mediana_de(valores):
    v = sorted(x for x in valores if x is not None)
    if not v:
        return None
    n = len(v)
    return v[n // 2] if n % 2 else round((v[n // 2 - 1] + v[n // 2]) / 2, 3)


def agregar(resultados):
    """Uma lista de repetições vira UM resultado cujos números são a MEDIANA de cada métrica (rótulo ganha «mediana de N»)."""
    if len(resultados) == 1:
        return resultados[0]
    saida = json.loads(json.dumps(resultados[0]))
    base = (resultados[0]["rotulo"].rsplit("-", 1)[0] if "-" in resultados[0]["rotulo"] else resultados[0]["rotulo"])
    saida["rotulo"] = f"{base} (mediana de {len(resultados)})"
    for fase in saida["fases"]:
        for canal, metricas in saida["fases"][fase].items():
            for chave in (metricas if isinstance(metricas, dict) else ()):
                valores = [r["fases"][fase][canal][chave] for r in resultados]
                if all(isinstance(x, (int, float)) or x is None for x in valores):
                    metricas[chave] = _mediana_de(valores)
    return saida


def comparar(a, b, markdown=False):
    """Tabela lado a lado (A = linha de base, B = com a política). Não interpreta: só mostra os números medidos.
    `a` e `b` podem ser um resultado ou uma LISTA de repetições (usa-se a mediana de cada métrica)."""
    a = agregar(a) if isinstance(a, list) else a
    b = agregar(b) if isinstance(b, list) else b
    linhas = []
    for canal, nome in (("interativo_tcp", "Interativo TCP"), ("interativo_udp", "Interativo UDP")):
        for chave, rot in (("p50_ms", "mediana (ms)"), ("p95_ms", "p95 (ms)"), ("p99_ms", "p99 (ms)"), ("perda_pct", "perda (%)")):
            va, vb = a["fases"]["com_carga"][canal][chave], b["fases"]["com_carga"][canal][chave]
            linhas.append((f"{nome} · {rot}", _f(va), _f(vb), _razao(va, vb)))
    va, vb = a["fases"]["com_carga"]["volume"]["mbit_s"], b["fases"]["com_carga"]["volume"]["mbit_s"]
    linhas.append(("Volume · vazão (Mbit/s)", _f(va), _f(vb), _razao(va, vb)))
    cab = ("Métrica (com o enlace cheio)", f"A: {a['rotulo']}", f"B: {b['rotulo']}", "B ÷ A")
    if markdown:
        out = ["| " + " | ".join(cab) + " |", "|---|---:|---:|---:|"] + ["| " + " | ".join(l) + " |" for l in linhas]
    else:
        larg = [max(len(str(x)) for x in col) for col in zip(cab, *linhas)]
        fmt = "  ".join("{:<%d}" % larg[0] if i == 0 else "{:>%d}" % w for i, w in enumerate(larg))
        out = [fmt.format(*cab), fmt.format(*("-" * w for w in larg))] + [fmt.format(*l) for l in linhas]
    print("\n".join(out))
    return linhas


# --- linha de comando -----------------------------------------------------------------------------------------
def principal(argv=None):
    p = argparse.ArgumentParser(description="Medidor do experimento de QoS (N2).")
    sub = p.add_subparsers(dest="modo", required=True)
    s = sub.add_parser("servidor", help="no Debian")
    s.add_argument("--bind", default="192.168.100.10", help="IP da interface da rede interna (padrão 192.168.100.10)")
    s.add_argument("--porta-base", type=int, default=PORTA_BASE)
    c = sub.add_parser("cliente", help="no Ubuntu")
    c.add_argument("--servidor", default="192.168.100.10")
    c.add_argument("--rotulo", required=True, help="nome da medição, ex.: fila_unica ou classes")
    c.add_argument("--duracao", type=int, default=30, help="segundos da fase com carga (10 a 120)")
    c.add_argument("--fluxos", type=int, default=4, help="transferências de volume simultâneas (1 a 8)")
    c.add_argument("--saida", help="arquivo .json do resultado")
    c.add_argument("--porta-base", type=int, default=PORTA_BASE)
    k = sub.add_parser("comparar", help="tabela antes/depois")
    k.add_argument("a", help="resultado(s) da linha de base (.json); várias repetições separadas por vírgula = mediana")
    k.add_argument("b", help="resultado(s) com a política (.json); várias repetições separadas por vírgula = mediana")
    k.add_argument("--markdown", action="store_true")
    args = p.parse_args(argv)
    if args.modo == "servidor":
        servidor(args.bind, args.porta_base)
    elif args.modo == "cliente":
        if not 10 <= args.duracao <= 120 or not 1 <= args.fluxos <= MAX_CONEXOES_VOLUME:
            p.error("duracao deve estar entre 10 e 120 e fluxos entre 1 e 8")
        cliente(args.servidor, args.porta_base, args.rotulo, args.duracao, args.fluxos, args.saida)
    else:
        def carregar(lista):
            saida = []
            for caminho in [c for c in lista.split(",") if c]:
                with open(caminho, encoding="utf-8") as f:
                    saida.append(json.load(f))
            if not saida:
                p.error("informe ao menos um arquivo .json")
            return saida if len(saida) > 1 else saida[0]

        comparar(carregar(args.a), carregar(args.b), args.markdown)
    return 0


if __name__ == "__main__":
    sys.exit(principal())
