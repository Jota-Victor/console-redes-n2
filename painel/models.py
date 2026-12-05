from django.conf import settings
from django.db import models
from django.utils import timezone


class ContaAutorizada(models.Model):
    """Quais contas de e-mail de teste cada usuário pode abrir (chave de contas_email.json)."""

    usuario = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="contas_email"
    )
    conta = models.CharField(max_length=40)

    class Meta:
        unique_together = ("usuario", "conta")
        # Permissões das operações de escrita: o administrador as concede por grupo ou usuário
        permissions = [
            ("enviar_arquivo", "Pode enviar arquivos ao FTP"),
            ("enviar_email", "Pode enviar e-mail por SMTP"),
            ("alterar_hostname", "Pode alterar e restaurar o nome do servidor por SSH"),
            ("operar_servico", "Pode iniciar, parar e reiniciar serviços"),
            ("alterar_configuracao", "Pode alterar e restaurar configurações de serviços"),
        ]

    def __str__(self):
        return f"{self.usuario} → {self.conta}"


class AlteracaoHostname(models.Model):
    """Guarda o nome original do Debian para a restauração, mesmo se o console reiniciar."""

    usuario = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    original = models.CharField(max_length=63)
    alterado_para = models.CharField(max_length=63)
    criado_em = models.DateTimeField(auto_now_add=True)
    restaurado_em = models.DateTimeField(null=True, blank=True)

    def __str__(self):
        return f"{self.original} → {self.alterado_para}"


class _AuditoriaQuerySet(models.QuerySet):
    """A trilha de auditoria só aceita inclusão: nada é alterado ou apagado pelo ORM."""

    def update(self, **kwargs):
        raise PermissionError("A auditoria não pode ser alterada.")

    def delete(self):
        raise PermissionError("A auditoria não pode ser apagada.")


class EventoAuditoria(models.Model):
    """Um evento por ação iniciada por usuário. Somente anexação (ORM e gatilhos do SQLite)."""

    RESULTADOS = (("sucesso", "Sucesso"), ("falha", "Falha"), ("negado", "Negado"))

    instante = models.DateTimeField(default=timezone.now, db_index=True, editable=False)
    # Texto, e não chave estrangeira: o histórico sobrevive à remoção do usuário.
    usuario = models.CharField(max_length=150, db_index=True)
    perfil = models.CharField(max_length=20)
    recurso = models.CharField(max_length=60, db_index=True)
    acao = models.CharField(max_length=40)
    resultado = models.CharField(max_length=10, choices=RESULTADOS)
    correlacao = models.CharField(max_length=32, db_index=True)
    ip_origem = models.GenericIPAddressField(null=True, blank=True)
    detalhe = models.CharField(max_length=255, blank=True)
    diferenca = models.JSONField(null=True, blank=True)

    objects = _AuditoriaQuerySet.as_manager()

    class Meta:
        ordering = ["-instante", "-id"]
        verbose_name = "evento de auditoria"
        verbose_name_plural = "eventos de auditoria"

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise PermissionError("A auditoria não pode ser alterada.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise PermissionError("A auditoria não pode ser apagada.")

    def __str__(self):
        return f"{self.instante:%Y-%m-%d %H:%M:%S} {self.usuario} {self.recurso}/{self.acao} {self.resultado}"


class Tarefa(models.Model):
    """Operação com identificador: registrada ANTES de executar e consultável depois."""

    ESTADOS = (
        ("solicitada", "Solicitada"),
        ("em_execucao", "Em execução"),
        ("concluida", "Concluída"),
        ("falha", "Falha"),
        ("resultado_desconhecido", "Resultado desconhecido"),
    )
    ATIVOS = ("solicitada", "em_execucao")

    usuario = models.CharField(max_length=150, db_index=True)
    tipo = models.CharField(max_length=40, db_index=True)  # ex.: ftp.upload, servico.reiniciar
    recurso = models.CharField(max_length=60, db_index=True)  # o que a tarefa disputa (ex.: apache)
    descricao = models.CharField(max_length=200, blank=True)
    parametros = models.JSONField(null=True, blank=True)
    estado = models.CharField(max_length=24, choices=ESTADOS, default="solicitada", db_index=True)
    exclusivo = models.BooleanField(default=False)  # no máximo uma tarefa ativa por recurso
    chave = models.CharField(max_length=64, blank=True)  # chave de idempotência (anti-repetição)
    correlacao = models.CharField(max_length=32, blank=True, db_index=True)
    progresso = models.PositiveSmallIntegerField(null=True, blank=True)
    detalhe = models.CharField(max_length=255, blank=True)
    resultado = models.JSONField(null=True, blank=True)
    solicitada_em = models.DateTimeField(default=timezone.now, db_index=True)
    iniciada_em = models.DateTimeField(null=True, blank=True)
    concluida_em = models.DateTimeField(null=True, blank=True)
    duracao_ms = models.PositiveIntegerField(null=True, blank=True)

    class Meta:
        ordering = ["-id"]
        constraints = [
            # O próprio banco impede duas tarefas exclusivas ativas no mesmo recurso.
            models.UniqueConstraint(
                fields=["recurso"],
                condition=models.Q(exclusivo=True, estado__in=["solicitada", "em_execucao"]),
                name="tarefa_uma_ativa_por_recurso",
            ),
            models.UniqueConstraint(
                fields=["usuario", "chave"],
                condition=~models.Q(chave=""),
                name="tarefa_chave_unica_por_usuario",
            ),
        ]

    def __str__(self):
        return f"#{self.pk} {self.tipo} {self.recurso} [{self.estado}]"


class ConfiguracaoVersao(models.Model):
    """Histórico de versões de cada configuração. Uma recusada não substitui a versão válida (atual)."""

    ESTADOS = (
        ("aplicando", "Aplicando"),
        ("atual", "Atual"),
        ("anterior", "Anterior"),
        ("recusada", "Recusada na validação"),
        ("revertida", "Revertida após falha"),
        ("incerta", "Resultado incerto"),
    )

    parametro = models.CharField(max_length=60, db_index=True)  # ex.: ssh.MaxAuthTries
    servico = models.CharField(max_length=30)
    versao = models.PositiveIntegerField()
    valor = models.CharField(max_length=40)
    estado = models.CharField(max_length=10, choices=ESTADOS)
    origem = models.CharField(max_length=12, default="alteracao")  # original | alteracao | restauracao
    restaura_versao = models.PositiveIntegerField(null=True, blank=True)
    autor = models.CharField(max_length=150)
    perfil = models.CharField(max_length=20, blank=True)
    criada_em = models.DateTimeField(default=timezone.now)
    aplicada_em = models.DateTimeField(null=True, blank=True)
    validacao = models.CharField(max_length=255, blank=True)
    backup_id = models.CharField(max_length=40, blank=True)  # cópia do arquivo anterior, guardada pelo agente
    tarefa_id = models.PositiveIntegerField(null=True, blank=True)
    correlacao = models.CharField(max_length=32, blank=True)

    class Meta:
        ordering = ["-versao"]
        constraints = [
            models.UniqueConstraint(fields=["parametro", "versao"], name="configuracao_versao_unica"),
            models.UniqueConstraint(  # o banco garante uma única versão válida em vigor por parâmetro
                fields=["parametro"], condition=models.Q(estado="atual"), name="configuracao_uma_atual"
            ),
        ]

    def __str__(self):
        return f"{self.parametro} v{self.versao}={self.valor} [{self.estado}]"


class TentativaLogin(models.Model):
    """Contador de falhas de login por (usuário, origem) e por origem; guarda o bloqueio temporário."""

    chave = models.CharField(max_length=200, unique=True)  # "u:<usuario>|<ip>" ou "ip:<ip>"
    falhas = models.PositiveIntegerField(default=0)
    primeira_em = models.DateTimeField(default=timezone.now)
    bloqueado_ate = models.DateTimeField(null=True, blank=True)

    def __str__(self):
        return f"{self.chave}: {self.falhas}"
