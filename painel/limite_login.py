"""Limite de tentativas de login: bloqueio temporário por (usuário, origem) e por origem.

A chave inclui a origem para que alguém de fora não consiga trancar a conta de outra pessoa
digitando o nome dela de propósito. Usuário inexistente é tratado igual a existente (sem pista).
"""

from datetime import timedelta

from django.conf import settings
from django.contrib.auth.signals import user_logged_in, user_login_failed
from django.db import transaction
from django.dispatch import receiver
from django.utils import timezone

from . import auditoria
from .models import TentativaLogin


def ip(request):
    return (getattr(request, "META", {}) or {}).get("REMOTE_ADDR") or "-"


def nome(username):
    n = str(username or "").strip().lower()
    return n if auditoria.NOME_VALIDO.match(n) else "(inválido)"


def _regras(username, origem):
    return (
        (f"u:{nome(username)}|{origem}", settings.LOGIN_MAX_FALHAS),
        (f"ip:{origem}", settings.LOGIN_MAX_FALHAS_ORIGEM),
    )


def segundos_bloqueado(username, origem):
    agora, maior = timezone.now(), 0
    for chave, _ in _regras(username, origem):
        t = TentativaLogin.objects.filter(chave=chave, bloqueado_ate__gt=agora).first()
        if t:
            maior = max(maior, int((t.bloqueado_ate - agora).total_seconds()) + 1)
    return maior


def _contar(chave, limite):
    """Soma uma falha. Retorna True se este foi o momento em que o bloqueio começou."""
    agora = timezone.now()
    with transaction.atomic():
        t, _ = TentativaLogin.objects.get_or_create(chave=chave, defaults={"primeira_em": agora})
        vencida = agora - t.primeira_em > timedelta(seconds=settings.LOGIN_JANELA_S)
        if vencida or (t.bloqueado_ate and t.bloqueado_ate <= agora):
            t.falhas, t.primeira_em, t.bloqueado_ate = 0, agora, None
        t.falhas += 1
        novo = t.falhas >= limite and t.bloqueado_ate is None
        if novo:
            t.bloqueado_ate = agora + timedelta(seconds=settings.LOGIN_BLOQUEIO_S)
        t.save()
    return novo


def registrar_falha(username, origem):
    return any([_contar(chave, limite) for chave, limite in _regras(username, origem)])


def limpar(username, origem):
    TentativaLogin.objects.filter(chave=f"u:{nome(username)}|{origem}").delete()


def usuario_bloqueado(username):
    return TentativaLogin.objects.filter(
        chave__startswith=f"u:{nome(username)}|", bloqueado_ate__gt=timezone.now()
    ).exists()


def desbloquear_usuario(username):
    """Remove os contadores do usuário (de todas as origens). Retorna quantos foram removidos."""
    return TentativaLogin.objects.filter(chave__startswith=f"u:{nome(username)}|").delete()[0]


@receiver(user_login_failed)
def _falhou(sender, credentials=None, request=None, **kwargs):
    usuario = (credentials or {}).get("username", "")
    if registrar_falha(usuario, ip(request)):
        auditoria.registrar(
            request, "sessao", "bloquear", "sucesso",
            f"login bloqueado por {settings.LOGIN_BLOQUEIO_S // 60} min após falhas repetidas",
            usuario=nome(usuario), perfil="-",
        )


@receiver(user_logged_in)
def _entrou(sender, request, user, **kwargs):
    limpar(user.get_username(), ip(request))
