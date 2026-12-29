# Prompt de handoff: integração Polar, Better Auth e Asaas

Use o texto abaixo no projeto que integrará os pagamentos:

---

Integre este projeto ao fork [wura-io/polar](https://github.com/wura-io/polar),
usando o plugin Polar do Better Auth. Antes de alterar código, examine a
autenticação, o modelo de usuários, os planos e os fluxos de pagamento já
existentes. Preserve as convenções do projeto e não migre usuários nem crie
cobranças sem autorização.

## Estado verificado em 29/12/2026

- Dashboard: `https://polar-web-production-682495d6.up.railway.app`.
- API: `https://polar-web-production-682495d6.up.railway.app/api`. O prefixo
  `/api` faz parte da base; não acrescente `/v1` nela.
- O dashboard `/auth` respondeu HTTP 200, o OpenAPI respondeu HTTP 200 e
  `/api/v1/organizations/` respondeu HTTP 401 sem autenticação. Isso não
  comprova login, checkout ou processamento de pagamentos.
- API e worker declaram `POLAR_EMAIL_SENDER=resend`, mas a configuração
  consultada no Railway não contém `POLAR_RESEND_API_KEY`. Verifique a origem
  efetiva da chave e a entrega de OTP antes de depender do login por email.
- O Railway usa o projeto **Kitchen Sink**, ambiente `production`, com
  `polar-web`, `polar-api`, `polar-worker`, PostgreSQL e Redis. A API é privada
  no Railway e publicada por proxy no domínio web.
- API e worker estão com `POLAR_ENV=production`. O código só permite conectar
  Asaas para cartões em sandbox. Não altere o ambiente existente para sandbox
  sem planejar isolamento de banco, fila, credenciais e impacto operacional.
- O SDK TypeScript `@wura-io/polar-sdk@1.0.0` e o plugin
  `@wura-io/polar-better-auth@1.0.0` estão publicados como pacotes privados
  no GitHub Packages e foram instalados e testados juntos. O plugin usa o SDK
  do fork como peer dependency e não é intercambiável com `@polar-sh/better-auth`.
- O SDK Python `wura-polar-sdk@1.0.0` também foi compilado. GitHub Packages
  não oferece registro PyPI; o wheel e o sdist estão disponíveis na
  [release sdk/1.0.0](https://github.com/wura-io/polar/releases/tag/sdk%2F1.0.0).
  O módulo Python continua se chamando `polar` e conflita com o SDK upstream se
  ambos forem instalados no mesmo ambiente.
- A versão 1.0.0 identifica o fork; não significa que pagamentos Asaas em
  produção estejam habilitados ou homologados.

## Objetivo

1. Configure o cliente Polar **no servidor**, com token de organização do fork
   e a base pública que inclui `/api`. Nunca use chave Asaas no cliente Polar.
   A API documentada pelo plugin é `createPolarCore` de
   `@wura-io/polar-sdk/2026-10`, com `baseUrl` e `accessToken`.
2. Integre `@wura-io/polar-better-auth` ao Better Auth existente. Avalie
   `createCustomerOnSignUp`, `checkout`, `portal` e `webhooks` conforme os
   fluxos reais. Não habilite sincronização experimental de organizações sem
   necessidade. Em criação automática, o ID externo do cliente é o ID do
   usuário Better Auth; considere usuários já existentes e falhas de criação.
3. Mantenha token Polar e segredo dos webhooks apenas no servidor. No Polar,
   configure os eventos necessários para o endpoint da aplicação:
   `/api/auth/polar/webhooks`, se o Better Auth usar a base padrão. Valide a
   assinatura e processe eventos de forma idempotente. Este webhook de saída
   do Polar é diferente do webhook de entrada do Asaas.
4. Use produtos do próprio ambiente, preços fixos em BRL e checkout hospedado
   no Polar. O plugin local de checkout não expõe um parâmetro `currency`;
   verifique a seleção de BRL com o produto e o SDK efetivamente instalados.
   Não presuma que o plugin força BRL nem redirecione para o checkout Asaas.
5. Teste primeiro em instalação Polar isolada e configurada para sandbox, com
   conta Asaas sandbox vinculada à organização. No fork, Pix e boleto não estão
   implementados; cartões sandbox e assinaturas mensais/anuais têm restrições.
   Renovação automática exige configuração e consentimento explícito.
6. Verifique instalação e resolução real dos pacotes, tipagem, login, criação
   de cliente, checkout BRL, aprovação e recusa com cartão de teste, portal e
   entrega de webhook. Confirme pedido pago e concessão de acesso após o
   processamento assíncrono. Não interprete resposta inicial ou HTTP 200 do
   webhook como confirmação de pagamento.

## Variáveis a obter com o responsável

- `POLAR_API_URL`: URL base pública do fork, incluindo `/api`.
- `POLAR_ACCESS_TOKEN`: token de organização do próprio ambiente, com os
  escopos mínimos necessários.
- `POLAR_WEBHOOK_SECRET`: segredo do webhook **de saída do Polar para este
  projeto**, diferente do token Asaas.
- IDs de produtos e URL pública deste projeto para os webhooks.

Não solicite nem registre os valores de segredos no chat. Informe bloqueios,
versões e URLs efetivamente verificadas. Não assuma compatibilidade de
produção, contas, banco, filas ou credenciais entre os ambientes.

Configure o `.npmrc` do projeto:

```ini
@wura-io:registry=https://npm.pkg.github.com
//npm.pkg.github.com/:_authToken=${NODE_AUTH_TOKEN}
```

Defina `NODE_AUTH_TOKEN` fora do repositório com um token GitHub que tenha
`read:packages` e acesso aos dois pacotes privados. Depois, com Node.js 24 ou
superior:

```bash
npm install @wura-io/polar-sdk@1.0.0 @wura-io/polar-better-auth@1.0.0 better-auth zod
```

Para Python, instale o wheel publicado na release em um ambiente separado do
SDK upstream:

```bash
python -m pip install https://github.com/wura-io/polar/releases/download/sdk/1.0.0/wura_polar_sdk-1.0.0-py3-none-any.whl
```

Para checar também as declarações das dependências sem `skipLibCheck`, o teste
isolado precisou de `ioredis`, `@types/node` e `@types/bun`, com os tipos
`node` e `bun` habilitados no TypeScript.
