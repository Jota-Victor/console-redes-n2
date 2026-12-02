from django.contrib import admin

from .models import AlteracaoHostname, ContaAutorizada, EventoAuditoria, Tarefa


@admin.register(ContaAutorizada)
class ContaAutorizadaAdmin(admin.ModelAdmin):
    list_display = ("usuario", "conta")


@admin.register(AlteracaoHostname)
class AlteracaoHostnameAdmin(admin.ModelAdmin):
    list_display = ("original", "alterado_para", "usuario", "criado_em", "restaurado_em")
    readonly_fields = ("usuario", "original", "alterado_para", "criado_em", "restaurado_em")


@admin.register(EventoAuditoria)
class EventoAuditoriaAdmin(admin.ModelAdmin):
    """Somente leitura: a trilha não se edita nem se apaga pelo painel."""

    list_display = ("instante", "usuario", "perfil", "recurso", "acao", "resultado", "correlacao")
    list_filter = ("resultado", "recurso", "perfil")
    search_fields = ("usuario", "correlacao", "detalhe")

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(Tarefa)
class TarefaAdmin(admin.ModelAdmin):
    """Somente leitura: o estado das tarefas é decidido pelo executor, não por edição manual."""

    list_display = ("id", "usuario", "tipo", "recurso", "estado", "solicitada_em", "duracao_ms")
    list_filter = ("estado", "tipo")
    search_fields = ("usuario", "correlacao", "detalhe")

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
