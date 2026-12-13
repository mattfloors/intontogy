# 0008 Authentication and roles

## Decision

- **Keycloak issues, the backend verifies.** The UI signs in with the OIDC authorization code flow and PKCE (public client, no secret). The backend accepts only bearer access tokens and checks signature (keys fetched from the realm's JWKS URL and cached), issuer, audience (`easy-api`, added by a Keycloak audience mapper) and expiry. Only asymmetric algorithms are accepted, so `none` and HMAC-with-the-public-key tokens fail (both tested).
- **Roles** are Keycloak realm roles: `viewer` < `data-editor` < `ontology-admin` (each implies the ones below). Ontology changes need admin, instance and link changes need editor, reads need any of the three.
- **Sites**: optional `site:<id>` roles restrict a user to those sites; none means all sites.
- **Default deny.** One policy function (`auth.required_role`) maps method and path to a role; an unknown path is refused, and a test checks that every registered route has a policy. It is applied as a global dependency, so a new route cannot be forgotten open.
- **Audit actor** is the token's `preferred_username`, carried in a context variable that `audit.record` reads. Writes that are refused (401/403) write nothing, as with any failed request.
- **Development switch** `EASY_AUTH=off` (and `VITE_AUTH=off`) makes everyone an admin named `dev`. It is explicit, logs a warning, and is not the default: without `EASY_OIDC_ISSUER` the backend refuses to start.
- The realm file `deploy/keycloak/easy-realm.json` has three throwaway users and is for development only.

## Limits

- Per-site rules are coarse (all or listed sites, same role everywhere). Per-site roles can come later without changing the token format.
- Keycloak groups and Active Directory federation are not set up; that is Keycloak configuration at the pilot, not code.
- The realm import has not been run against a real Keycloak yet: the backend logic is tested with locally signed tokens, the realm file and the UI sign-in are not.
- Tokens are kept in `sessionStorage` by the OIDC library; a refresh token renews them silently.
