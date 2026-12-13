# 0003 - Stack and repository layout

Status: accepted

## Decision
- Monorepo: `frontend/` (React, Vite, IBM Carbon, TanStack Query, React Router, Cytoscape.js), `backend/` (FastAPI), `ontology/`, `connectors/`, `deploy/`, `docs/`.
- Python backend for rdflib, pySHACL, IfcOpenShell and LLM clients; the frontend is a static single-page app.
- PostgreSQL for operational state (audit, versions, jobs); Fuseki for ontology and instances.
- Keycloak for auth; roles `ontology-admin`, `data-editor`, `viewer`; local users first, AD federation at pilot.
- One installation per customer; sites are named graphs.
- Code, API, URIs, docs and default UI language are English; Italian is an i18n option.
- Tests: pytest (with competency questions as SPARQL) and Playwright.

## Frontend choice
Initially Nuxt + PrimeVue; replaced before any code depended on it by React + Carbon. Carbon is React-first (Vue support is community-only), is Apache 2.0, ships DataTable and TreeView, and matches the Maximo UI the pilot already uses. Vite instead of Next.js: the app is authenticated and internal, so SSR adds nothing, and a static build avoids running a Node server in every on-premise installation.

## Consequences
Two languages in the team. Development runs entirely in Docker Compose.
