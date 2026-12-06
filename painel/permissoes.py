"""Perfis e autorização no BACKEND. Esconder um botão na tela não protege nada."""

from functools import wraps

from django.conf import settings
from django.http import JsonResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.http import urlencode

from . import auditoria

PAPEIS = ("administrador", "operador", "leitor")


def papel(user):
    if not user.is_authenticated:
        return None
    if user.is_superuser:
        return "administrador"
    nomes = set(user.groups.values_list("name", flat=True))
    return next((p for p in PAPEIS if p in nomes), None)


def contas_permitidas(user):
    """Chaves das contas de e-mail que o usuário pode abrir (administrador: todas)."""
    if papel(user) == "administrador":
        return list(settings.CONTAS_EMAIL)
    concedidas = user.contas_email.values_list("conta", flat=True)
    return [c for c in concedidas if c in settings.CONTAS_EMAIL]


def contexto(request):
    """Variáveis disponíveis em todos os templates (apenas para exibição)."""
    u = getattr(request, "user", None)
    if u is None or not u.is_authenticated:
        return {"servidor": settings.SERVIDOR}
    return {
        "servidor": settings.SERVIDOR,
        "papel": papel(u),
        "pode": {
            "arquivo": u.has_perm("painel.enviar_arquivo"),
            "email": u.has_perm("painel.enviar_email"),
            "hostname": u.has_perm("painel.alterar_hostname"),
            "servico": u.has_perm("painel.operar_servico"),
            "configuracao": u.has_perm("painel.alterar_configuracao"),
            "dns": u.has_perm("painel.gerir_dns"),
            "dhcp": u.has_perm("painel.gerir_dhcp"),
            "qos": u.has_perm("painel.gerir_qos"),
            "lab": u.has_perm("painel.usar_lab"),
        },
    }


def _api(request):
    return request.path.startswith("/api/")


def exige(permissao=None, recurso=None, acao=None, perfis=None):
    """Exige sessão válida, um perfil e (opcionalmente) a permissão ou o perfil da operação.

    Com `recurso`, grava um evento de auditoria ao fim da requisição (sucesso, falha ou
    negado). Recusas por falta de permissão são sempre auditadas.
    """

    def decorador(view):
        @wraps(view)
        def interno(request, *args, **kwargs):
            u = request.user
            if not u.is_authenticated:
                if _api(request):
                    return JsonResponse(
                        {"erro": "sessao_expirada", "mensagem": "Sessão expirada. Entre novamente."},
                        status=401,
                    )
                params = {"next": request.get_full_path()}
                if request.COOKIES.get(settings.SESSION_COOKIE_NAME):
                    params["expirada"] = "1"  # havia cookie de sessão, mas não vale mais
                return redirect(f"{reverse('login')}?{urlencode(params)}")
            p = papel(u)
            if p is None or (permissao and not u.has_perm(permissao)) or (perfis and p not in perfis):
                exigido = permissao or "perfil " + "/".join(perfis or ())
                auditoria.registrar(
                    request, recurso or request.path.strip("/")[:60] or "raiz",
                    acao or ("consultar" if request.method in ("GET", "HEAD") else "executar"),
                    "negado", f"exige {exigido}",
                )
                if _api(request):
                    return JsonResponse(
                        {"erro": "negado", "mensagem": "Seu perfil não permite esta operação."}, status=403
                    )
                return render(request, "painel/403.html", status=403)
            try:
                resposta = view(request, *args, **kwargs)
            except Exception:
                if recurso:
                    auditoria.registrar(request, recurso, acao or "executar", "falha", "erro interno")
                raise
            if recurso:
                auditoria.da_resposta(request, recurso, acao or "executar", resposta)
            return resposta

        return interno

    return decorador
