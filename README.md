# FrankLIN

A private workspace for valuation, finance, tax and project work. It answers with a model on your own machine or a cloud
model, runs the arithmetic in tested code rather than in the model, and produces Excel and Word files.

This is Phase 1 (Core Personal Workspace) of the PRD: one user, one machine.

## Run it

You need Docker and [Ollama](https://ollama.com) on the host.

```sh
ollama pull qwen3:8b
ollama pull nomic-embed-text      # needed to upload and search documents
cp .env.example .env              # set FRANKLIN_API_TOKEN; cloud keys are optional
docker compose up --build
```

Open http://localhost:3000. On Linux, Ollama must also listen on the Docker bridge: set `OLLAMA_HOST=0.0.0.0` for its
service and keep port 11434 closed to your network in the firewall.

Without Docker:

```sh
cd backend && uv sync && uv run uvicorn app.main:app --port 8000
cd frontend && npm ci && npm run dev
```

`run_python` is offered only when `FRANKLIN_SANDBOX_URL` is set. Do not run `sandbox/server.py` outside its container:
the container is the isolation.

## How a message is handled

1. **Router** (`backend/app/routing.py`). Local-Only conversations use the local model and nothing else. Otherwise, text with
   a Ghana Card or SSNIT number stays local unless you pick a cloud model yourself, routine requests go local, and complex
   or long ones go to Claude or Gemini. If a model fails before it has said anything, the next one is tried. The reply footer
   says which model answered and why.
2. **Tools** (`backend/app/tools.py`). The model calls tested functions for valuations, DCF, WACC, VAT and stamp duty, searches
   your documents, runs Python, or exports files. Inputs are validated whichever model sent them.
3. **Storage** (`backend/app/db.py`). Messages, documents and generated files are encrypted. Every row has a `tenant_id`.

## Confidentiality rules

- Local-Only can be turned on during a conversation but never off.
- A document marked confidential can be attached, read or searched only in a Local-Only conversation. Uploads containing
  a Ghana Card or SSNIT number are marked confidential automatically. That check is a safety net, not a guarantee:
  mark sensitive files yourself.
- Embeddings are always computed locally. Ollama's hosted `-cloud` models are refused.
- Encryption is at rest, not end to end: the server must read documents to answer questions about them. Back up the
  encryption key (`/data/encryption.key`, unless you set your own). Without it the data cannot be recovered.
- Traffic is plain HTTP on this machine only. Put TLS in front before exposing it to a network.

## Tax rates

Rates live in `backend/app/data/ghana_rates.json` with their law, sources and review date, and the model is told not to quote
any others. **They were compiled from secondary sources and have not been checked against the Acts or GRA publications.**
Have a tax professional confirm them, then update the file.

## Settings

Environment variables are listed in `backend/app/config.py` with the prefix `FRANKLIN_`.

## Tests

```sh
cd backend && uv run pytest -n auto     # uses LibreOffice, if present, to recalculate exported workbooks
cd frontend && npm run typecheck && npm run build
```

Model APIs are replaced by a wire-level stub (`tests/stub_models.py`), so tests cost nothing and send nothing.

## Not built yet

- **Knowledge bases:** no GhIS, IVS, RICS or IFRS texts are included, as they are licensed. Upload your own copies.
- OCR for scanned documents; image input; PDF export.
- CPM/Gantt, lease administration and other estate tools beyond what `export_workbook` and `run_python` can do.
- Phase 2: flyers, video, live code previews.
- Phase 3: accounts, billing, LoRA fine-tuning. Before several tenants share it: replace `current_tenant` in `main.py`, give each
  sandbox run its own container, move to Postgres (`FRANKLIN_DATABASE_URL`, plus a driver) and add migrations.
