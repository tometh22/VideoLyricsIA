# Genly

Genly is an automated lyric video production platform. It transforms audio files into broadcast-ready lyric videos with synchronized text overlays, visual effects, and professional delivery formats.

## What Genly Does

Given an audio file (MP3/WAV), Genly:

1. **Transcribes** the audio using AI (OpenAI Whisper) with multi-stage verification
2. **Synchronizes** lyrics to the audio with sub-second timing precision using forced alignment
3. **Generates** visual backgrounds using AI (Google Vertex AI / Veo) or a curated library
4. **Renders** multiple output formats:
   - Full HD lyric video (1920×1080)
   - YouTube Shorts vertical clip (1080×1920)
   - ProRes 422 HQ masters for broadcast delivery (UMG/label specifications)
   - Thumbnail artwork

## Architecture

```mermaid
flowchart TB
    subgraph Clients
        WebUI[Web Frontend<br/>React / Vite]
        Portal[Label portal<br/>delivery UI]
    end

    subgraph API["API on the OVH host"]
        FastAPI[FastAPI<br/>uvicorn]
    end

    subgraph Workers["Workers on the OVH host"]
        WRender[Render Worker<br/>enterprise, canary]
        WDefault[Default Worker<br/>outbox, light tasks]
        WProRes[ProRes Worker<br/>prores_portal, prores_prewarm]
        WInteractive[Interactive Worker<br/>transcription, previews]
        WBatchShort[Batch Short Worker<br/>campaign_control, transcription_batch]
        WBatchRender[Batch Render Worker<br/>batch_render]
        WQuality[Quality Worker<br/>transcription_quality]
    end

    subgraph Queue["Job Queue"]
        Redis[(Redis<br/>RQ queues)]
    end

    subgraph Storage["Persistence"]
        Postgres[(PostgreSQL<br/>state, users, jobs)]
        R2[(Cloudflare R2<br/>masters, deliverables)]
    end

    subgraph External["External Providers"]
        OpenAI[OpenAI<br/>Whisper transcription]
        Vertex[Google Vertex AI<br/>Veo, Gemini, Imagen]
        Replicate[Replicate<br/>Demucs vocal separation]
        Stripe[Stripe<br/>billing]
        Sentry[Sentry<br/>error tracking]
        Resend[Resend<br/>transactional email]
    end

    WebUI --> FastAPI
    Portal --> FastAPI
    FastAPI --> Redis
    FastAPI --> Postgres
    FastAPI --> R2

    Redis --> WRender
    Redis --> WDefault
    Redis --> WProRes
    Redis --> WInteractive
    Redis --> WBatchShort
    Redis --> WBatchRender
    Redis --> WQuality

    WRender --> Postgres
    WRender --> R2
    WRender --> OpenAI
    WRender --> Vertex
    WRender --> Replicate

    WInteractive --> OpenAI
    WInteractive --> Postgres

    WProRes --> R2
    WProRes --> Postgres

    FastAPI --> Stripe
    FastAPI --> Sentry
    FastAPI --> Resend
```

### Component Overview

| Component | Technology | Purpose |
|-----------|------------|---------|
| Frontend | React 18, Vite, Tailwind CSS | Web UI for upload, editing, preview. Older docs host it on Vercel. **POR VERIFICAR** that this is still the production frontend host. |
| API | FastAPI, uvicorn | REST endpoints, job orchestration, auth. Runs on the OVH host since 2026-12-01. |
| Workers | Python, RQ (Redis Queue) 1.16.2 | Async jobs by queue. Layout: `docs/OVH_WORKERS.md` and `deploy/ovh/`. |
| Database | PostgreSQL | Users, jobs, audit logs, billing state. Canonical store. |
| Cache/Queue | Redis | Job queues and operational locks. Not the canonical job record. |
| Object storage | Cloudflare R2 | Masters and deliverables (`R2_*` variables). |
| Errors | Sentry | `SENTRY_DSN`. Empty disables it. |

Production API and workers are on one OVH host. Staging is a second stack
on that same host (separate database, Redis, and queue prefix). Railway is
a cold backup only: `docs/operations/RAILWAY.md`.

The public API hostname used in-repo is `api.genly.pro`. The public site is
`genly.pro`.

## Repository Map

```
VideoLyricsIA/
├── lyricgen/                    # Main application
│   ├── backend/                 # FastAPI + workers (Python)
│   │   ├── main.py              # API routes
│   │   ├── pipeline.py          # Core render pipeline
│   │   ├── worker.py            # RQ worker entry point
│   │   ├── database.py          # SQLAlchemy models
│   │   ├── auth.py              # Authentication
│   │   ├── queue_jobs.py        # Job queue management
│   │   ├── prores.py            # ProRes encoding
│   │   ├── forced_align.py      # Lyric-to-audio alignment
│   │   ├── tests/               # Backend test suite
│   │   └── scripts/             # Operational scripts
│   ├── frontend/                # React SPA
│   │   ├── src/                 # React components
│   │   └── public/              # Static assets
│   ├── assets/                  # Fonts, backgrounds
│   └── .env.example             # Environment template
├── deploy/
│   └── ovh/                     # OVH deployment config
│       ├── docker-compose.yml   # Worker orchestration
│       └── start-workers.sh     # Worker startup script
├── docs/                        # Documentation
│   ├── operations/              # Current OVH runbooks
│   └── *.md                     # Feature docs; Railway-era runbooks are marked LEGACY
├── railway/                     # Legacy Railway config (cold backup)
├── sentinel/                    # Telegram alerting bot
├── umg-portal/                  # UMG delivery portal assets
├── ci/                          # CI test infrastructure
├── docker-compose.yml           # Local development stack
├── Makefile                     # Development commands
└── CLAUDE.md                    # Agent instructions
```

## Local Development

### Prerequisites

- Python 3.11+
- Node.js 20+
- FFmpeg (with ProRes support): `sudo apt install ffmpeg` or `brew install ffmpeg`
- Docker and Docker Compose (optional, for full stack)

### Quick Start

1. **Clone and configure**:
   ```bash
   git clone <repository-url>
   cd VideoLyricsIA
   cp lyricgen/backend/.env.example lyricgen/backend/.env
   # Edit .env with your credentials (see Configuration below)
   ```

2. **Backend setup**:
   ```bash
   cd lyricgen/backend
   python -m venv venv
   source venv/bin/activate
   pip install -r requirements.txt
   ```

3. **Frontend setup**:
   ```bash
   cd lyricgen/frontend
   npm install
   ```

4. **Run locally** (two terminals):
   ```bash
   # Terminal 1: Backend
   cd lyricgen/backend
   uvicorn main:app --reload --port 8000

   # Terminal 2: Frontend
   cd lyricgen/frontend
   npm run dev
   ```

5. **Or use Docker Compose.** Two files, two scopes:
   - `lyricgen/docker-compose.yml` — Postgres 16, Redis, the combined
     app image (`lyricgen/Dockerfile`), and nginx. From `lyricgen/`:
     `cp .env.example .env` then `docker compose up -d --build`.
     Nginx in that file listens for the app on port 80.
   - `docker-compose.yml` at the repo root — Redis plus API and a subset
     of workers. It does **not** start Postgres. It expects `DATABASE_URL`
     and the other variables in an `.env` next to the file.
     Worker layout for the OVH host is `deploy/ovh/docker-compose.yml`,
     which also does not start Postgres, Redis, or the API.

   With the frontend dev server, open http://localhost:5173.

### Using the Makefile

```bash
make install-hooks   # point git at .githooks (pre-push runs make check)
make check           # ruff F821, syntax, frontend i18n, unit tests, build
make test            # full backend pytest (needs Postgres and DATABASE_URL)
```

## Running Tests

### Backend Tests

```bash
cd lyricgen/backend
source venv/bin/activate

# Run all tests
pytest

# Run with coverage
pytest --cov=. --cov-report=html

# Run specific test file
pytest tests/test_pipeline.py -v

# Run tests requiring Postgres (needs DATABASE_URL set)
pytest -m postgres
```

### Frontend Tests

```bash
cd lyricgen/frontend

# Unit tests
npm test

# E2E tests (requires Playwright)
npm run test:e2e:install   # First time only
npm run test:e2e
```

### CI

The GitHub Actions workflow (`.github/workflows/ci.yml`) runs:
- Backend tests in parallel shards with PostgreSQL
- Frontend unit and E2E tests
- Lint checks (`ruff`, i18n keys)
- Dependency vulnerability audits (`pip-audit`, `npm audit`)

## Configuration

Configuration is environment variables. The full backend template is
`lyricgen/backend/.env.example`. `lyricgen/.env.example` is the shorter
file for `lyricgen/docker-compose.yml`. Copy the one you need to `.env`
and fill it in. Never commit `.env`.

Names below are the variables. Values stay out of git.

### Required for Production

| Variable | Description |
|----------|-------------|
| `DATABASE_URL` | PostgreSQL connection string |
| `REDIS_URL` | Redis connection string |
| `JWT_SECRET` | Secret key for JWT tokens (generate with `openssl rand -base64 32`) |
| `OPENAI_API_KEY` | OpenAI API key for Whisper transcription |

### External Services

| Variable | Description |
|----------|-------------|
| `GOOGLE_APPLICATION_CREDENTIALS` | Path to Vertex AI service account JSON |
| `VERTEX_PROJECT` | GCP project ID for Vertex AI |
| `R2_ACCESS_KEY_ID`, `R2_SECRET_ACCESS_KEY` | Cloudflare R2 credentials |
| `R2_ENDPOINT_URL`, `R2_BUCKET` | R2 bucket configuration |
| `SENTRY_DSN` | Sentry error tracking DSN |
| `STRIPE_SECRET_KEY`, `STRIPE_WEBHOOK_SECRET` | Stripe billing (optional) |
| `SMTP_*` | Email configuration (Resend SMTP gateway) |

### Worker Configuration

| Variable | Description |
|----------|-------------|
| `QUEUES` | Comma-separated queue names for the worker |
| `WHISPER_PRELOAD` | Set to `1` to preload Whisper model at startup |
| `PRORES_PORTAL_QUEUE`, `PRORES_PREWARM_QUEUE` | ProRes queue names |
| `PRORES_MAX_CONCURRENCY` | Max concurrent ProRes encodes |

### Feature flags, including temporary ones

Hundreds of variables are read by the backend. The groups above are the
ones a buyer needs on day one. Everything else is in
`lyricgen/backend/.env.example`, including research flags that must stay
off on API and worker processes (`RESEARCH_*`, `LORA_V1_*`,
`CATALOG_AUDIO_TRAINING_ENABLED`).

Flags called out because they change production behavior and are easy to
misread:

| Variable | Default in code | What to know |
|----------|-----------------|--------------|
| `DELIVERY_QC_GATES_OFF` | unset (gates follow `DELIVERY_QC_MODE`) | Set to `1`, it disables delivery QC gates in **any** environment, including production (`delivery_qc_runtime.py`). The 2026-12-02 OVH deploy note recorded it **on** (`1`). **POR VERIFICAR** that production still runs with it on, and why. |
| `UMG_PUBLISH_NOTIFY_ENABLED` | unset (off) | Publication email. The same deploy note recorded it unset, treated as off. |
| `LANGUAGE_REVIEW_ADVISORY` | see code | October 2026 promotion notes set it so language review would not block. **POR VERIFICAR** the value on OVH. |
| `SUBMISSIONS_PAUSED` | off | Fallback for the Redis pause key `ops:submissions_paused`. Does not stop editor saves. See `docs/operations/ROLLBACK.md`. |
| `VEO_MAX_CALLS_PER_SONG` | `0` (ceiling off) | Per-song Veo budget. Empty `VEO_BUDGET_TENANTS` is the fail-safe. |
| `FORCED_ALIGNER_ENABLED` | `0` | Forced alignment via Replicate. Needs `REPLICATE_API_TOKEN`. |
| `VOCAL_SEP_ENABLED` | `0` | Demucs vocal separation via Replicate. |
| `TRANSCRIPTION_QUALITY_MODE` | `observe` | `enforce` blocks generate when evidence is critical. Rollout percents default to 0. |
| `RAILWAY_SHUTDOWN_TIMEOUT_SECONDS` | see `.env.example` | Railway-era drain timeout. **POR VERIFICAR** whether OVH uses it. |

`PRORES_PORTAL_QUEUE` and `PRORES_PREWARM_QUEUE` empty means the Railway-era
queue name `enterprise`. On OVH both must be set (`prores_portal` and
`prores_prewarm`). Setting only one leaves a queue with no consumer.

### Environment Modes

| `ENV` / `ENVIRONMENT` | Behavior |
|-----------------------|----------|
| `dev` | Development defaults, relaxed validation |
| `test` | Test mode, some background tasks disabled |
| `prod` / `production` | Production mode, requires all secrets |

## Documentation

- **Operations (current):** `docs/operations/` — deploy, rollback, backups, proxy/TLS, monitoring. Railway is documented there as a cold backup.
- **Railway-era runbooks** under `docs/` are marked LEGACY in a header. They describe a platform that no longer serves production.
- **API:** OpenAPI at `/docs` when the server is running.
- **Features:** other files in `docs/`.

## License

Copyright (c) 2026 FyraPower, LLC. All rights reserved. See [LICENSE](LICENSE).
