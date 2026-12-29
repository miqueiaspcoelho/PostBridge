# 0002 — Registro de aprovação externa pelo operador

**Situação:** implementada; validação com provedor simulado concluída.

## Contexto e objetivo

Permitir que o operador registre uma aprovação explícita recebida externamente, inclusive via ChatGPT, sem exigir acesso do owner ao painel para cada publicação. O sistema não verifica a aprovação externa nem acessa a conversa.

## Escopo e requisitos

- Adicionar `OPERATOR_CAN_APPROVE`, desabilitada por padrão; somente `true`, sem distinção de maiúsculas e minúsculas, habilita o recurso.
- Quando habilitada, apresentar ao operador um formulário de registro com declaração explícita de que recebeu a aprovação externa e de que ela não é verificada pela API. Exigir essa confirmação no servidor.
- Enviar a versão exibida na prévia e, sob o bloqueio transacional do rascunho, rejeitar a solicitação se a versão atual for diferente. Aprovar somente rascunhos em `DRAFT` com perfil conectado, vinculando texto, versão e perfil atuais.
- Registrar no histórico que o operador registrou uma autorização externa não verificada pela API, incluindo a versão. Preservar a aprovação direta pelo owner e distingui-la do registro externo.
- Preservar autenticação, CSRF, OAuth exclusivo do owner, invalidação da aprovação por edição, vínculo ao perfil, idempotência, concorrência e demais controles de publicação e resolução.
- Atualizar README e `.env.example` com configuração, procedimento e limitação de confiança. Não integrar com ChatGPT nem armazenar credenciais ou conversas.

## Critérios de aceitação e testes

- Com a configuração ausente ou desabilitada, ocultar o formulário e negar a solicitação do operador; a aprovação do owner continua disponível.
- Com a configuração habilitada, exigir confirmação explícita e versão válida, rejeitar versões desatualizadas, estado inadequado e ausência de perfil; persistir aprovação e histórico identificável.
- Verificar CSRF e papéis, OAuth exclusivo do owner, invalidação por edição, bloqueio após mudança de perfil, proteção contra duplicidade e publicação apenas do texto aprovado.
- Executar testes direcionados e suíte de regressão aplicável exclusivamente com provedor simulado e dados de teste; executar testes PostgreSQL quando houver banco de teste disponível. Não realizar publicação real.

## Decisões técnicas

Reutilizar o mecanismo existente de aprovação, bloqueio transacional e histórico persistente, sem alterar o esquema caso os campos atuais sejam suficientes. A versão enviada pelo formulário protege contra aprovação de uma prévia desatualizada; a confiança na declaração externa permanece responsabilidade do operador.

## Resultado da implementação

Implementados configuração, confirmação do operador, verificação transacional da versão e registro explícito no histórico, com documentação atualizada. A suíte com provedor simulado passou; o teste de concorrência PostgreSQL é ignorado quando não há banco de teste configurado. Nenhuma publicação real foi realizada.
