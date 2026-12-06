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
            ("gerir_dns", "Pode criar, alterar, remover e restaurar registros DNS"),
            ("gerir_dhcp", "Pode alterar parâmetros e reservas DHCP e restaurar versões"),
            ("gerir_qos", "Pode aplicar, confirmar, remover e restaurar políticas de QoS"),
            ("usar_lab", "Pode solicitar e operar as próprias instâncias do laboratório virtual"),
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


class DnsVersao(models.Model):
    """Cada versão guarda TODOS os registros das zonas (cópia completa): restaurar é reaplicar uma cópia."""

    ESTADOS = (
        ("aplicando", "Aplicando"),
        ("atual", "Atual"),
        ("anterior", "Anterior"),
        ("recusada", "Recusada na validação"),
        ("revertida", "Revertida após falha"),
        ("incerta", "Resultado incerto"),
    )

    versao = models.PositiveIntegerField(unique=True)
    serial = models.PositiveBigIntegerField()  # serial SOA desta versão (sempre crescente)
    registros = models.JSONField()
    estado = models.CharField(max_length=10, choices=ESTADOS)
    origem = models.CharField(max_length=12, default="alteracao")  # original | alteracao | restauracao
    restaura_versao = models.PositiveIntegerField(null=True, blank=True)
    descricao = models.CharField(max_length=200, blank=True)  # o que mudou, em uma linha
    autor = models.CharField(max_length=150)
    perfil = models.CharField(max_length=20, blank=True)
    criada_em = models.DateTimeField(default=timezone.now)
    aplicada_em = models.DateTimeField(null=True, blank=True)
    validacao = models.CharField(max_length=255, blank=True)
    backup_id = models.CharField(max_length=40, blank=True)
    tarefa_id = models.PositiveIntegerField(null=True, blank=True)
    correlacao = models.CharField(max_length=32, blank=True)

    class Meta:
        ordering = ["-versao"]
        constraints = [
            models.UniqueConstraint(  # o banco garante uma única versão em vigor
                fields=["estado"], condition=models.Q(estado="atual"), name="dns_uma_atual"
            ),
        ]

    def __str__(self):
        return f"DNS v{self.versao} serial={self.serial} [{self.estado}]"


class DhcpVersao(models.Model):
    """Cópia completa da configuração do DHCP (sub-rede, faixa, validade, DNS e reservas) em cada versão."""

    ESTADOS = DnsVersao.ESTADOS

    versao = models.PositiveIntegerField(unique=True)
    config = models.JSONField()
    estado = models.CharField(max_length=10, choices=ESTADOS)
    origem = models.CharField(max_length=12, default="alteracao")  # original | alteracao | restauracao
    restaura_versao = models.PositiveIntegerField(null=True, blank=True)
    descricao = models.CharField(max_length=200, blank=True)
    autor = models.CharField(max_length=150)
    perfil = models.CharField(max_length=20, blank=True)
    criada_em = models.DateTimeField(default=timezone.now)
    aplicada_em = models.DateTimeField(null=True, blank=True)
    validacao = models.CharField(max_length=255, blank=True)
    backup_id = models.CharField(max_length=40, blank=True)
    tarefa_id = models.PositiveIntegerField(null=True, blank=True)
    correlacao = models.CharField(max_length=32, blank=True)

    class Meta:
        ordering = ["-versao"]
        constraints = [
            models.UniqueConstraint(fields=["estado"], condition=models.Q(estado="atual"), name="dhcp_uma_atual"),
        ]

    def __str__(self):
        return f"DHCP v{self.versao} [{self.estado}]"


class QosVersao(models.Model):
    """Política de QoS por versão. config nulo = sem política (tráfego sem classes). 'pendente' aguarda confirmação."""

    ESTADOS = DnsVersao.ESTADOS + (("pendente", "Aguardando confirmação"),)

    versao = models.PositiveIntegerField(unique=True)
    config = models.JSONField(null=True, blank=True)
    estado = models.CharField(max_length=10, choices=ESTADOS)
    origem = models.CharField(max_length=12, default="alteracao")  # original | alteracao | restauracao
    restaura_versao = models.PositiveIntegerField(null=True, blank=True)
    descricao = models.CharField(max_length=200, blank=True)
    autor = models.CharField(max_length=150)
    perfil = models.CharField(max_length=20, blank=True)
    criada_em = models.DateTimeField(default=timezone.now)
    aplicada_em = models.DateTimeField(null=True, blank=True)
    validacao = models.CharField(max_length=255, blank=True)
    backup_id = models.CharField(max_length=40, blank=True)
    tarefa_id = models.PositiveIntegerField(null=True, blank=True)
    correlacao = models.CharField(max_length=32, blank=True)

    class Meta:
        ordering = ["-versao"]
        constraints = [
            models.UniqueConstraint(fields=["estado"], condition=models.Q(estado="atual"), name="qos_uma_atual"),
            models.UniqueConstraint(fields=["estado"], condition=models.Q(estado="pendente"), name="qos_uma_pendente"),
        ]

    def __str__(self):
        return f"QoS v{self.versao} [{self.estado}]"


# --- Laboratório virtual sob demanda -----------------------------------------------------------------------
class ImagemLab(models.Model):
    """Catálogo: uma imagem-base versionada (VM desligada no VirtualBox do host). Nunca é alterada por usuários."""

    nome = models.CharField(max_length=40)  # exibido ao usuário
    versao = models.CharField(max_length=20)
    vm_base = models.CharField(max_length=60)  # nome da VM-base no VirtualBox, ex.: BASE-LINUX-v1
    checksum = models.CharField(max_length=80, blank=True)  # SHA-256 do disco-base, registrado na preparação
    sistema = models.CharField(max_length=60, blank=True)
    disco_gib = models.PositiveIntegerField(default=10)  # estimativa do disco de um clone completo
    porta_remota = models.PositiveIntegerField(default=3389)
    ativa = models.BooleanField(default=True)
    descricao = models.CharField(max_length=200, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["nome", "versao"], name="lab_imagem_unica")]
        ordering = ["nome", "-versao"]

    def __str__(self):
        return f"{self.nome} {self.versao}"


class PerfilLab(models.Model):
    """Perfil de recursos atribuídos (não confundir com o consumo medido)."""

    nome = models.CharField(max_length=30, unique=True)
    vcpus = models.PositiveSmallIntegerField()
    memoria_mib = models.PositiveIntegerField()
    ativo = models.BooleanField(default=True)
    descricao = models.CharField(max_length=200, blank=True)

    class Meta:
        ordering = ["memoria_mib"]

    def __str__(self):
        return f"{self.nome} ({self.vcpus} vCPU / {self.memoria_mib} MiB)"


class LabCapacidade(models.Model):
    """Linha única usada como trava: a admissão faz UPDATE nela antes de somar as reservas.
    Duas solicitações simultâneas passam uma de cada vez pelo banco, então não reservam a mesma capacidade."""

    id = models.PositiveSmallIntegerField(primary_key=True, default=1)
    trava = models.PositiveBigIntegerField(default=0)


class InstanciaLab(models.Model):
    ESTADOS = (
        ("solicitada", "Solicitada"), ("em_criacao", "Em criação"), ("iniciando", "Iniciando"),
        ("disponivel", "Disponível"), ("desligada", "Desligada"), ("falha", "Falha"),
        ("em_exclusao", "Em exclusão"), ("excluida", "Excluída"),
    )
    RESERVAM_CPU_MEM = ("solicitada", "em_criacao", "iniciando", "disponivel", "em_exclusao")
    OCUPAM_DISCO = ("solicitada", "em_criacao", "iniciando", "disponivel", "desligada", "falha", "em_exclusao")
    ATIVAS = ("solicitada", "em_criacao", "iniciando", "disponivel", "desligada", "falha", "em_exclusao")

    codigo = models.CharField(max_length=12, unique=True)  # identificador curto, parte do nome da VM e do hostname
    dono = models.CharField(max_length=150, db_index=True)
    imagem = models.ForeignKey(ImagemLab, on_delete=models.PROTECT)
    perfil = models.ForeignKey(PerfilLab, on_delete=models.PROTECT)
    estado = models.CharField(max_length=12, choices=ESTADOS, default="solicitada", db_index=True)
    nome_vm = models.CharField(max_length=60, unique=True)
    hostname = models.CharField(max_length=40)
    vbox_uuid = models.CharField(max_length=40, blank=True)
    mac = models.CharField(max_length=17, blank=True)
    ip = models.CharField(max_length=15, blank=True)
    operacao_id = models.CharField(max_length=64)  # idempotência do pedido de criação
    tarefa_id = models.PositiveIntegerField(null=True, blank=True)
    correlacao = models.CharField(max_length=32, blank=True)
    versao_imagem = models.CharField(max_length=20, blank=True)  # versão da base no momento da criação
    reserva_vcpus = models.PositiveSmallIntegerField(default=0)
    reserva_memoria_mib = models.PositiveIntegerField(default=0)
    reserva_disco_gib = models.PositiveIntegerField(default=0)
    detalhe = models.CharField(max_length=255, blank=True)
    limpeza_pendente = models.BooleanField(default=False)  # falhou e a VM talvez ainda exista/rode: mantém a reserva
    criada_em = models.DateTimeField(default=timezone.now)
    atualizada_em = models.DateTimeField(auto_now=True)
    pronta_em = models.DateTimeField(null=True, blank=True)
    tempo_prontidao_s = models.FloatField(null=True, blank=True)  # da solicitação à liberação do acesso

    class Meta:
        ordering = ["-id"]
        constraints = [
            models.UniqueConstraint(fields=["dono", "operacao_id"], name="lab_operacao_unica"),
        ]

    def __str__(self):
        return f"{self.nome_vm} [{self.estado}]"


class TransicaoLab(models.Model):
    """Histórico das mudanças de estado de uma instância (quem, quando, por quê)."""

    instancia = models.ForeignKey(InstanciaLab, on_delete=models.CASCADE, related_name="transicoes")
    de = models.CharField(max_length=12, blank=True)
    para = models.CharField(max_length=12)
    instante = models.DateTimeField(default=timezone.now)
    usuario = models.CharField(max_length=150, blank=True)
    tarefa_id = models.PositiveIntegerField(null=True, blank=True)
    detalhe = models.CharField(max_length=255, blank=True)

    class Meta:
        ordering = ["id"]
