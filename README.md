# FrankLIN

A private workspace for valuation, finance, tax and project work. It answers with a model on your own machine or a cloud
model, runs the arithmetic in tested code rather than in the model, and produces Excel and Word files.

This is Phase 1 (Core Personal Workspace) of the PRD: one user, one machine.

## Run it

1. Install [Docker Desktop](https://www.docker.com/products/docker-desktop/) and [Ollama](https://ollama.com/download), and start both.
2. In this folder, run the start script. The first run downloads about 3 GB of models and builds the app; later runs take seconds.

   | System | Command |
   |---|---|
   | Windows (PowerShell) | `powershell -ExecutionPolicy Bypass -File start.ps1` |
   | macOS or Linux | `./start.sh` |

3. Open http://localhost:3000 and sign in with the password the script shows. To stop, run `docker compose down`. Your data is kept.

An ordinary laptop is enough, ideally with 16 GB of memory; 8 GB is tight. The first words take several seconds without a
graphics card. For harder work, add a Claude or Gemini key to `.env` and run the script again.

On Linux, Ollama must also listen on the Docker bridge: set `OLLAMA_HOST=0.0.0.0` for its
service and keep port 11434 closed to your network in the firewall.

## Use it on your phone

The phone is the screen; your computer still does the work, so it must be on and awake.

1. Install [Tailscale](https://tailscale.com/download) on the computer and the phone, signed in to the same account.
2. On the computer, run `tailscale serve --bg 3000`.
3. Open the `https://...ts.net` address it prints on the phone and sign in.
4. Add it to the home screen: Share, then Add to Home Screen (iPhone), or the menu, then Install or Add to Home screen (Android).

Replies carry on if the phone locks or loses signal, and appear when you return. Do not use Tailscale Funnel or open port
3000 to the internet: one password is not enough protection for client records.

## Run it without Docker


```sh
cd backend && uv sync && uv run uvicorn app.main:app --port 8000
cd frontend && npm ci && FRANKLIN_PASSWORD=choose-one npm run dev
```

`run_python` is offered only when `FRANKLIN_SANDBOX_URL` is set. Do not run `sandbox/server.py` outside its container:
the container is the isolation.

## How a message is handled

1. **Router** (`backend/app/routing.py`). Local-Only conversations use the local model and nothing else. Otherwise, text with
   a Ghana Card or SSNIT number stays local unless you pick a cloud model yourself, routine requests go local, and complex
   or long ones go to Claude or Gemini. If a model fails before it has said anything, the next one is tried. The reply footer
   says which model answered and why.
2. **Tools** (`backend/app/tools.py`). The local model is shown only the tools a request calls for, because reading all of
   them takes a laptop minutes. The model calls tested functions for valuations, DCF, WACC, VAT and stamp duty, searches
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

## Is the model good enough?

`backend/scripts/check_model.py` gives a running FrankLIN jobs with known answers and reports what it got right and how
long it took. Run it after changing model. With the Docker setup the API is not published, so run it inside:

```sh
docker compose exec api .venv/bin/python scripts/check_model.py
```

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
