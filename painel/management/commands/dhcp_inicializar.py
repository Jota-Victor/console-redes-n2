from django.core.management.base import BaseCommand, CommandError

from painel import dhcp_gestao
from painel.integracao.erros import ErroConsole


class Command(BaseCommand):
    help = ("Aplica a configuração inicial do Kea (versão 1 do DHCP). Informe --ubuntu-mac para já reservar o endereço do "
            "cliente Ubuntu (192.168.100.20): a migração para DHCP não muda o IP dele.")

    def add_arguments(self, parser):
        parser.add_argument("--ubuntu-mac", default="", help="MAC do Ubuntu-Cliente (ex.: 08:00:27:aa:bb:cc)")
        parser.add_argument("--ubuntu-ip", default="192.168.100.20")
        parser.add_argument("--ubuntu-nome", default="cliente")

    def handle(self, *args, ubuntu_mac="", ubuntu_ip="192.168.100.20", ubuntu_nome="cliente", **opcoes):
        try:
            v = dhcp_gestao.inicializar("sistema", ubuntu_mac, ubuntu_ip, ubuntu_nome)
        except ErroConsole as e:
            raise CommandError(f"[{e.codigo}] {e.mensagem}") from e
        if v is None:
            self.stdout.write("DHCP já inicializado: nada a fazer.")
        else:
            self.stdout.write(f"DHCP inicializado: versão {v.versao}, {len(v.config['reservas'])} reserva(s), faixa {' – '.join(v.config['pool'])}.")
