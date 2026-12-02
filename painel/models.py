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
