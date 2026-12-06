"""WSGI do Console N2. O coletor de métricas inicia junto com o servidor web."""

import os

from django.core.wsgi import get_wsgi_application

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "console.settings")
application = get_wsgi_application()

from painel.integracao import metricas  # noqa: E402  (precisa do Django já configurado)

metricas.iniciar_coletor()

from painel import tarefas  # noqa: E402

try:
    tarefas.reconciliar_na_partida()  # tarefas ativas de uma execução anterior viram "resultado desconhecido"
except Exception:  # tabela ainda não migrada, por exemplo: o console sobe mesmo assim
    import logging

    logging.getLogger("painel.tarefas").exception("reconciliação na partida falhou")

try:
    from painel import lab_gestao

    lab_gestao.reconciliar_orfas()  # instâncias 'solicitadas' cuja tarefa se perdeu no reinício viram 'falha' (nada foi criado)
except Exception:
    import logging

    logging.getLogger("painel.tarefas").exception("reconciliação do laboratório na partida falhou")
