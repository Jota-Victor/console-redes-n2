"""DNS interno gerenciado: registros versionados, validação, aplicação pelo agente e verificação por consulta real.

Fluxo de cada alteração (criar, alterar, remover ou restaurar):
  1. valida a entrada e o conjunto resultante (nomes, tipos, valores, duplicidades, dependências);
  2. grava a nova versão (cópia COMPLETA dos registros) como "aplicando", com serial maior que o em vigor;
  3. o agente valida de novo, gera as zonas, confere com named-checkzone, troca os arquivos e recarrega;
  4. o console consulta o próprio servidor (UDP e TCP): o serial SOA deve ser o novo e cada registro
     alterado deve responder como esperado;
  5. só então a versão vira "atual". Se a verificação falhar, a versão anterior é reaplicada com um
     serial ainda maior (o serial nunca volta) e a nova fica "revertida".
"""

import hashlib
import ipaddress
import re
import time
import uuid

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from . import auditoria, operacao_servicos, tarefas
from .integracao import agente, dns
from .integracao.erros import ErroConsole, ResultadoDesconhecido
from .models import DnsVersao, Tarefa

TIPOS_DIRETA = ("A", "CNAME", "MX", "TXT")
ROTULO = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
RE_NOME = re.compile(rf"(?:{ROTULO})(?:\.{ROTULO})*")
RE_OCTETO = re.compile(r"(?:[1-9]|[1-9]\d|1\d\d|2[0-4]\d|25[0-4])")
RE_TXT = re.compile(r"[A-Za-z0-9 ._:=/+@-]{1,200}")
TTL_MIN, TTL_MAX = 60, 86400


def _cfg():
    return settings.DNS


def _redes():
    return [ipaddress.ip_network(r) for r in _cfg()["redes"]]


def _prefixo_ptr():
    """'192.168.100.' a partir de '100.168.192.in-addr.arpa'."""
    partes = _cfg()["reversa"].split(".")[:3]
    return ".".join(reversed(partes)) + "."


def fqdn(r):
    if r["zona"] == "reversa":
        return f"{r['nome']}.{_cfg()['reversa']}"
    return _cfg()["zona"] if r["nome"] == "@" else f"{r['nome']}.{_cfg()['zona']}"


def _valor_exibido(r):
    return f"{r['prio']} {r['valor']}" if r["tipo"] == "MX" else r["valor"]


def descrever(r):
    return f"{fqdn(r)} {r['tipo']} {_valor_exibido(r)}"


# --- Normalização e validação de uma entrada -----------------------------------------------------------
def _erro(msg, codigo="entrada_invalida"):
    return ErroConsole(msg, codigo)


def _normalizar_nome(tipo, nome):
    nome = (nome or "").strip().lower()
    if tipo == "PTR":
        sufixo = "." + _cfg()["reversa"]
        if nome.endswith(sufixo):
            nome = nome[: -len(sufixo)]
        elif nome.startswith(_prefixo_ptr()):
            nome = nome[len(_prefixo_ptr()):]
        if not RE_OCTETO.fullmatch(nome):
            raise _erro(f"PTR: informe o último número do endereço (1 a 254) da rede {_prefixo_ptr()}0/24.")
        return nome
    zona = _cfg()["zona"]
    if nome in ("", "@", zona):
        return "@"
    if nome.endswith("." + zona):
        nome = nome[: -len(zona) - 1]
    if nome.endswith(".") or not RE_NOME.fullmatch(nome) or len(nome) > 100:
        raise _erro("Nome inválido: use letras minúsculas, números e hífen, sem ponto no fim (ex.: teste).")
    return nome


def _normalizar_alvo(valor):
    zona, v = _cfg()["zona"], (valor or "").strip().lower()
    if v.endswith("."):
        pass
    elif v.endswith("." + zona):
        v += "."
    elif "." not in v and v:
        v = f"{v}.{zona}."
    else:
        raise _erro(f"O destino deve ser um nome da zona {zona}.")
    if not v.endswith(f".{zona}.") or not RE_NOME.fullmatch(v[: -len(zona) - 2]):
        raise _erro(f"O destino deve ser um nome da zona {zona}.")
    return v


def normalizar(entrada):
    """Converte a entrada do formulário em um registro limpo (sem id). Levanta ErroConsole se inválida."""
    tipo = str(entrada.get("tipo", "")).strip().upper()
    if tipo not in TIPOS_DIRETA + ("PTR",):
        raise _erro("Tipo não permitido. Use A, CNAME, MX, TXT ou PTR.")
    r = {"zona": "reversa" if tipo == "PTR" else "direta", "tipo": tipo, "nome": _normalizar_nome(tipo, entrada.get("nome"))}
    bruto = str(entrada.get("valor", "")).strip()
    if tipo == "A":
        try:
            ip = ipaddress.IPv4Address(bruto)
        except ValueError:
            raise _erro(f"Endereço IPv4 inválido: {bruto[:40]!r}.") from None
        if not any(ip in rede for rede in _redes()):
            raise _erro(f"O endereço {ip} está fora das redes autorizadas ({', '.join(_cfg()['redes'])}).")
        r["valor"] = str(ip)
    elif tipo in ("CNAME", "MX", "PTR"):
        r["valor"] = _normalizar_alvo(bruto)
    else:
        if not RE_TXT.fullmatch(bruto):
            raise _erro("TXT: use até 200 caracteres entre letras, números, espaço e . _ : = / + @ -")
        r["valor"] = bruto
    if tipo == "MX":
        try:
            prio = int(str(entrada.get("prio", "10")).strip() or "10")
        except ValueError:
            raise _erro("Prioridade MX inválida (0 a 65535).") from None
        if not 0 <= prio <= 65535:
            raise _erro("Prioridade MX inválida (0 a 65535).")
        r["prio"] = prio
    try:
        ttl = int(str(entrada.get("ttl", "")).strip() or _cfg()["ttl_padrao"])
    except ValueError:
        raise _erro(f"TTL inválido ({TTL_MIN} a {TTL_MAX} segundos).") from None
    if not TTL_MIN <= ttl <= TTL_MAX:
        raise _erro(f"TTL inválido ({TTL_MIN} a {TTL_MAX} segundos).")
    r["ttl"] = ttl
    return r


def _chave(r):
    return (r["zona"], r["nome"], r["tipo"], r["valor"], r.get("prio"))


def validar_conjunto(registros):
    """Regras que dependem do conjunto: duplicidade, exclusividade de CNAME, destinos e PTR coerentes."""
    if len(registros) > _cfg()["max_registros"]:
        raise _erro(f"Limite de {_cfg()['max_registros']} registros atingido.", "limite")
    vistos, por_nome = set(), {}
    for r in registros:
        if _chave(r) in vistos:
            raise _erro(f"Registro duplicado: {descrever(r)}.", "duplicado")
        vistos.add(_chave(r))
        por_nome.setdefault((r["zona"], r["nome"]), []).append(r)
    for (zona, nome), grupo in por_nome.items():
        tipos = [g["tipo"] for g in grupo]
        rotulo = fqdn(grupo[0])
        for unico in ("A", "CNAME", "PTR"):
            if tipos.count(unico) > 1:
                raise _erro(f"O nome {rotulo} já possui um registro {unico}. Altere o existente.", "duplicado")
        if "CNAME" in tipos and len(tipos) > 1:
            raise _erro(f"{rotulo} é um apelido (CNAME) e não pode ter outros registros no mesmo nome.", "conflito")
        if "CNAME" in tipos and nome == "@":
            raise _erro("O nome da zona (@) não pode ser um CNAME.", "conflito")
    enderecos = {r["nome"]: r["valor"] for r in registros if r["tipo"] == "A"}
    zona = _cfg()["zona"]

    def rotulo_alvo(valor):
        return valor[: -len(zona) - 2]

    for r in registros:
        if r["tipo"] in ("MX", "CNAME") and rotulo_alvo(r["valor"]) not in enderecos:
            raise _erro(f"{descrever(r)}: o destino {r['valor']} não tem registro A na zona.", "em_uso")
        if r["tipo"] == "PTR":
            alvo = rotulo_alvo(r["valor"])
            esperado = _prefixo_ptr() + r["nome"]
            if enderecos.get(alvo) != esperado:
                raise _erro(f"PTR incoerente: {r['valor']} não tem registro A com o endereço {esperado}.", "em_uso")
    if not any(r["tipo"] == "A" and r["nome"] == "ns1" for r in registros):
        raise _erro("O servidor de nomes (ns1) precisa de um registro A.", "protegido")


def _novo_id():
    return uuid.uuid4().hex[:8]


def _id_semente(r):
    return hashlib.sha1(f"{r['zona']}|{r['nome']}|{r['tipo']}|{r['valor']}".encode()).hexdigest()[:8]


def aplicar_mudanca(registros, acao, entrada=None, id_=None):
    """Retorna a NOVA lista de registros (sem tocar na original). Não grava nada."""
    novos = [dict(r) for r in registros]
    if acao == "criar":
        r = normalizar(entrada)
        r["id"] = _novo_id()
        novos.append(r)
    elif acao in ("alterar", "remover"):
        alvo = next((r for r in novos if r["id"] == id_), None)
        if alvo is None:
            raise ErroConsole("Registro não encontrado.", "nao_encontrado_registro")
        if acao == "remover":
            if alvo.get("protegido"):
                raise ErroConsole(f"{descrever(alvo)} é essencial para a zona e não pode ser removido.", "protegido")
            novos.remove(alvo)
        else:
            r = normalizar(entrada)
            if alvo.get("protegido") and (r["nome"], r["tipo"]) != (alvo["nome"], alvo["tipo"]):
                raise ErroConsole("Em um registro essencial só o valor pode ser alterado.", "protegido")
            r["id"] = alvo["id"]
            if alvo.get("protegido"):
                r["protegido"] = True
            novos[novos.index(alvo)] = r
    else:
        raise ErroConsole("Ação desconhecida.", "acao_invalida")
    validar_conjunto(novos)
    return novos


def diferenca(antes, depois):
    """{'descrição': {'de': ..., 'para': ...}} por registro criado, alterado ou removido."""
    a, d = {r["id"]: r for r in antes}, {r["id"]: r for r in depois}
    saida = {}
    for id_ in sorted(set(a) | set(d)):
        ra, rd = a.get(id_), d.get(id_)
        if ra and rd and _chave(ra) == _chave(rd) and ra.get("ttl") == rd.get("ttl"):
            continue
        base = rd or ra
        saida[f"{fqdn(base)} {base['tipo']}"] = {"de": _valor_exibido(ra) if ra else None,
                                                 "para": _valor_exibido(rd) if rd else None}
    return saida


def _resumo(dif):
    if not dif:
        return "sem mudança"
    partes = []
    for chave, v in list(dif.items())[:3]:
        verbo = "criado" if v["de"] is None else "removido" if v["para"] is None else f"{v['de']} → {v['para']}"
        partes.append(f"{chave}: {verbo}")
    return "; ".join(partes) + (f" (+{len(dif) - 3})" if len(dif) > 3 else "")


# --- Versões ------------------------------------------------------------------------------------------
def atual():
    return DnsVersao.objects.filter(estado="atual").first()


def inicializado():
    """Só versões que valeram (ou podem ter valido) contam: uma primeira aplicação recusada/revertida permite tentar de novo."""
    return DnsVersao.objects.exclude(estado__in=("recusada", "revertida")).exists()


def proximo_serial(servidor_atual=0):
    """AAAAMMDDNN, sempre maior que qualquer serial já usado ou em vigor."""
    base = int(timezone.localtime().strftime("%Y%m%d")) * 100
    usado = max([servidor_atual or 0, *DnsVersao.objects.values_list("serial", flat=True)] or [0])
    return max(base, usado + 1)


def _serial_do_servidor():
    try:
        d = agente.chamar("dns_estado")
        return max(d.get("serial_direta") or 0, d.get("serial_reversa") or 0)
    except ErroConsole:
        return 0


def _historico(v):
    return {"versao": v.versao, "serial": v.serial, "estado": v.estado, "origem": v.origem,
            "restaura_versao": v.restaura_versao, "descricao": v.descricao, "autor": v.autor, "perfil": v.perfil,
            "criada_em": v.criada_em.isoformat(), "validacao": v.validacao, "tarefa_id": v.tarefa_id,
            "registros": len(v.registros)}


def _ordem(r):
    return (0 if r["zona"] == "direta" else 1, r["nome"] if r["zona"] == "direta" else int(r["nome"]), r["tipo"], r["valor"])


def resumo():
    """Dados da tela: registros em vigor, histórico e o estado informado pelo agente."""
    v = atual()
    dados = {"inicializado": inicializado(), "zona": _cfg()["zona"], "reversa": _cfg()["reversa"],
             "servidor": _cfg()["servidor"], "porta": _cfg()["porta"], "redes": _cfg()["redes"],
             "registros": [], "versao_atual": None, "serial_atual": None,
             "historico": [_historico(x) for x in DnsVersao.objects.all()[:15]]}
    if v:
        dados["versao_atual"], dados["serial_atual"] = v.versao, v.serial
        dados["registros"] = [{**r, "fqdn": fqdn(r), "exibicao": _valor_exibido(r)} for r in sorted(v.registros, key=_ordem)]
    try:
        d = agente.chamar("dns_estado")
        dados["agente"] = {"serial_direta": d.get("serial_direta"), "serial_reversa": d.get("serial_reversa"),
                           "checkconf": d.get("checkconf")}
    except ErroConsole as e:
        dados["agente"] = {"erro": e.codigo, "mensagem": e.mensagem}
    return dados


# --- Solicitação ------------------------------------------------------------------------------------------
def solicitar(usuario, perfil, acao, entrada=None, id_=None, versao=None, idem=""):
    """Valida contra a versão em vigor (resposta imediata) e cria a tarefa exclusiva. A tarefa valida de novo."""
    if operacao_servicos.CHAVE_IDEM.match(idem or ""):  # repetição do mesmo pedido: devolve a tarefa já criada
        repetida = Tarefa.objects.filter(usuario=usuario.get_username(), chave=idem).first()
        if repetida is not None:
            return repetida, False
    v = atual()
    if v is None:
        raise ErroConsole("O DNS ainda não foi inicializado (execute 'manage.py dns_inicializar').", "dns_nao_inicializado")
    if acao == "restaurar":
        alvo = DnsVersao.objects.filter(versao=versao, estado__in=("anterior", "atual")).first()
        if alvo is None:
            raise ErroConsole("Só versões que já estiveram em vigor podem ser restauradas.", "versao_invalida")
        if alvo.estado == "atual":
            raise ErroConsole(f"A versão {alvo.versao} já é a que está em vigor.", "sem_mudanca")
        validar_conjunto(alvo.registros)
        descricao = f"restaurar v{alvo.versao}"
    else:
        novos = aplicar_mudanca(v.registros, acao, entrada, id_)
        descricao = _resumo(diferenca(v.registros, novos))
        if descricao == "sem mudança":
            raise ErroConsole("Nada mudou: o registro já está assim.", "sem_mudanca")
    return tarefas.solicitar(
        usuario.get_username(), "dns.alterar", "servico:dns", f"DNS {acao}: {descricao}"[:200],
        {"acao": acao, "entrada": entrada or {}, "id": id_, "versao": versao, "perfil": perfil},
        exclusivo=True, chave=idem if operacao_servicos.CHAVE_IDEM.match(idem or "") else "",
    )


# --- Execução ---------------------------------------------------------------------------------------------
def _prazo():
    return _cfg().get("prazo_verificacao", 10)


def _consultar(nome, tipo, proto):
    return dns.consultar(nome, tipo, _cfg()["servidor"], _cfg()["porta"], proto, _cfg()["timeout"])


def _verificar(serial, antes, depois):
    """Retorna '' se o servidor responde como a versão aplicada; senão, o motivo."""
    zonas = (_cfg()["zona"], _cfg()["reversa"])
    limite = time.monotonic() + _prazo()
    while True:
        try:
            vistos = {(z, p): dns.serial_soa(z, _cfg()["servidor"], _cfg()["porta"], p, _cfg()["timeout"])
                      for z in zonas for p in ("udp", "tcp")}
        except ErroConsole as e:
            vistos = {"erro": e.codigo}
        if all(v == serial for v in vistos.values()):
            break
        if time.monotonic() >= limite:
            return f"o serial servido é {sorted(set(map(str, vistos.values())))}, esperado {serial}"
        time.sleep(0.5)
    a, d = {r["id"]: r for r in antes}, {r["id"]: r for r in depois}
    conferir = [(r, True) for i, r in d.items() if i not in a or _chave(a[i]) != _chave(r)]
    conferir += [(r, False) for i, r in a.items() if i not in d or _chave(d[i]) != _chave(r)]
    try:
        for r, presente in conferir:
            for proto in ("udp", "tcp"):
                resp = _consultar(fqdn(r), r["tipo"], proto)
                achou = any(i["tipo"] == r["tipo"] and i["valor"] == _valor_exibido(r) for i in resp["respostas"])
                if achou != presente:
                    return (f"{fqdn(r)} {r['tipo']} {'não respondeu' if presente else 'ainda responde'} "
                            f"como esperado por {proto.upper()}")
    except ErroConsole as e:
        return f"consulta de verificação falhou ({e.codigo})"
    return ""


def _enviar(versao_obj, registros):
    agente.chamar("dns_aplicar", id=versao_obj.backup_id, serial=versao_obj.serial, registros=registros, mutante=True)


def _criar_versao(registros, origem, descricao, autor, perfil, tarefa=None, restaura=None):
    ultimo = DnsVersao.objects.order_by("-versao").first()
    numero = (ultimo.versao if ultimo else 0) + 1
    serial = proximo_serial(_serial_do_servidor())
    return DnsVersao.objects.create(
        versao=numero, serial=serial, registros=registros, estado="aplicando", origem=origem, restaura_versao=restaura,
        descricao=descricao[:200], autor=autor, perfil=perfil, tarefa_id=tarefa.id if tarefa else None,
        correlacao=tarefa.correlacao if tarefa else "", backup_id=f"v{numero}" + (f"-t{tarefa.id}" if tarefa else ""),
    )


def _efetivar(nova, validacao):
    with transaction.atomic():
        DnsVersao.objects.filter(estado="atual").update(estado="anterior")
        nova.estado, nova.aplicada_em, nova.validacao = "atual", timezone.now(), validacao
        nova.save(update_fields=["estado", "aplicada_em", "validacao"])


def _aplicar_e_verificar(nova, anterior_registros, t=None):
    """Envia ao agente e confere por consulta. Em falha de verificação, reaplica a versão anterior."""
    try:
        _enviar(nova, nova.registros)
    except ResultadoDesconhecido:
        nova.estado, nova.validacao = "incerta", "o agente não respondeu: reconcilie antes de repetir"
        nova.save(update_fields=["estado", "validacao"])
        raise
    except ErroConsole as e:  # validação do agente/named-checkzone: a versão em vigor continua
        nova.estado, nova.validacao = "recusada", e.mensagem[:255]
        nova.save(update_fields=["estado", "validacao"])
        raise ErroConsole(f"Alteração recusada: {e.mensagem} A versão em vigor continua valendo.", e.codigo) from e
    if t:
        tarefas.atualizar(t, 70, "zonas recarregadas; consultando o servidor")
    falha = _verificar(nova.serial, anterior_registros, nova.registros)
    if not falha:
        _efetivar(nova, "validada, aplicada e confirmada por consulta UDP/TCP")
        return
    try:  # reaplica a cópia anterior com serial MAIOR: o serial nunca volta
        volta = DnsVersao(versao=0, serial=proximo_serial(nova.serial), backup_id=f"{nova.backup_id}-volta"[:40])
        _enviar(volta, anterior_registros)
        desfecho = f"versão anterior reaplicada automaticamente (serial {volta.serial})"
    except ErroConsole as e:
        desfecho = f"ATENÇÃO: a reversão automática falhou ({e.codigo}); restaure manualmente"
    nova.estado, nova.validacao = "revertida", f"{falha}; {desfecho}"[:255]
    nova.save(update_fields=["estado", "validacao"])
    raise ErroConsole(f"A verificação falhou: {falha}; {desfecho}.", "verificacao")


def _auditar(t, resultado, detalhe, dif=None):
    auditoria.registrar(None, "dns", t.parametros.get("acao", "alterar"), resultado, detalhe, dif,
                        usuario=t.usuario, perfil=t.parametros.get("perfil", "-"), correlacao=t.correlacao)


def _alterar(t):
    p = t.parametros
    v = atual()
    if v is None:
        raise ErroConsole("O DNS ainda não foi inicializado.", "dns_nao_inicializado")
    if p["acao"] == "restaurar":
        alvo = DnsVersao.objects.filter(versao=p["versao"], estado__in=("anterior", "atual")).first()
        if alvo is None or alvo.estado == "atual":
            raise ErroConsole("A versão pedida não pode mais ser restaurada.", "versao_invalida")
        novos, origem, restaura = [dict(r) for r in alvo.registros], "restauracao", alvo.versao
        validar_conjunto(novos)
    else:
        novos, origem, restaura = aplicar_mudanca(v.registros, p["acao"], p.get("entrada"), p.get("id")), "alteracao", None
    dif = diferenca(v.registros, novos)
    if not dif:
        raise ErroConsole("Nada mudou: o registro já está assim.", "sem_mudanca")
    nova = _criar_versao(novos, origem, _resumo(dif), t.usuario, p.get("perfil", ""), t, restaura)
    tarefas.atualizar(t, 25, f"versão {nova.versao} (serial {nova.serial}): validação e aplicação")
    _aplicar_e_verificar(nova, v.registros, t)
    return {"detalhe": f"v{v.versao} → v{nova.versao} (serial {nova.serial}): {_resumo(dif)}", "versao": nova.versao,
            "serial": nova.serial, "diferenca": dif}


def _executor(t):
    try:
        r = _alterar(t)
    except ResultadoDesconhecido:
        _auditar(t, "falha", f"tarefa #{t.id}: resultado desconhecido")
        raise
    except ErroConsole as e:
        _auditar(t, "falha", f"tarefa #{t.id} [{e.codigo}]")
        raise
    _auditar(t, "sucesso", f"tarefa #{t.id} v{r['versao']} serial {r['serial']}", r["diferenca"])
    return {k: r[k] for k in ("detalhe", "versao", "serial")}


tarefas.EXECUTORES["dns.alterar"] = _executor


def inicializar(autor="sistema"):
    """Cria a versão 1 ("original") com os registros da semente e a aplica. Não repete se já houver versões."""
    if inicializado():
        return None
    registros = []
    for item in _cfg()["semente"]:
        r = normalizar(item)
        r["id"] = _id_semente(r)
        if item.get("protegido"):
            r["protegido"] = True
        registros.append(r)
    validar_conjunto(registros)
    nova = _criar_versao(registros, "original", "zona inicial do laboratório", autor, "-")
    _aplicar_e_verificar(nova, [], None)
    auditoria.registrar(None, "dns", "inicializar", "sucesso", f"v1 serial {nova.serial}: {len(registros)} registros",
                        None, usuario=autor, perfil="-", correlacao="")
    return nova


def reconciliar(t):
    """Resultado desconhecido: o serial que o servidor serve diz se a versão chegou a ser carregada."""
    v = DnsVersao.objects.filter(tarefa_id=t.id, estado__in=("aplicando", "incerta")).first()
    servido = None
    try:
        servido = dns.serial_soa(_cfg()["zona"], _cfg()["servidor"], _cfg()["porta"], "udp", _cfg()["timeout"])
    except ErroConsole:
        pass
    if servido is None:
        raise ErroConsole("Não foi possível consultar o servidor DNS agora; tente reconciliar de novo.", "dns_indisponivel")
    anterior = atual()
    if v is not None and servido == v.serial:
        falha = _verificar(v.serial, anterior.registros if anterior else [], v.registros)
        if falha:
            v.estado, v.validacao = "recusada", f"reconciliado: {falha}"[:255]
            v.save(update_fields=["estado", "validacao"])
            tarefas.encerrar(t, "falha", f"reconciliado: a versão carregou, mas {falha}; revise os registros")
            _auditar(t, "falha", f"tarefa #{t.id} reconciliada [verificacao]")
        else:
            _efetivar(v, "reconciliado: o servidor serve esta versão")
            tarefas.encerrar(t, "concluida", f"reconciliado: o servidor serve o serial {servido}")
            _auditar(t, "sucesso", f"tarefa #{t.id} reconciliada", {"serial": {"real": servido, "esperado": v.serial}})
    else:
        if v is not None:
            v.estado, v.validacao = "recusada", f"reconciliado: o servidor serve o serial {servido}"
            v.save(update_fields=["estado", "validacao"])
        tarefas.encerrar(t, "falha", f"reconciliado: o servidor serve o serial {servido}, não o pretendido; pode repetir")
        _auditar(t, "falha", f"tarefa #{t.id} reconciliada [serial_diferente]")
    return t


def consultar(nome, tipo, proto):
    """Consulta de tela: pergunta ao servidor DNS do laboratório (não ao resolvedor do sistema)."""
    return _consultar(nome, tipo, proto)
