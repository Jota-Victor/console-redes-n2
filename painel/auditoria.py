"""Trilha de auditoria: quem, quando, onde, o quê e com que resultado.

Nunca grava senhas, tokens, chaves nem corpos de mensagens. Se a gravação falhar, o erro vai
para o log do serviço e a ação já executada não é desfeita (limitação documentada).
"""

import json
import logging
import re
import uuid

from django.contrib.auth.signals import user_logged_in, user_logged_out, user_login_failed
from django.dispatch import receiver

from .models import EventoAuditoria

log = logging.getLogger("painel.auditoria")
SENSIVEL = re.compile(r"(?i)(senha|password|passwd|token|secret|segredo|chave|key|cookie|authorization|corpo|body)")
CONTROLE = re.compile(r"[\x00-\x1f\x7f]")
NOME_VALIDO = re.compile(r"^[\w.@+-]{1,150}$")


def limpar_texto(valor, limite=255):
    return CONTROLE.sub(" ", str(valor))[:limite]


def sanitizar(valor, nivel=0):
    """Deixa só dados simples e seguros: chaves sensíveis viram ***, textos são truncados."""
    if nivel > 3:
        return "…"
    if isinstance(valor, dict):
        return {
            limpar_texto(k, 60): ("***" if SENSIVEL.search(str(k)) else sanitizar(v, nivel + 1))
            for k, v in list(valor.items())[:30]
        }
    if isinstance(valor, (list, tuple)):
        return [sanitizar(v, nivel + 1) for v in list(valor)[:20]]
    if valor is None or isinstance(valor, (bool, int, float)):
        return valor
    return limpar_texto(valor, 200)


def anotar(request, detalhe=None, diferenca=None):
    """Complementa o evento que o decorador `exige` grava ao fim da requisição."""
    dados = request.__dict__.setdefault("auditoria", {})
    if detalhe is not None:
        dados["detalhe"] = limpar_texto(detalhe)
    if diferenca is not None:
        dados["diferenca"] = diferenca


def registrar(request, recurso, acao, resultado, detalhe="", diferenca=None, usuario=None, perfil=None,
              correlacao=None):
    from .permissoes import papel  # import tardio: permissoes também importa este módulo

    u = getattr(request, "user", None)
    autenticado = bool(u is not None and u.is_authenticated)
    if usuario is None:
        usuario = u.get_username() if autenticado else "-"
    if perfil is None:
        perfil = (papel(u) or "sem_perfil") if autenticado else "-"
    meta = getattr(request, "META", {}) or {}
    try:
        EventoAuditoria.objects.create(
            usuario=limpar_texto(usuario, 150),
            perfil=limpar_texto(perfil, 20),
            recurso=limpar_texto(recurso, 60),
            acao=limpar_texto(acao, 40),
            resultado=resultado,
            correlacao=correlacao or getattr(request, "correlacao", None) or uuid.uuid4().hex,
            ip_origem=meta.get("REMOTE_ADDR") or None,
            detalhe=limpar_texto(detalhe),
            diferenca=sanitizar(diferenca) if diferenca else None,
        )
    except Exception:  # a auditoria não derruba a operação, mas a falha precisa aparecer no log
        log.exception("FALHA AO GRAVAR AUDITORIA: %s/%s (%s)", recurso, acao, resultado)


def resultado_da_resposta(resposta):
    if resposta.status_code < 400:
        return "sucesso"
    return "negado" if resposta.status_code == 403 else "falha"


def _codigo_de_erro(resposta):
    try:
        return str(json.loads(resposta.content).get("erro", ""))[:60]
    except Exception:
        return f"HTTP {resposta.status_code}"


def da_resposta(request, recurso, acao, resposta):
    """Grava o evento de uma requisição já concluída, usando o que as views anotaram."""
    extra = getattr(request, "auditoria", {})
    resultado = resultado_da_resposta(resposta)
    detalhe = extra.get("detalhe", "")
    if resultado != "sucesso":
        detalhe = f"{detalhe} [{_codigo_de_erro(resposta)}]".strip()
    registrar(request, recurso, acao, resultado, detalhe, extra.get("diferenca"))


# --- Sessão: login, falha de login e logout ----------------------------------------------
@receiver(user_logged_in)
def _entrou(sender, request, user, **kwargs):
    from .permissoes import papel

    registrar(request, "sessao", "login", "sucesso", usuario=user.get_username(),
              perfil=papel(user) or "sem_perfil")


@receiver(user_login_failed)
def _falhou(sender, credentials=None, request=None, **kwargs):
    nome = str((credentials or {}).get("username", ""))
    nome = nome if NOME_VALIDO.match(nome) else "(nome inválido)"
    registrar(request, "sessao", "login", "falha", "credenciais inválidas", usuario=nome, perfil="-")


@receiver(user_logged_out)
def _saiu(sender, request, user, **kwargs):
    from .permissoes import papel

    if user is not None:
        registrar(request, "sessao", "logout", "sucesso", usuario=user.get_username(),
                  perfil=papel(user) or "sem_perfil")
