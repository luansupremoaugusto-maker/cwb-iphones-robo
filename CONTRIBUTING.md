# Correções do Robô Loja

Abra o PR assim que houver uma versão revisável para o Codex revisar em paralelo com o CI. Acompanhe a revisão automática do repositório ou solicite uma com `@codex review` quando ela ainda não tiver sido iniciada.

Antes do merge, confira o commit revisado e leia as discussões no diff. Pelo CLI, use `gh pr view --json headRefOid,reviews` e consulte `pullRequest.reviewThreads` pela API GraphQL. Aguarde uma revisão em andamento. Registre qualquer exceção autorizada quando a revisão estiver indisponível ou houver urgência.

Reproduza os apontamentos contra o código atual. Corrija os problemas confirmados no mesmo PR e repita os testes afetados. Após subir as correções, solicite `@codex review` se a revisão ainda apontar para o commit anterior. Confira novamente os comentários e checks antes de integrar. Registre a evidência quando um apontamento já estiver corrigido ou não se aplicar.

Após o merge, confira novamente as discussões. Valide comentários tardios na `main` e abra um PR complementar para as correções que persistirem. Acompanhe o workflow **Deploy VPS**, confirme que o SHA ativo inclui a mudança e verifique `/ready` e `/health`. Consulte [Implantação na VPS](docs/deploy.md).
