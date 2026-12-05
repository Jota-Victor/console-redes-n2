"""Configurações versionadas: valor validado → cópia do anterior → validação no agente → aplicação → verificação.

- Uma alteração recusada na validação NUNCA substitui a versão válida (a "atual").
- Se a verificação posterior falhar, o agente restaura a cópia e a versão fica "revertida".
- Restaurar uma versão antiga é uma nova versão (origem "restauracao"), com a mesma validação e verificação.
- Não há campo livre: só os parâmetros do CATALOGO, com número inteiro dentro da faixa.
"""

import re

from django.db import IntegrityError, transaction
from django.utils import timezone

from . import auditoria, operacao_servicos, tarefas
from .integracao import agente, ssh
from .integracao.erros import ErroConsole, ResultadoDesconhecido
from .models import ConfiguracaoVersao

CATALOGO = {
    "vsftpd.max_clients": {
        "servico": "vsftpd", "aba": "ftp", "rotulo": "Máximo de clientes simultâneos (vsftpd)",
        "unidade": "conexões", "min": 1, "max": 2000, "efeito": "o serviço será reiniciado",
    },
    "postfix.message_size_limit": {
        "servico": "postfix", "aba": "email", "rotulo": "Tamanho máximo de mensagem (Postfix)",
        "unidade": "bytes", "min": 1048576, "max": 52428800, "efeito": "o serviço será recarregado",
    },
    "dovecot.mail_max_userip_connections": {
        "servico": "dovecot", "aba": "email", "rotulo": "Conexões IMAP por usuário e IP (Dovecot)",
        "unidade": "conexões", "min": 1, "max": 50, "efeito": "o serviço será recarregado",
    },
    "ssh.MaxAuthTries": {
        "servico": "ssh", "aba": "ssh", "rotulo": "Máximo de tentativas de autenticação (OpenSSH)",
        "unidade": "tentativas", "min": 1, "max": 10,
        "efeito": "o serviço será recarregado e uma nova conexão SSH será testada",
    },
}
ABAS = ("http", "ftp", "email", "ssh")


def validar_valor(parametro, texto):
    cfg = CATALOGO.get(parametro)
    if cfg is None:
        raise ErroConsole("Parâmetro desconhecido.", "nao_encontrado_parametro")
    texto = str(texto).strip()
    if not re.fullmatch(r"\d{1,10}", texto):
        raise ErroConsole("Informe apenas um número inteiro.", "valor_invalido")
    n = int(texto)
    if not cfg["min"] <= n <= cfg["max"]:
        raise ErroConsole(f"Valor fora da faixa permitida ({cfg['min']} a {cfg['max']} {cfg['unidade']}).", "valor_invalido")
    return n


def garantir_base(parametro):
    """A primeira versão é o valor que o sistema já tinha: assim ele também pode ser restaurado."""
    if ConfiguracaoVersao.objects.filter(parametro=parametro).exists():
        return
    valor = agente.chamar("config_ler", parametro=parametro)["valor"]
    try:
        with transaction.atomic():
            ConfiguracaoVersao.objects.create(
                parametro=parametro, servico=CATALOGO[parametro]["servico"], versao=1, valor=valor,
                estado="atual", origem="original", autor="sistema", perfil="-", aplicada_em=timezone.now(),
                validacao="valor encontrado no servidor",
            )
    except IntegrityError:
        pass  # outra requisição criou a base ao mesmo tempo


def _historico(v):
    return {
        "versao": v.versao, "valor": v.valor, "estado": v.estado, "origem": v.origem,
        "restaura_versao": v.restaura_versao, "autor": v.autor, "perfil": v.perfil,
        "criada_em": v.criada_em.isoformat(), "validacao": v.validacao, "tarefa_id": v.tarefa_id,
    }


def listar(aba):
    itens = []
    for parametro, c in CATALOGO.items():
        if c["aba"] != aba:
            continue
        item = {k: c[k] for k in ("servico", "rotulo", "unidade", "min", "max", "efeito")}
        item["parametro"] = parametro
        try:
            garantir_base(parametro)
            item["valor_efetivo"] = agente.chamar("config_ler", parametro=parametro)["valor"]
        except ErroConsole as e:
            item["valor_efetivo"], item["erro"] = None, e.mensagem
        item["historico"] = [_historico(v) for v in ConfiguracaoVersao.objects.filter(parametro=parametro)[:10]]
        atual = ConfiguracaoVersao.objects.filter(parametro=parametro, estado="atual").first()
        item["versao_atual"] = atual.versao if atual else None
        itens.append(item)
    return itens


def solicitar(usuario, perfil, parametro, valor, idem="", restaura_versao=None):
    n = validar_valor(parametro, valor)
    cfg = CATALOGO[parametro]
    return tarefas.solicitar(
        usuario.get_username(), "config.alterar", f"servico:{cfg['servico']}", f"{parametro} = {n}",
        {"parametro": parametro, "valor": str(n), "perfil": perfil, "restaura_versao": restaura_versao},
        exclusivo=True, chave=idem if operacao_servicos.CHAVE_IDEM.match(idem or "") else "",
    )


def solicitar_restauracao(usuario, perfil, parametro, versao, idem=""):
    if parametro not in CATALOGO:
        raise ErroConsole("Parâmetro desconhecido.", "nao_encontrado_parametro")
    alvo = ConfiguracaoVersao.objects.filter(
        parametro=parametro, versao=versao, estado__in=("anterior", "atual")
    ).first()
    if alvo is None:
        raise ErroConsole("Só versões que já estiveram em vigor podem ser restauradas.", "versao_invalida")
    return solicitar(usuario, perfil, parametro, alvo.valor, idem, restaura_versao=alvo.versao)


def _verificar(parametro, valor, cfg):
    """Retorna '' se o serviço continua saudável com o valor aplicado; senão, o motivo da falha."""
    try:
        estado = operacao_servicos._aguardar_estado(cfg["servico"], "active")
        if estado != "active":
            return f"o serviço ficou '{estado}'"
        scfg = operacao_servicos.configuracao(cfg["servico"])
        if not operacao_servicos._testar_porta(scfg, True)["ok"]:
            return f"a porta {scfg['porta']} não respondeu"
        efetivo = agente.chamar("config_ler", parametro=parametro)["valor"]
        if efetivo != valor:
            return f"o valor efetivo é {efetivo}, não {valor}"
    except ErroConsole as e:
        return f"não foi possível verificar ({e.codigo})"
    if cfg["servico"] == "ssh":
        try:
            ssh.executar("identificar")  # confirma uma NOVA conexão SSH com a configuração aplicada
        except ErroConsole as e:
            return f"a nova conexão SSH falhou ({e.codigo})"
    return ""


def _auditar(t, resultado, detalhe, diferenca=None):
    auditoria.registrar(
        None, "configuracao", "alterar", resultado, detalhe, diferenca,
        usuario=t.usuario, perfil=t.parametros.get("perfil", "-"), correlacao=t.correlacao,
    )


def _alterar(t):
    p = t.parametros
    parametro, valor, cfg = p["parametro"], p["valor"], CATALOGO[p["parametro"]]
    garantir_base(parametro)
    atual = ConfiguracaoVersao.objects.get(parametro=parametro, estado="atual")
    if atual.valor == valor:
        raise ErroConsole(f"O valor {valor} já é o da versão {atual.versao} em vigor.", "sem_mudanca")
    numero = ConfiguracaoVersao.objects.filter(parametro=parametro).order_by("-versao").first().versao + 1
    nova = ConfiguracaoVersao.objects.create(
        parametro=parametro, servico=cfg["servico"], versao=numero, valor=valor, estado="aplicando",
        origem="restauracao" if p.get("restaura_versao") else "alteracao", restaura_versao=p.get("restaura_versao"),
        autor=t.usuario, perfil=p.get("perfil", ""), tarefa_id=t.id, correlacao=t.correlacao,
        backup_id=f"v{numero}-t{t.id}",
    )
    tarefas.atualizar(t, 20, f"versão {numero}: cópia, validação e aplicação")
    try:
        agente.chamar("config_aplicar", parametro=parametro, valor=valor, id=nova.backup_id, mutante=True)
    except ResultadoDesconhecido:
        nova.estado, nova.validacao = "incerta", "o agente não respondeu: reconcilie antes de repetir"
        nova.save(update_fields=["estado", "validacao"])
        raise
    except ErroConsole as e:  # a versão atual continua em vigor
        nova.estado, nova.validacao = "recusada", e.mensagem[:255]
        nova.save(update_fields=["estado", "validacao"])
        raise ErroConsole(f"Alteração recusada: {e.mensagem} A versão {atual.versao} continua em vigor.", e.codigo) from e
    tarefas.atualizar(t, 60, "aplicada; verificando o serviço")
    falha = _verificar(parametro, valor, cfg)
    if falha:
        try:
            agente.chamar("config_restaurar", parametro=parametro, id=nova.backup_id, mutante=True)
            desfecho = "configuração anterior restaurada automaticamente"
        except ErroConsole as e:
            desfecho = f"ATENÇÃO: a restauração automática falhou ({e.codigo}); restaure manualmente"
        nova.estado, nova.validacao = "revertida", f"{falha}; {desfecho}"[:255]
        nova.save(update_fields=["estado", "validacao"])
        raise ErroConsole(f"A verificação falhou: {falha}; {desfecho}.", "verificacao")
    with transaction.atomic():
        ConfiguracaoVersao.objects.filter(parametro=parametro, estado="atual").update(estado="anterior")
        nova.estado, nova.aplicada_em, nova.validacao = "atual", timezone.now(), "validada, aplicada e verificada"
        nova.save(update_fields=["estado", "aplicada_em", "validacao"])
    return {"detalhe": f"v{atual.versao} → v{numero}: {atual.valor} → {valor}", "versao": numero,
            "de": atual.valor, "para": valor}


def _executor(t):
    parametro = t.parametros["parametro"]
    try:
        r = _alterar(t)
    except ResultadoDesconhecido:
        _auditar(t, "falha", f"tarefa #{t.id}: resultado desconhecido")
        raise
    except ErroConsole as e:
        _auditar(t, "falha", f"tarefa #{t.id} [{e.codigo}]")
        raise
    _auditar(t, "sucesso", f"tarefa #{t.id} v{r['versao']}", {parametro: {"de": r["de"], "para": r["para"]}})
    return r


tarefas.EXECUTORES["config.alterar"] = _executor


def reconciliar(t):
    """Resultado desconhecido: compara o valor realmente em vigor com o que se pretendia aplicar."""
    p = t.parametros
    v = ConfiguracaoVersao.objects.filter(tarefa_id=t.id, estado__in=("aplicando", "incerta")).first()
    efetivo = agente.chamar("config_ler", parametro=p["parametro"])["valor"]
    if v is not None and efetivo == p["valor"]:
        with transaction.atomic():
            ConfiguracaoVersao.objects.filter(parametro=p["parametro"], estado="atual").update(estado="anterior")
            v.estado, v.aplicada_em, v.validacao = "atual", timezone.now(), "reconciliado: o valor está em vigor"
            v.save(update_fields=["estado", "aplicada_em", "validacao"])
        tarefas.encerrar(t, "concluida", f"reconciliado: o valor {efetivo} está em vigor")
        _auditar(t, "sucesso", f"tarefa #{t.id} reconciliada", {p["parametro"]: {"real": efetivo, "esperado": p["valor"]}})
    else:
        if v is not None:
            v.estado, v.validacao = "recusada", f"reconciliado: o valor em vigor é {efetivo}"
            v.save(update_fields=["estado", "validacao"])
        tarefas.encerrar(t, "falha", f"reconciliado: o valor em vigor é {efetivo}, não {p['valor']}; pode repetir")
        _auditar(t, "falha", f"tarefa #{t.id} reconciliada [valor_diferente]")
    return t
