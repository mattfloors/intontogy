# easy-app

Web application to model an industrial ontology (assets, documents, processes) and manage its instances.
See [docs/architecture.md](docs/architecture.md) and [docs/adr](docs/adr).

## Layout

| Folder | Content |
|---|---|
| `frontend/` | React + Vite + IBM Carbon application |
| `backend/` | FastAPI service (ontology, instances, SHACL validation) |
| `ontology/` | Core ontology and shapes (Turtle) |
| `connectors/` | Maximo, SAP, IFC (later phases) |
| `deploy/` | Docker Compose stack |
| `docs/` | Architecture and decision records |

## Quick start

One script starts and stops everything (Fuseki, Keycloak, backend, frontend):

```bash
./dev.sh start              # full stack with login: open http://localhost:5173
./dev.sh start --no-auth    # without Keycloak: everybody is a dev admin (lighter, quicker)
./dev.sh start --memory     # without Fuseki: data is kept in memory and lost on restart
./dev.sh status             # what is up
./dev.sh logs [service]     # follow logs: fuseki, keycloak, backend, frontend
./dev.sh stop               # stop what the script started
```

Options combine (`./dev.sh start --no-auth --memory --open`; `--open` also opens the browser). It waits until each service answers, skips the ones already running, and writes logs and pids to `.dev/`. With login on, sign in as `admin/admin`, `editor/editor` or `viewer/viewer` (development users only). Install paths default to `~/fuseki` and `~/keycloak` and can be overridden with `FUSEKI_HOME`, `KEYCLOAK_HOME` and `JAVA_HOME`. The sections below explain each piece, for setting it up the first time.

Two browser test suites exist (see below): `npm run e2e` (self-contained) and `npm run e2e:login`, which needs `./dev.sh start` running and checks the real Keycloak sign-in and the three roles.

## Fuseki without Docker (older Macs)

Fuseki is a plain Java program. On macOS 12 Colima cannot start (it needs QEMU, which needs Xcode 15 to build) and `brew install openjdk` compiles from source, so download a prebuilt Temurin 21 JRE and Apache Jena Fuseki 6.2.0 instead and unpack them under `~/fuseki`.

```bash
export JAVA_HOME="$HOME/fuseki/jdk-21.0.13+9-jre/Contents/Home"
export PATH="$JAVA_HOME/bin:$PATH"
cd ~/fuseki/apache-jena-fuseki-6.2.0 && mkdir -p databases
FUSEKI_BASE=. ./fuseki-server --config=<repo>/deploy/fuseki/config.ttl
curl http://localhost:3030/\$/ping           # in another terminal: answers with a timestamp
```

Data lives in `databases/easy` and survives restarts.

## Docker (newer machines, servers)

`deploy/docker-compose.yml` runs Fuseki (built from `deploy/fuseki`), Postgres and Keycloak, all bound to localhost.

```bash
docker compose -f deploy/docker-compose.yml up -d --build fuseki
```

Start only `fuseki` for now: Postgres and Keycloak are not used by the code yet. On a small VM (Colima) 4 GB is enough for Fuseki alone.

## Login and roles (Keycloak)

The backend only verifies tokens signed by Keycloak (OpenID Connect); the UI signs in with the authorization code flow and PKCE. Roles are Keycloak realm roles:

| Role | Can |
|---|---|
| `viewer` | read ontology and data |
| `data-editor` | also create, edit and delete instances and links |
| `ontology-admin` | also edit and publish the ontology |
| `site:<id>` (optional) | limit the user to that site; without any `site:` role a user sees every site |

Authorization is default-deny: a route without an explicit policy in `backend/app/auth.py` is refused.

`deploy/keycloak/easy-realm.json` defines the realm `easy`, the web client and three **development-only** users (`admin`/`admin`, `editor`/`editor`, `viewer`/`viewer`). Never use that file in production.

> **Security note.** The three users have passwords equal to their usernames, and the file is committed to the repository, so anyone can read them. The same applies to the Keycloak bootstrap admin (`admin`/`admin`) in the command below. For any shared or production instance, create a separate realm: no preset users (or users with `"temporary": true` passwords), strong secrets passed through environment variables rather than committed, and the web client's redirect URIs and web origins restricted to your real hostnames.

Run Keycloak without Docker (needs Java 21; the JRE under `~/fuseki` works):

```bash
mkdir -p ~/keycloak && cd ~/keycloak
curl -LO https://github.com/keycloak/keycloak/releases/download/26.0.8/keycloak-26.0.8.zip
unzip keycloak-26.0.8.zip && cd keycloak-26.0.8
mkdir -p data/import && cp <repo>/deploy/keycloak/easy-realm.json data/import/

export JAVA_HOME="$HOME/fuseki/jdk-21.0.13+9-jre/Contents/Home" PATH="$JAVA_HOME/bin:$PATH"
KC_BOOTSTRAP_ADMIN_USERNAME=admin KC_BOOTSTRAP_ADMIN_PASSWORD=admin bin/kc.sh start-dev --import-realm
```

It listens on http://localhost:8080 (admin console: user `admin`, password `admin`). It needs about 1 GB of memory, so stop it when you are not working.

Start the backend with the realm's address, then the frontend:

```bash
EASY_AUTH=oidc EASY_OIDC_ISSUER=http://localhost:8080/realms/easy \
EASY_STORE=fuseki FUSEKI_URL=http://localhost:3030/easy \
  .venv/bin/uvicorn app.main:app --reload
```

Without `EASY_OIDC_ISSUER` the backend refuses to start. For quick development without Keycloak, start the backend with `EASY_AUTH=off` (everybody is a `dev` admin; it logs a warning) and the frontend with `VITE_AUTH=off npm run dev`. Never run a shared or production instance that way.

Settings: `EASY_OIDC_ISSUER`, `EASY_OIDC_AUDIENCE` (default `easy-api`), `EASY_OIDC_JWKS_URL` (default `<issuer>/protocol/openid-connect/certs`) on the backend; `VITE_OIDC_AUTHORITY`, `VITE_OIDC_CLIENT_ID` on the frontend.

## Actions

An action is a guided change made of several steps that all happen or none do, for example "Replace pump": create the new pump, link it to its area, mark the old one decommissioned.

- **Define** (ontology admin, **Actions** page → New action type): parameters the user fills in (a value, or an existing instance), conditions that must hold, and steps. Save it to the draft, then **Review and publish**.
- **Run** (anyone with the required role, **Actions** page): pick the action, fill the form, **Preview** shows exactly what would change without changing anything, **Run** applies it. Each change appears in the instances' history as usual, plus one "Action" entry. Steps: create, change or delete an instance, create or delete a link, and copy or move the links of one instance to another.

See `docs/adr/0012-action-types.md` for what steps and conditions can do, and what they cannot yet.

## Excel import and export

On the **Instances** page, choose a class: **Download template** gives an empty workbook with one column per attribute, **Export data** the current instances. Fill or edit it, then **Check file** and **Import**. Rows with an `Instance ID` update that instance, rows without one create a new one, and an empty cell means "no value". If any row has an error nothing is imported and every error is listed with its row number. Columns starting with `→` are relations: list the targets by their identifier attribute (the one flagged in the editor, otherwise the first; for Maximo data, the Maximo ID) separated by `;`, and the targets must already exist. Limits: 10 MB and 5,000 rows per file.

## Maximo connector

Read-only import of locations, assets (with their classifications) and work orders. It runs on fictitious sample data in `connectors/maximo/sample/` until real exports exist; see `connectors/maximo/README.md` for the file shapes.

1. Sign in as an ontology admin, open **Maximo** and click **Prepare ontology**: it adds the needed classes to the draft.
2. In **Ontology**, review and publish the draft.
3. Back in **Maximo**, choose the Maximo site (`PLANT1` in the sample), click **Preview** to see exactly what would change without changing anything, then **Import**. Run it again any time: only what changed in Maximo is updated, and nothing is ever deleted.

To use other data, put `locations.json`, `classifications.json`, `assets.json` and `workorders.json` in a folder and start the backend with `EASY_MAXIMO_DIR=<folder>`.

## Backend

```bash
cd backend
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"
.venv/bin/python -m pytest
```

Run it in memory (data is lost on restart) or on Fuseki. These two skip the login (`EASY_AUTH=off`); see above for the real thing:

```bash
EASY_AUTH=off .venv/bin/uvicorn app.main:app --reload                   # memory
EASY_AUTH=off EASY_STORE=fuseki FUSEKI_URL=http://localhost:3030/easy \
  .venv/bin/uvicorn app.main:app --reload                                # Fuseki
```

### Tests

Every service and API test runs against three stores: in memory, against an in-process fake of Fuseki (always), and against a real Fuseki (skipped when none is running).
With Fuseki up, `pytest` runs the real-server variants too, on the in-memory `/test` dataset (`FUSEKI_TEST_URL`, default `http://localhost:3030/test`). The tests wipe that dataset, so the URL must end in `/test`.

## End-to-end tests (browser)

```bash
cd frontend
npm run e2e          # or: npm run e2e:ui  for the interactive runner
```

Playwright drives the real UI in the Google Chrome installed on the machine (no browser download). It starts its own backend (port 8100, in-memory store, login off) and frontend (port 5199), so it never touches your development data and does not need Fuseki or Keycloak. It covers the ontology editor, publishing, instances, Excel import/export, version history, actions (including the editor) and the Maximo import. Tests run one at a time because the ontology draft is shared. The real Keycloak sign-in is covered by a separate suite, `npm run e2e:login` (start the full stack first with `./dev.sh start`; it only reads data).

## Frontend

```bash
cd frontend
npm install
npm run dev   # proxies /api to http://localhost:8000
```
