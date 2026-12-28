# Development

Polar's stack consists of the following elements:

- A backend written in Python, exposing a REST API and workers
- A frontend written in JavaScript
- A PostgreSQL database
- A Redis database
- An S3-compatible storage

```mermaid
flowchart TD
    subgraph "Backend"
        API["Rest API"]
        POSTGRESQL["PostgreSQL"]
        REDIS["Redis"]
        S3["S3 Storage"]
        WORKER["Worker"]
    end
    subgraph "Frontend"
        WEB["Web client"]
    end
    PROVIDER_WH["Provider webhooks"]
    USERS["Users"]

    WEB --> API
    API --> POSTGRESQL
    API --> REDIS
    REDIS <--> WORKER
    WORKER --> POSTGRESQL
    API --> S3
    WEB --> S3

    PROVIDER_WH -.-> API
    USERS -.-> API
    USERS -.-> WEB
```

## Direct-payment deployment

This fork is a breaking change. See Issue ([#27](https://github.com/wura-io/polar/issues/27))
for the direct-payment requirements and [ADR-0017](adr/0017-direct-provider-payments.md)
for the proposed architecture. Start with a single web process, an API and a
worker with one scheduler. Keep the worker running even if the API is idle.
PostgreSQL holds orders, usage, scheduled cycles and report evidence. Redis
holds queues, locks and retries. Configure persistence and `noeviction`.
Use private object storage for documents and a separate public file bucket.

### Cutover and recovery

1. Back up the database, encrypted records, keys, object storage and queue
   configuration together. Restore to an isolated database and check that the
   backup is readable. Don't give the rehearsal access to live providers.
2. Ship schema changes separately from application changes per
   [ADR-0006](adr/0006-migration-and-backfill-safety.md). Stop old producers,
   workers and schedulers before the final trigger removal. Don't attach the
   new worker to the old queue. Isolate old scheduled jobs, retries and outbox
   rows. Reconcile outstanding operations with the provider before resuming.
3. In `server/`, run `uv run task check_migrations`, `uv run alembic upgrade head`
   and `uv run alembic check`. Revision `a6f8523e295d` removes the payout status
   trigger and function. It has no automatic downgrade. The old tables and
   columns aren't mapped or used by the application. Don't drop them during
   this cutover.
4. Start workers, then API and matching clients. Don't mix old checkout forms
   or webhook consumers with the new contract. Check the worker health route
   `/` on its private port and `/healthz` on the API. Verify a queued task
   runs after restart and the scheduler heartbeat advances.
5. If verification fails, stop new writes. Recover into an isolated environment
   from the pre-cutover backup. Compare provider references with orders,
   refunds and disputes before resuming. Never replay a payment or payout
   to repair reporting. Don't restart old money-moving jobs.

### Configuration matrix

Unless specified, backend settings apply at runtime to both API and worker.
Keep secrets in the environment's secret store. Rotate them on both processes
and restart together. Public origins come from the operator's DNS and proxy;
change them together with OAuth callbacks and webhook destinations.

| Component | Variables | Source, sensitivity and absence |
| --- | --- | --- |
| Backend | `POLAR_ENV`, `POLAR_BASE_URL`, `POLAR_FRONTEND_BASE_URL`, `POLAR_CHECKOUT_BASE_URL` | Required public configuration outside development. Defaults target localhost. The link URL is an API redirect template ending in `/v1/checkout-links/{client_secret}/redirect`, not a bare origin. Never log a resolved URL. |
| API | `POLAR_CORS_ORIGINS`, `POLAR_ALLOWED_HOSTS`, `POLAR_USER_SESSION_COOKIE_DOMAIN`, `POLAR_USER_SESSION_COOKIE_KEY` | Public proxy configuration. Allow only your hosts and browser origins. The cookie domain defaults to `127.0.0.1`. Set it explicitly for your installation. Match the cookie key in the web app. |
| Web | `NEXT_PUBLIC_API_URL`, `NEXT_PUBLIC_FRONTEND_BASE_URL`, `POLAR_API_URL`, `POLAR_AUTH_COOKIE_KEY` | First two are public build values. Rebuild after a change. The last two are server-side runtime overrides for the API origin and cookie name. Default cookie: `polar_session`. |
| Mobile | `EXPO_PUBLIC_POLAR_SERVER_URL`, `EXPO_PUBLIC_POLAR_FRONTEND_URL`, `EXPO_PUBLIC_POLAR_CLIENT_ID` | Public build values. Register a public OAuth client with `polar://oauth/callback`. Without an ID, login won't work. Rebuild when switching deployments. |
| PostgreSQL | `POLAR_POSTGRES_HOST`, `POLAR_POSTGRES_PORT`, `POLAR_POSTGRES_DATABASE`, `POLAR_POSTGRES_USER`, `POLAR_POSTGRES_PWD`, `POLAR_DATABASE_POOL_SIZE` | Required dedicated database and role. Rotate the password through the DB operator. Size the pool across processes. `POLAR_POSTGRES_URL_NON_POOLING` is an optional secret direct migration DSN. Without a replica the primary handles reads. |
| Redis | `POLAR_REDIS_URL` or `POLAR_REDIS_HOST`, `POLAR_REDIS_PORT`, `POLAR_REDIS_DB` | Required isolated persistent instance. Treat credential-bearing URLs as secrets. Rotate through the Redis operator. No queue service means no reliable processing. |
| Authentication | `POLAR_SECRET`, `POLAR_AWS_HASH_SECRET_ARN` or `POLAR_HASH_SECRETS` and `POLAR_CURRENT_HASH_SECRET_ID` | Generate independent secret material per environment. The ARN identifies the secret. Retain previous hash keys for outstanding tokens. Don't rely on development defaults. |
| Encryption and signing | `POLAR_AWS_KMS_KEY_ID`, `POLAR_AWS_JWKS_KMS_KEY_ID`, `POLAR_AWS_JWKS_KMS_PUBLISHED_KEY_IDS`, `POLAR_AWS_JWKS_KMS_SIGNING_KEY_IDS` | Key IDs are not secrets. Sandbox and production require KMS access. Publish verification keys before switching signers and retain old decryption keys. `POLAR_ENCRYPTION_LOCAL_KEY` is a local-only secret. |
| Storage | `POLAR_AWS_REGION`, `POLAR_AWS_ACCESS_KEY_ID`, `POLAR_AWS_SECRET_ACCESS_KEY`, `POLAR_S3_ENDPOINT_URL`, `POLAR_S3_PUBLIC_ENDPOINT_URL` | Sandbox and production use the AWS credential chain. Rotate credentials through IAM. Development uses the local credentials and must set the MinIO endpoint on API and worker. Without an endpoint, the client targets AWS. |
| Documents | `POLAR_S3_FILES_BUCKET_NAME`, `POLAR_S3_FILES_PUBLIC_BUCKET_NAME`, `POLAR_S3_CUSTOMER_INVOICES_BUCKET_NAME`, `POLAR_S3_CUSTOMER_RECEIPTS_BUCKET_NAME`, `POLAR_S3_FILES_DOWNLOAD_SECRET`, `POLAR_S3_FILES_DOWNLOAD_SALT` | Provision the named buckets. Generate private download signing material. Changing it invalidates outstanding signed links. |
| Asaas | Per-organization API key and webhook token, `POLAR_ASAAS_SANDBOX_AUTO_RENEWALS`, `POLAR_ASAAS_LOCAL_MANUAL_RENEWALS` | No global payment key. Rotate each secret on the original connection and provider. Both flags default off. Follow the [sandbox guide](server/polar/integrations/asaas/README.md). No supported connection means no paid confirmation. |
| Email | `POLAR_EMAIL_RENDERER_BINARY_PATH`, `POLAR_EMAIL_SENDER`, `POLAR_EMAIL_FROM_DOMAIN`, `POLAR_RESEND_API_KEY`, `POLAR_RESEND_WEBHOOK_SECRET` | Build the renderer before startup. Local `logger` doesn't deliver OTPs. For `resend`, verify the domain and rotate the API key and webhook secret with the provider. |
| Telemetry | `POLAR_SENTRY_DSN`, `POLAR_LOGFIRE_TOKEN`, `POLAR_POSTHOG_PROJECT_API_KEY`, `POLAR_GRAFANA_CLOUD_PROMETHEUS_WRITE_URL`, `POLAR_GRAFANA_CLOUD_PROMETHEUS_WRITE_USERNAME`, `POLAR_GRAFANA_CLOUD_PROMETHEUS_WRITE_PASSWORD` | Optional runtime integrations. Leave unset to avoid exporting. Rotate credentials at the destination. Web `NEXT_PUBLIC_SENTRY_DSN` and `NEXT_PUBLIC_POSTHOG_TOKEN` are public build identifiers only. |

### Cost and verification

The default Compose infrastructure consists of PostgreSQL, Redis, MinIO and a
one-shot bucket initializer. There is no separate analytics service or payout
worker to size. Production costs still include compute, durable storage, backups,
queue persistence, key operations, email and network traffic. Compare those
items against the previous environment's invoices before claiming savings.
Local process memory isn't a production capacity estimate.

Local acceptance on 2026-12-28 used PostgreSQL 15, Redis 8.2, MinIO, Python
3.14 and Node 24.18.0. The initial Next.js build took 116 seconds with a
2.01 GiB peak RSS. One idle sample after checkout showed 59 MiB for web,
180 MiB for API and 247 MiB summed across the worker and its children,
with each process below 1% CPU. Summed RSS can count shared pages twice.
This excludes storage and database processes; no hosting bill was available.

Both generated SDKs (`1.10.0-beta.1`) created and read local checkouts and
links. Links redirected to the installation in all three API versions.
A free confirmation generated one order and a PDF; confirming again returned
`403 NotOpenCheckout`. A paid confirmation without a route returned
`403 PaymentNotReady`, with no payment created. A second organization saw
no matching orders or events and received `403` for both CSVs and the report.
The database restore retained synthetic checkouts without the retired trigger.
Card approval, renewals, refunds and disputes used simulated provider responses.

Use the [sandbox checklist](server/polar/integrations/asaas/README.md) before
enabling any provider. Local test results don't establish merchant ownership,
internet webhook delivery, live card acceptance or the provider's actual fees.
Replace the installation's legal notices with operator-approved terms before launch.

## Quick start with `dev`

We have an internal tool in place called `dev` for an easy setup:

```sh
./dev/cli/install              # One-time setup to add the 'dev' alias (restart your terminal after)
dev up                         # Sets up the entire environment
dev seed --new-org <org-name>  # Optional, seeds a new organization with basic data
```

The `dev up` command will:

- Install missing prerequisites (Homebrew, Docker, uv, Just, pnpm, Node.js)
- Generate environment files and starts infrastructure (PostgreSQL, Redis, MinIO)
- Install Python and JS dependencies, builds packages
- Walk you through GitHub App setup interactively
- Run database migrations and builds email templates and backoffice

After `dev up` completes, start the services you need:

```sh
dev api              # Start backend API server (http://127.0.0.1:8000)
dev worker           # Start background job worker
dev web              # Start frontend Next.js dev server (http://127.0.0.1:3000)
```

Running `dev up` after pulling new code is also recommended to make sure dependencies and DB migrations are up-to-date.

## Setup environment variables

For the Polar stack to run properly, it needs quite a bunch of settings defined as environment variables. To ease things, we provide a script to bootstrap them. It requires [uv](https://docs.astral.sh/uv/getting-started/installation/) to be installed on your system.

```sh
./dev/setup-environment
```

Once done, the script will automatically create `server/.env` and `clients/apps/web/.env.local` files with the necessary environment variables.

**Optional: setup GitHub App**

If you want to work with GitHub login, you'll need to have a [GitHub App](https://docs.github.com/en/apps/creating-github-apps/about-creating-github-apps/about-creating-github-apps) for your development environment. Our script is able to help in this task by passing the following parameters:

```sh
./dev/setup-environment --setup-github-app --backend-external-url https://mydomain.ngrok.dev
```

Note that you'll need a valid external URL that'll route to your development server. For this task, we recommend to use [ngrok](https://ngrok.com/).

Your browser will open a new page and you'll be prompted to **create a GitHub App**. You can just proceed, all the necessary configuration is already done automatically. The script will then add the necessary values to the environment files.

**Shared secrets (multi-worktree development)**

If you work with multiple Git worktrees, secrets (GitHub) are automatically shared via `~/.config/polar/secrets.env`:

1. Run `./dev/setup-environment` in your first worktree
2. If you set up a GitHub App with `--setup-github-app`, credentials are saved automatically to the central file
4. Run `./dev/setup-environment` in each additional worktree - secrets are merged automatically

You can override the secrets file location with `POLAR_SECRETS_FILE` environment variable.

**Optional: test a payment provider**

Free products need no payment credentials. For paid checkout, follow the
[Asaas sandbox guide](server/polar/integrations/asaas/README.md) and connect a
sandbox account to your test organisation. Use only the supported BRL test card
scenarios. A global Stripe key does not enable paid checkout.

**Optional: setup SSO (local mock OIDC)**

If you want to work on or test enterprise SSO login, you can point it at a local mock OIDC identity provider instead of a real one. The default seed (`dev seed`) already creates an **enabled** SSO connection on the `admin-org` organization that targets this mock server, so no manual configuration is needed.

1. **Start the mock OIDC server** with Docker. It exposes an issuer at `http://localhost:8080/default` — the issuer the seed points at:

    ```sh
    docker run -p 8080:8080 ghcr.io/navikt/mock-oauth2-server:2.1.0
    ```

    The seeded connection uses `client_secret` authentication (`client_id=polar`, `client_secret=polar-secret`). The mock server accepts any client, so there's nothing to register.

2. **Start the SSO login** by opening [http://127.0.0.1:3000/auth/sso/admin-org](http://127.0.0.1:3000/auth/sso/admin-org). You'll be redirected to the mock IdP's login page.

3. **Assert an identity.** The callback requires a *verified* email and will provision the user and organization membership on the fly, so in the mock login form submit these claims (the seeded admin is a member of `admin-org`):

    ```json
    {"email": "admin@polar.sh", "email_verified": true}
    ```

    You'll be redirected back to Polar, where the org-scoped session completes.

### Setup backend

Setting up the backend consists of basically three things:

**1. Start the development containers**

This will start PostgreSQL, Redis and Minio (S3 storage) containers. You'll need to have [Docker](https://docs.docker.com/get-started/) installed.

```sh
./dev/setup-environment
docker compose up -d
```

**2. Install Python dependencies**

We use [uv](https://docs.astral.sh/uv/) to manage our Python dependencies. Make sure it's installed on your system.

```sh
cd server
uv sync
```

### Setup frontend

**1. Install JavaScript dependencies**

We use [pnpm](https://pnpm.io/installation) to manage our JavaScript dependencies. Make sure it's installed on your system.

```sh
cd clients
```

```sh
pnpm install
```

## Start environment

> [!TIP]
> Use several terminal tabs to run things in parallel.

### Start backend

The backend consists of an API server and a worker. You can run them like this:

```sh
cd server
```

**1. Build email binary**

```sh
uv run task emails
```

> [!NOTE]
> If you're in local development, you should build the email renderer binary, as it's required for first time.

**2. Apply the database migrations**

```sh
uv run task db_migrate
```

> [!NOTE]
> You don't necessarily need to run it each time you start the server, but it's a good idea to regularly do it nonetheless.

**3. Start server and workers**

```sh
uv run task api
```

```sh
uv run task worker
```

By default, the API server will be available at [http://127.0.0.1:8000](http://127.0.0.1:8000).

> [!TIP]
> The processes will restart automatically if you make changes to the code.

### Start frontend

The frontend mainly consists of a web client server, plus other projects useful for testing or examples. You can run them like this:

```sh
cd clients
```

```sh
pnpm dev
```

By default, the web client will be available at [http://127.0.0.1:3000](http://127.0.0.1:3000).

> [!TIP]
> The processes will restart automatically if you make changes to the code.

## Running the tests

The test suites don't need the API, worker or web processes running — only the Docker services
and the setup from the sections above.

### Backend

From `server/` after running `dev up`:

```sh
just test         # parallel, no coverage
just lint         # Ruff and custom lint checks
just lint-fix     # apply Ruff fixes
just typecheck    # mypy for the app, ty for workspace packages
```

Or a single path: `just test tests/<module>`.

`just test-coverage` adds coverage and runs serially, so prefer `just test` locally. CI does
neither — it shards the tests across four parallel jobs. Tests read the committed
`server/.env.testing` (forced by `tests/conftest.py`), not `server/.env`, and each test worker
gets its own `polar_test_<worker_id>` database. Export `POLAR_TEST_DATABASE_TEMPLATE=polar_test` — with
`polar_test` created and migrated — to have workers clone that database instead of replaying
every migration; refresh it with `POLAR_ENV=testing uv run task db_migrate` whenever you add a
migration.

Redis, Stripe credentials and a GitHub App are not required: tests substitute a fake Redis and
construct Stripe objects locally.
PostgreSQL is required, and the file/order/receipt tests need MinIO with its buckets created.

### Frontend

From `clients/`:

```sh
pnpm lint
pnpm typecheck
pnpm test --filter web   # scope with --filter; unscoped runs all 19 packages
```

Unit tests need neither the backend nor `.env.local`. `packages/cli` tests require
[bun](https://bun.sh).

## Docker-Based Development (Alternative)

For a fully containerized development environment with hot-reloading, you can use the Docker-based setup. This is useful for:

- Running multiple isolated instances for testing
- Consistent environments across different machines
- AI agents that need isolated development environments

Both development workflows use the root infrastructure project. It requires
Docker Compose 2.20.3 or later.

### Quick Start

```sh
dev docker up
```

This single command will:

1. Build the necessary Docker images
2. Ensure the root Compose infrastructure is running
3. Install Python and Node.js dependencies
4. Run database migrations
5. Start the API server, worker, and web frontend with hot-reloading

### Access Points

| Service      | URL                   |
| ------------ | --------------------- |
| Web Frontend | http://localhost:3000 |
| API Server   | http://localhost:8000 |

Run `dev docker ports` to see instance-specific ports and URLs.

### Common Commands

```sh
# Start in background (detached mode)
dev docker up -d

# View logs
dev docker logs

# View logs for specific service
dev docker logs api

# Stop this worktree's app containers
dev docker down

# Rebuild images
dev docker build

# Open shell in container
dev docker shell api

# Include monitoring (Prometheus + Grafana)
dev docker up --monitoring
```

### Running Multiple Instances

For parallel development or testing, you can run multiple isolated instances:

```sh
# Instance 0: API on 8000, Web on 3000
dev docker -i 0 up -d

# Instance 1: API on 8101, Web on 3101
dev docker -i 1 up -d

# Instance 2: API on 8102, Web on 3102
dev docker -i 2 up -d
```

Each instance has its own:

- Docker containers and networks
- PostgreSQL database (`polar_dev_<N>`)
- Redis database index (`<N>`, or `100` for instance 0)
- MinIO buckets (`polar-s3-<N>`)

### Port Mapping

API and web publish ports per worktree. PostgreSQL, Redis and MinIO
publish one set of ports for the shared root project.

| Service | Instance 0 | Instance 1 | Instance 2 |
| ------- | ---------- | ---------- | ---------- |
| API     | 8000       | 8101       | 8102       |
| Web     | 3000       | 3101       | 3102       |

Run `dev docker ports` to see resolved ports for the current worktree.

### Hot-Reloading

The Docker setup supports hot-reloading:

- **Backend (API)**: Uses uvicorn with `--reload` flag
- **Backend (Worker)**: Uses dramatiq with `--watch` flag
- **Frontend (Web)**: Uses Next.js with Turbopack

Code changes on your host machine are immediately reflected in the running containers.

### Configuration

The root `.env` controls shared service ports and credentials. Use the same
values in worktrees on the same machine. The host app uses Redis DB 0 by default.
Per-worktree settings live in `docker/.env.docker`.

```sh
# Copy template (done automatically on first run)
cp docker/.env.docker.template docker/.env.docker

# Edit as needed
vim docker/.env.docker
```

> [!NOTE]
> For host-based development, run `docker compose up -d` at the workspace root, then run `uv run task api` from `server/`.

## Visual Regression Testing

Use `dev snap` to capture before/after screenshots and detect visual changes across branches:

```sh
dev snap                            # Interactive: pick branch and URLs
dev snap --branch my-feature        # Test a specific branch
dev snap --url /dashboard/settings  # Test specific URL(s)
dev snap --detect                   # Auto-detect URLs from git diff
dev snap --viewport desktop,mobile  # Test multiple viewports
```

The tool:
1. Screenshots each URL on your feature branch
2. Checks out the base branch and screenshots again
3. Generates a visual diff report with pixel-level comparison

Results are saved to `screenshots/runs/<timestamp>/result/` with an HTML report for side-by-side comparison.

### Snapping the customer portal

`dev snap` logs into the dashboard, but the customer portal authenticates with a
`?customer_session_token=` query parameter instead. `dev portal-urls` mints a session over
the seeded data so a portal run needs no interaction:

```sh
dev portal-urls                     # Print every portal URL with a fresh token
dev portal-urls --snap              # Print them as a ready-to-run `dev snap` command
dev portal-urls --org my-org        # Pick a customer from another seeded org
```

The session lasts 24 hours by default (`--ttl-hours`), because `dev snap` captures both
branches against one set of URLs and the token has to outlive the whole run.

## Login using email

To log in for the first time, follow these steps:

1. Navigate to the login page.
2. Enter your email address in the provided field.
3. Click the "Login" button.
4. To use the seeded admin, use **admin@polar.sh** ([seeds_load.py](server/scripts/seeds_load.py)).
5. Check the terminal where the API is running (`uv run task api`) to get the OTP code.
6. Enter the OTP code in the login form.

## Testing Apple Pay / Google Pay

Apple Pay and Google Pay require HTTPS to work. To test these payment methods locally, you'll need to use [ngrok](https://ngrok.com/) to expose your local development server.

1. **Start ngrok** to create an HTTPS tunnel to your frontend:

    ```sh
    ngrok http 3000
    ```

    Copy the ngrok URL (e.g., `https://abc123.ngrok-free.app`).

2. **Update `clients/apps/web/next.config.mjs`** to allow ngrok connections and proxy API requests:

    Add `https://*.ngrok-free.dev` to the `connect-src` CSP directive:

    ```diff
    -    connect-src 'self' ${process.env.NEXT_PUBLIC_API_URL} ... https://prod-uk-services-attachm-attachmentsuploadbucket2-1l2e4906o2asm.s3.eu-west-2.amazonaws.com;
    +    connect-src 'self' ${process.env.NEXT_PUBLIC_API_URL} ... https://prod-uk-services-attachm-attachmentsuploadbucket2-1l2e4906o2asm.s3.eu-west-2.amazonaws.com https://*.ngrok-free.dev;
    ```

    Add an API proxy rewrite in the `rewrites` function:

    ```javascript
    // Proxy API requests to backend (useful for ngrok testing)
    {
      source: '/api-proxy/:path*',
      destination: 'http://127.0.0.1:8000/:path*',
    },
    ```

3. **Update `clients/apps/web/.env.local`** to use the ngrok proxy:

    ```
    NEXT_PUBLIC_API_URL="https://your-ngrok-url.ngrok-free.app/api-proxy"
    ```

4. **Update `server/.env`** to allow CORS from ngrok and set the frontend URL:

    ```
    POLAR_CORS_ORIGINS='["http://localhost:3000", "http://127.0.0.1:3000", "https://github.com", "https://your-ngrok-url.ngrok-free.app"]'
    POLAR_FRONTEND_BASE_URL="https://your-ngrok-url.ngrok-free.app"
    ```

5. **Access your app** via the ngrok HTTPS URL (e.g., `https://abc123.ngrok-free.app`) in Safari (for Apple Pay) or Chrome (for Google Pay).

> [!WARNING]
> Remember to revert these changes before committing. They are for local development only.
