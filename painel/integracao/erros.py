"""Erros da camada de integração: a mensagem pode ser exibida ao usuário."""


class ErroConsole(Exception):
    """Erro previsto. `mensagem` nunca contém credenciais nem detalhes internos."""

    def __init__(self, mensagem, codigo="erro"):
        super().__init__(mensagem)
        self.mensagem = mensagem
        self.codigo = codigo


class ResultadoDesconhecido(ErroConsole):
    """Houve timeout ou perda de contato quando a execução remota PODE ter ocorrido.
    A tarefa fica como "resultado desconhecido": reconcilie o estado antes de repetir."""

    def __init__(self, mensagem, codigo="resultado_desconhecido"):
        super().__init__(mensagem, codigo)
