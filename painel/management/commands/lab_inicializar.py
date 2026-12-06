from django.core.management.base import BaseCommand, CommandError

from painel import lab_gestao
from painel.integracao import labagente
from painel.integracao.erros import ErroConsole


class Command(BaseCommand):
    help = ("Cria o catálogo do laboratório (imagem BASE-LINUX-v1 e dois perfis). Com --checksum registra o SHA-256 da base; "
            "com --calcular-checksum pede ao agente do host que o calcule (lê o disco inteiro: demora).")

    def add_arguments(self, parser):
        parser.add_argument("--checksum", default="")
        parser.add_argument("--calcular-checksum", action="store_true")
        parser.add_argument("--vm-base", default=None)

    def handle(self, *args, checksum="", calcular_checksum=False, vm_base=None, **opcoes):
        try:
            if calcular_checksum:
                base = vm_base or lab_gestao._cfg()["catalogo_semente"]["imagem"]["vm_base"]
                self.stdout.write(f"Calculando o SHA-256 do disco de {base} (pode demorar)…")
                checksum = labagente.checksum_base(base)["sha256"]
            imagem = lab_gestao.inicializar_catalogo(checksum, vm_base)
        except ErroConsole as e:
            raise CommandError(f"[{e.codigo}] {e.mensagem}") from e
        self.stdout.write(f"Catálogo pronto: {imagem} · base {imagem.vm_base} · SHA-256 {imagem.checksum or 'não registrado'}")
        for p in lab_gestao.catalogo()["perfis"]:
            self.stdout.write(f"  perfil {p['nome']}: {p['vcpus']} vCPU / {p['memoria_mib']} MiB")
