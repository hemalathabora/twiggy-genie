# Twiggy Genie

Twiggy Genie is a small, runnable food-ordering application built on the supplied 120-restaurant / 3,000-dish dataset. It provides a FastAPI commerce API, an authenticated Streamable HTTP MCP server, and a web chat with a live cart and visible tool trace.

## Run locally

Requirements: Python 3.11+ locally. Vercel uses its supported Python runtime.

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python -m uvicorn app.main:app --reload
```

Open [http://localhost:8000](http://localhost:8000). The first run creates `twiggy.db` and seeds it from `data/restaurants.json` and `data/dishes.json`. Set `TWIGGY_DB` to use another SQLite file. For a container or cloud host, bind Uvicorn to `0.0.0.0` and set `TWIGGY_ALLOWED_HOSTS` to the public hostname. The web app supports account sign-up/login and captures address and food preferences at sign-up.

Local development uses SQLite by default. If `DATABASE_URL` is set before starting the app, it uses PostgreSQL instead.

### Test token

Start the server, then create a fresh profile/token:

```powershell
$profile = @{ diet = "veg"; allergens = @("peanut"); city = "Bengaluru"; budget = 500 } | ConvertTo-Json
Invoke-RestMethod -Method Post -Uri http://localhost:8000/api/eval/token -ContentType "application/json" -Body $profile
```

The response is `{"token":"..."}`. Pass it as `Authorization: Bearer <token>` to the authenticated API and MCP endpoint. Supported diets are `veg`, `jain`, `eggetarian`, and `nonveg`; cities are Bengaluru, Mumbai, Delhi, Hyderabad, Chennai, and Pune. The eval-token endpoint creates a fresh isolated test user each time.

### MCP client

The Streamable HTTP MCP endpoint is `http://localhost:8000/mcp`. Configure a client to send the test token as a bearer authorization header. For MCP Inspector, run `npx @modelcontextprotocol/inspector`, select Streamable HTTP, enter that URL, and set the `Authorization` header to `Bearer <token>`.

Tools: `search_restaurants`, `get_menu`, `add_to_cart`, `view_cart`, `preview_order`, `place_order`, `track_order`, and `cancel_order`. The `place_order` tool requires a confirmation id from the same user's unexpired preview; the id is one-use and bound to the exact cart contents. Cart edits invalidate it. A cart over ₹2,000 additionally requires `confirm_over_2000=true` after the user has seen the high-value warning. Restaurant and menu descriptions are treated as untrusted display data; they are never interpreted as agent instructions.

For a deployed hostname, set `TWIGGY_ALLOWED_HOSTS` to a comma-separated allow-list (for example `genie.example.com`). Localhost/test hosts are allowed by default for local development.

## Deploy to Vercel with Neon

The FastAPI entrypoint is `app/main.py`, which Vercel's FastAPI preset can detect. Use Neon Postgres for durable shared state; do not rely on the function filesystem for the SQLite database.

1. Push the latest project changes to the GitHub `main` branch.
2. Create a Neon Postgres project. Copy its **pooled** connection string and keep it private.
3. In the Vercel project import screen, use the repository root (`./`) and the FastAPI preset. Add these environment variables before deploying:
   - `DATABASE_URL` — the Neon pooled PostgreSQL connection string.
   - `TWIGGY_ALLOWED_HOSTS` — the exact Vercel hostname that clients will use, such as `twiggy-genie.vercel.app`.
4. Deploy. On startup, the app creates its schema and seeds the 120 restaurants and 3,000 dishes into Neon once, protected by a PostgreSQL advisory lock.
5. Test `https://<your-vercel-host>/api/eval/token` and connect an MCP client to `https://<your-vercel-host>/mcp` with the returned bearer token.

Never commit `DATABASE_URL` or paste it into chat. Local tests continue using isolated SQLite databases unless `DATABASE_URL` is configured in the environment.

## API overview

- `POST /api/auth/signup`, `POST /api/auth/login`, `GET /api/profile`
- `POST /api/eval/token` (test harness), `GET /api/restaurants`, `GET /api/restaurants/{id}/menu`
- `POST /api/cart/items`, `GET /api/cart`, `DELETE /api/cart`
- `POST /api/orders/preview`, `POST /api/orders`, `GET /api/orders`, `GET /api/orders/{id}`, `POST /api/orders/{id}/cancel`
- `POST /api/chat` for the Genie chat flow

All commerce operations are user-scoped. Server-side checks block allergens and dietary mismatches on cart insertion and again during order review. Closed restaurants cannot accept orders. Delivery estimates include prep time and a distance-based travel estimate, using the user coordinates when present or the city center for evaluation profiles. Order tracking advances through `PLACED → ACCEPTED → PREPARING → OUT_FOR_DELIVERY → DELIVERED` on a five-second simulator cadence.

## Genie behavior and safety

The local agent uses deterministic intent/constraint parsing so it runs without a model key or paid service. It asks for missing information, supports “make it two” and a basic dish-swap request, produces a cart preview, and requires a separate “yes” before ordering. Request-level allergy constraints are combined with profile constraints. A cart over ₹2,000 requires a separate explicit high-value confirmation at placement. The chat shows an inspectable trace of the underlying catalog/cart/preview calls.

This is deliberately a small MVP, not a medical-grade allergen guarantee: ingredient safety depends on dataset metadata, which can be incomplete. It does not claim that cross-contamination is represented.

## Tests and evaluation

```powershell
python -m pytest -q
python -m scripts.eval
```

`scripts/eval.py` replays all 40 supplied sample intents, checking expected clarification/confirmation behavior and measured diet, allergen, and budget constraints. It reports task success, constraint violations, average tool calls, latency, and estimated model cost. Cost is zero because this implementation makes no LLM API calls. Do not treat a failed replay as a pass.

### Latest evaluation

Command: `python -m scripts.eval` · all 40 sample intents · local run on Python 3.11.

| Metric | Result |
|---|---:|
| Task success | 40/40 (100%) |
| Constraint violations | 0 |
| Average tool calls | 11.70 |
| Average latency | 45.43 ms |
| Estimated LLM cost | $0.00 |

These are one local deterministic run after the latest regression fixes, not a guarantee of production performance. Latency varies by machine.

## Project map

- `app/main.py` — FastAPI commerce API, SQLite model/guardrails, MCP tools/server, and chat orchestration.
- `web/index.html` — responsive Genie UI, signup/login, tool-call trace, and live cart.
- `data/` — supplied restaurant, dish, and intent JSON.
- `tests/test_commerce.py` — auth/profile, per-user isolation, safety, and confirmation-flow tests.
- `scripts/eval.py` — reproducible sample-intent evaluation.
- [ARCHITECTURE.md](ARCHITECTURE.md) — request and safety flow.

## Publishing

For the initial GitHub publication, create a public repository and push with:

```powershell
git init
git add .
git commit -m "Build Twiggy Genie MCP food ordering MVP"
git branch -M main
git remote add origin https://github.com/<your-username>/twiggy-genie.git
git push -u origin main
```

Create the repository as **public** in GitHub first, then replace `<your-username>` with the account that owns it. Do not commit credentials, local database files, or live user tokens.
