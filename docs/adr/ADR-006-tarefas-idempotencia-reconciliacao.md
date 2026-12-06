# ADR-006 — Tarefas persistentes, idempotência e reconciliação de "resultado desconhecido"

- **Status:** aceita · **Escopo:** todas as operações que mudam estado

## Contexto
Operações remotas podem demorar (clonar um disco leva minutos), o usuário pode clicar duas vezes, o console pode reiniciar no meio e uma chamada pode
**estourar o tempo depois de já ter feito efeito**. O enunciado exige distinguir *falha confirmada* de *execução sem confirmação*.

## Alternativas
1. **Síncrono na requisição:** estoura o tempo do navegador e perde estado no reinício.
2. **Celery/Redis:** robusto, porém acrescenta serviços para uma única VM de laboratório.
3. **Tarefas no banco + executores registrados + trava por recurso** — **escolhida**.

## Decisão
- Tabela `Tarefa` com estados *solicitada, em execução, concluída, falha, resultado desconhecido*; **chave de idempotência** única; **recurso exclusivo** imposto por
  restrição parcial do banco (no máximo uma tarefa ativa por recurso).
- Cada tipo de tarefa registra um **executor** e um **reconciliador**; timeout numa ação mutante levanta `ResultadoDesconhecido`, e o reconciliador **consulta o estado real**
  (`buscar` por `operacao_id`, `showvminfo`, versão do DNS no servidor, política do `tc`) antes de concluir, limpar ou repetir.
- Na partida, `reconciliar_na_partida()` trata tarefas que ficaram ativas.
- Parâmetros de tarefa são **rasos** e sanitizados; estruturas aninhadas são reconstruídas no executor a partir do banco.

## Justificativa
Mantém o estado verdadeiro mesmo sob falha parcial, sem componente externo, e torna a recuperação uma operação do painel ("Reconciliar"), não manual.

## Consequências
- (+) Sem VM duplicada, sem recurso órfão, auditoria preservada.
- (−) Execução no próprio processo do console (threads): limite de concorrência baixo — aceitável no laboratório; em produção, usar fila externa.
