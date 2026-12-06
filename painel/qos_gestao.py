"""QoS e banda dinâmica (serviço exclusivo): políticas HTB versionadas com confirmação e reversão automática.

Como funciona:
  - O agente monta, na interface da rede interna, uma árvore HTB: uma classe raiz (capacidade do enlace)
    e classes filhas com banda GARANTIDA (rate), TETO (ceil) e PRIORIDADE (prio). Banda que uma classe não
    usa é emprestada às outras, por prioridade: é a "redistribuição dinâmica de banda".
  - Cada classe tem uma fila fq_codel (modo "classes") ou uma fila FIFO longa (modo "fila_unica", a linha de
    base do experimento, que reproduz o efeito de uma fila só com o enlace congestionado).
  - Uma política nova nasce "pendente": se ninguém a confirmar dentro da janela, o AGENTE a reverte sozinho.
    Assim uma regra que prejudique o acesso ao console não precisa do próprio console para ser desfeita.
  - Respostas do SSH (22) e do console (8443) são sempre incluídas na classe prioritária.
"""

import time
import uuid

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from . import auditoria, operacao_servicos, tarefas
from .integracao import agente
from .integracao.erros import ErroConsole, ResultadoDesconhecido
from .models import QosVersao, Tarefa

LINK = (2000, 1000000)
MAX_CLASSES, MAX_FILTROS = 8, 8
PORTAS_DEMO = {"volume": 5301, "interativo_tcp": 5302, "interativo_udp": 5303}  # usadas por tools/qos_medidor.py


def _cfg():
    return settings.QOS


def _erro(msg, codigo="entrada_invalida"):
    return ErroConsole(msg, codigo)


# --- Políticas pré-definidas (e como o experimento as usa) ---------------------------------------------------
def _protegidos():
    return [{"proto": p, "lado": lado, "porta": porta, "protegido": True} for p, lado, porta in _cfg()["protegidas"]]


def preset(nome, link_kbit=None, prioritaria_kbit=None, volume_teto_kbit=None):
    link = int(link_kbit or _cfg()["link_padrao_kbit"])
    if not LINK[0] <= link <= LINK[1]:
        raise _erro(f"Capacidade do enlace fora da faixa {LINK[0]} a {LINK[1]} kbit/s.")
    if nome == "fila_unica":
        return {"modo": "fila_unica", "link_kbit": link, "classes": [
            {"id": "unica", "nome": "Fila única (sem prioridade)", "prio": 0, "garantido_kbit": link, "teto_kbit": link,
             "padrao": True, "filtros": []}]}
    if nome != "classes":
        raise _erro("Política desconhecida (fila_unica ou classes).")
    prio_g = int(prioritaria_kbit or link * 20 // 100)
    vol_g = link * 30 // 100
    vol_t = int(volume_teto_kbit or link * 60 // 100)
    pad_g = link - prio_g - vol_g
    return {"modo": "classes", "link_kbit": link, "classes": [
        {"id": "prioritaria", "nome": "Prioritária (interativo, DNS, SSH, console)", "prio": 0, "garantido_kbit": prio_g,
         "teto_kbit": link, "padrao": False,
         "filtros": [{"proto": "udp", "lado": "origem", "porta": PORTAS_DEMO["interativo_udp"]},
                     {"proto": "tcp", "lado": "origem", "porta": PORTAS_DEMO["interativo_tcp"]},
                     {"proto": "udp", "lado": "origem", "porta": 53}, {"proto": "icmp"}]},
        {"id": "padrao", "nome": "Padrão (restante do tráfego)", "prio": 1, "garantido_kbit": pad_g, "teto_kbit": link,
         "padrao": True, "filtros": []},
        {"id": "volume", "nome": "Volume (transferências grandes)", "prio": 2, "garantido_kbit": vol_g, "teto_kbit": vol_t,
         "padrao": False, "filtros": [{"proto": "tcp", "lado": "origem", "porta": PORTAS_DEMO["volume"]}]}]}


def _com_protecao(config):
    """Garante que SSH e console estejam na classe de menor número de prioridade (a mais favorecida)."""
    if config is None:
        return None
    novo = {**config, "classes": [{**k, "filtros": [dict(f) for f in k.get("filtros", [])]} for k in config["classes"]]}
    if novo["modo"] == "fila_unica":
        return novo
    topo = min(novo["classes"], key=lambda k: k["prio"])
    for f in novo["classes"]:
        f["filtros"] = [x for x in f["filtros"] if not x.get("protegido")]
    for p in _protegidos():
        topo["filtros"] = [x for x in topo["filtros"] if (x["proto"], x.get("lado"), x.get("porta")) != (p["proto"], p["lado"], p["porta"])]
    topo["filtros"] += _protegidos()
    return novo


def validar_config(c):
    """Regras da política (o agente valida de novo, na raiz)."""
    if c is None:
        return
    if c.get("modo") not in ("classes", "fila_unica"):
        raise _erro("Modo inválido: classes ou fila_unica.")
    link = c.get("link_kbit")
    if not isinstance(link, int) or not LINK[0] <= link <= LINK[1]:
        raise _erro(f"Capacidade do enlace fora da faixa {LINK[0]} a {LINK[1]} kbit/s.")
    classes = c.get("classes") or []
    if not 1 <= len(classes) <= MAX_CLASSES:
        raise _erro(f"Informe de 1 a {MAX_CLASSES} classes.")
    if c["modo"] == "fila_unica" and len(classes) != 1:
        raise _erro("A fila única tem exatamente uma classe.")
    ids, soma, padrao = set(), 0, 0
    for k in classes:
        if not isinstance(k.get("id"), str) or not k["id"] or k["id"] in ids:
            raise _erro("Cada classe precisa de um identificador único.")
        ids.add(k["id"])
        g, t, p = k.get("garantido_kbit"), k.get("teto_kbit"), k.get("prio")
        if not all(isinstance(x, int) and not isinstance(x, bool) for x in (g, t, p)):
            raise _erro(f"Classe {k['id']}: garantido, teto e prioridade devem ser números inteiros.")
        if not 1 <= g <= t <= link:
            raise _erro(f"Classe {k['id']}: use 1 ≤ garantido ({g}) ≤ teto ({t}) ≤ capacidade do enlace ({link}).")
        if not 0 <= p <= 7:
            raise _erro(f"Classe {k['id']}: a prioridade vai de 0 (mais favorecida) a 7.")
        if len(k.get("filtros", [])) > MAX_FILTROS:
            raise _erro(f"Classe {k['id']}: no máximo {MAX_FILTROS} filtros.")
        soma += g
        padrao += bool(k.get("padrao"))
    if padrao != 1:
        raise _erro("Exatamente uma classe deve ser a padrão (recebe o tráfego que nenhum filtro captura).")
    if soma > link:
        raise _erro(f"A soma das bandas garantidas ({soma} kbit/s) excede a capacidade do enlace ({link} kbit/s).")


def _essencial(c):
    """Forma comparável: o que o agente guarda (sem nome e sem a marca 'protegido')."""
    if c is None:
        return None
    return {"modo": c["modo"], "link_kbit": c["link_kbit"], "classes": sorted((
        {"id": k["id"], "prio": k["prio"], "garantido_kbit": k["garantido_kbit"], "teto_kbit": k["teto_kbit"],
         "padrao": bool(k.get("padrao")),
         "filtros": sorted(({"proto": f["proto"], "lado": f.get("lado") or "", "porta": f.get("porta")} for f in k.get("filtros", [])),
                           key=lambda f: (f["proto"], f["lado"], f["porta"] or 0))} for k in c["classes"]), key=lambda k: k["id"])}


# --- Versões -------------------------------------------------------------------------------------------------
def garantir_base():
    """Versão 1 = o estado em que o sistema já estava (sem política); permite voltar a ele."""
    if QosVersao.objects.exists():
        return
    aplicada = None
    try:
        aplicada = agente.chamar("qos_estado").get("aplicada")
    except ErroConsole:
        pass
    QosVersao.objects.create(versao=1, config=aplicada, estado="atual", origem="original", autor="sistema", perfil="-",
                             descricao="estado encontrado no servidor" if aplicada is None else "política já existente",
                             aplicada_em=timezone.now(), validacao="estado inicial",
                             backup_id="v1")


def atual():
    garantir_base()
    return QosVersao.objects.filter(estado="atual").first()


def pendente():
    return QosVersao.objects.filter(estado="pendente").first()


def sincronizar():
    """Se o agente reverteu uma política sem confirmação, a versão pendente vira 'revertida'."""
    p = pendente()
    if p is None:
        return None
    try:
        e = agente.chamar("qos_estado")
    except ErroConsole:
        return None
    if e.get("pendente"):
        return None
    rev = e.get("revertida") or {}
    if rev.get("id") != p.backup_id and e.get("id") == p.backup_id and _essencial(e.get("aplicada")) == _essencial(p.config):
        _efetivar(p, "confirmada no agente (o console registrou depois)")  # confirmou, mas o console caiu antes de gravar
        return p
    p.estado = "revertida"
    p.validacao = ("sem confirmação no prazo: o agente restaurou a política anterior"
                   if rev.get("id") == p.backup_id else "a política deixou de estar pendente sem confirmação")[:255]
    p.save(update_fields=["estado", "validacao"])
    auditoria.registrar(None, "qos", "reverter", "sucesso", f"v{p.versao}: {p.validacao}", None, usuario="sistema", perfil="-",
                        correlacao=p.correlacao)
    return p


def _historico(v):
    return {"versao": v.versao, "estado": v.estado, "origem": v.origem, "restaura_versao": v.restaura_versao,
            "descricao": v.descricao, "autor": v.autor, "perfil": v.perfil, "criada_em": v.criada_em.isoformat(),
            "validacao": v.validacao, "tarefa_id": v.tarefa_id, "modo": (v.config or {}).get("modo", "sem política")}


def resumo():
    garantir_base()
    sincronizar()
    v, p = atual(), pendente()
    dados = {"versao_atual": v.versao if v else None, "config": v.config if v else None,
             "pendente": {"versao": p.versao, "config": p.config} if p else None,
             "historico": [_historico(x) for x in QosVersao.objects.all()[:15]],
             "janela_padrao_s": _cfg()["janela_padrao_s"], "link_padrao_kbit": _cfg()["link_padrao_kbit"],
             "portas_demo": PORTAS_DEMO}
    try:
        e = agente.chamar("qos_estado")
        dados["agente"] = {k: e.get(k) for k in ("interface", "tc", "pendente", "revertida")}
        em_uso = p.config if (p and e.get("pendente")) else (v.config if v else None)
        dados["agente"]["confere"] = _essencial(e.get("aplicada")) == _essencial(em_uso)
    except ErroConsole as err:
        dados["agente"] = {"erro": err.codigo, "mensagem": err.mensagem}
    return dados


# --- Solicitação e execução ---------------------------------------------------------------------------------
def montar_config(entrada):
    """Política a partir da entrada do formulário/API: preset (com parâmetros) ou JSON próprio; 'nenhuma' remove."""
    nome = (entrada.get("preset") or "").strip()
    if nome == "nenhuma":
        return None
    if nome:
        def num(chave):
            bruto = str(entrada.get(chave, "")).strip()
            if not bruto:
                return None
            if not bruto.isdigit():
                raise _erro(f"{chave}: informe um número inteiro de kbit/s.")
            return int(bruto)
        cfg = preset(nome, num("link_kbit"), num("prioritaria_kbit"), num("volume_teto_kbit"))
    else:
        cfg = entrada.get("config")
        if not isinstance(cfg, dict):
            raise _erro("Informe um preset ou uma política (config).")
    cfg = _com_protecao(cfg)
    validar_config(cfg)
    return cfg


def solicitar(usuario, perfil, acao, entrada=None, versao=None, idem=""):
    """acao: aplicar | remover | restaurar."""
    if operacao_servicos.CHAVE_IDEM.match(idem or ""):
        repetida = Tarefa.objects.filter(usuario=usuario.get_username(), chave=idem).first()
        if repetida is not None:
            return repetida, False
    garantir_base()
    sincronizar()
    if pendente() is not None:
        raise ErroConsole("Há uma política aguardando confirmação: confirme-a ou aguarde a reversão automática.", "pendente")
    entrada = entrada or {}
    janela = 0
    if acao == "remover":
        config, descricao = None, "remover a política (volta ao tráfego sem classes)"
    elif acao == "restaurar":
        alvo = QosVersao.objects.filter(versao=versao, estado__in=("anterior", "atual")).first()
        if alvo is None:
            raise ErroConsole("Só versões que já estiveram em vigor podem ser restauradas.", "versao_invalida")
        if alvo.estado == "atual":
            raise ErroConsole(f"A versão {alvo.versao} já é a que está em vigor.", "sem_mudanca")
        config, descricao = alvo.config, f"restaurar v{alvo.versao}"
        validar_config(config)
        if config is not None:
            janela = _cfg()["janela_padrao_s"]  # restaurar uma política também exige confirmação
    elif acao == "aplicar":
        config = montar_config(entrada)
        descricao = "política " + (config["modo"] if config else "nenhuma") + (f" ({config['link_kbit']} kbit/s)" if config else "")
        if str(entrada.get("sem_janela", "")) != "1" and config is not None:
            janela = _cfg()["janela_padrao_s"]
    else:
        raise ErroConsole("Ação desconhecida.", "acao_invalida")
    if _essencial(config) == _essencial(atual().config):
        raise ErroConsole("Nada mudou: esta já é a política em vigor.", "sem_mudanca")
    return tarefas.solicitar(
        usuario.get_username(), "qos.alterar", "servico:qos", f"QoS {acao}: {descricao}"[:200],
        # só dados rasos: os parâmetros da tarefa são sanitizados (profundidade limitada); o executor refaz a política
        {"acao": acao, "entrada": {k: str(v)[:20] for k, v in entrada.items()} if acao == "aplicar" else {}, "versao": versao,
         "janela_s": janela, "perfil": perfil},
        exclusivo=True, chave=idem if operacao_servicos.CHAVE_IDEM.match(idem or "") else "",
    )


def _verificar_tc(config):
    """'' se o tc do servidor reflete a política; senão, o motivo."""
    fim, motivo = time.monotonic() + _cfg().get("prazo_verificacao", 6), ""
    while True:
        try:
            e = agente.chamar("qos_estado")
            tc = e["tc"]
            if config is None:
                if not tc["raiz_htb"]:
                    return ""
                motivo = "a raiz HTB ainda está instalada"
            elif not tc["raiz_htb"]:
                motivo = "a raiz HTB não foi instalada"
            elif _essencial(e.get("aplicada")) != _essencial(config):
                motivo = "a política registrada no servidor difere da pedida"
            else:
                por_id = {c["classid"]: c for c in tc["classes"]}
                motivo = ""
                if "1:1" not in por_id or por_id["1:1"]["rate_kbit"] != config["link_kbit"]:
                    motivo = "a classe raiz do tc não tem a capacidade pedida"
                for i, k in enumerate(config["classes"]):  # o agente numera as classes na ordem recebida
                    c = por_id.get(f"1:{('10', '20', '30', '40', '50', '60', '70', '80')[i]}")
                    if c is None or c["rate_kbit"] != k["garantido_kbit"] or c["ceil_kbit"] != k["teto_kbit"] or c["prio"] != k["prio"]:
                        motivo = f"a classe {k['id']} no tc difere da política"
                if not motivo:
                    return ""
        except (ErroConsole, KeyError) as err:
            motivo = f"não foi possível verificar ({getattr(err, 'codigo', 'dados')})"
        if time.monotonic() >= fim:
            return motivo
        time.sleep(0.4)


def _auditar(t, resultado, detalhe, dif=None):
    auditoria.registrar(None, "qos", t.parametros.get("acao", "alterar"), resultado, detalhe, dif,
                        usuario=t.usuario, perfil=t.parametros.get("perfil", "-"), correlacao=t.correlacao)


def _resumo_config(c):
    if c is None:
        return "sem política"
    partes = ", ".join(f"{k['id']} {k['garantido_kbit']}–{k['teto_kbit']} kbit/s (prio {k['prio']})" for k in c["classes"])
    return f"{c['modo']} · enlace {c['link_kbit']} kbit/s · {partes}"


def _config_da_tarefa(p):
    if p["acao"] == "remover":
        return None
    if p["acao"] == "restaurar":
        alvo = QosVersao.objects.filter(versao=p["versao"], estado__in=("anterior", "atual")).first()
        if alvo is None:
            raise ErroConsole("A versão pedida não pode mais ser restaurada.", "versao_invalida")
        validar_config(alvo.config)
        return alvo.config
    return montar_config(p["entrada"])


def _alterar(t):
    p = t.parametros
    anterior = atual()
    config, janela = _config_da_tarefa(p), p.get("janela_s", 0)
    ultimo = QosVersao.objects.order_by("-versao").first()
    numero = ultimo.versao + 1
    origem = "restauracao" if p["acao"] == "restaurar" else "alteracao"
    nova = QosVersao.objects.create(
        versao=numero, config=config, estado="aplicando", origem=origem,
        restaura_versao=p.get("versao") if p["acao"] == "restaurar" else None,
        descricao=f"{_resumo_config(anterior.config)} → {_resumo_config(config)}"[:200], autor=t.usuario,
        perfil=p.get("perfil", ""), tarefa_id=t.id, correlacao=t.correlacao, backup_id=f"v{numero}-t{t.id}")
    tarefas.atualizar(t, 25, f"versão {numero}: validação e instalação do tc")
    try:
        agente.chamar("qos_aplicar", id=nova.backup_id, config=config, janela_s=janela, mutante=True)
    except ResultadoDesconhecido:
        nova.estado, nova.validacao = "incerta", "o agente não respondeu: reconcilie antes de repetir"
        nova.save(update_fields=["estado", "validacao"])
        raise
    except ErroConsole as e:
        nova.estado, nova.validacao = "recusada", e.mensagem[:255]
        nova.save(update_fields=["estado", "validacao"])
        raise ErroConsole(f"Política recusada: {e.mensagem} A versão {anterior.versao} continua em vigor.", e.codigo) from e
    tarefas.atualizar(t, 70, "instalada; conferindo o tc")
    falha = _verificar_tc(config)
    if falha:
        try:
            agente.chamar("qos_aplicar", id=f"{nova.backup_id}-volta"[:40], config=anterior.config, janela_s=0, mutante=True)
            desfecho = "política anterior reinstalada automaticamente"
        except ErroConsole as e:
            desfecho = f"ATENÇÃO: a reversão automática falhou ({e.codigo})"
        nova.estado, nova.validacao = "revertida", f"{falha}; {desfecho}"[:255]
        nova.save(update_fields=["estado", "validacao"])
        raise ErroConsole(f"A verificação falhou: {falha}; {desfecho}.", "verificacao")
    if janela:
        nova.estado, nova.validacao = "pendente", f"instalada e conferida; confirme em até {janela} s ou será revertida"
        nova.save(update_fields=["estado", "validacao"])
        detalhe = f"v{numero} instalada; aguardando confirmação por {janela} s (depois, o agente reverte)"
    else:
        _efetivar(nova, "validada, instalada e conferida no tc")
        detalhe = f"v{anterior.versao} → v{numero}: {_resumo_config(config)}"
    return {"detalhe": detalhe, "versao": numero, "pendente": bool(janela), "de": _resumo_config(anterior.config),
            "para": _resumo_config(config)}


def _efetivar(v, validacao):
    with transaction.atomic():
        QosVersao.objects.filter(estado="atual").update(estado="anterior")
        v.estado, v.aplicada_em, v.validacao = "atual", timezone.now(), validacao
        v.save(update_fields=["estado", "aplicada_em", "validacao"])


def _executor(t):
    try:
        r = _alterar(t)
    except ResultadoDesconhecido:
        _auditar(t, "falha", f"tarefa #{t.id}: resultado desconhecido")
        raise
    except ErroConsole as e:
        _auditar(t, "falha", f"tarefa #{t.id} [{e.codigo}]")
        raise
    _auditar(t, "sucesso", f"tarefa #{t.id} v{r['versao']}" + (" (pendente)" if r["pendente"] else ""),
             {"politica": {"de": r["de"], "para": r["para"]}})
    return {k: r[k] for k in ("detalhe", "versao")}


tarefas.EXECUTORES["qos.alterar"] = _executor


def confirmar(usuario, perfil):
    """Confirma a política pendente: cancela a reversão automática no agente e a torna a versão em vigor."""
    sincronizar()
    p = pendente()
    if p is None:
        raise ErroConsole("Não há política aguardando confirmação (já confirmada ou revertida).", "nada_pendente")
    agente.chamar("qos_confirmar", id=p.backup_id, mutante=True)
    anterior = atual()
    _efetivar(p, "confirmada pelo operador dentro da janela")
    auditoria.registrar(None, "qos", "confirmar", "sucesso", f"v{p.versao} confirmada", {"politica": {
        "de": _resumo_config(anterior.config), "para": _resumo_config(p.config)}},
        usuario=usuario.get_username(), perfil=perfil, correlacao=p.correlacao)
    return p


def reconciliar(t):
    """Resultado desconhecido: o estado do agente diz se a política chegou a ser instalada."""
    v = QosVersao.objects.filter(tarefa_id=t.id, estado__in=("aplicando", "incerta")).first()
    try:
        e = agente.chamar("qos_estado")
    except ErroConsole as err:
        raise ErroConsole("Não foi possível consultar o agente agora; tente reconciliar de novo.", err.codigo) from err
    if v is not None and e.get("id") == v.backup_id and _essencial(e.get("aplicada")) == _essencial(v.config):
        if e.get("pendente"):
            v.estado, v.validacao = "pendente", "reconciliado: instalada e aguardando confirmação"
            v.save(update_fields=["estado", "validacao"])
        else:
            _efetivar(v, "reconciliado: o servidor usa esta política")
        tarefas.encerrar(t, "concluida", "reconciliado: a política pretendida está instalada")
        _auditar(t, "sucesso", f"tarefa #{t.id} reconciliada")
    else:
        if v is not None:
            v.estado, v.validacao = "recusada", "reconciliado: a política pretendida não está instalada"
            v.save(update_fields=["estado", "validacao"])
        tarefas.encerrar(t, "falha", "reconciliado: a política pretendida não está instalada; pode repetir")
        _auditar(t, "falha", f"tarefa #{t.id} reconciliada [politica_diferente]")
    return t
