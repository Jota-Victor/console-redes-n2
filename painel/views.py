"""Backend do console: páginas e API JSON. Cada rota declara a permissão exigida."""

import re
from datetime import datetime, timedelta

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth import views as auth_views
from django.http import FileResponse, HttpResponse, JsonResponse
from django.shortcuts import render
from django.utils import timezone
from django.views.decorators.http import require_GET, require_POST

from . import (auditoria, configuracoes, dhcp_gestao, dns_gestao, lab_gestao, limite_login, operacao_servicos, qos_gestao,
               tarefas, usuarios)
from .integracao import agente, correio, dns, ftp, logs, metricas, operacoes, servicos, ssh
from .integracao.erros import ErroConsole
from .models import AlteracaoHostname, EventoAuditoria, Tarefa
from .permissoes import contas_permitidas, exige, papel

SUFIXOS_502 = (
    "_indisponivel",
    "_recusado",
    "_hostkey",
    "_auth",
    "_config",
    "_comando",
    "_remetente",
    "_destinatarios",
    "_dados",
)


def _status(codigo):
    if codigo.startswith("nao_encontrad"):
        return 404
    if codigo in ("ocupado", "usuario_existe", "duplicado", "conflito", "em_uso", "conflito_concessao", "pendente", "nada_pendente", "capacidade", "cota"):
        return 409  # outra operação já ocupa o recurso / nome já usado
    if codigo in ("protegido", "proprio_usuario", "acesso_negado"):
        return 403
    if codigo == "limite":
        return 429
    if codigo.endswith(SUFIXOS_502) or codigo == "copia":
        return 502  # falha no serviço de trás (FTP, SMTP, IMAP, SSH...), não no pedido
    return 400


def _erro(e):
    return JsonResponse({"erro": e.codigo, "mensagem": e.mensagem}, status=_status(e.codigo))


def _negar():
    return JsonResponse({"erro": "negado", "mensagem": "Seu perfil não permite esta operação."}, status=403)


def _usuario(request):
    return request.user.username


# --- Sessão e páginas -------------------------------------------------------------
class Entrar(auth_views.LoginView):
    template_name = "painel/login.html"
    redirect_authenticated_user = True

    def post(self, request, *args, **kwargs):
        usuario, origem = request.POST.get("username", ""), limite_login.ip(request)
        resta = limite_login.segundos_bloqueado(usuario, origem)
        if resta:  # bloqueado: nem tenta autenticar, mesmo que a senha esteja certa (sem pista de conta)
            auditoria.registrar(request, "sessao", "login", "negado", "bloqueado por excesso de tentativas",
                                usuario=limite_login.nome(usuario), perfil="-")
            contexto = self.get_context_data(form=self.get_form_class()(request=request),
                                             bloqueado_min=max(1, -(-resta // 60)))
            return self.render_to_response(contexto, status=429)
        return super().post(request, *args, **kwargs)


@exige()
def pagina_visao_geral(request):
    return render(request, "painel/visao_geral.html", {"pagina": "visao-geral"})


@exige()
def pagina_servicos(request):
    return render(
        request,
        "painel/servicos.html",
        {
            "pagina": "servicos",
            "url_site": settings.HTTP_URL_TESTE,
            "url_arquivos": settings.HTTP_URL_ARQUIVOS,
        },
    )


@exige()
def pagina_arquivos(request):
    return render(
        request,
        "painel/arquivos.html",
        {
            "pagina": "arquivos",
            "extensoes": ", ".join(sorted(settings.ARQUIVOS_EXTENSOES)),
            "limite_mb": settings.ARQUIVOS_TAMANHO_MAX // (1024 * 1024),
        },
    )


@exige()
def pagina_email(request):
    contas = correio.contas_publicas(contas_permitidas(request.user))
    return render(request, "painel/email.html", {"pagina": "email", "contas": contas})


@exige()
def pagina_ssh(request):
    return render(request, "painel/ssh.html", {"pagina": "ssh"})


@exige(perfis=("administrador", "operador"))
def pagina_auditoria(request):
    return render(request, "painel/auditoria.html", {"pagina": "auditoria"})


@exige()
def pagina_logs(request):
    return render(request, "painel/logs.html", {"pagina": "logs", "fontes": logs.fontes()})


# --- Visão geral, HTTP e operações ----------------------------------------------------
@exige()
@require_GET
def api_visao_geral(request):
    dados = metricas.instantaneo()
    dados["operacoes"] = operacoes.recentes(_usuario(request))
    return JsonResponse(dados)


@exige(recurso="http", acao="testar")
@require_GET
def api_http_testar(request):
    try:
        with operacoes.registrar(_usuario(request), "http.teste", settings.HTTP_URL_TESTE) as op:
            r = servicos.medir_http(settings.HTTP_URL_TESTE)
            r["ponto"] = f"Debian (backend) → {r['url']}"
            op.atualizar(
                detalhe=f"HTTP {r['codigo']} em {r['duracao_ms']} ms" if r["codigo"] else f"erro: {r['erro']}"
            )
    except ErroConsole as e:
        return _erro(e)
    return JsonResponse(r)


@exige()
@require_GET
def api_operacoes(request):
    return JsonResponse({"operacoes": operacoes.recentes(_usuario(request))})


# --- Arquivos (FTP) ----------------------------------------------------------------
@exige(recurso="ftp", acao="listar")
@require_GET
def api_arquivos_listar(request):
    try:
        return JsonResponse({"arquivos": ftp.listar(), "publicacao": settings.HTTP_URL_ARQUIVOS})
    except ErroConsole as e:
        return _erro(e)


@exige("painel.enviar_arquivo", recurso="ftp", acao="enviar")
@require_POST
def api_arquivos_enviar(request):
    arq = request.FILES.get("arquivo")
    if arq is None:
        return JsonResponse({"erro": "arquivo", "mensagem": "Selecione um arquivo."}, status=400)
    auditoria.anotar(request, f"arquivo={arq.name[:80]} tamanho={arq.size}")
    try:
        with operacoes.registrar(_usuario(request), "ftp.upload", arq.name[:80]) as op:
            if arq.size == 0 or arq.size > settings.ARQUIVOS_TAMANHO_MAX:
                raise ErroConsole(
                    f"Tamanho inválido: use de 1 byte a {settings.ARQUIVOS_TAMANHO_MAX // 1048576} MB.",
                    "tamanho",
                )
            nome = ftp.validar_nome(ftp.normalizar_nome(arq.name))
            sha_local = ftp.sha256_arquivo(arq)
            op.atualizar(0, "enviando ao vsftpd")
            envio = ftp.enviar(nome, arq, arq.size, op.atualizar)
            op.atualizar(100, "conferindo integridade")
            integ = ftp.conferir_integridade(nome, sha_local)
            if integ["ftp_igual_local"] is False:
                raise ErroConsole(
                    "Integridade divergente: o arquivo recuperado difere do enviado.", "integridade"
                )
            op.atualizar(
                detalhe="íntegro" if integ["integro"] else "enviado; publicação HTTP não confirmada"
            )
    except ErroConsole as e:
        return _erro(e)
    return JsonResponse(
        {
            "nome": nome,
            "tamanho": arq.size,
            "resposta_ftp": envio["resposta"],
            "substituiu": envio["substituiu"],
            "integridade": integ,
            "url": ftp.url_publicada(nome),
        }
    )


@exige(recurso="ftp", acao="baixar")
@require_GET
def pagina_arquivo_baixar(request, nome):
    auditoria.anotar(request, f"arquivo={nome[:80]}")
    try:
        with operacoes.registrar(_usuario(request), "ftp.download", nome[:80]):
            temporario = ftp.baixar(nome)
    except ErroConsole as e:
        return HttpResponse(e.mensagem, status=_status(e.codigo), content_type="text/plain; charset=utf-8")
    return FileResponse(temporario, as_attachment=True, filename=nome)


@exige(recurso="ftp", acao="verificar_integridade")
@require_GET
def api_arquivo_integridade(request, nome):
    auditoria.anotar(request, f"arquivo={nome[:80]}")
    try:
        ftp.validar_nome(nome, checar_extensao=False)
        with operacoes.registrar(_usuario(request), "ftp.integridade", nome):
            return JsonResponse(ftp.conferir_integridade(nome))
    except ErroConsole as e:
        return _erro(e)


# --- E-mail (SMTP/IMAP) ---------------------------------------------------------------
@exige(recurso="email", acao="listar")
@require_GET
def api_email_mensagens(request):
    conta = request.GET.get("conta", "")
    auditoria.anotar(request, f"conta={conta[:40]} pasta={request.GET.get('pasta', 'INBOX')[:40]}")
    if conta not in contas_permitidas(request.user):
        return _negar()
    try:
        return JsonResponse(correio.listar(conta, request.GET.get("pasta", "INBOX")))
    except ErroConsole as e:
        return _erro(e)


@exige(recurso="email", acao="ler")
@require_GET
def api_email_mensagem(request):
    conta = request.GET.get("conta", "")
    auditoria.anotar(request, f"conta={conta[:40]} pasta={request.GET.get('pasta', 'INBOX')[:40]}")
    if conta not in contas_permitidas(request.user):
        return _negar()
    try:
        return JsonResponse(
            correio.ler(conta, request.GET.get("pasta", "INBOX"), request.GET.get("uid", ""))
        )
    except ErroConsole as e:
        return _erro(e)


@exige("painel.enviar_email", recurso="email", acao="enviar")
@require_POST
def api_email_enviar(request):
    conta, p = request.POST.get("conta", ""), request.POST
    auditoria.anotar(request, f"conta={conta[:40]}")  # nunca o corpo nem o assunto da mensagem
    if conta not in contas_permitidas(request.user):
        return _negar()
    try:
        with operacoes.registrar(
            _usuario(request), "email.enviar", f"{conta} → {p.get('para', '')[:60]}"
        ) as op:
            r = correio.enviar_e_arquivar(
                conta, p.get("para"), p.get("assunto"), p.get("corpo"), p.get("em_resposta")
            )
            if not r["copia"]["ok"]:
                op.finalizar(
                    "falha", "SMTP aceitou a mensagem, mas a cópia em Enviados falhou (não reenviar)"
                )
    except ErroConsole as e:
        return _erro(e)
    return JsonResponse(r)


# --- SSH --------------------------------------------------------------------------------
@exige(recurso="ssh", acao="identificar")
@require_GET
def api_ssh_identificar(request):
    try:
        with operacoes.registrar(_usuario(request), "ssh.identificar", "usuário e servidor"):
            return JsonResponse(ssh.executar("identificar"))
    except ErroConsole as e:
        return _erro(e)


@exige(recurso="ssh", acao="consultar_hostname")
@require_GET
def api_ssh_hostname(request):
    try:
        estatico, arquivo = ssh.hostname_estatico()
    except ErroConsole as e:
        return _erro(e)
    todos = AlteracaoHostname.objects.order_by("-criado_em")
    return JsonResponse(
        {
            "estatico": estatico,
            "arquivo": arquivo,
            "pendente": todos.filter(restaurado_em__isnull=True)
            .values("original", "alterado_para", "criado_em")
            .first(),
            "historico": list(todos.values("original", "alterado_para", "criado_em", "restaurado_em")[:5]),
        }
    )


@exige("painel.alterar_hostname", recurso="ssh", acao="alterar_hostname")
@require_POST
def api_ssh_hostname_alterar(request):
    try:
        novo = ssh.validar_hostname(request.POST.get("nome", "").strip().lower())
        with operacoes.registrar(
            _usuario(request), "ssh.hostname", f"definir {novo}", recurso="ssh-hostname", exclusivo=True
        ) as op:
            if AlteracaoHostname.objects.filter(restaurado_em__isnull=True).exists():
                raise ErroConsole(
                    "Já existe uma alteração pendente: restaure o nome original antes.", "pendente"
                )
            anterior, _ = ssh.hostname_estatico()
            if anterior == novo:
                raise ErroConsole("O nome informado já é o nome atual do servidor.", "igual")
            registro = AlteracaoHostname.objects.create(
                usuario=request.user, original=anterior, alterado_para=novo
            )
            try:
                ssh.executar("hostname-definir", novo)
            except ErroConsole:
                registro.delete()
                raise
            atual, arquivo = ssh.hostname_estatico()
            op.atualizar(detalhe=f"{anterior} → {atual}")
            auditoria.anotar(request, "hostname do servidor", {"hostname": {"de": anterior, "para": atual}})
            if atual != novo:
                raise ErroConsole(
                    "O comando foi aceito, mas o nome lido de volta não confere.", "hostname_divergente"
                )
    except ErroConsole as e:
        return _erro(e)
    return JsonResponse({"anterior": anterior, "atual": atual, "arquivo": arquivo, "confirmado": True})


@exige("painel.alterar_hostname", recurso="ssh", acao="restaurar_hostname")
@require_POST
def api_ssh_hostname_restaurar(request):
    pendente = AlteracaoHostname.objects.filter(restaurado_em__isnull=True).order_by("-criado_em").first()
    if pendente is None:
        return JsonResponse(
            {"erro": "nada", "mensagem": "Não há alteração pendente para restaurar."}, status=409
        )
    try:
        with operacoes.registrar(
            _usuario(request), "ssh.hostname", f"restaurar {pendente.original}", recurso="ssh-hostname", exclusivo=True
        ) as op:
            ssh.executar("hostname-definir", pendente.original)
            atual, arquivo = ssh.hostname_estatico()
            if atual != pendente.original:
                raise ErroConsole("O nome lido de volta não confere com o original.", "hostname_divergente")
            pendente.restaurado_em = timezone.now()
            pendente.save(update_fields=["restaurado_em"])
            op.atualizar(detalhe=f"{pendente.alterado_para} → {atual}")
            auditoria.anotar(
                request, "hostname do servidor", {"hostname": {"de": pendente.alterado_para, "para": atual}}
            )
    except ErroConsole as e:
        return _erro(e)
    return JsonResponse(
        {"anterior": pendente.alterado_para, "atual": atual, "arquivo": arquivo, "confirmado": True}
    )


# --- Logs --------------------------------------------------------------------------------
@exige(recurso="logs", acao="consultar")
@require_GET
def api_logs(request):
    auditoria.anotar(
        request,
        f"servico={request.GET.get('servico', '')[:30]} linhas={request.GET.get('linhas', '')[:5]}"
        + (" com filtro" if request.GET.get("filtro") else ""),
    )
    try:
        return JsonResponse(
            logs.consultar(
                request.GET.get("servico", ""), request.GET.get("linhas", 50), request.GET.get("filtro", "")
            )
        )
    except ErroConsole as e:
        return _erro(e)


# --- Auditoria ---------------------------------------------------------------------------
FILTRO_NOME = re.compile(r"^[\w.@+-]{1,150}$")
FILTRO_ROTULO = re.compile(r"^[a-z0-9_.-]{1,60}$")
FILTRO_CORRELACAO = re.compile(r"^[0-9a-f]{32}$")


def _data(texto):
    return timezone.make_aware(datetime.strptime(texto, "%Y-%m-%d"), timezone.get_current_timezone())


@exige(recurso="auditoria", acao="consultar", perfis=("administrador", "operador"))
@require_GET
def api_auditoria(request):
    """Administrador vê tudo; operador, somente as próprias ações; leitor não acessa."""
    q, qs = request.GET, EventoAuditoria.objects.all()
    global_ = papel(request.user) == "administrador"
    if not global_:
        qs = qs.filter(usuario=request.user.get_username())
    try:
        for campo, regex in (("usuario", FILTRO_NOME), ("recurso", FILTRO_ROTULO), ("acao", FILTRO_ROTULO)):
            valor = q.get(campo, "").strip()
            if not valor:
                continue
            if not regex.match(valor):
                raise ValueError(campo)
            if campo != "usuario" or global_:  # operador já está limitado às próprias ações
                qs = qs.filter(**{campo: valor})
        if q.get("resultado"):
            if q["resultado"] not in dict(EventoAuditoria.RESULTADOS):
                raise ValueError("resultado")
            qs = qs.filter(resultado=q["resultado"])
        if q.get("correlacao"):
            if not FILTRO_CORRELACAO.match(q["correlacao"]):
                raise ValueError("correlacao")
            qs = qs.filter(correlacao=q["correlacao"])
        if q.get("de"):
            qs = qs.filter(instante__gte=_data(q["de"]))
        if q.get("ate"):
            qs = qs.filter(instante__lt=_data(q["ate"]) + timedelta(days=1))
        pagina = max(1, int(q.get("pagina", 1)))
        tamanho = min(100, max(1, int(q.get("tamanho", 25))))
    except ValueError as e:
        return JsonResponse({"erro": "filtro_invalido", "mensagem": f"Filtro inválido: {e}."}, status=400)
    total = qs.count()
    inicio = (pagina - 1) * tamanho
    eventos = [
        {
            "id": e.id,
            "instante": e.instante.isoformat(),
            "usuario": e.usuario,
            "perfil": e.perfil,
            "recurso": e.recurso,
            "acao": e.acao,
            "resultado": e.resultado,
            "correlacao": e.correlacao,
            "ip_origem": e.ip_origem,
            "detalhe": e.detalhe,
            "diferenca": e.diferenca,
        }
        for e in qs[inicio : inicio + tamanho]
    ]
    return JsonResponse(
        {
            "escopo": "global" if global_ else "proprio",
            "total": total,
            "pagina": pagina,
            "tamanho": tamanho,
            "paginas": max(1, -(-total // tamanho)),
            "eventos": eventos,
        }
    )


# --- Tarefas (acompanhamento por identificador) ----------------------------------------------
FILTRO_TIPO = re.compile(r"^[a-z0-9_.-]{1,40}$")


def _tarefas_visiveis(request):
    """Administrador vê todas; os demais perfis, apenas as próprias."""
    qs = Tarefa.objects.all()
    if papel(request.user) != "administrador":
        qs = qs.filter(usuario=request.user.get_username())
    return qs


@exige()
@require_GET
def api_tarefas(request):
    q, qs = request.GET, _tarefas_visiveis(request)
    try:
        if q.get("estado"):
            if q["estado"] not in dict(Tarefa.ESTADOS):
                raise ValueError("estado")
            qs = qs.filter(estado=q["estado"])
        if q.get("tipo"):
            if not FILTRO_TIPO.match(q["tipo"]):
                raise ValueError("tipo")
            qs = qs.filter(tipo=q["tipo"])
        pagina = max(1, int(q.get("pagina", 1)))
        tamanho = min(100, max(1, int(q.get("tamanho", 25))))
    except ValueError as e:
        return JsonResponse({"erro": "filtro_invalido", "mensagem": f"Filtro inválido: {e}."}, status=400)
    total, inicio = qs.count(), (pagina - 1) * tamanho
    return JsonResponse(
        {
            "total": total,
            "pagina": pagina,
            "paginas": max(1, -(-total // tamanho)),
            "tarefas": [tarefas.como_dict(t) for t in qs[inicio : inicio + tamanho]],
        }
    )


@exige()
@require_GET
def api_tarefa(request, tarefa_id):
    t = _tarefas_visiveis(request).filter(pk=tarefa_id).first()
    if t is None:  # inexistente ou de outro usuário: mesma resposta, sem revelar a existência
        return JsonResponse({"erro": "nao_encontrada", "mensagem": "Tarefa não encontrada."}, status=404)
    return JsonResponse(tarefas.como_dict(t))


# --- Operação de serviços (iniciar, parar, reiniciar) -------------------------------------------
@exige("painel.operar_servico", recurso="servico", acao="solicitar")
@require_POST
def api_servico_acao(request, chave, acao):
    """Cria a tarefa e responde 202 com o identificador; o acompanhamento é por /api/tarefas/<id>/."""
    perfil = papel(request.user)
    auditoria.anotar(request, f"{acao} {chave}")
    if chave == "ssh" and acao in ("parar", "reiniciar") and perfil != "administrador":
        auditoria.anotar(request, f"{acao} {chave}: somente o administrador controla o canal SSH")
        return _negar()
    try:
        t, criada = operacao_servicos.solicitar(request.user, perfil, chave, acao, request.POST.get("idem", ""))
    except ErroConsole as e:
        return _erro(e)
    auditoria.anotar(request, f"{acao} {chave} → tarefa #{t.id}" + ("" if criada else " (repetição ignorada)"))
    return JsonResponse(tarefas.como_dict(t), status=202 if criada else 200)


@exige("painel.operar_servico", recurso="tarefas", acao="reconciliar")
@require_POST
def api_tarefa_reconciliar(request, tarefa_id):
    t = _tarefas_visiveis(request).filter(pk=tarefa_id).first()
    if t is None:
        return JsonResponse({"erro": "nao_encontrada", "mensagem": "Tarefa não encontrada."}, status=404)
    auditoria.anotar(request, f"tarefa #{t.id}")
    try:
        operacao_servicos.reconciliar(t)
    except ErroConsole as e:
        return _erro(e)
    return JsonResponse(tarefas.como_dict(t))


@exige()
@require_GET
def api_agente(request):
    """Saúde do agente de controle (sempre 200: 'indisponível' é uma resposta, não um erro)."""
    r = agente.ping()
    r.update(instante=servicos.agora_iso(), medido="ida e volta do socket Unix local do agente")
    return JsonResponse(r)


# --- Configurações versionadas ---------------------------------------------------------------------
@exige()
@require_GET
def api_configuracoes(request, aba):
    if aba not in configuracoes.ABAS:
        return JsonResponse({"erro": "nao_encontrada", "mensagem": "Aba desconhecida."}, status=404)
    return JsonResponse({"itens": configuracoes.listar(aba)})


@exige("painel.alterar_configuracao", recurso="configuracao", acao="solicitar")
@require_POST
def api_configuracao_alterar(request, parametro):
    valor = request.POST.get("valor", "")
    auditoria.anotar(request, f"{parametro[:60]} = {valor[:12]}")
    try:
        t, criada = configuracoes.solicitar(request.user, papel(request.user), parametro, valor, request.POST.get("idem", ""))
    except ErroConsole as e:
        return _erro(e)
    auditoria.anotar(request, f"{parametro} = {valor[:12]} → tarefa #{t.id}" + ("" if criada else " (repetição ignorada)"))
    return JsonResponse(tarefas.como_dict(t), status=202 if criada else 200)


@exige("painel.alterar_configuracao", recurso="configuracao", acao="restaurar")
@require_POST
def api_configuracao_restaurar(request, parametro):
    try:
        versao = int(request.POST.get("versao", ""))
    except ValueError:
        return JsonResponse({"erro": "versao_invalida", "mensagem": "Informe o número da versão."}, status=400)
    auditoria.anotar(request, f"{parametro[:60]} → versão {versao}")
    try:
        t, criada = configuracoes.solicitar_restauracao(
            request.user, papel(request.user), parametro, versao, request.POST.get("idem", "")
        )
    except ErroConsole as e:
        return _erro(e)
    auditoria.anotar(request, f"{parametro} → versão {versao} → tarefa #{t.id}")
    return JsonResponse(tarefas.como_dict(t), status=202 if criada else 200)


# --- DNS ---------------------------------------------------------------------------------------------
@exige()
def pagina_dns(request):
    return render(request, "painel/dns.html", {"pagina": "dns"})


@exige()
@require_GET
def api_dns(request):
    return JsonResponse(dns_gestao.resumo())


def _acao_dns(request, acao, **extra):
    p = request.POST
    entrada = {k: p.get(k, "") for k in ("nome", "tipo", "valor", "prio", "ttl")}
    auditoria.anotar(request, f"{acao} {entrada['nome'][:40]} {entrada['tipo'][:6]} {entrada['valor'][:60]}".strip())
    try:
        t, criada = dns_gestao.solicitar(request.user, papel(request.user), acao, entrada, idem=p.get("idem", ""), **extra)
    except ErroConsole as e:
        return _erro(e)
    auditoria.anotar(request, f"DNS {acao} → tarefa #{t.id}" + ("" if criada else " (repetição ignorada)"))
    return JsonResponse(tarefas.como_dict(t), status=202 if criada else 200)


@exige("painel.gerir_dns", recurso="dns", acao="criar")
@require_POST
def api_dns_criar(request):
    return _acao_dns(request, "criar")


@exige("painel.gerir_dns", recurso="dns", acao="alterar")
@require_POST
def api_dns_alterar(request, registro_id):
    return _acao_dns(request, "alterar", id_=registro_id)


@exige("painel.gerir_dns", recurso="dns", acao="remover")
@require_POST
def api_dns_remover(request, registro_id):
    return _acao_dns(request, "remover", id_=registro_id)


@exige("painel.gerir_dns", recurso="dns", acao="restaurar")
@require_POST
def api_dns_restaurar(request):
    try:
        versao = int(request.POST.get("versao", ""))
    except ValueError:
        return JsonResponse({"erro": "versao_invalida", "mensagem": "Informe o número da versão."}, status=400)
    auditoria.anotar(request, f"restaurar versão {versao}")
    try:
        t, criada = dns_gestao.solicitar(request.user, papel(request.user), "restaurar", versao=versao,
                                         idem=request.POST.get("idem", ""))
    except ErroConsole as e:
        return _erro(e)
    auditoria.anotar(request, f"DNS restaurar v{versao} → tarefa #{t.id}")
    return JsonResponse(tarefas.como_dict(t), status=202 if criada else 200)


@exige(recurso="dns", acao="consultar")
@require_POST
def api_dns_consultar(request):
    nome, tipo, proto = request.POST.get("nome", ""), request.POST.get("tipo", "A").upper(), request.POST.get("proto", "udp")
    auditoria.anotar(request, f"{nome[:60]} {tipo[:6]} {proto[:3]}")
    try:
        r = dns_gestao.consultar(nome, tipo, proto)
    except ErroConsole as e:
        return _erro(e)
    return JsonResponse(r)


# --- DHCP --------------------------------------------------------------------------------------------
@exige()
def pagina_dhcp(request):
    return render(request, "painel/dhcp.html", {"pagina": "dhcp"})


@exige()
@require_GET
def api_dhcp(request):
    return JsonResponse(dhcp_gestao.resumo())


def _acao_dhcp(request, acao, **extra):
    p = request.POST
    chaves = ("mac", "ip", "hostname", "pool_inicio", "pool_fim", "validade_s", "dns", "dominio")
    entrada = {k: p.get(k, "") for k in chaves}
    auditoria.anotar(request, f"{acao} {entrada['mac'][:17]} {entrada['ip'][:15]}".strip())
    try:
        t, criada = dhcp_gestao.solicitar(request.user, papel(request.user), acao, entrada, idem=p.get("idem", ""), **extra)
    except ErroConsole as e:
        return _erro(e)
    auditoria.anotar(request, f"DHCP {acao} → tarefa #{t.id}" + ("" if criada else " (repetição ignorada)"))
    return JsonResponse(tarefas.como_dict(t), status=202 if criada else 200)


@exige("painel.gerir_dhcp", recurso="dhcp", acao="criar_reserva")
@require_POST
def api_dhcp_reserva_criar(request):
    return _acao_dhcp(request, "criar_reserva")


@exige("painel.gerir_dhcp", recurso="dhcp", acao="alterar_reserva")
@require_POST
def api_dhcp_reserva_alterar(request, reserva_id):
    return _acao_dhcp(request, "alterar_reserva", id_=reserva_id)


@exige("painel.gerir_dhcp", recurso="dhcp", acao="remover_reserva")
@require_POST
def api_dhcp_reserva_remover(request, reserva_id):
    return _acao_dhcp(request, "remover_reserva", id_=reserva_id)


@exige("painel.gerir_dhcp", recurso="dhcp", acao="parametros")
@require_POST
def api_dhcp_parametros(request):
    return _acao_dhcp(request, "parametros")


@exige("painel.gerir_dhcp", recurso="dhcp", acao="restaurar")
@require_POST
def api_dhcp_restaurar(request):
    try:
        versao = int(request.POST.get("versao", ""))
    except ValueError:
        return JsonResponse({"erro": "versao_invalida", "mensagem": "Informe o número da versão."}, status=400)
    auditoria.anotar(request, f"restaurar versão {versao}")
    try:
        t, criada = dhcp_gestao.solicitar(request.user, papel(request.user), "restaurar", versao=versao,
                                          idem=request.POST.get("idem", ""))
    except ErroConsole as e:
        return _erro(e)
    auditoria.anotar(request, f"DHCP restaurar v{versao} → tarefa #{t.id}")
    return JsonResponse(tarefas.como_dict(t), status=202 if criada else 200)


# --- QoS (serviço exclusivo) -------------------------------------------------------------------------
@exige()
def pagina_qos(request):
    return render(request, "painel/qos.html", {"pagina": "qos"})


@exige()
@require_GET
def api_qos(request):
    return JsonResponse(qos_gestao.resumo())


def _tarefa_qos(request, acao, **extra):
    try:
        t, criada = qos_gestao.solicitar(request.user, papel(request.user), acao, idem=request.POST.get("idem", ""), **extra)
    except ErroConsole as e:
        return _erro(e)
    auditoria.anotar(request, f"QoS {acao} → tarefa #{t.id}" + ("" if criada else " (repetição ignorada)"))
    return JsonResponse(tarefas.como_dict(t), status=202 if criada else 200)


@exige("painel.gerir_qos", recurso="qos", acao="aplicar")
@require_POST
def api_qos_aplicar(request):
    p = request.POST
    entrada = {k: p.get(k, "") for k in ("preset", "link_kbit", "prioritaria_kbit", "volume_teto_kbit", "sem_janela")}
    auditoria.anotar(request, f"preset={entrada['preset'][:12]} link={entrada['link_kbit'][:8]}")
    return _tarefa_qos(request, "aplicar", entrada=entrada)


@exige("painel.gerir_qos", recurso="qos", acao="remover")
@require_POST
def api_qos_remover(request):
    return _tarefa_qos(request, "remover")


@exige("painel.gerir_qos", recurso="qos", acao="restaurar")
@require_POST
def api_qos_restaurar(request):
    try:
        versao = int(request.POST.get("versao", ""))
    except ValueError:
        return JsonResponse({"erro": "versao_invalida", "mensagem": "Informe o número da versão."}, status=400)
    auditoria.anotar(request, f"restaurar versão {versao}")
    return _tarefa_qos(request, "restaurar", versao=versao)


@exige("painel.gerir_qos", recurso="qos", acao="confirmar")
@require_POST
def api_qos_confirmar(request):
    try:
        v = qos_gestao.confirmar(request.user, papel(request.user))
    except ErroConsole as e:
        return _erro(e)
    auditoria.anotar(request, f"política v{v.versao} confirmada")
    return JsonResponse({"versao": v.versao, "estado": v.estado})


# --- Laboratório virtual -----------------------------------------------------------------------------
@exige()
def pagina_lab(request):
    return render(request, "painel/lab.html", {"pagina": "lab"})


@exige()
@require_GET
def api_lab(request):
    return JsonResponse(lab_gestao.resumo(request.user, papel(request.user)))


@exige(recurso="lab", acao="indicadores")
@require_GET
def api_lab_indicadores(request):
    try:
        return JsonResponse(lab_gestao.indicadores(request.user, papel(request.user)))
    except ErroConsole as e:
        return _erro(e)


def _resposta_lab(request, acao, t):
    auditoria.anotar(request, f"lab {acao} → tarefa #{t.id}")
    return JsonResponse(tarefas.como_dict(t), status=202)


@exige("painel.usar_lab", recurso="lab", acao="solicitar")
@require_POST
def api_lab_criar(request):
    p = request.POST
    try:
        imagem, perfil = int(p.get("imagem", "")), int(p.get("perfil", ""))
    except ValueError:
        return JsonResponse({"erro": "entrada_invalida", "mensagem": "Escolha uma imagem e um perfil."}, status=400)
    auditoria.anotar(request, f"imagem={imagem} perfil={perfil}")
    try:
        t, i, nova = lab_gestao.solicitar_criacao(request.user, papel(request.user), imagem, perfil, p.get("idem", ""))
    except ErroConsole as e:
        return _erro(e)
    auditoria.anotar(request, f"{i.nome_vm} → tarefa #{t.id}" + ("" if nova else " (repetição ignorada)"))
    return JsonResponse({**tarefas.como_dict(t), "instancia": i.codigo}, status=202 if nova else 200)


def _acao_lab(request, codigo, acao, funcao, **extra):
    p = request.POST
    auditoria.anotar(request, f"{acao} {codigo[:12]}")
    try:
        t, i = funcao(request.user, papel(request.user), codigo, idem=p.get("idem", ""), **extra)
    except ErroConsole as e:
        return _erro(e)
    return _resposta_lab(request, f"{acao} {i.nome_vm}", t)


@exige("painel.usar_lab", recurso="lab", acao="iniciar")
@require_POST
def api_lab_iniciar(request, codigo):
    return _acao_lab(request, codigo, "iniciar", lab_gestao.solicitar_iniciar)


@exige("painel.usar_lab", recurso="lab", acao="desligar")
@require_POST
def api_lab_desligar(request, codigo):
    return _acao_lab(request, codigo, "desligar", lab_gestao.solicitar_desligar, forcar=request.POST.get("forcar") == "1")


@exige("painel.usar_lab", recurso="lab", acao="excluir")
@require_POST
def api_lab_excluir(request, codigo):
    return _acao_lab(request, codigo, "excluir", lab_gestao.solicitar_exclusao, forcar=request.POST.get("forcar") == "1")


@exige("painel.usar_lab", recurso="lab", acao="revelar_conexao")
@require_POST
def api_lab_conexao(request, codigo):
    auditoria.anotar(request, f"dados de conexão de {codigo[:12]}")
    try:
        dados = lab_gestao.conexao(request.user, papel(request.user), codigo)
    except ErroConsole as e:
        return _erro(e)
    r = JsonResponse(dados)
    r["Cache-Control"] = "no-store"
    return r


# --- Usuários (somente administrador) ------------------------------------------------------------
@exige(perfis=("administrador",))
def pagina_usuarios(request):
    return render(request, "painel/usuarios.html", {"pagina": "usuarios"})


@exige(perfis=("administrador",), recurso="usuarios", acao="listar")
@require_GET
def api_usuarios(request):
    return JsonResponse({"usuarios": usuarios.listar(), "perfis": list(usuarios.PAPEIS),
                         "contas_disponiveis": sorted(settings.CONTAS_EMAIL)})


@exige(perfis=("administrador",), recurso="usuarios", acao="criar")
@require_POST
def api_usuario_criar(request):
    p = request.POST
    auditoria.anotar(request, f"usuario={p.get('username', '')[:32]} perfil={p.get('perfil', '')[:15]}")
    try:
        u = usuarios.criar(p.get("username"), p.get("perfil"), p.get("senha"), p.getlist("contas"))
    except ErroConsole as e:
        return _erro(e)
    auditoria.anotar(request, f"usuario={u.username}", {"perfil": {"de": None, "para": papel(u)},
                                                          "contas": {"de": [], "para": sorted(p.getlist("contas"))}})
    return JsonResponse(usuarios.como_dict(u), status=201)


@exige(perfis=("administrador",), recurso="usuarios", acao="alterar")
@require_POST
def api_usuario_alterar(request, uid):
    alvo = get_user_model().objects.filter(pk=uid).first()
    if alvo is None:
        return JsonResponse({"erro": "nao_encontrado", "mensagem": "Usuário não encontrado."}, status=404)
    acao, valor = request.POST.get("acao", ""), request.POST.get("valor", "")
    auditoria.anotar(request, f"usuario={alvo.username} acao={acao[:12]}")
    try:
        if acao == "perfil":
            diferenca = usuarios.alterar_perfil(request.user, alvo, valor)
        elif acao == "ativo":
            diferenca = usuarios.alterar_ativo(request.user, alvo, valor == "1")
        elif acao == "contas":
            diferenca = usuarios.alterar_contas(request.user, alvo, [c for c in valor.split(",") if c])
        elif acao == "senha":
            usuarios.redefinir_senha(request.user, alvo, valor)
            diferenca = None  # a senha nunca vai para a auditoria
        elif acao == "desbloquear":
            diferenca = {"bloqueios": {"removidos": usuarios.desbloquear(alvo)}}
        else:
            return JsonResponse({"erro": "acao_invalida", "mensagem": "Ação desconhecida."}, status=400)
    except ErroConsole as e:
        return _erro(e)
    auditoria.anotar(request, f"usuario={alvo.username} acao={acao}", diferenca)
    return JsonResponse(usuarios.como_dict(get_user_model().objects.get(pk=alvo.pk)))
