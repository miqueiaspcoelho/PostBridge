# PostBridge

Aplicação privada para criar, aprovar e publicar textos no perfil pessoal conectado do LinkedIn. A interface é em português e funciona em telas pequenas. Somente o owner conecta o LinkedIn; operators cadastram e publicam versões aprovadas.

## Requisitos

- Python 3.10 ou superior.
- PostgreSQL. Para uso hospedado, configure um banco Neon e use a URL de conexão PostgreSQL fornecida pelo projeto.
- Credenciais de uma aplicação LinkedIn Developer apenas para habilitar o provedor real. O provedor simulado é o padrão e não envia chamadas ao LinkedIn.

## Configuração local

Crie e ative um ambiente virtual, instale as dependências do projeto e copie `.env.example` para `.env`. Preencha os valores locais sem compartilhar o arquivo. Os nomes e comandos abaixo devem acompanhar `.env.example` e o ponto de entrada fornecidos pelo projeto.

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env
```

Configure uma URL PostgreSQL local ou Neon, credenciais privadas do owner e operator, segredo de sessão e chave de criptografia dos tokens. Mantenha a chave de criptografia estável e separada da URL do banco. Se ela for perdida, tokens já salvos não poderão ser descriptografados.

Variáveis: `DATABASE_URL` é a conexão PostgreSQL; `SESSION_SECRET` assina sessões; `TOKEN_ENCRYPTION_KEY` criptografa tokens; `OWNER_USERNAME` e `OWNER_PASSWORD` identificam o owner; `OPERATOR_USERNAME` e `OPERATOR_PASSWORD` identificam o operator; `COOKIE_SECURE` exige HTTPS; `LINKEDIN_PROVIDER` escolhe `mock` ou `linkedin`; `LINKEDIN_CLIENT_ID`, `LINKEDIN_CLIENT_SECRET` e `LINKEDIN_REDIRECT_URI` configuram OAuth real. Nunca compartilhe valores reais ou inclua-os em logs.

`OPERATOR_CAN_APPROVE=false` é o padrão. Com `OPERATOR_CAN_APPROVE=true`, o operador pode confirmar que recebeu aprovação externa, inclusive via ChatGPT, e registrá-la para a versão exibida. A aplicação não acessa a conversa nem verifica essa autorização pela API: confia na declaração do operador e identifica sua origem no histórico. Uma edição invalida a aprovação; uma mudança de perfil conectado impede a publicação até nova aprovação. O owner continua responsável pela conexão OAuth.

Gere os segredos com `python -c "import secrets; print(secrets.token_urlsafe(48))"` e `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`. Em desenvolvimento local sem HTTPS, ajuste `COOKIE_SECURE=false`; em produção, mantenha `true` e use HTTPS. `LINKEDIN_PROVIDER=mock` é o padrão; use `linkedin` somente após configurar a aplicação LinkedIn e suas credenciais. `LINKEDIN_REDIRECT_URI` deve corresponder exatamente à URL registrada no portal.

Execute as migrations antes de iniciar a aplicação:

```powershell
alembic upgrade head
uvicorn app.main:app --reload --no-access-log
```

Acesse `http://127.0.0.1:8000` no navegador e confira `GET /health`. Desative logs de acesso também em proxies, pois o callback OAuth contém um código temporário na URL.

## LinkedIn Developer Portal

1. Crie uma aplicação no [LinkedIn Developer Portal](https://www.linkedin.com/developers/).
2. Habilite **Sign In with LinkedIn using OpenID Connect** e **Share on LinkedIn**. Confirme que a aplicação recebeu os escopos `openid`, `profile` e `w_member_social`; a disponibilidade pode depender da aprovação e dos produtos liberados para a aplicação.
3. Cadastre no OAuth 2.0 a URL de callback exata usada pela aplicação (local e hospedada, conforme necessário).
4. Configure client ID e client secret apenas no ambiente do servidor. Não os coloque no HTML, JavaScript, repositório ou logs.
5. No painel, o owner inicia a conexão. A aplicação verifica `state`, identifica o membro pelo endpoint OpenID Connect e fixa esse perfil como destino autorizado.

O token de acesso do LinkedIn normalmente expira em 60 dias. Renovação programática só está disponível para aplicações habilitadas pelo LinkedIn; caso contrário, o owner precisa reconectar. O token fica criptografado no banco e é usado apenas no servidor.

## Persistência, publicação e limites

O PostgreSQL guarda rascunhos, versões aprovadas, histórico, perfil conectado, token criptografado e chaves de idempotência. SQLAlchemy acessa o banco e Alembic aplica migrations. A publicação usa uma transição atômica para impedir tentativas concorrentes iniciadas pela aplicação.

Timeout ou resposta ambígua após envio ao LinkedIn move o texto para `UNKNOWN`. A aplicação não repete automaticamente: o owner deve verificar manualmente o LinkedIn antes de decidir sobre uma nova tentativa. Idempotência não consegue garantir exatamente uma publicação quando o LinkedIn pode ter recebido a solicitação, mas a resposta se perdeu; também não cobre publicações feitas fora do PostBridge.

Se o processo cair durante o envio, o estado pode permanecer `PUBLISHING`. Para recuperá-lo, o administrador deve primeiro parar **todas** as instâncias da aplicação e confirmar que nenhuma requisição anterior permanece em execução. Depois, em uma sessão `psql` autenticada no banco correto, execute o bloco abaixo, substituindo `123` pelo ID do rascunho. O procedimento registra a recuperação no histórico; não reenvia a publicação. Somente então reinicie a aplicação e peça ao owner que verifique o LinkedIn e decida o resultado na tela `UNKNOWN`. Nunca execute a recuperação com uma instância ainda ativa.

```sql
BEGIN;
WITH recovered AS (
  UPDATE drafts SET status = 'UNKNOWN'
  WHERE id = 123 AND status = 'PUBLISHING'
  RETURNING id
), recorded AS (
  INSERT INTO events (draft_id, action, created_at)
  SELECT id, 'Interrupção recuperada; verificação manual necessária', CURRENT_TIMESTAMP FROM recovered
)
UPDATE attempts SET status = 'UNKNOWN'
WHERE draft_id IN (SELECT id FROM recovered) AND status = 'PUBLISHING';
COMMIT;
```

Use um pool pequeno e sem tarefas periódicas para reduzir conexões e consumo. Serviços gratuitos podem suspender ou reiniciar; a primeira requisição pode demorar e conexões podem precisar ser restabelecidas. O banco persiste os dados entre reinícios, mas a disponibilidade e os limites dependem dos planos do Neon e do Render.

## Testes

Execute a suíte com o provedor simulado, sem credenciais ou chamadas reais:

```powershell
pytest
```

Os testes de integração que verificam concorrência e transações precisam de um PostgreSQL de teste separado. Nunca aponte a suíte para o banco com dados reais.

Defina `TEST_DATABASE_URL` com a URL de um banco PostgreSQL exclusivo de teste com permissão para criar e remover schemas; sem ela, o teste de concorrência PostgreSQL será ignorado.

## Homologação pelo navegador

1. Configure ambiente de teste com provedor simulado e dados não sensíveis.
2. Entre como operator, crie e edite um rascunho e confira o preview; confirme que editar remove a aprovação anterior.
3. Entre como owner, aprove uma versão e confira que ela não pode ser alterada sem voltar a `DRAFT`.
4. Entre como operator, publique a versão aprovada no provedor simulado e confira o histórico. Repita a solicitação com a mesma chave para confirmar que não surge uma segunda publicação.
5. Simule expiração, rejeição e timeout. Confirme a reconexão do owner e que um caso `UNKNOWN` exige verificação manual.
6. Só habilite o provedor real em homologação controlada, confira o perfil fixado e publique apenas conteúdo de teste autorizado pelo owner.

## Render e variáveis

`render.yaml` descreve um serviço web no plano Free e solicita os segredos e a URL PostgreSQL como valores configurados no painel do Render. Revise os nomes de variáveis do manifesto junto de `.env.example` antes de criar o serviço. Não inclua tokens, senhas, URLs com credenciais ou chaves de criptografia no manifesto.

Não há cadastro público, publicação agendada, suporte a mídia ou recuperação automática de dados a partir da conversa com o agente. O agente não acessa o banco: a aplicação consulta seus próprios registros.
