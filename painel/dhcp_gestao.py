"""DHCP gerenciado (Kea DHCPv4): parâmetros e reservas versionados, concessões reais lidas do servidor.

Três conceitos que a tela e a documentação distinguem:
  - RESERVA: regra da configuração (MAC → IP). Vale para o próximo pedido do cliente.
  - CONCESSÃO: registro do Kea de que um IP foi emprestado a um MAC até certo instante.
  - RENOVAÇÃO: o cliente pede de novo antes de a concessão vencer; o Kea estende o prazo.
Remover uma reserva NÃO revoga a concessão ativa: o cliente mantém o endereço até o vencimento.

Fluxo de uma alteração: valida → grava a versão (cópia completa) como "aplicando" → o agente valida o
arquivo com `kea-dhcp4 -t`, troca e reinicia o serviço → o console confere o que o agente leu do
arquivo → só então a versão vira "atual". Se a conferência falhar, a versão anterior é reaplicada.
"""

import ipaddress
import re
import time
import uuid

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from . import auditoria, operacao_servicos, tarefas
from .integracao import agente
from .integracao.erros import ErroConsole, ResultadoDesconhecido
from .models import DhcpVersao, Tarefa

RE_HOST = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")
RE_DOMINIO = re.compile(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)*[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")
VALIDADE = (60, 604800)
ESTADO_CONCESSAO = {0: "expirada", 1: "recusada", 2: "recuperada"}


def _cfg():
    return settings.DHCP


def _rede():
    return ipaddress.ip_network(_cfg()["rede"])


def _infra():
    return {ipaddress.IPv4Address(x) for x in _cfg()["infra"]}


def _erro(msg, codigo="entrada_invalida"):
    return ErroConsole(msg, codigo)


# --- Normalização -------------------------------------------------------------------------------------
def normalizar_mac(texto):
    bruto = re.sub(r"[:\-.]", "", (texto or "").strip().lower())
    if not re.fullmatch(r"[0-9a-f]{12}", bruto):
        raise _erro("MAC inválido: use 6 pares hexadecimais, como 08:00:27:aa:bb:cc.")
    mac = ":".join(bruto[i:i + 2] for i in range(0, 12, 2))
    if int(bruto[:2], 16) & 1 or bruto == "0" * 12:
        raise _erro("MAC inválido: multicast, broadcast ou zerado não identificam um cliente.")
    return mac


def _ip(texto, rotulo="Endereço"):
    try:
        return ipaddress.IPv4Address((texto or "").strip())
    except ValueError:
        raise _erro(f"{rotulo} IPv4 inválido: {str(texto)[:40]!r}.") from None


def normalizar_reserva(entrada):
    mac = normalizar_mac(entrada.get("mac"))
    ip = _ip(entrada.get("ip"))
    host = (entrada.get("hostname") or "").strip().lower()
    if host and not RE_HOST.fullmatch(host):
        raise _erro("Nome do cliente inválido: letras minúsculas, números e hífen (até 63).")
    return {"mac": mac, "ip": str(ip), "hostname": host}


def _comparavel(config):
    return {"subnet": config["subnet"], "pool": list(config["pool"]), "validade_s": config["validade_s"],
            "dns": list(config["dns"]), "dominio": config.get("dominio", ""),
            "reservas": sorted(({"mac": r["mac"], "ip": r["ip"], "hostname": r.get("hostname", "")}
                                for r in config["reservas"]), key=lambda r: r["mac"])}


# --- Validação do conjunto ---------------------------------------------------------------------------------
def validar_config(c):
    rede, infra = _rede(), _infra()
    ini, fim = _ip(c["pool"][0], "Início da faixa"), _ip(c["pool"][1], "Fim da faixa")
    if ini not in rede or fim not in rede or ini in (rede.network_address, rede.broadcast_address) \
            or fim in (rede.network_address, rede.broadcast_address):
        raise _erro(f"A faixa dinâmica deve estar dentro de {rede} (sem o endereço de rede e de broadcast).")
    if ini > fim:
        raise _erro("O início da faixa deve ser menor ou igual ao fim.")
    for fixo in sorted(infra):
        if ini <= fixo <= fim:
            raise _erro(f"A faixa dinâmica não pode conter o endereço fixo de infraestrutura {fixo}.", "conflito")
    if not isinstance(c["validade_s"], int) or not VALIDADE[0] <= c["validade_s"] <= VALIDADE[1]:
        raise _erro(f"Duração da concessão fora da faixa {VALIDADE[0]} a {VALIDADE[1]} segundos.")
    dns = [_ip(x, "Servidor DNS") for x in c["dns"]]
    if not 1 <= len(dns) <= 3 or len(set(dns)) != len(dns):
        raise _erro("Informe de 1 a 3 servidores DNS diferentes.")
    for d in dns:
        if d.is_loopback or d.is_multicast or d.is_unspecified or d.is_reserved:
            raise _erro(f"Servidor DNS inválido para clientes: {d}.")
    if c.get("dominio") and not RE_DOMINIO.fullmatch(c["dominio"]):
        raise _erro("Domínio inválido.")
    if len(c["reservas"]) > _cfg()["max_reservas"]:
        raise _erro(f"Limite de {_cfg()['max_reservas']} reservas atingido.", "limite")
    macs, ips, nomes = {}, {}, {}
    for r in c["reservas"]:
        ip = ipaddress.IPv4Address(r["ip"])
        if ip not in rede or ip in (rede.network_address, rede.broadcast_address):
            raise _erro(f"O endereço {ip} está fora da sub-rede {rede}.")
        if ip in infra:
            raise _erro(f"O endereço {ip} é fixo de infraestrutura e não pode ser reservado.", "conflito")
        if ini <= ip <= fim:
            raise _erro(f"O endereço {ip} está dentro da faixa dinâmica ({ini} a {fim}): reserve fora dela.", "conflito")
        if r["mac"] in macs:
            raise _erro(f"O MAC {r['mac']} já tem a reserva {macs[r['mac']]}.", "duplicado")
        if r["ip"] in ips:
            raise _erro(f"O endereço {r['ip']} já está reservado para {ips[r['ip']]}.", "duplicado")
        if r["hostname"] and r["hostname"] in nomes:
            raise _erro(f"O nome {r['hostname']} já está em uso por outra reserva.", "duplicado")
        macs[r["mac"]], ips[r["ip"]] = r["ip"], r["mac"]
        if r["hostname"]:
            nomes[r["hostname"]] = r["mac"]


def _id_novo():
    return uuid.uuid4().hex[:8]


def concessoes_brutas():
    """Concessões lidas do servidor ({} se o agente não responder: a validação segue sem esta checagem)."""
    try:
        return agente.chamar("dhcp_concessoes")
    except ErroConsole:
        return {"concessoes": [], "agora": int(time.time())}


def _conflito_concessao(ip, mac):
    d = concessoes_brutas()
    for c in d["concessoes"]:
        if c["ip"] == ip and c["estado"] == 0 and c["expira"] > d["agora"] and c["mac"] != mac:
            raise _erro(f"O endereço {ip} está emprestado agora ao MAC {c['mac']} (concessão ativa por mais "
                        f"{c['expira'] - d['agora']} s). Escolha outro endereço ou aguarde o vencimento.", "conflito_concessao")


def aplicar_mudanca(config, acao, entrada=None, id_=None):
    """Nova configuração (cópia) com a mudança pedida, já validada. Não grava nada."""
    novo = {**{k: (list(v) if isinstance(v, list) else v) for k, v in config.items()},
            "reservas": [dict(r) for r in config["reservas"]]}
    entrada = entrada or {}
    if acao == "criar_reserva":
        r = normalizar_reserva(entrada)
        _conflito_concessao(r["ip"], r["mac"])
        novo["reservas"].append({"id": _id_novo(), **r})
    elif acao in ("alterar_reserva", "remover_reserva"):
        alvo = next((r for r in novo["reservas"] if r["id"] == id_), None)
        if alvo is None:
            raise ErroConsole("Reserva não encontrada.", "nao_encontrado_reserva")
        if acao == "remover_reserva":
            novo["reservas"].remove(alvo)
        else:
            r = normalizar_reserva(entrada)
            _conflito_concessao(r["ip"], r["mac"])
            alvo.update(r)
    elif acao == "parametros":
        try:
            validade = int(str(entrada.get("validade_s", "")).strip())
        except ValueError:
            raise _erro("Duração da concessão inválida: informe segundos.") from None
        novo.update(pool=[str(_ip(entrada.get("pool_inicio"), "Início da faixa")), str(_ip(entrada.get("pool_fim"), "Fim da faixa"))],
                    validade_s=validade,
                    dns=[str(_ip(x.strip(), "Servidor DNS")) for x in str(entrada.get("dns", "")).split(",") if x.strip()],
                    dominio=(entrada.get("dominio") or "").strip().lower())
    else:
        raise ErroConsole("Ação desconhecida.", "acao_invalida")
    validar_config(novo)
    return novo


def diferenca(antes, depois):
    saida = {}
    for chave, rotulo in (("pool", "faixa dinâmica"), ("validade_s", "duração da concessão (s)"), ("dns", "servidores DNS"),
                          ("dominio", "domínio")):
        if antes.get(chave) != depois.get(chave):
            fmt = (lambda v: " – ".join(v) if chave == "pool" else ", ".join(v) if chave == "dns" else v)
            saida[rotulo] = {"de": fmt(antes[chave]), "para": fmt(depois[chave])}
    a, d = {r["id"]: r for r in antes["reservas"]}, {r["id"]: r for r in depois["reservas"]}
    for id_ in sorted(set(a) | set(d)):
        ra, rd = a.get(id_), d.get(id_)
        if ra == rd:
            continue
        base = rd or ra
        fmt = lambda r: f"{r['mac']} → {r['ip']}" + (f" ({r['hostname']})" if r["hostname"] else "") if r else None  # noqa: E731
        saida[f"reserva {base['mac']}"] = {"de": fmt(ra), "para": fmt(rd)}
    return saida


def _resumo_diff(dif):
    if not dif:
        return "sem mudança"
    partes = []
    for k, v in list(dif.items())[:3]:
        partes.append(f"{k}: " + ("criada" if v["de"] is None else "removida" if v["para"] is None else f"{v['de']} → {v['para']}"))
    return "; ".join(partes) + (f" (+{len(dif) - 3})" if len(dif) > 3 else "")


# --- Versões ---------------------------------------------------------------------------------------------------
def atual():
    return DhcpVersao.objects.filter(estado="atual").first()


def inicializado():
    """Só versões que valeram (ou podem ter valido) contam: uma primeira aplicação recusada/revertida permite tentar de novo."""
    return DhcpVersao.objects.exclude(estado__in=("recusada", "revertida")).exists()


def _historico(v):
    return {"versao": v.versao, "estado": v.estado, "origem": v.origem, "restaura_versao": v.restaura_versao,
            "descricao": v.descricao, "autor": v.autor, "perfil": v.perfil, "criada_em": v.criada_em.isoformat(),
            "validacao": v.validacao, "tarefa_id": v.tarefa_id, "reservas": len(v.config["reservas"])}


def listar_concessoes(config=None):
    """Concessões reais do Kea, rotuladas como reserva ou dinâmica, ativa ou não."""
    d = agente.chamar("dhcp_concessoes")
    reservas = {r["mac"]: r for r in (config or {}).get("reservas", [])}
    itens = []
    for c in d["concessoes"]:
        r = reservas.get(c["mac"])
        tipo = "reserva" if r and r["ip"] == c["ip"] else "dinâmica (MAC com reserva em outro IP)" if r else "dinâmica"
        ativa = c["estado"] == 0 and c["expira"] > d["agora"]
        itens.append({**c, "tipo": tipo, "ativa": ativa,
                      "situacao": "ativa" if ativa else ESTADO_CONCESSAO.get(c["estado"], "desconhecida"),
                      "restam_s": max(0, c["expira"] - d["agora"]) if ativa else 0,
                      "obtida_ou_renovada_em": c["expira"] - c["validade_s"]})
    itens.sort(key=lambda i: (not i["ativa"], tuple(int(x) for x in i["ip"].split("."))))
    return {"itens": itens, "agora": d["agora"], "arquivo": d.get("arquivo", True)}


def ip_por_mac(mac):
    """Endereço da concessão ativa mais recente deste MAC (usado pelo laboratório virtual); None se não houver."""
    try:
        d = agente.chamar("dhcp_concessoes")
    except ErroConsole:
        return None
    ativos = [c for c in d["concessoes"] if c["mac"] == mac.lower() and c["estado"] == 0 and c["expira"] > d["agora"]]
    return max(ativos, key=lambda c: c["expira"])["ip"] if ativos else None


def resumo():
    v = atual()
    dados = {"inicializado": inicializado(), "versao_atual": v.versao if v else None,
             "config": None, "historico": [_historico(x) for x in DhcpVersao.objects.all()[:15]],
             "infra": _cfg()["infra"], "rede": _cfg()["rede"]}
    if v:
        dados["config"] = v.config
    try:
        e = agente.chamar("dhcp_estado")
        dados["agente"] = {k: e.get(k) for k in ("ativo", "estado", "escutando_udp67", "interface", "servidor")}
        dados["agente"]["confere"] = bool(v and e.get("config") and _comparavel(e["config"]) == _comparavel(v.config))
    except ErroConsole as e:
        dados["agente"] = {"erro": e.codigo, "mensagem": e.mensagem}
    try:
        dados["concessoes"] = listar_concessoes(v.config if v else None)
    except ErroConsole as e:
        dados["concessoes"] = {"itens": [], "erro": e.mensagem}
    return dados


# --- Solicitação e execução ------------------------------------------------------------------------------
def solicitar(usuario, perfil, acao, entrada=None, id_=None, versao=None, idem=""):
    if operacao_servicos.CHAVE_IDEM.match(idem or ""):
        repetida = Tarefa.objects.filter(usuario=usuario.get_username(), chave=idem).first()
        if repetida is not None:
            return repetida, False
    v = atual()
    if v is None:
        raise ErroConsole("O DHCP ainda não foi inicializado (execute 'manage.py dhcp_inicializar').", "dhcp_nao_inicializado")
    if acao == "restaurar":
        alvo = DhcpVersao.objects.filter(versao=versao, estado__in=("anterior", "atual")).first()
        if alvo is None:
            raise ErroConsole("Só versões que já estiveram em vigor podem ser restauradas.", "versao_invalida")
        if alvo.estado == "atual":
            raise ErroConsole(f"A versão {alvo.versao} já é a que está em vigor.", "sem_mudanca")
        validar_config(alvo.config)
        descricao = f"restaurar v{alvo.versao}"
    else:
        novo = aplicar_mudanca(v.config, acao, entrada, id_)
        descricao = _resumo_diff(diferenca(v.config, novo))
        if descricao == "sem mudança":
            raise ErroConsole("Nada mudou: a configuração já é esta.", "sem_mudanca")
    return tarefas.solicitar(
        usuario.get_username(), "dhcp.alterar", "servico:dhcp", f"DHCP {acao}: {descricao}"[:200],
        {"acao": acao, "entrada": entrada or {}, "id": id_, "versao": versao, "perfil": perfil},
        exclusivo=True, chave=idem if operacao_servicos.CHAVE_IDEM.match(idem or "") else "",
    )


def _prazo():
    return _cfg().get("prazo_verificacao", 8)


def _verificar(esperada):
    """'' se o Kea está ativo com a configuração esperada em uso; senão, o motivo."""
    fim, motivo = time.monotonic() + _prazo(), ""
    while True:
        try:
            e = agente.chamar("dhcp_estado")
            if not e.get("ativo"):
                motivo = f"o serviço está '{e.get('estado')}'"
            elif not e.get("config") or _comparavel(e["config"]) != _comparavel(esperada):
                motivo = "a configuração em uso no servidor difere da aplicada"
            else:
                return ""
        except ErroConsole as err:
            motivo = f"não foi possível verificar ({err.codigo})"
        if time.monotonic() >= fim:
            return motivo
        time.sleep(0.5)


def _enviar(backup_id, config):
    agente.chamar("dhcp_aplicar", id=backup_id, config=config, mutante=True)


def _criar_versao(config, origem, descricao, autor, perfil, tarefa=None, restaura=None):
    ultimo = DhcpVersao.objects.order_by("-versao").first()
    numero = (ultimo.versao if ultimo else 0) + 1
    return DhcpVersao.objects.create(
        versao=numero, config=config, estado="aplicando", origem=origem, restaura_versao=restaura,
        descricao=descricao[:200], autor=autor, perfil=perfil, tarefa_id=tarefa.id if tarefa else None,
        correlacao=tarefa.correlacao if tarefa else "", backup_id=f"v{numero}" + (f"-t{tarefa.id}" if tarefa else ""))


def _efetivar(nova, validacao):
    with transaction.atomic():
        DhcpVersao.objects.filter(estado="atual").update(estado="anterior")
        nova.estado, nova.aplicada_em, nova.validacao = "atual", timezone.now(), validacao
        nova.save(update_fields=["estado", "aplicada_em", "validacao"])


def _aplicar_e_verificar(nova, anterior, t=None):
    try:
        _enviar(nova.backup_id, nova.config)
    except ResultadoDesconhecido:
        nova.estado, nova.validacao = "incerta", "o agente não respondeu: reconcilie antes de repetir"
        nova.save(update_fields=["estado", "validacao"])
        raise
    except ErroConsole as e:
        nova.estado, nova.validacao = "recusada", e.mensagem[:255]
        nova.save(update_fields=["estado", "validacao"])
        raise ErroConsole(f"Alteração recusada: {e.mensagem} A configuração em vigor continua valendo.", e.codigo) from e
    if t:
        tarefas.atualizar(t, 70, "serviço reiniciado; conferindo a configuração em uso")
    falha = _verificar(nova.config)
    if not falha:
        _efetivar(nova, "validada com kea-dhcp4 -t, aplicada e conferida no servidor")
        return
    try:
        if anterior is None:
            raise ErroConsole("sem versão anterior", "sem_anterior")
        _enviar(f"{nova.backup_id}-volta"[:40], anterior)
        desfecho = "configuração anterior reaplicada automaticamente"
    except ErroConsole as e:
        desfecho = f"ATENÇÃO: a reversão automática falhou ({e.codigo}); restaure manualmente"
    nova.estado, nova.validacao = "revertida", f"{falha}; {desfecho}"[:255]
    nova.save(update_fields=["estado", "validacao"])
    raise ErroConsole(f"A verificação falhou: {falha}; {desfecho}.", "verificacao")


def _auditar(t, resultado, detalhe, dif=None):
    auditoria.registrar(None, "dhcp", t.parametros.get("acao", "alterar"), resultado, detalhe, dif,
                        usuario=t.usuario, perfil=t.parametros.get("perfil", "-"), correlacao=t.correlacao)


def _alterar(t):
    p = t.parametros
    v = atual()
    if v is None:
        raise ErroConsole("O DHCP ainda não foi inicializado.", "dhcp_nao_inicializado")
    if p["acao"] == "restaurar":
        alvo = DhcpVersao.objects.filter(versao=p["versao"], estado__in=("anterior", "atual")).first()
        if alvo is None or alvo.estado == "atual":
            raise ErroConsole("A versão pedida não pode mais ser restaurada.", "versao_invalida")
        novo, origem, restaura = alvo.config, "restauracao", alvo.versao
        validar_config(novo)
    else:
        novo, origem, restaura = aplicar_mudanca(v.config, p["acao"], p.get("entrada"), p.get("id")), "alteracao", None
    dif = diferenca(v.config, novo)
    if not dif:
        raise ErroConsole("Nada mudou: a configuração já é esta.", "sem_mudanca")
    nova = _criar_versao(novo, origem, _resumo_diff(dif), t.usuario, p.get("perfil", ""), t, restaura)
    tarefas.atualizar(t, 25, f"versão {nova.versao}: validação, troca do arquivo e reinício")
    _aplicar_e_verificar(nova, v.config, t)
    return {"detalhe": f"v{v.versao} → v{nova.versao}: {_resumo_diff(dif)}", "versao": nova.versao, "diferenca": dif}


def _executor(t):
    try:
        r = _alterar(t)
    except ResultadoDesconhecido:
        _auditar(t, "falha", f"tarefa #{t.id}: resultado desconhecido")
        raise
    except ErroConsole as e:
        _auditar(t, "falha", f"tarefa #{t.id} [{e.codigo}]")
        raise
    _auditar(t, "sucesso", f"tarefa #{t.id} v{r['versao']}", r["diferenca"])
    return {k: r[k] for k in ("detalhe", "versao")}


tarefas.EXECUTORES["dhcp.alterar"] = _executor


def inicializar(autor="sistema", mac_cliente="", ip_cliente="192.168.100.20", nome_cliente="cliente"):
    """Versão 1: parâmetros da semente e, se informado, a reserva do cliente Ubuntu."""
    if inicializado():
        return None
    s = _cfg()["semente"]
    config = {"subnet": _cfg()["rede"], "pool": list(s["pool"]), "validade_s": s["validade_s"], "dns": list(s["dns"]),
              "dominio": s["dominio"], "reservas": []}
    if mac_cliente:
        config["reservas"].append({"id": _id_novo(), **normalizar_reserva({"mac": mac_cliente, "ip": ip_cliente, "hostname": nome_cliente})})
    validar_config(config)
    nova = _criar_versao(config, "original", "configuração inicial do laboratório", autor, "-")
    _aplicar_e_verificar(nova, None)
    auditoria.registrar(None, "dhcp", "inicializar", "sucesso", f"v1: {len(config['reservas'])} reserva(s)", None,
                        usuario=autor, perfil="-", correlacao="")
    return nova


def reconciliar(t):
    """Resultado desconhecido: o arquivo em uso diz se a versão pretendida chegou a valer."""
    v = DhcpVersao.objects.filter(tarefa_id=t.id, estado__in=("aplicando", "incerta")).first()
    try:
        e = agente.chamar("dhcp_estado")
    except ErroConsole as err:
        raise ErroConsole("Não foi possível consultar o servidor DHCP agora; tente reconciliar de novo.", err.codigo) from err
    if v is not None and e.get("ativo") and e.get("config") and _comparavel(e["config"]) == _comparavel(v.config):
        _efetivar(v, "reconciliado: o servidor usa esta configuração")
        tarefas.encerrar(t, "concluida", "reconciliado: a configuração pretendida está em uso")
        _auditar(t, "sucesso", f"tarefa #{t.id} reconciliada", {"configuracao": {"real": "igual", "esperado": "igual"}})
    else:
        if v is not None:
            v.estado, v.validacao = "recusada", "reconciliado: a configuração pretendida não está em uso"
            v.save(update_fields=["estado", "validacao"])
        tarefas.encerrar(t, "falha", "reconciliado: a configuração pretendida não está em uso; pode repetir")
        _auditar(t, "falha", f"tarefa #{t.id} reconciliada [configuracao_diferente]")
    return t
