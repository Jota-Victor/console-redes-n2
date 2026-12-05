"""Gestão de usuários do console (somente administrador): criar, perfil, ativar/desativar, contas, senha.

Salvaguardas: ninguém altera o próprio perfil ou estado (evita trancar o sistema), contas de
superusuário são protegidas, e a senha segue os validadores do Django e nunca vai para a auditoria.
"""

import re

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.db import transaction

from . import limite_login
from .integracao.erros import ErroConsole
from .models import ContaAutorizada
from .permissoes import PAPEIS, papel

NOME_USUARIO = re.compile(r"^[A-Za-z0-9_.-]{3,32}$")


def _contas_validas(contas):
    contas = sorted({c for c in contas if c})
    desconhecidas = [c for c in contas if c not in settings.CONTAS_EMAIL]
    if desconhecidas:
        raise ErroConsole("Conta de e-mail desconhecida: " + ", ".join(desconhecidas[:3]), "conta_invalida")
    return contas


def _senha_valida(senha, usuario):
    try:
        validate_password(senha, user=usuario)
    except ValidationError as e:
        raise ErroConsole(" ".join(e.messages), "senha_fraca") from e


def _alvo_alteravel(admin, alvo, para_alterar_estado=True):
    if alvo.pk == admin.pk and para_alterar_estado:
        raise ErroConsole("Você não pode alterar o próprio perfil nem desativar a própria conta.", "proprio_usuario")
    if alvo.is_superuser:
        raise ErroConsole("Contas de superusuário são gerenciadas pelo Django Admin, não por esta tela.", "protegido")


def como_dict(u):
    return {
        "id": u.id, "username": u.username, "perfil": papel(u) or "sem_perfil", "superusuario": u.is_superuser,
        "ativo": u.is_active, "ultimo_login": u.last_login.isoformat() if u.last_login else None,
        "contas": sorted(u.contas_email.values_list("conta", flat=True)),
        "bloqueado": limite_login.usuario_bloqueado(u.username),
    }


def listar():
    User = get_user_model()
    return [como_dict(u) for u in User.objects.order_by("username")]


def criar(username, perfil, senha, contas):
    User = get_user_model()
    username = (username or "").strip()
    if not NOME_USUARIO.match(username):
        raise ErroConsole("Nome de usuário: 3 a 32 caracteres (letras, números, ponto, hífen e sublinhado).", "usuario_invalido")
    if perfil not in PAPEIS:
        raise ErroConsole("Perfil inválido.", "perfil_invalido")
    contas = _contas_validas(contas)
    if User.objects.filter(username__iexact=username).exists():
        raise ErroConsole("Já existe um usuário com esse nome.", "usuario_existe")
    _senha_valida(senha or "", User(username=username))
    with transaction.atomic():
        u = User.objects.create_user(username=username, password=senha)
        u.groups.add(Group.objects.get(name=perfil))
        for c in contas:
            ContaAutorizada.objects.create(usuario=u, conta=c)
    return u


def alterar_perfil(admin, alvo, perfil):
    _alvo_alteravel(admin, alvo)
    if perfil not in PAPEIS:
        raise ErroConsole("Perfil inválido.", "perfil_invalido")
    antes = papel(alvo) or "sem_perfil"
    with transaction.atomic():
        alvo.groups.remove(*Group.objects.filter(name__in=PAPEIS))
        alvo.groups.add(Group.objects.get(name=perfil))
    return {"perfil": {"de": antes, "para": perfil}}


def alterar_ativo(admin, alvo, ativo):
    _alvo_alteravel(admin, alvo)
    antes = alvo.is_active
    alvo.is_active = ativo  # Django recusa a sessão de conta inativa a cada requisição
    alvo.save(update_fields=["is_active"])
    return {"ativo": {"de": antes, "para": ativo}}


def alterar_contas(admin, alvo, contas):
    contas = _contas_validas(contas)
    antes = sorted(alvo.contas_email.values_list("conta", flat=True))
    with transaction.atomic():
        alvo.contas_email.exclude(conta__in=contas).delete()
        for c in contas:
            ContaAutorizada.objects.get_or_create(usuario=alvo, conta=c)
    return {"contas": {"de": antes, "para": contas}}


def redefinir_senha(admin, alvo, senha):
    _alvo_alteravel(admin, alvo, para_alterar_estado=False)
    _senha_valida(senha or "", alvo)
    alvo.set_password(senha)  # a troca da senha encerra as sessões abertas dessa conta
    alvo.save(update_fields=["password"])


def desbloquear(alvo):
    return limite_login.desbloquear_usuario(alvo.username)
