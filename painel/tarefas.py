"""Tarefas persistentes: solicitada → em execução → concluída | falha | resultado desconhecido.

Regras (fluxo de uma alteração do enunciado):
- a tarefa é gravada ANTES de executar e tem identificador;
- uma chave de idempotência impede repetição acidental da mesma solicitação;
- recursos exclusivos não aceitam duas tarefas ativas ao mesmo tempo (garantido pelo banco);
- limites: tarefas simultâneas no servidor e tarefas ativas por usuário;
- em timeout ou reinício durante a execução o resultado é "desconhecido", nunca "sucesso".
"""

import logging
import threading
from datetime import timedelta

from django.conf import settings
from django.db import IntegrityError, connections, transaction
from django.utils import timezone

from .auditoria import limpar_texto, sanitizar
from .integracao.erros import ErroConsole, ResultadoDesconhecido
from .middleware import correlacao_atual
from .models import Tarefa

log = logging.getLogger("painel.tarefas")
EXECUTORES = {}  # tipo -> função(tarefa) -> dict | None; registrada por cada módulo de serviço
FINAIS = ("concluida", "falha", "resultado_desconhecido")
TRANSICOES = {
    "solicitada": {"em_execucao", "falha"},
    "em_execucao": {"concluida", "falha", "resultado_desconhecido"},
    "resultado_desconhecido": {"concluida", "falha"},  # somente após reconciliar o estado real
    "concluida": set(),
    "falha": set(),
}
_vagas = None
_trava_vagas = threading.Lock()


class TransicaoInvalida(Exception):
    pass


def _semaforo():
    global _vagas
    with _trava_vagas:
        if _vagas is None:
            _vagas = threading.BoundedSemaphore(max(1, settings.TAREFAS_MAX_SIMULTANEAS))
        return _vagas


def como_dict(t):
    def epoca(d):
        return d.timestamp() if d else None

    return {
        "id": t.id,
        "usuario": t.usuario,
        "tipo": t.tipo,
        "recurso": t.recurso,
        "descricao": t.descricao,
        "estado": t.estado,
        "detalhe": t.detalhe,
        "progresso": t.progresso,
        "resultado": t.resultado,
        "correlacao": t.correlacao,
        "solicitada_em": t.solicitada_em.isoformat(),
        "iniciada_em": t.iniciada_em.isoformat() if t.iniciada_em else None,
        "concluida_em": t.concluida_em.isoformat() if t.concluida_em else None,
        "duracao_ms": t.duracao_ms,
        "inicio": epoca(t.iniciada_em or t.solicitada_em),  # usado pela interface
        "fim": epoca(t.concluida_em),
    }


def _mudar(t, novo, detalhe=None, resultado=None):
    if novo not in TRANSICOES[t.estado]:
        raise TransicaoInvalida(f"{t.estado} → {novo}")
    agora = timezone.now()
    campos = ["estado"]
    t.estado = novo
    if novo == "em_execucao":
        t.iniciada_em = agora
        campos.append("iniciada_em")
    if novo in FINAIS:
        t.concluida_em = agora
        t.duracao_ms = int((agora - (t.iniciada_em or t.solicitada_em)).total_seconds() * 1000)
        campos += ["concluida_em", "duracao_ms"]
        if novo == "concluida" and t.progresso is not None:
            t.progresso = 100
            campos.append("progresso")
    if detalhe is not None:
        t.detalhe = limpar_texto(detalhe)
        campos.append("detalhe")
    if resultado is not None:
        t.resultado = sanitizar(resultado)
        campos.append("resultado")
    t.save(update_fields=campos)


def iniciar(t):
    _mudar(t, "em_execucao")


def encerrar(t, estado, detalhe=""):
    _mudar(t, estado, detalhe)


def atualizar(t, progresso=None, detalhe=None):
    campos = []
    if progresso is not None:
        t.progresso, campos = round(progresso), campos + ["progresso"]
    if detalhe is not None:
        t.detalhe, campos = limpar_texto(detalhe), campos + ["detalhe"]
    if campos:
        t.save(update_fields=campos)


def _encerrar_orfa(t, motivo):
    """Tarefa ativa que perdeu o executor: só 'solicitada' prova que nada rodou."""
    if t.estado == "solicitada":
        _mudar(t, "falha", f"{motivo} antes de iniciar: nada foi executado; pode repetir.")
    else:
        _mudar(t, "resultado_desconhecido",
               f"{motivo} durante a execução: verifique o estado real do servidor antes de repetir.")


def _liberar_vencidas(recurso):
    limite = timezone.now() - timedelta(seconds=settings.TAREFAS_VALIDADE_S)
    vencidas = Tarefa.objects.filter(
        recurso=recurso, exclusivo=True, estado__in=Tarefa.ATIVOS, solicitada_em__lt=limite
    )
    for t in vencidas:
        _encerrar_orfa(t, "Tempo máximo excedido")


def criar(usuario, tipo, recurso, descricao="", parametros=None, exclusivo=False, chave="", correlacao=None):
    """Grava a solicitação. Retorna (tarefa, criada); criada=False se a chave já existia."""
    if exclusivo:
        _liberar_vencidas(recurso)
    if Tarefa.objects.filter(usuario=usuario, estado__in=Tarefa.ATIVOS).count() >= settings.TAREFAS_MAX_ATIVAS_USUARIO:
        raise ErroConsole("Há tarefas demais em andamento para o seu usuário. Aguarde alguma concluir.", "limite")
    try:
        with transaction.atomic():
            t = Tarefa.objects.create(
                usuario=limpar_texto(usuario, 150), tipo=tipo, recurso=recurso,
                descricao=limpar_texto(descricao, 200), parametros=sanitizar(parametros) if parametros else None,
                exclusivo=exclusivo, chave=chave or "",
                correlacao=correlacao if correlacao is not None else correlacao_atual.get(),
            )
        return t, True
    except IntegrityError:
        if chave:
            existente = Tarefa.objects.filter(usuario=usuario, chave=chave).first()
            if existente:
                return existente, False
        raise ErroConsole(
            "Já existe uma operação em andamento neste recurso. Aguarde a conclusão.", "ocupado"
        ) from None


def _executar(tarefa_id, funcao):
    with _semaforo():  # enquanto espera a vaga, a tarefa continua "solicitada" (fila)
        t = Tarefa.objects.get(pk=tarefa_id)
        if t.estado != "solicitada":
            return  # foi encerrada por reconciliação enquanto esperava
        _mudar(t, "em_execucao")
        try:
            resultado = funcao(t)
        except ResultadoDesconhecido as e:
            _mudar(t, "resultado_desconhecido", e.mensagem)
        except ErroConsole as e:
            _mudar(t, "falha", e.mensagem)
        except Exception:
            log.exception("erro inesperado na tarefa %s (%s)", t.id, t.tipo)
            _mudar(t, "falha", "erro interno (consulte o log do serviço)")
        else:
            detalhe = resultado.get("detalhe", "") if isinstance(resultado, dict) else ""
            _mudar(t, "concluida", detalhe, resultado if isinstance(resultado, dict) else None)


def _corpo_da_thread(tarefa_id, funcao):
    try:
        _executar(tarefa_id, funcao)
    except Exception:
        log.exception("falha no executor da tarefa %s", tarefa_id)
    finally:
        connections.close_all()  # cada thread tem a sua conexão com o banco


def solicitar(usuario, tipo, recurso, descricao="", parametros=None, exclusivo=True, chave="", executor=None):
    """Registra a tarefa e a executa em segundo plano. Retorna (tarefa, criada)."""
    funcao = executor or EXECUTORES.get(tipo)
    if funcao is None:
        raise ErroConsole("Tipo de tarefa desconhecido.", "tarefa_tipo")
    t, criada = criar(usuario, tipo, recurso, descricao, parametros, exclusivo, chave)
    if criada:
        if settings.TAREFAS_EM_SEGUNDO_PLANO:
            threading.Thread(target=_corpo_da_thread, args=(t.id, funcao), name=f"tarefa-{t.id}", daemon=True).start()
        else:
            _executar(t.id, funcao)  # modo síncrono (testes)
            t.refresh_from_db()
    return t, criada


def reconciliar_na_partida():
    """Chamada ao subir o console: tarefas ativas perderam o executor (reinício ou queda).
    Roda em um único worker; com vários workers esta rotina precisaria de outra estratégia."""
    n = 0
    for t in Tarefa.objects.filter(estado__in=Tarefa.ATIVOS):
        _encerrar_orfa(t, "Console reiniciado")
        n += 1
    if n:
        log.warning("%s tarefa(s) ativa(s) reconciliada(s) na partida", n)
    return n
