#!/usr/bin/env python3
"""Agente do host físico do laboratório virtual (Windows 11 + VirtualBox; funciona também em Linux).

Responsabilidade ÚNICA: executar operações delimitadas de VM pedidas pelo backend (console no Debian).
  - escuta SOMENTE no IP da rede host-only (ex.: 192.168.56.1) e só aceita o IP do console (ex.: 192.168.56.10);
  - cada pedido leva assinatura HMAC-SHA256 (segredo compartilhado), carimbo de tempo e nonce (anti-repetição);
  - nenhuma operação aceita texto livre de shell: nomes, UUIDs, MAC, perfis e redes são validados e o
    VBoxManage é chamado com lista de argumentos (sem shell);
  - só mexe em VMs criadas por este projeto (nome LAB-XXXXXXXX com marca lab/projeto) e nunca na imagem-base.

Uso:  python lab_agent.py --config agente-lab.json
Somente biblioteca padrão do Python 3.9+. Executar pela MESMA conta do Windows que administra as VMs do projeto
(o registro de VMs do VirtualBox é por usuário).
"""

import argparse
import hashlib
import hmac
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

VERSAO = "1"
PROJETO = "n2-console"
# A identidade inicial viaja pelo "número de série" DMI da VM. A chave depende do firmware da VM (BIOS ou EFI):
# gravamos nas duas, o que é inofensivo, para não depender de como a base foi criada.
DMI_SERIAL = "VBoxInternal/Devices/pcbios/0/Config/DmiSystemSerial"
DMI_PRODUTO = "VBoxInternal/Devices/pcbios/0/Config/DmiSystemProduct"
DMI_SERIAL_EFI = "VBoxInternal/Devices/efi/0/Config/DmiSystemSerial"
DMI_PRODUTO_EFI = "VBoxInternal/Devices/efi/0/Config/DmiSystemProduct"
DMI_CHAVES_SERIAL = (DMI_SERIAL, DMI_SERIAL_EFI)
# O VBoxManage 7.1+ passou a usar hífen nas opções do modifyvm; versões anteriores usam a grafia antiga.
# O agente tenta a atual e, se o VirtualBox recusar, a outra (e lembra qual funcionou).
GRAFIAS_MODIFYVM = (("--mac-address1", "--cable-connected1"), ("--macaddress1", "--cableconnected1"))
JANELA_TEMPO_S = 60  # tolerância entre o relógio do console e o do host
LIMITE_CORPO = 16384

RE_NOME = re.compile(r"LAB-[A-Z0-9]{8}")
RE_UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
RE_MAC = re.compile(r"[0-9a-f]{2}(:[0-9a-f]{2}){5}")
RE_OPERACAO = re.compile(r"[A-Za-z0-9_-]{8,64}")
RE_DONO = re.compile(r"[A-Za-z0-9_.@+-]{1,60}")
RE_REDE = re.compile(r"[A-Za-z0-9_-]{1,30}")
RE_BASE = re.compile(r"[A-Za-z0-9_.-]{1,60}")
RE_IDENTIDADE = re.compile(r"[A-Za-z0-9;:._@+=-]{1,200}")
RE_ASSINATURA = re.compile(r"[0-9a-f]{64}")
RE_NONCE = re.compile(r"[0-9a-f]{16,64}")

log = logging.getLogger("lab-agente")


class ErroAgente(Exception):
    def __init__(self, codigo, mensagem, http=400, completo=""):
        super().__init__(mensagem)
        self.codigo, self.mensagem, self.http, self.completo = codigo, mensagem, http, completo


# --- Configuração -----------------------------------------------------------------------------------
PADRAO = {
    "bind": "192.168.56.1",
    "porta": 8765,
    "origens": ["192.168.56.10"],
    "vboxmanage": "VBoxManage",
    "bases": ["BASE-LINUX-v1"],
    "redes": ["lab"],
    "max_cpus": 2,
    "max_memoria_mib": 4096,
    "dir_vms": "",  # onde medir o espaço livre (padrão: pasta de VMs do VirtualBox)
    "segredo_arquivo": "segredo.txt",
    "log": "lab-agente.log",
    "timeout_curto_s": 30,
    "timeout_clonar_s": 900,
    "permitir_qualquer_bind": False,
}


def carregar_config(caminho):
    cfg = dict(PADRAO)
    with open(caminho, encoding="utf-8-sig") as f:  # utf-8-sig: o PowerShell 5.1 e o Bloco de Notas gravam BOM
        cfg.update(json.load(f))
    base = os.path.dirname(os.path.abspath(caminho))
    for chave in ("segredo_arquivo", "log"):
        if cfg[chave] and not os.path.isabs(cfg[chave]):
            cfg[chave] = os.path.join(base, cfg[chave])
    return cfg


def ler_segredo(cfg):
    with open(cfg["segredo_arquivo"], encoding="utf-8-sig") as f:
        s = f.read().strip()
    if len(s) < 32:
        raise SystemExit("O segredo compartilhado precisa ter pelo menos 32 caracteres.")
    return s.encode("utf-8")


# --- VBoxManage (sempre com lista de argumentos, nunca por shell) --------------------------------------
class Vbox:
    def __init__(self, cfg):
        self.cfg = cfg
        self._travas = {}
        self._mestra = threading.Lock()
        self.clonagem = threading.Semaphore(1)  # clonar copia gigabytes: uma por vez
        self._grafia = 0  # índice em GRAFIAS_MODIFYVM que funcionou por último

    def trava(self, nome):
        with self._mestra:
            return self._travas.setdefault(nome, threading.Lock())

    def rodar(self, args, timeout=None, tolerar=False):
        timeout = timeout or self.cfg["timeout_curto_s"]
        try:
            r = subprocess.run([self.cfg["vboxmanage"], *args], capture_output=True, text=True, timeout=timeout,
                               stdin=subprocess.DEVNULL, shell=False)
        except subprocess.TimeoutExpired:
            raise ErroAgente("timeout", "O VBoxManage não terminou no prazo; o resultado é desconhecido.", 504) from None
        except OSError:
            raise ErroAgente("vbox_ausente", "VBoxManage não encontrado no host.", 503) from None
        if r.returncode != 0 and not tolerar:
            msg = (r.stderr or r.stdout or "").strip().splitlines()
            raise ErroAgente("vbox_erro", ("VBoxManage: " + (msg[-1] if msg else f"código {r.returncode}"))[:200], 502,
                             completo=(r.stderr or "") + (r.stdout or ""))
        return r

    def modificar(self, nome, cpus, memoria, mac, rede):
        """`modifyvm` com a grafia de opções aceita pelo VirtualBox instalado (ver GRAFIAS_MODIFYVM)."""
        primeiro = None
        for g in (self._grafia, 1 - self._grafia):
            op_mac, op_cabo = GRAFIAS_MODIFYVM[g]
            try:
                self.rodar(["modifyvm", nome, "--cpus", str(cpus), "--memory", str(memoria), op_mac, mac.replace(":", ""),
                            "--nic1", "intnet", "--intnet1", rede, op_cabo, "on"])
                self._grafia = g
                return
            except ErroAgente as e:
                if e.codigo != "vbox_erro":
                    raise
                primeiro = primeiro or e  # se as duas falharem, vale o erro da grafia preferida (mais informativo)
        raise primeiro

    def versao(self):
        return self.rodar(["--version"]).stdout.strip()

    def info(self, nome):
        """Dicionário de `showvminfo --machinereadable`, ou None se a VM não existe."""
        r = self.rodar(["showvminfo", nome, "--machinereadable"], tolerar=True)
        if r.returncode != 0:
            return None
        d = {}
        for linha in r.stdout.splitlines():
            if "=" in linha:
                k, v = linha.split("=", 1)
                d[k.strip().strip('"')] = v.strip().strip('"')
        return d

    def extradata(self, nome, chave):
        r = self.rodar(["getextradata", nome, chave], tolerar=True)
        saida = r.stdout.strip()
        return saida[len("Value: "):] if saida.startswith("Value: ") else ""

    def listar(self):
        r = self.rodar(["list", "vms"])
        nomes = re.findall(r'^"([^"]+)" \{', r.stdout, re.M)
        return nomes

    def resumo(self, nome, extras=True):
        d = self.info(nome)
        if d is None:
            return {"existe": False, "nome": nome}
        memoria = int(d.get("memory", "0") or 0)
        mac = d.get("macaddress1", "").lower()
        mac = ":".join(mac[i:i + 2] for i in range(0, 12, 2)) if len(mac) == 12 else mac
        return {"existe": True, "nome": nome, "uuid": d.get("UUID", "").lower(), "estado": d.get("VMState", "desconhecido"),
                "cpus": int(d.get("cpus", "0") or 0), "memoria_mib": memoria, "mac": mac,
                "rede": d.get("intnet1", "") or d.get("nic1", ""),
                "projeto": self.extradata(nome, "lab/projeto") if extras else "",
                "operacao_id": self.extradata(nome, "lab/operacao") if extras else "",
                "dono": self.extradata(nome, "lab/dono") if extras else "",
                "base": self.extradata(nome, "lab/base") if extras else ""}


# --- Validação -----------------------------------------------------------------------------------------
def _txt(dados, campo, rx, rotulo):
    v = dados.get(campo)
    if not isinstance(v, str) or not rx.fullmatch(v):
        raise ErroAgente("entrada_invalida", f"{rotulo} inválido.")
    return v


def _int(dados, campo, minimo, maximo, rotulo):
    v = dados.get(campo)
    if not isinstance(v, int) or isinstance(v, bool) or not minimo <= v <= maximo:
        raise ErroAgente("entrada_invalida", f"{rotulo} deve estar entre {minimo} e {maximo}.")
    return v


def _vm_do_projeto(vbox, dados, exigir_uuid=False, exigir_dono=False):
    """Nome válido + a VM existe + foi criada por este projeto. A imagem-base e VMs alheias nunca passam."""
    nome = _txt(dados, "nome", RE_NOME, "Nome da VM")
    if nome in vbox.cfg["bases"]:
        raise ErroAgente("protegida", "A imagem-base não pode ser alterada.", 403)
    r = vbox.resumo(nome)
    if not r["existe"]:
        raise ErroAgente("nao_encontrado", "A VM não existe no host.", 404)
    if r["projeto"] != PROJETO:
        raise ErroAgente("protegida", "Esta VM não pertence ao laboratório do projeto.", 403)
    if exigir_uuid and _txt(dados, "uuid", RE_UUID, "UUID") != r["uuid"]:
        raise ErroAgente("uuid_diferente", "O UUID informado não é o da VM com este nome.", 409)
    if exigir_dono and _txt(dados, "dono", RE_DONO, "Proprietário") != r["dono"]:
        raise ErroAgente("dono_diferente", "O proprietário informado não é o da VM.", 403)
    return nome, r


# --- Operações --------------------------------------------------------------------------------------------
def op_estado(vbox, _dados):
    return {"versao_agente": VERSAO, "virtualbox": vbox.versao(), "hora": time.time()}


def memoria_host():
    """(total_mib, livre_mib) do computador físico."""
    if sys.platform == "win32":
        import ctypes

        class Estado(ctypes.Structure):
            _fields_ = [("tam", ctypes.c_ulong), ("carga", ctypes.c_ulong), ("total_fis", ctypes.c_ulonglong),
                        ("livre_fis", ctypes.c_ulonglong), ("total_pag", ctypes.c_ulonglong), ("livre_pag", ctypes.c_ulonglong),
                        ("total_virt", ctypes.c_ulonglong), ("livre_virt", ctypes.c_ulonglong), ("livre_ext", ctypes.c_ulonglong)]

        e = Estado()
        e.tam = ctypes.sizeof(Estado)
        ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(e))
        return int(e.total_fis // 2**20), int(e.livre_fis // 2**20)
    dados = {}
    with open("/proc/meminfo", encoding="utf-8") as f:
        for linha in f:
            k, _, v = linha.partition(":")
            dados[k] = int(v.split()[0])
    return dados["MemTotal"] // 1024, dados.get("MemAvailable", dados["MemFree"]) // 1024


def _cpu_tempos():
    """(ocioso, total) acumulados do computador físico."""
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes

        ociosa, kernel, usuario = wintypes.FILETIME(), wintypes.FILETIME(), wintypes.FILETIME()
        ctypes.windll.kernel32.GetSystemTimes(ctypes.byref(ociosa), ctypes.byref(kernel), ctypes.byref(usuario))
        v = lambda f: (f.dwHighDateTime << 32) | f.dwLowDateTime  # noqa: E731
        return v(ociosa), v(kernel) + v(usuario)  # no Windows, 'kernel' já inclui o tempo ocioso
    with open("/proc/stat", encoding="utf-8") as f:
        c = [int(x) for x in f.readline().split()[1:]]
    return c[3] + c[4], sum(c[:8])


class AmostradorCpu(threading.Thread):
    """Mede a carga de CPU do host em intervalos fixos (fonte: GetSystemTimes no Windows, /proc/stat no Linux)."""

    def __init__(self, intervalo_s=5):
        super().__init__(daemon=True, name="amostrador-cpu")
        self.intervalo_s, self.valor, self.instante = intervalo_s, None, None
        self._parar = threading.Event()

    def run(self):
        antes = _cpu_tempos()
        while not self._parar.wait(self.intervalo_s):
            agora = _cpu_tempos()
            d_total, d_ocioso = agora[1] - antes[1], agora[0] - antes[0]
            if d_total > 0:
                self.valor, self.instante = round(100 * (1 - d_ocioso / d_total), 1), time.time()
            antes = agora

    def parar(self):
        self._parar.set()


def _disco_livre_gib(cfg):
    pasta = cfg.get("dir_vms") or os.path.expanduser("~")
    return round(shutil.disk_usage(pasta).free / 2**30, 1)


def op_inventario(vbox, _dados, amostrador=None):
    total, livre = memoria_host()
    vms = []
    for nome in vbox.listar():
        s = vbox.resumo(nome, extras=bool(RE_NOME.fullmatch(nome)))  # só as VMs do laboratório precisam da marca do projeto
        vms.append({"nome": nome, "estado": s.get("estado"), "cpus": s.get("cpus"), "memoria_mib": s.get("memoria_mib"),
                    "do_projeto": s.get("projeto") == PROJETO, "base": nome in vbox.cfg["bases"]})
    return {"virtualbox": vbox.versao(), "sistema": sys.platform, "cpus_logicas": os.cpu_count() or 1,
            "memoria_total_mib": total, "memoria_livre_mib": livre, "disco_livre_gib": _disco_livre_gib(vbox.cfg),
            "cpu_pct": amostrador.valor if amostrador else None, "vms": vms,
            "limites": {"max_cpus": vbox.cfg["max_cpus"], "max_memoria_mib": vbox.cfg["max_memoria_mib"]},
            "bases": vbox.cfg["bases"], "redes": vbox.cfg["redes"],
            "fonte": "GlobalMemoryStatusEx/GetSystemTimes (Windows) ou /proc (Linux); VBoxManage list vms"}


def _metrica_vm(vbox, nome):
    """CPU (%) e RAM usada (MiB) de uma VM em execução, pelo VBoxManage metrics. None se indisponível."""
    vbox.rodar(["metrics", "setup", "--period", "5", "--samples", "1", nome, "CPU/Load,RAM/Usage"], tolerar=True)
    r = vbox.rodar(["metrics", "query", nome, "CPU/Load/User,CPU/Load/Kernel,RAM/Usage/Used"], tolerar=True)
    cpu_u = cpu_k = ram = None
    for linha in r.stdout.splitlines():
        partes = linha.split()
        if len(partes) < 3 or partes[0] != nome:
            continue
        valor = partes[2].replace("%", "").replace(",", ".")
        try:
            x = float(valor)
        except ValueError:
            continue
        if partes[1] == "CPU/Load/User":
            cpu_u = x
        elif partes[1] == "CPU/Load/Kernel":
            cpu_k = x
        elif partes[1] == "RAM/Usage/Used":
            ram = x / 1024 if len(partes) < 4 or partes[3].lower().startswith("k") else x  # kB → MiB
    cpu = round(cpu_u + cpu_k, 1) if cpu_u is not None and cpu_k is not None else None
    return {"cpu_pct": cpu, "memoria_usada_mib": round(ram) if ram is not None else None}


def op_metricas(vbox, _dados, amostrador=None):
    total, livre = memoria_host()
    vms = []
    for nome in vbox.listar():
        if not RE_NOME.fullmatch(nome):
            continue
        s = vbox.resumo(nome)
        if s.get("projeto") != PROJETO:
            continue
        item = {"nome": nome, "estado": s["estado"], "vcpus_atribuidas": s["cpus"], "memoria_atribuida_mib": s["memoria_mib"]}
        if s["estado"] == "running":
            item.update(_metrica_vm(vbox, nome))
        vms.append(item)
    return {"instante": time.time(), "intervalo_s": amostrador.intervalo_s if amostrador else None,
            "host": {"cpu_pct": amostrador.valor if amostrador else None, "memoria_total_mib": total, "memoria_livre_mib": livre,
                     "memoria_usada_mib": total - livre, "disco_livre_gib": _disco_livre_gib(vbox.cfg)},
            "vms": vms, "fonte_host": "GetSystemTimes/GlobalMemoryStatusEx (computador físico, não o Debian virtualizado)",
            "fonte_vms": "VBoxManage metrics query (CPU/Load, RAM/Usage), período 5 s"}


def op_consultar(vbox, dados):
    nome = _txt(dados, "nome", RE_NOME, "Nome da VM")
    return vbox.resumo(nome)


def op_buscar(vbox, dados):
    """Procura a VM criada por uma operação (usado para reconciliar após timeout)."""
    op = _txt(dados, "operacao_id", RE_OPERACAO, "Operação")
    for nome in vbox.listar():
        if RE_NOME.fullmatch(nome) and vbox.extradata(nome, "lab/operacao") == op and vbox.extradata(nome, "lab/projeto") == PROJETO:
            return vbox.resumo(nome)
    return {"existe": False}


def op_clonar(vbox, dados):
    nome = _txt(dados, "nome", RE_NOME, "Nome da VM")
    base = _txt(dados, "base", RE_BASE, "Imagem-base")
    op = _txt(dados, "operacao_id", RE_OPERACAO, "Operação")
    dono = _txt(dados, "dono", RE_DONO, "Proprietário")
    if base not in vbox.cfg["bases"]:
        raise ErroAgente("base_desconhecida", "Imagem-base fora da lista autorizada do agente.", 403)
    with vbox.trava(nome):
        atual = vbox.resumo(nome)
        if atual["existe"]:
            if atual["projeto"] == PROJETO and atual["operacao_id"] == op:
                return {**atual, "repetida": True}  # a mesma operação repetida não duplica o clone
            raise ErroAgente("ja_existe", "Já existe uma VM com este nome.", 409)
        b = vbox.resumo(base)
        if not b["existe"]:
            raise ErroAgente("base_ausente", "A imagem-base não está registrada no VirtualBox do host.", 404)
        if b["estado"] != "poweroff":
            raise ErroAgente("base_em_uso", f"A imagem-base precisa estar desligada (estado: {b['estado']}).", 409)
        with vbox.clonagem:
            vbox.rodar(["clonevm", base, "--name", nome, "--register"], timeout=vbox.cfg["timeout_clonar_s"])
        for chave, valor in (("lab/projeto", PROJETO), ("lab/operacao", op), ("lab/dono", dono), ("lab/base", base)):
            vbox.rodar(["setextradata", nome, chave, valor])
        return {**vbox.resumo(nome), "repetida": False}


def op_configurar(vbox, dados):
    nome, r = _vm_do_projeto(vbox, dados)
    if r["estado"] != "poweroff":
        raise ErroAgente("vm_ligada", "A VM precisa estar desligada para ser configurada.", 409)
    cpus = _int(dados, "cpus", 1, vbox.cfg["max_cpus"], "vCPUs")
    memoria = _int(dados, "memoria_mib", 512, vbox.cfg["max_memoria_mib"], "Memória (MiB)")
    mac = _txt(dados, "mac", RE_MAC, "MAC")
    rede = _txt(dados, "rede", RE_REDE, "Rede")
    identidade = _txt(dados, "identidade", RE_IDENTIDADE, "Identidade")
    if rede not in vbox.cfg["redes"]:
        raise ErroAgente("rede_desconhecida", "Rede fora da lista autorizada do agente.", 403)
    if int(mac[:2], 16) & 1:
        raise ErroAgente("entrada_invalida", "MAC multicast não é permitido.")
    with vbox.trava(nome):
        vbox.modificar(nome, cpus, memoria, mac, rede)
        for chave in (DMI_PRODUTO, DMI_PRODUTO_EFI):
            vbox.rodar(["setextradata", nome, chave, "LAB-N2"])
        for chave in DMI_CHAVES_SERIAL:  # lido no convidado em /sys/class/dmi/id/product_serial (só root)
            vbox.rodar(["setextradata", nome, chave, identidade])
        return vbox.resumo(nome)


def op_iniciar(vbox, dados):
    nome, r = _vm_do_projeto(vbox, dados)
    with vbox.trava(nome):
        if r["estado"] == "running":
            return {**r, "repetida": True}
        if r["estado"] != "poweroff":
            raise ErroAgente("estado_invalido", f"A VM não pode ser iniciada no estado '{r['estado']}'.", 409)
        vbox.rodar(["startvm", nome, "--type", "headless"], timeout=120)
        return vbox.resumo(nome)


def op_desligar(vbox, dados):
    nome, r = _vm_do_projeto(vbox, dados)
    forcar = dados.get("forcar") is True
    with vbox.trava(nome):
        if r["estado"] == "poweroff":
            return {**r, "repetida": True}
        if r["estado"] != "running":
            raise ErroAgente("estado_invalido", f"A VM não pode ser desligada no estado '{r['estado']}'.", 409)
        vbox.rodar(["controlvm", nome, "poweroff" if forcar else "acpipowerbutton"])
        return vbox.resumo(nome)  # o desligamento ACPI depende do convidado: o console confere o estado depois


def op_limpar_identidade(vbox, dados):
    nome, _r = _vm_do_projeto(vbox, dados)
    with vbox.trava(nome):
        for chave in DMI_CHAVES_SERIAL:
            vbox.rodar(["setextradata", nome, chave])  # sem valor: remove a chave do arquivo da VM no host
        return {"nome": nome, "limpo": True}


def op_excluir(vbox, dados):
    nome, r = _vm_do_projeto(vbox, dados, exigir_uuid=True, exigir_dono=True)
    with vbox.trava(nome):
        if r["estado"] not in ("poweroff", "aborted", "saved"):
            if dados.get("forcar") is not True:
                raise ErroAgente("vm_ligada", "A VM está ligada; desligue-a antes de excluir (ou confirme o desligamento forçado).", 409)
            vbox.rodar(["controlvm", nome, "poweroff"], tolerar=True)
            for _ in range(20):
                if (vbox.resumo(nome).get("estado") or "") in ("poweroff", "aborted"):
                    break
                time.sleep(0.5)
        vbox.rodar(["unregistervm", nome, "--delete"], timeout=300)
        return {"nome": nome, "existe": vbox.resumo(nome)["existe"], "excluida": not vbox.resumo(nome)["existe"]}


def op_imagem_checksum(vbox, dados):
    """SHA-256 do disco da imagem-base (calculado sob demanda; fica no catálogo como versão/checksum da base)."""
    base = _txt(dados, "base", RE_BASE, "Imagem-base")
    if base not in vbox.cfg["bases"]:
        raise ErroAgente("base_desconhecida", "Imagem-base fora da lista autorizada do agente.", 403)
    d = vbox.info(base)
    if d is None:
        raise ErroAgente("base_ausente", "A imagem-base não está registrada.", 404)
    disco = next((v for k, v in d.items() if re.fullmatch(r"(SATA|IDE|SCSI|NVMe|VirtIO)[^=]*-0-0", k) and v.lower().endswith((".vdi", ".vmdk", ".vhd"))), None)
    if not disco or not os.path.isfile(disco):
        raise ErroAgente("disco_ausente", "Não foi possível localizar o disco da imagem-base.", 404)
    h = hashlib.sha256()
    with open(disco, "rb") as f:
        for bloco in iter(lambda: f.read(8 * 2**20), b""):
            h.update(bloco)
    return {"base": base, "sha256": h.hexdigest(), "arquivo": os.path.basename(disco)}


OPERACOES = {
    ("GET", "/v1/estado"): (op_estado, False),
    ("GET", "/v1/inventario"): (op_inventario, True),
    ("GET", "/v1/metricas"): (op_metricas, True),
    ("POST", "/v1/vm/consultar"): (op_consultar, False),
    ("POST", "/v1/vm/buscar"): (op_buscar, False),
    ("POST", "/v1/vm/clonar"): (op_clonar, False),
    ("POST", "/v1/vm/configurar"): (op_configurar, False),
    ("POST", "/v1/vm/iniciar"): (op_iniciar, False),
    ("POST", "/v1/vm/desligar"): (op_desligar, False),
    ("POST", "/v1/vm/limpar-identidade"): (op_limpar_identidade, False),
    ("POST", "/v1/vm/excluir"): (op_excluir, False),
    ("POST", "/v1/imagem/checksum"): (op_imagem_checksum, False),
}


# --- Autenticação ------------------------------------------------------------------------------------
def assinar(segredo, ts, nonce, metodo, caminho, corpo):
    msg = f"{ts}\n{nonce}\n{metodo}\n{caminho}\n{hashlib.sha256(corpo).hexdigest()}".encode()
    return hmac.new(segredo, msg, hashlib.sha256).hexdigest()


class Nonces:
    def __init__(self):
        self._vistos, self._trava = {}, threading.Lock()

    def novo(self, nonce, agora):
        with self._trava:
            for k in [k for k, v in self._vistos.items() if v < agora]:
                del self._vistos[k]
            if nonce in self._vistos:
                return False
            self._vistos[nonce] = agora + 2 * JANELA_TEMPO_S
            return True


class Servidor(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, cfg, segredo, vbox=None, amostrador=None):
        self.cfg, self.segredo = cfg, segredo
        self.vbox = vbox or Vbox(cfg)
        self.amostrador = amostrador
        self.nonces = Nonces()
        super().__init__((cfg["bind"], cfg["porta"]), Manipulador)


class Manipulador(BaseHTTPRequestHandler):
    server_version = "lab-agente"
    sys_version = ""
    protocol_version = "HTTP/1.1"
    timeout = 20

    def log_message(self, formato, *args):  # o log próprio abaixo não registra segredos nem corpos
        pass

    def _responder(self, http, corpo):
        bruto = json.dumps(corpo, ensure_ascii=False).encode("utf-8")
        self.send_response(http)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(bruto)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(bruto)

    def _tratar(self, metodo):
        t0, origem = time.monotonic(), self.client_address[0]
        self.close_connection = True
        caminho = urlsplit(self.path).path
        codigo = "ok"
        try:
            if origem not in self.server.cfg["origens"]:
                codigo = "origem_negada"
                raise ErroAgente("origem_negada", "Origem não autorizada.", 403)
            try:
                tam = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                tam = -1
            if not 0 <= tam <= LIMITE_CORPO:
                codigo = "corpo_invalido"
                raise ErroAgente("corpo_invalido", "Corpo ausente ou grande demais.", 413)
            corpo = self.rfile.read(tam) if tam else b""
            ts, nonce, ass = (self.headers.get(h, "") for h in ("X-Lab-Ts", "X-Lab-Nonce", "X-Lab-Assinatura"))
            agora = time.time()
            if not (ts.isdigit() and RE_NONCE.fullmatch(nonce) and RE_ASSINATURA.fullmatch(ass)):
                codigo = "assinatura_invalida"
                raise ErroAgente("nao_autenticado", "Pedido sem autenticação válida.", 401)
            esperada = assinar(self.server.segredo, ts, nonce, metodo, self.path, corpo)
            if not hmac.compare_digest(esperada, ass):
                codigo = "assinatura_invalida"
                raise ErroAgente("nao_autenticado", "Pedido sem autenticação válida.", 401)
            if abs(agora - int(ts)) > JANELA_TEMPO_S:
                codigo = "fora_da_janela"
                raise ErroAgente("pedido_expirado", "Carimbo de tempo fora da janela permitida (confira os relógios).", 401)
            if not self.server.nonces.novo(nonce, agora):
                codigo = "repeticao"
                raise ErroAgente("repeticao", "Pedido repetido.", 401)
            operacao = OPERACOES.get((metodo, caminho))
            if operacao is None:
                codigo = "operacao_desconhecida"
                raise ErroAgente("operacao_desconhecida", "Operação não existe neste agente.", 404)
            funcao, usa_amostrador = operacao
            dados = {}
            if metodo == "POST":
                try:
                    dados = json.loads(corpo.decode("utf-8") or "{}")
                except ValueError:
                    raise ErroAgente("json_invalido", "Corpo não é um JSON válido.") from None
                if not isinstance(dados, dict):
                    raise ErroAgente("json_invalido", "O corpo deve ser um objeto JSON.")
            resultado = funcao(self.server.vbox, dados, self.server.amostrador) if usa_amostrador else funcao(self.server.vbox, dados)
            self._responder(200, {"ok": True, "dados": resultado})
        except ErroAgente as e:
            codigo = e.codigo
            self._responder(e.http, {"ok": False, "erro": e.codigo, "mensagem": e.mensagem})
        except Exception:
            codigo = "erro_interno"
            log.exception("erro interno em %s %s", metodo, caminho)
            self._responder(500, {"ok": False, "erro": "erro_interno", "mensagem": "Erro interno do agente (veja o log)."})
        finally:
            log.info("%s %s %s -> %s (%d ms)", origem, metodo, caminho, codigo, (time.monotonic() - t0) * 1000)

    def do_GET(self):  # noqa: N802
        self._tratar("GET")

    def do_POST(self):  # noqa: N802
        self._tratar("POST")


# --- Diagnóstico no VirtualBox real ---------------------------------------------------------------------
NOME_DIAGNOSTICO = "LAB-DIAG0000"


def diagnostico(cfg, saida=print):
    """Prova, no VirtualBox REAL deste computador, cada comando que o agente usa, com uma VM descartável (sem disco).

    Existe porque a sintaxe do VBoxManage muda entre versões e o código foi escrito sem acesso ao seu VirtualBox:
    este roteiro mostra, em vez de supor, o que funciona. Não toca nas bases nem em VMs que não sejam a descartável.
    Retorna 0 se nenhuma verificação FALHOU (AVISO não conta como falha).
    """
    vbox = Vbox(cfg)
    nome = NOME_DIAGNOSTICO
    linhas = []

    def passo(titulo, fn):
        try:
            nivel, detalhe = fn()
        except ErroAgente as e:
            nivel, detalhe = "FALHA", e.mensagem
        except Exception as e:  # noqa: BLE001 - o diagnóstico precisa continuar e relatar
            nivel, detalhe = "FALHA", f"{type(e).__name__}: {e}"
        linhas.append((nivel, titulo, detalhe))
        saida(f"[{nivel:<5}] {titulo}: {detalhe}")

    def versao():
        return "OK", f"VirtualBox {vbox.versao()}"

    def bases():
        partes, nivel = [], "OK"
        for b in cfg["bases"]:
            r = vbox.resumo(b, extras=False)
            if not r["existe"]:
                partes.append(f"{b}: ainda não registrada")
                nivel = "AVISO"
                continue
            i = vbox.info(b) or {}
            partes.append(f"{b}: {r['estado']}, firmware {i.get('firmware', '?')}, {i.get('cpus', '?')} vCPU, {i.get('memory', '?')} MiB")
            if r["estado"] != "poweroff":
                nivel = "AVISO"
        return nivel, "; ".join(partes)

    def limpar_antiga():
        if vbox.resumo(nome, extras=False)["existe"]:
            vbox.rodar(["controlvm", nome, "poweroff"], tolerar=True)
            vbox.rodar(["unregistervm", nome, "--delete"])
            return "AVISO", "havia uma VM descartável de um diagnóstico interrompido; removida"
        return "OK", "nenhuma sobra de diagnóstico anterior"

    def criar():
        vbox.rodar(["createvm", "--name", nome, "--ostype", "Linux_64", "--register"])
        return "OK", "VM descartável criada e registrada"

    def marcar():
        vbox.rodar(["setextradata", nome, "lab/projeto", PROJETO])
        lido = vbox.extradata(nome, "lab/projeto")
        return ("OK", "setextradata/getextradata coerentes") if lido == PROJETO else ("FALHA", f"valor lido: {lido!r}")

    def configurar():
        vbox.modificar(nome, 1, 512, "08:00:27:aa:bb:01", cfg["redes"][0])
        i = vbox.info(nome) or {}
        esperado = {"cpus": "1", "memory": "512", "macaddress1": "080027AABB01", "intnet1": cfg["redes"][0]}
        errados = {k: i.get(k) for k, v in esperado.items() if str(i.get(k, "")).upper() != v.upper()}
        if errados:
            return "FALHA", f"valores diferentes do pedido: {errados}"
        return "OK", f"modifyvm aplicado e conferido (grafia {'nova, com hífen' if vbox._grafia == 0 else 'antiga, sem hífen'})"

    def identidade():
        for chave in DMI_CHAVES_SERIAL:
            vbox.rodar(["setextradata", nome, chave, "lab1;diag;u;x"])
            if vbox.extradata(nome, chave) != "lab1;diag;u;x":
                return "FALHA", f"não consegui gravar {chave}"
            vbox.rodar(["setextradata", nome, chave])
            if vbox.extradata(nome, chave):
                return "FALHA", f"não consegui remover {chave}"
        return "OK", "serial DMI gravado e removido (BIOS e EFI)"

    def metricas():
        vbox.rodar(["metrics", "setup", "--period", "5", "--samples", "1", nome, "CPU/Load,RAM/Usage"])
        r = vbox.rodar(["metrics", "query", nome, "CPU/Load/User,CPU/Load/Kernel,RAM/Usage/Used"])
        return "OK", "metrics setup/query aceitos (valores só existem com a VM ligada)" + ("" if r.stdout.strip() else " — saída vazia")

    def listar():
        r = vbox.rodar(["list", "vms"])
        return ("OK", "list vms mostra a VM descartável") if f'"{nome}"' in r.stdout else ("FALHA", "a VM não aparece em list vms")

    def host():
        total, livre = memoria_host()
        return "OK", f"{total} MiB de RAM ({livre} MiB livres), {os.cpu_count()} CPUs lógicas, {_disco_livre_gib(cfg)} GiB livres para VMs"

    def excluir():
        vbox.rodar(["controlvm", nome, "poweroff"], tolerar=True)
        vbox.rodar(["unregistervm", nome, "--delete"], tolerar=True)
        if vbox.resumo(nome, extras=False)["existe"]:
            return "FALHA", "a VM descartável continua registrada"
        return "OK", "VM descartável excluída"

    try:
        passo("VBoxManage responde", versao)
        passo("Imagens-base", bases)
        passo("Sobras de diagnóstico", limpar_antiga)
        passo("Criar VM descartável", criar)
        if linhas[-1][0] != "FALHA":
            passo("Marcar a VM (extradata)", marcar)
            passo("Configurar (CPU, memória, MAC, rede interna)", configurar)
            passo("Identidade inicial (serial DMI)", identidade)
            passo("Métricas", metricas)
            passo("Listar VMs", listar)
    finally:
        passo("Excluir VM descartável", excluir)
    passo("Recursos do computador", host)
    falhas = [x for x in linhas if x[0] == "FALHA"]
    saida(f"\nResultado: {len(linhas) - len(falhas)} verificação(ões) sem falha, {len(falhas)} falha(s).")
    return 1 if falhas else 0


def principal(argv=None):
    ap = argparse.ArgumentParser(description="Agente do laboratório virtual (host físico)")
    ap.add_argument("--config", required=True)
    ap.add_argument("--diagnostico", action="store_true",
                    help="testa os comandos do VBoxManage com uma VM descartável e sai (não inicia o servidor)")
    a = ap.parse_args(argv)
    cfg = carregar_config(a.config)
    if a.diagnostico:
        raise SystemExit(diagnostico(cfg))
    if cfg["bind"] in ("0.0.0.0", "", "::") and not cfg["permitir_qualquer_bind"]:
        raise SystemExit("Recusado: o agente deve escutar apenas no IP da rede host-only (ex.: 192.168.56.1).")
    manipuladores = [logging.FileHandler(cfg["log"], encoding="utf-8")]
    if sys.stderr is not None:  # com pythonw.exe (tarefa agendada) não há console
        manipuladores.append(logging.StreamHandler())
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", handlers=manipuladores)
    segredo = ler_segredo(cfg)
    amostrador = AmostradorCpu(5)
    amostrador.start()
    servidor = Servidor(cfg, segredo, amostrador=amostrador)
    log.info("agente v%s em %s:%s (origens: %s)", VERSAO, cfg["bind"], cfg["porta"], ", ".join(cfg["origens"]))
    try:
        servidor.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        amostrador.parar()
        servidor.server_close()


if __name__ == "__main__":
    principal()
