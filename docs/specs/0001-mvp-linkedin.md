# 0001 — MVP de publicação de textos no LinkedIn

**Situação:** implementação validada localmente; homologação externa pendente.

## Objetivo e escopo

Permitir que owner e operator gerenciem textos e que um operator publique no perfil pessoal do LinkedIn conectado pelo owner. A interface será em português brasileiro, adaptada a dispositivos móveis; código em inglês. Stack: FastAPI, SQLAlchemy 2, Alembic, Pydantic, PostgreSQL/Neon, httpx, Jinja2, HTML/CSS e pytest. Não haverá cadastro público, agendamento ou publicação de mídia.

## Contratos e regras

- Autenticação privada com credenciais configuradas no servidor, sessões seguras e proteção CSRF. O owner conecta o LinkedIn e aprova; o operator cadastra e edita rascunhos e publica somente versões aprovadas. A edição invalida a aprovação. Ações são autorizadas no servidor.
- Rascunhos possuem identificador, texto, versão, estado, referência à versão aprovada e histórico persistente. Estados: `DRAFT`, `APPROVED`, `PUBLISHING`, `PUBLISHED`, `FAILED` e `UNKNOWN`.
- Aprovação associa uma versão imutável ao perfil autorizado fixado no servidor. A publicação utiliza essa versão e esse perfil. Uma mudança de perfil exige nova aprovação.
- A transição de `APPROVED` para `PUBLISHING` e o registro da chave de idempotência ocorrem atomicamente em transação no PostgreSQL, inclusive entre processos e instâncias. Pedidos repetidos com a mesma chave não iniciam outra chamada; chaves reutilizadas para outra operação são rejeitadas. Uma interrupção após a reserva pode deixar o resultado indeterminado e exige verificação manual, sem repetição automática.
- Sucesso confirmado gera `PUBLISHED`; erro comprovadamente anterior ao envio ou rejeição definitiva gera `FAILED`. Timeout ou qualquer resultado ambíguo após possível envio gera `UNKNOWN`, sem repetição automática. A nova tentativa exige verificação manual e decisão explícita do owner; essa decisão e seu resultado são registrados no histórico persistente.
- `GET /health` informa disponibilidade. Painel autenticado oferece rascunhos, edição, preview, aprovação, publicação e histórico. Erros de expiração exigem reconexão pelo owner.
- OAuth 2.0 Authorization Code valida `state` e solicita `openid`, `profile` e `w_member_social`. A identidade vem de `GET https://api.linkedin.com/v2/userinfo` e seu campo `sub`; a publicação usa `POST https://api.linkedin.com/v2/ugcPosts`, conforme a documentação do produto Share on LinkedIn. Tokens são criptografados antes de persistidos; a chave de criptografia fica em variável de ambiente separada do banco.
- Os tokens são utilizados somente no servidor e não são retornados por endpoint nem enviados à conversa. Ao expirar, o owner deve reconectar, salvo autorização específica do LinkedIn para renovação programática. Não se presume acesso automático do agente ao banco ou à conversa.
- O provedor simulado é o padrão, sem chamadas reais. O provedor LinkedIn é habilitado explicitamente por configuração.

## Persistência e limitações

PostgreSQL/Neon persiste rascunhos, versões aprovadas, histórico, perfil conectado, tokens criptografados e chaves de idempotência. Alembic mantém o esquema. Usar pool pequeno, conexões sob demanda e nenhuma tarefa periódica, para reduzir consumo. Render Free e Neon podem suspender serviços ou conexões; documentar inicialização e reconexão. A chave de criptografia deve permanecer estável e separada do banco: sua perda impede recuperar tokens. A aplicação não consegue acessar automaticamente esta conversa. A idempotência protege as tentativas controladas pela aplicação, mas não impede publicações externas ou garante exatamente uma publicação no LinkedIn após resultado ambíguo. Não armazenar credenciais ou dados reais no Git.

## Critérios de aceitação e testes

- Testar autenticação, papéis, CSRF, conexão e state OAuth, perfil fixado, aprovação, invalidação por edição e bloqueio de conteúdo não aprovado.
- Testar pedidos concorrentes e duplicados com PostgreSQL, inclusive entre sessões, chaves conflitantes, persistência após reinício, expiração, falhas definitivas, timeout ambíguo, bloqueio de repetição e liberação mediante verificação manual.
- Executar testes direcionados e suíte pytest completa, sem chamadas reais ao LinkedIn.
- Fornecer `.env.example`, `.gitignore`, `render.yaml` para Render Free e README em português com configuração do Developer Portal e Neon, variáveis, execução, testes, migrations, limitações e homologação no navegador. Não publicar conteúdo real, fazer push ou deploy sem autorização.

## Referências oficiais

- [Share on LinkedIn](https://learn.microsoft.com/en-us/linkedin/consumer/integrations/self-serve/share-on-linkedin)
- [Sign In with LinkedIn using OpenID Connect](https://learn.microsoft.com/en-us/linkedin/consumer/integrations/self-serve/sign-in-with-linkedin-v2)
- [OAuth Authorization Code](https://learn.microsoft.com/en-us/linkedin/shared/authentication/authorization-code-flow)
- [Programmatic refresh tokens](https://learn.microsoft.com/en-us/linkedin/shared/authentication/programmatic-refresh-tokens)

## Resultado da implementação

Implementados o painel e os controles de acesso, OAuth e provedor simulado, persistência com tokens criptografados, migrations e prevenção transacional de duplicidade. Um processo interrompido pode deixar `PUBLISHING`: o README descreve a recuperação administrativa com todas as instâncias paradas, seguida de verificação manual do owner. A suíte executou 18 testes com PostgreSQL local, incluindo concorrência; `alembic upgrade`, `check` e `downgrade` passaram. A homologação do Neon, Render, LinkedIn Developer Portal e navegador com credenciais reais permanece pendente. Nenhuma publicação real foi feita.
