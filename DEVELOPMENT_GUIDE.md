# InsureFlow – Local Development Guide (Windows + VS Code, no Docker)

Everything here runs natively on Windows: Python, Node, PostgreSQL and RabbitMQ as normal Windows programs and services. Docker is optional and only described in DEPLOYMENT_GUIDE.md.

**Time needed:** about 45 minutes the first time (mostly installers), then 1 minute to start everything.

---

## 1. Install the tools (once)

Open **PowerShell** (normal user) and run:

```powershell
Set-ExecutionPolicy -Scope CurrentUser RemoteSigned      # lets you run the project's .ps1 scripts
winget install -e --id Python.Python.3.12
winget install -e --id Git.Git
winget install -e --id Microsoft.VisualStudioCode
winget install -e --id CoreyButler.NVMforWindows
```

Close and reopen PowerShell, then:

```powershell
nvm install 22
nvm use 22
```

Next, install the database and the message broker:

| Tool | How | Notes |
|---|---|---|
| **PostgreSQL 16 or 17** | Installer from postgresql.org (EDB) | Keep port **5432**. Remember the `postgres` password you choose. Tick *Command Line Tools*. |
| **Erlang/OTP** | Installer from erlang.org | Choose the version RabbitMQ's "Erlang version requirements" page lists for your RabbitMQ version. Install it **before** RabbitMQ. |
| **RabbitMQ** | Windows installer from rabbitmq.com | Installs a Windows service on port 5672. |

Then enable the RabbitMQ web UI. From the Start menu, open **"RabbitMQ Command Prompt (sbin dir)"** and run:

```bat
rabbitmq-plugins enable rabbitmq_management
```

**Optional but recommended:** open PowerShell **as Administrator** once and enable long paths, which some `node_modules` folders need:

```powershell
New-ItemProperty -Path "HKLM:\SYSTEM\CurrentControlSet\Control\FileSystem" -Name LongPathsEnabled -Value 1 -PropertyType DWORD -Force
```

**Check your machine:**

```powershell
cd C:\path\to\insureflow
.\scripts\check-env.ps1
```

Fix every `FAIL` line before going on. Warnings about ports in use are fine if InsureFlow is already running.

## 2. Open the project in VS Code

```powershell
cd C:\path\to\insureflow
code .
```

Accept **"Install recommended extensions"** when VS Code asks. The list is in `.vscode/extensions.json`.

## 3. One-time project setup

```powershell
.\scripts\setup.ps1
```

What the script does (it is safe to re-run; it never drops data or overwrites your `.env` files):

1. Creates `.venv` (Python 3.12) and installs every service's `requirements.txt` plus the dev tools.
2. Runs `npm ci` for both portals.
3. Runs `python scripts\devtool.py init-env`, which:
   - writes `backend\<service>\.env` from each `.env.example`, filling in freshly generated passwords and secrets;
   - creates the JWT signing keys in `var\keys\`;
   - prints the exact `rabbitmqctl add_user ...` command you need in step 4.
4. Runs `devtool.py setup-db`. **It asks for your `postgres` password**, then creates one database role and one database per service (`auth_db`, `policy_db`, ...), plus matching `*_test` databases for the tests. Each role can connect only to its own databases.
5. Runs Alembic migrations for all 10 services.
6. Seeds data:
   - 4 synthetic health plans with illustrative rates;
   - dated GST settings;
   - demo accounts. Their random passwords are written to **`var\demo-credentials.txt`**.

The secrets live in `var\local-secrets.json` and the `.env` files, all of which are git-ignored.

In VS Code, press `Ctrl+Shift+P`, choose **Python: Select Interpreter**, and pick `.venv`.

## 4. Create the RabbitMQ user (once)

In **"RabbitMQ Command Prompt (sbin dir)"**, paste the `add_user` line that setup printed (it contains your generated password). Then run the rest:

```bat
rabbitmqctl add_vhost insureflow
rabbitmqctl add_user insureflow_app <password-printed-by-setup>
rabbitmqctl set_permissions -p insureflow insureflow_app ".*" ".*" ".*"
rabbitmqctl set_user_tags insureflow_app management
```

If you lost the printed line, run `.\.venv\Scripts\python scripts\devtool.py init-env` again. It keeps the existing files and prints the command again.

Verify the whole setup:

```powershell
.\.venv\Scripts\python scripts\devtool.py check
```

Every line should say `[OK]`, including "RabbitMQ reachable".

## 5. Run everything

```powershell
.\scripts\start-all.ps1 -Frontend
```

- Starts the gateway and the 10 services in the background with auto-reload. Logs go to `var\logs\<service>.log` and `.err.log`.
- `-Frontend` also opens two windows running the Vite dev servers.
- At the end it prints a health table, which should show 11 × `[UP]`.

| Open | URL |
|---|---|
| Client Portal | http://localhost:5173 |
| Admin Portal | http://localhost:5174 |
| API Gateway docs list | http://localhost:8000/api-docs |
| Swagger UI for one service | http://localhost:8005/docs (policy), 8001 (auth), … |
| RabbitMQ UI | http://localhost:15672 (log in as `insureflow_app`) |

**Sign in.** Demo staff accounts are in `var\demo-credentials.txt`: super admin, admin, underwriter and claims officer. You can also register a new customer in the Client Portal.

**Stop everything:**

```powershell
.\scripts\stop-all.ps1        # stops only the processes start-all started
```

**Other useful commands:**

```powershell
.\scripts\status.ps1                                  # health of every service
.\scripts\start-all.ps1 -Windows                      # one visible window per service instead of background
.\scripts\start-all.ps1 -Only api-gateway,auth-service,product-service   # a subset
.\scripts\start-all.ps1 -NoReload                     # lower CPU usage
```

**Run one service by hand** (for example while debugging):

```powershell
.\.venv\Scripts\Activate.ps1
uvicorn policy_service.main:create_application --factory --app-dir backend/policy-service --port 8005 --reload
```

> The spec's example `uvicorn backend.auth_service.main:app` cannot work with hyphenated folders. Each service exposes an app *factory*, hence `--factory --app-dir` (ADR-008).

**Run a portal by hand:**

```powershell
cd frontend\client-portal; npm run dev      # http://localhost:5173
cd frontend\admin-portal;  npm run dev      # http://localhost:5174
```

The portals call `/api/...` on their own origin, and Vite proxies that to the gateway on port 8000. No CORS setup is needed in development.

**AI assistant knowledge base.** assistant-service now has its own database (`assistant_db`, ADR-017). If you set up InsureFlow before
this change, run once: `devtool.py setup-db` (asks for the postgres password), `devtool.py init-env --service assistant-service --force`
(rewrites only the assistant `.env`; keep a copy of any Azure settings you added), then `devtool.py migrate --service assistant-service`.
It runs without Azure (local files, keyword search, quoted answers); see [RAG_IMPLEMENTATION.md](RAG_IMPLEMENTATION.md) to add Azure.

**Microsoft Foundry and Azure Blob Storage (ADR-018).** Nothing changes for local development until you set them:
- Apply the new migrations once: `.\.venv\Scripts\python scripts\devtool.py migrate` (assistant 0002, document 0002; both additive).
- Install the new Python dependency (`defusedxml`, for Word files): `.\.venv\Scripts\pip install -r backend\assistant-service\requirements.txt`.
- **Use your gpt-oss-20b deployment:** add to `backend\assistant-service\.env` (git-ignored) - not to `.env.example`:
  ```
  LLM_PROVIDER=microsoft_foundry
  FOUNDRY_ENDPOINT=<Target URI from the Foundry deployment page>
  FOUNDRY_API_KEY=<key>
  FOUNDRY_MODEL_DEPLOYMENT=gpt-oss-20b
  FOUNDRY_EMBEDDING_DEPLOYMENT=text-embedding-3-large     # needed only with SEARCH_BACKEND=azure_search
  ```
  Then check it: `cd backend\assistant-service; ..\..\.venv\Scripts\python -m assistant_service.llm.probe`, and restart the service.
- **Switch document storage to Azure Blob:** in `backend\document-service\.env` set `STORAGE_PROVIDER=azure_blob` and either
  `AZURE_STORAGE_ACCOUNT_URL=https://<account>.blob.core.windows.net` (after `az login`, with the role *Storage Blob Data
  Contributor*) or, for a quick local test only, `AZURE_STORAGE_CONNECTION_STRING=...`. For the knowledge base set
  `KNOWLEDGE_STORAGE=azure_blob` in `backend\assistant-service\.env`. Switch back with `STORAGE_PROVIDER=local` /
  `KNOWLEDGE_STORAGE=local`. Files already stored locally are not copied to Azure automatically.
- **Try it:** Admin Portal > *AI Knowledge Base*: upload a PDF or .docx (audience *Staff only*, tick *Underwriter*); when it
  shows *Indexed*, sign in as the underwriter and open *AI Knowledge Assistant*: the answer cites document, page and version.
  The admin (not ticked) gets "I could not find sufficient information..."; customers never see STAFF documents.

## 6. Try the complete business flow

1. **Client Portal:** register, then go to *Profile & KYC*. Fill in the profile and an address, upload any small PDF as an ID document, and submit KYC.
2. *Premium calculator*: pick **FamilyShield Floater**, add members, calculate, then *Save quote and apply*. Fill in member names and dates of birth (ages must match the quote) and submit.
3. **Admin Portal:** sign in as the underwriter. Go to *Applications*, open the application, *Assign to me*, then *Approve*. Open the customer and *Verify KYC*.
4. **Client Portal:** the dashboard now shows *Pay now*. Use the mock gateway's *Pay successfully* button.
   - The payment is verified on the server, and the policy appears and becomes **Active**.
   - The PDF schedule appears under the policy.
   - Notifications appear under the bell icon.
   - Emails are saved as `.eml` files in `var\mail\`.
5. **Claims:** submit a claim with a PDF bill. In the Admin Portal, as the claims officer: assign to yourself, approve, initiate settlement, then record settlement.
6. **Admin Portal** as admin: check *Dashboard*, *Reports*, *Audit logs* and *Payments* (refunds).

**Or verify automatically, while everything is running:**

```powershell
.\.venv\Scripts\python scripts\smoke_test.py
```

It runs 12 checks through the gateway, from registration to policy PDF and notifications.

### 6a. AI claim assessment (ADR-019)

Every submitted claim is checked automatically: claims-service downloads the claim documents from document-service,
reads them, extracts the data, runs the policy checks and **proposes** APPROVE / PARTIAL (with amount) / REJECT /
NEED_INFO. The claims officer still makes every decision.

1. **Migrate** the claims database once: `cd backend\claims-service` then `..\..\.venv\Scripts\alembic upgrade head`.
   Install the new dependency: `..\..\.venv\Scripts\pip install -r requirements.txt` (adds `pypdf`).
2. **Model (optional but recommended):** copy the `FOUNDRY_*` lines from `backend\assistant-service\.env` into
   `backend\claims-service\.env` (same endpoint, key and deployment work). Without them the assessment runs in
   rules-only mode with LOW confidence. See `backend\claims-service\.env.example` for all settings.
3. **OCR (optional):** for scanned PDFs and phone photos set `OCR_PROVIDER=azure_document_intelligence` plus
   `AZURE_DOCUMENT_INTELLIGENCE_ENDPOINT` and `_KEY`. Without OCR those files are marked for the officer to read.
4. **Restart** policy-service, document-service and claims-service (they read `.env` at start). The claims log shows
   `AI claim assessment on (model=microsoft_foundry, ocr=..., worker=True)`.
5. **Try it:** in the Client Portal create a HOSPITALISATION claim; the form lists the documents needed. Upload a
   discharge summary, the final bill and the payment receipt as text PDFs. After a few seconds the Admin Portal claim
   page shows the **AI assessment** card (recommendation, amount, checks, deductions, documents read, risk flags).
   Leave out the receipt to see the automatic request to the customer.
6. **Turn it off** with `CLAIM_AI_ENABLED=false` (claims work exactly as before).

### 6b. AI KYC check (ADR-020)

Every KYC submission is checked automatically: customer-service reads the ID through document-service, checks the
document type, number format, last 4, name, date of birth, expiry and masking, looks for fraud signals, and **recommends**
VERIFY / NEEDS REVIEW / REJECT. Problems the customer can fix are sent back to them ("Resubmission required").
An underwriter still verifies or rejects every KYC.

1. **Migrate and install** once: `cd backend\customer-service`, then `..\..\.venv\Scripts\pip install -r requirements.txt`
   and `..\..\.venv\Scripts\alembic upgrade head`.
2. **Model:** copy the same `FOUNDRY_*` lines into `backend\customer-service\.env` (without them the check runs on rules only).
3. **Restart** customer-service and notification-service. The log shows `AI KYC check on (model=microsoft_foundry, ...)`.
4. **Fake sample IDs:** `.\.venv\Scripts\python scripts\make_kyc_samples.py --name "Your Name" --dob 1988-04-15`
   (name and date of birth exactly as on the profile). The script's help lists the "last 4" to type for each file.
5. **Try it:** Client Portal -> Profile & KYC -> submit `1-pan-ok.pdf` as PAN, last 4 `234X`. Admin Portal -> Customers ->
   the customer -> **AI KYC check** card (VERIFY, Fast track with a model). Then try `8-not-an-id.pdf` to see
   "Resubmission required" on the customer side.
6. **Turn it off** with `KYC_AI_ENABLED=false`.

## 7. Test, lint and type-check

```powershell
.\scripts\check-all.ps1          # everything CI runs; JUnit reports in reports\
```

Or run pieces:

```powershell
.\.venv\Scripts\python -m pytest                     # all 105 Python tests (unit, service, messaging, end-to-end)
cd backend\policy-service; ..\..\.venv\Scripts\python -m pytest     # one service
.\.venv\Scripts\python -m pytest tests\e2e           # end-to-end only
cd frontend\client-portal; npm run lint; npm run typecheck; npm test; npm run build
```

Tests use the `*_test` databases and refuse to run against anything else. Details are in TESTING_GUIDE.md.

**VS Code:**
- **Testing panel** (beaker icon) discovers all Python tests.
- **Vitest extension** runs the frontend tests.
- **Terminal → Run Task** has *start all*, *stop all*, *status*, *run all checks* and *smoke test*.

## 8. Debug in VS Code

1. Stop the background copy of the service you want to debug, so its port is free:
   - `.\scripts\stop-all.ps1`, then restart with `.\scripts\start-all.ps1 -Only ...` listing all the *other* services; or
   - stop everything and debug the whole backend.
2. **Run and Debug** (`Ctrl+Shift+D`): choose a service (for example *policy-service*) or **All backend**, set breakpoints, and press `F5`.
3. *pytest: current file* debugs the open test file.

## 9. Daily workflow

```powershell
git pull
.\scripts\setup.ps1 -SkipFrontend -SkipSeed     # picks up new dependencies and migrations
.\scripts\start-all.ps1 -Frontend
# ...work...
.\scripts\check-all.ps1
.\scripts\stop-all.ps1
```

New database changes: edit `models.py`, then run:

```powershell
cd backend\<service>
..\..\.venv\Scripts\python -m alembic revision --autogenerate -m "describe change"
```

Review the generated file, then run `.\scripts\migrate-all.ps1`.

## 10. Where things are

| Path | What |
|---|---|
| `backend\<service>\<pkg>\` | service code (config, models, schemas, service, routes, handlers, main) |
| `backend\<service>\migrations\` | Alembic migrations for that service's database only |
| `libs\insureflow-common\` | shared plumbing: security, events/outbox, bus, logging, errors, HTTP client |
| `frontend\client-portal`, `frontend\admin-portal` | the two React apps |
| `scripts\` | setup/start/stop/check (PowerShell), `devtool.py`, `smoke_test.py`, `gen_docs.py` |
| `specs\`, `context\`, `docs\adr\` | specifications, AI context, architecture decisions |
| `var\` (git-ignored) | keys, secrets, logs, uploaded documents, mock emails, demo credentials |

Problems? See TROUBLESHOOTING.md.
