# ADR-002 — DNS: BIND9 autoritativo com zonas versionadas, verificadas e reversíveis

- **Status:** aceita · **Escopo:** incremento DNS

## Contexto
Precisa-se gerir registros pelo painel, com validação, restauração e prova de efeito num cliente real, sem deixar o DNS quebrado após erro.

## Alternativas
1. **dnsmasq:** leve, porém mistura DNS/DHCP e tem menos controle por zona.
2. **Unbound:** bom resolvedor, fraco como autoritativo.
3. **BIND9 com atualização dinâmica (`nsupdate`)**: exige chaves TSIG e dificulta o versionamento por arquivo.
4. **BIND9 com zonas em arquivo geradas pelo agente** — **escolhida**.

## Decisão
O banco guarda **versões** da lista de registros (estado `aplicando → atual`, ou `recusada`/`revertida`/`incerta`). Ao alterar: valida no console
(nome, tipo, IP **dentro das redes permitidas**, CNAME sem conflito, limites) → gera a zona com **serial crescente** → o agente grava em temporário,
roda `named-checkzone`, troca atomicamente, `rndc reload` → o console **consulta o servidor** e confere que ele serve o serial novo. Se a conferência
falhar, **reverte** para a zona anterior com serial ainda maior (o serial nunca volta). Restaurar uma versão cria **uma nova versão** com o conteúdo antigo.
Recursão permitida só para a rede do laboratório (não é resolvedor aberto).

## Justificativa
Arquivo versionado é auditável e reproduzível; o serial garante propagação; a conferência pós-aplicação transforma "comando executou" em "efeito observado".

## Consequências
- (+) Erro de entrada nunca chega ao servidor; erro do servidor não deixa a zona quebrada.
- (+) Histórico completo com diferença e autor.
- (−) Alterações simultâneas são serializadas (recurso exclusivo `dns`).
- (−) Sem DNSSEC e sem transferência de zona (`allow-transfer { none; }`): fora do escopo.
