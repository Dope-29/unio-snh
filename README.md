# UNIO

UNIO is a browser-based AI workspace backed by a Python API. It inspects each prompt, optionally retrieves evidence from uploaded PDFs, and routes the request to a configured Gemini or Kimi model. The API returns an answer with its selected model, heuristic confidence, decision, retrieved sources, and a trace of the work performed.

The project is also referred to as **NeuroRoute** in some configuration and browser storage identifiers.

## Features

- Account signup, login, and logout with database-backed bearer sessions.
- A static workspace UI for prompts, PDF uploads, answers, sources, and routing traces.
- Heuristic prompt classification for short answers, reasoning, synthesis, and coding, plus risk and retrieval signals.
- Local arithmetic evaluation for expressions recognized by the prompt parser.
- Model selection based on task-fit priors, estimated token cost, and observed latency from previous successful calls.
- Fallback to another configured model when the first generation call fails.
- Independent verification for high-risk, complex, or retrieval-backed requests, with an abstention policy when confidence requirements are not met.
- PDF text extraction, chunking, local vector embeddings, PostgreSQL full-text search, and vector similarity retrieval.
- Persisted request traces, model-call metrics, and decisions.

## Technology stack

| Area | Technologies |
| --- | --- |
| Frontend | HTML, CSS, vanilla JavaScript; no build step or package manager |
| API | Python 3.11, FastAPI, Uvicorn, Pydantic |
| Database | PostgreSQL 16, `asyncpg`, pgvector, PostgreSQL full-text search |
| Model providers | Gemini and Kimi through the OpenAI-compatible Python SDK (`AsyncOpenAI`) |
| Document processing | `pypdf`; `fastembed` with `BAAI/bge-small-en-v1.5` embeddings |
| Local orchestration | Docker Compose |

## Repository layout

```text
.
├── backend/
│   ├── app/
│   │   ├── auth.py          # Signup, login, sessions, user dependency
│   │   ├── db.py            # Async PostgreSQL pool setup
│   │   ├── gateway.py       # Gemini/Kimi clients, generation, verification
│   │   ├── main.py          # FastAPI app, endpoints, query and retrieval flow
│   │   ├── router.py        # Prompt features, model scoring, safe calculator
│   │   └── types.py         # Request and response models
│   ├── tests/               # Router-focused tests
│   ├── schema.sql           # Database schema and indexes
│   ├── requirements.txt
│   └── Dockerfile
├── forntend/                # Static frontend (directory name as committed)
├── docker-compose.yml       # PostgreSQL and backend services
└── README.md
```

## Run locally with Docker Compose

### Prerequisites

- Docker Desktop (or Docker Engine) with the Compose plugin.
- A Gemini API key for model-backed prompts. Kimi is optional and has an explicit enablement flag described below.

### 1. Configure environment variables

Copy the example file to the repository root. The root `.env` is ignored by Git.

```powershell
Copy-Item backend/.env.example .env
```

Edit `.env` and set `GEMINI_API_KEY`. Compose supplies the database connection string to the backend, so the example `DATABASE_URL` is primarily useful when running the API directly on your host.

The current Compose database is configured with local development credentials in `docker-compose.yml`. Change those credentials before using this stack beyond local development, and keep the database password in sync with the backend `DATABASE_URL`.

### 2. Start the services

```powershell
docker compose up --build
```

Compose starts PostgreSQL 16 with pgvector, waits for its health check, then starts the API on `http://localhost:8000`. The database is published on `127.0.0.1:5432`; PostgreSQL data is kept in the named `neuroroute_pgdata` volume. The schema is applied when PostgreSQL initializes a new data directory.

To stop the services, press `Ctrl+C`, then run:

```powershell
docker compose down
```

To remove the persisted local database as well, run `docker compose down -v`.

### 3. Open the frontend

In a second terminal, serve the static files from the repository root:

```powershell
python -m http.server 5500 --directory forntend
```

Open `http://localhost:5500`. The frontend defaults to the API at `http://localhost:8000`. To use a different API URL, define `window.NEUROUTE_API` before `app.js` loads in `forntend/index.html`.

The browser frontend and API are separate services. The backend currently allows all CORS origins for development; restrict CORS before exposing the API outside a local environment.

### Optional Kimi configuration

Set `KIMI_API_KEY` (or `MOONSHOT_API_KEY`) and `KIMI_FREE_QUOTA_CONFIRMED=true` in the root `.env` to enable Kimi routing. The flag is an operator confirmation; the application does not check quota or account billing status. An optional `KIMI_BASE_URL` (or `MOONSHOT_BASE_URL`) changes the API endpoint. Model IDs and optional token rates can also be configured with the `MODEL_*` and `*_INPUT_USD_PER_MILLION` / `*_OUTPUT_USD_PER_MILLION` environment variables read in `backend/app/router.py`.

## Using the workspace

1. Create an account or log in with a deliverable Gmail address.
2. Enter a prompt. The API requires a non-empty prompt up to 12,000 characters.
3. Optionally upload a PDF (maximum 15 MiB) for document-grounded questions.
4. Review the answer, decision, retrieved source snippets, and routing trace.

Signup currently requires a password of at least eight characters, including an uppercase letter, a number, and a symbol. The API validates the Gmail address and domain, but does not verify mailbox ownership by sending an email.

## Request lifecycle

For a prompt sent to `POST /api/query`, the backend:

1. Extracts task, complexity, risk, arithmetic, and retrieval features using regular expressions and keyword rules.
2. Records the request and an analysis trace in PostgreSQL.
3. Searches uploaded document chunks when retrieval-related terms are detected.
4. Evaluates arithmetic locally when a supported expression is recognized.
5. Otherwise scores eligible models using task-fit (58%), latency (27%), and estimated cost (15%), then calls the highest-ranked candidate.
6. Tries a remaining configured model if the initial generation call fails.
7. Requests a separate verifier for high-risk, complex, or retrieval-backed questions when a different configured provider is available.
8. Applies the confidence policy, records the decision and trace, and returns a structured response.

The route score and confidence are heuristics, not calibrated probabilities or quality guarantees. Latency averages improve as successful model calls accumulate. Estimated token costs influence routing, but recorded `model_calls.cost_usd` values are currently zero rather than provider billing data.

## PDF indexing and retrieval

The authenticated upload endpoint extracts text page by page with `pypdf`, then creates 900-character chunks with a 150-character overlap. `fastembed` generates 384-dimensional vectors locally using `BAAI/bge-small-en-v1.5`. PostgreSQL stores the chunks, vectors, and generated English `tsvector` values. Retrieval combines full-text rank and cosine similarity and returns up to four chunks, with source snippets included in the query response.

Documents are deduplicated by the SHA-256 hash of their contents. Re-uploading identical content updates its display name and replaces its chunks.

## API reference

FastAPI's interactive API documentation is available at `http://localhost:8000/docs` while the backend is running.

| Method | Path | Authentication | Purpose |
| --- | --- | --- | --- |
| `GET` | `/health` | No | Check API and database connectivity |
| `POST` | `/api/auth/signup` | No | Create account and session |
| `POST` | `/api/auth/login` | No | Authenticate and create session |
| `GET` | `/api/auth/me` | Bearer token | Get the current account |
| `POST` | `/api/auth/logout` | Bearer token | Revoke the current session |
| `GET` | `/api/routing/options` | No | Inspect provider status and eligible model options |
| `POST` | `/api/query` | Bearer token | Route a prompt and return answer, decision, sources, and trace |
| `POST` | `/api/documents` | Bearer token | Upload and index a PDF (`multipart/form-data`, field `file`) |
| `GET` | `/api/requests/{request_id}` | Bearer token | Read the caller's request, nodes, and decisions |
| `GET` | `/api/admin/summary` | Bearer token | Read per-account request and model-call aggregates |

Protected endpoints expect `Authorization: Bearer <token>`. A query request uses JSON such as:

```json
{
  "prompt": "Summarize the uploaded document's main requirements."
}
```

## Database and persistence

`backend/schema.sql` creates the pgvector extension, tables, and indexes. The main tables cover users and sessions, requests, execution nodes, model calls, decisions, documents, and chunks. Additional feedback, cache, router parameter, and evaluation tables are schema scaffolding; they are not currently connected to active API workflows.

The browser stores its session token and recent chat history in `localStorage`. Recent chats are per browser profile and account email, are not persisted to the API, and are not sent as prior-turn context to the model. The request and model-call data that the API records are stored in PostgreSQL.

## Configuration

The backend reads the root `.env` with `python-dotenv`. Common variables include:

| Variable | Purpose |
| --- | --- |
| `DATABASE_URL` | PostgreSQL connection URL; Compose overrides this for the backend container |
| `GEMINI_API_KEY` or `GOOGLE_API_KEY` | Enable Gemini models |
| `KIMI_API_KEY` or `MOONSHOT_API_KEY` | Kimi API key |
| `KIMI_FREE_QUOTA_CONFIRMED` | Must be `true` to enable Kimi calls |
| `KIMI_BASE_URL` or `MOONSHOT_BASE_URL` | Optional Kimi-compatible API base URL |
| `MODEL_GEMINI_FAST`, `MODEL_GEMINI_QUALITY`, `MODEL_KIMI` | Override built-in model IDs |
| `MODEL_KIMI_QUALITY` | Add an optional Kimi quality candidate |

Provider secrets belong on the backend. The Models dialog in the frontend is informational: it does not save provider credentials or register dynamic providers.

## Development notes

To run the API directly on the host, first provide a PostgreSQL 16 database with pgvector and apply `backend/schema.sql`, then install dependencies and start Uvicorn:

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install -r backend/requirements.txt
python -m uvicorn app.main:app --app-dir backend --reload
```

Set `DATABASE_URL` in the root `.env` to point at that database. PDF embedding downloads/model initialization may require network access on the first upload.

The test module is `backend/tests/test_router.py`. `pytest` is not currently listed in `backend/requirements.txt`; install it separately if you want to run that module.

## Current limitations and deployment considerations

- Prompt classification, model fit, confidence, and risk detection are keyword-based heuristics. Confidence has no calibration or measured accuracy guarantee.
- High-risk queries require a verifier pass and use a higher confidence threshold; normal queries also require the configured confidence threshold. Verification cannot run successfully without another enabled provider.
- Uploaded documents and chunks are global in the current schema and retrieval code, not scoped to the uploading user. Do not use this deployment for private documents across multiple accounts.
- CORS allows all origins. Restrict it and configure production-grade secrets, database credentials, and network access before deployment.
- The active request pipeline is sequential. The trace and schema do not imply a general-purpose DAG executor.
- The frontend does not send previous chat turns to the API. Conversation history is only browser-local UI state.
- The Models dialog, cache, evaluations, feedback, calibration, image/audio input, and streaming are not implemented as active features.

## License

No license file is currently included. Add a license before publishing if you want to grant others explicit reuse rights.
