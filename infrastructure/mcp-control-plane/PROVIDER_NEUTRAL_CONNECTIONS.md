# Provider-neutral MCP connections

SupremeAI exposes one provider-neutral MCP endpoint. Customers may connect any MCP-compatible AI client; the server does not assume Claude, Cursor, or a specific vendor.

## Name-only authentication (default)

Owner directive 2026-12-11: **the URL + the client name is the authentication.**
If the registry (the database) has an `active` row for that exact name, its role
applies — no token, no header, no approval round-trip.

```text
https://<MCP_HOST>/mcp?client=<client-name>        # streamable HTTP
https://<MCP_HOST>/mcp/<client-name>               # stable path
https://<MCP_HOST>/sse?client=<client-name>        # legacy SSE
```

| DB row (`mcp_clients`) | Result |
| :--- | :--- |
| `active` + `viewer` / `agent` | **Authenticated by name** — the row's role and scopes apply |
| `active` + `admin` / `supremeadmin` | `403 simple_auth_credential_required` — privileged roles are never granted by name; send the client credential or a current `x-mcp-totp` code |
| `pending` / `suspended` / `revoked` / `expired` | `401 simple_auth_inactive_name` |
| no durable row (guest/`named_*` rows do not count) | `401 simple_auth_unknown_name` |

Where the names are read from (the one thing that breaks it silently):

* The Tower reads the **Supabase `mcp_clients` table** only when
  `MCP_CLIENT_REGISTRY_BACKEND=supabase` is set on the service (it is set in
  `render.yaml`; confirm it in the Render Environment tab). Otherwise it reads the
  Upstash-backed registry, and a row inserted in the DB is invisible — the name
  answers `401 simple_auth_unknown_name` despite existing.
* Check the boot log line `[simple-auth] registry source = supabase:mcp_clients
  (clients=N)`; `N` must be ≥ 1. A warning line at boot names the wrong store.
* Fastest way to add a name without the API:
  `core/database/supabase/mcp_clients_add_name.sql` (one `INSERT`, name + role).
* A hand-inserted row may leave `provider` / `protocol` / `token_hash` /
  timestamps NULL, and `tenant_id` NULL — all four are tolerated now. An
  unrecognised `role` or `status` value is quarantined as `pending` (visible, but
  never usable), never coerced upward.

Notes:

* Rows created with `POST /clients` start `pending` → activate with
  `PATCH /clients/<id> {"status":"active"}` (or `POST /clients/<id>/approve`).
* A row carrying only `name` + `role` is enough: empty `scopes` fall back to the
  role's canonical set (see `effectiveClientScopes`).
* `GET /auth` publishes this contract as JSON for any agent that can only read URLs.
* `MCP_SIMPLE_AUTH=false` restores strict token-only authentication.

## Admin flow

1. Create a client in the admin dashboard or `POST /clients`.
2. Set a descriptive `provider` value such as `generic`, `claude`, `cursor`, `openai`, `gemini`, or an internal client name.
3. Choose a protocol supported by the client: `streamable-http`, `sse`, `stdio`, or `custom`.
4. Start with `viewer` and read-only scopes.
5. Share the one-time bearer token through a secure channel.
6. Promote to `agent` or `admin` only when the customer explicitly needs those capabilities.
7. Revoke, rotate, expire, and audit every client from the admin control plane.

Provider labels are metadata only. Authorization is determined by the issued token, role, scopes, tenant policy, approval policy, and service health—not by the provider name supplied by a client.

## Client contract

Any MCP-compatible client should connect to the same endpoint with:

```text
Authorization: Bearer <admin-issued-token>
```

The default role is viewer. Write, destructive, and administrative operations require explicit role and scope grants plus the normal approval policy.

## Remote Streamable HTTP setup

Use the deployed MCP endpoint, not the health endpoint:

```text
https://<MCP_HOST>/mcp
```

Create a client token as an administrator:

```bash
curl -X POST "https://<MCP_HOST>/clients" \
  -H "Authorization: Bearer $MCP_ADMIN_KEY" \
  -H "Content-Type: application/json" \
  -d '{
    "name": "External AI Assistant",
    "provider": "generic",
    "protocol": "streamable-http",
    "role": "viewer"
  }'
```

The response contains a one-time `token`. Store it in the AI client's secret configuration; do not commit it to Git, expose it in a URL, or paste it into prompts.

Generic client configuration:

```json
{
  "mcpServers": {
    "supremeai-control-tower": {
      "url": "https://<MCP_HOST>/mcp",
      "headers": {
        "Authorization": "Bearer mcp_<CLIENT_TOKEN>"
      }
    }
  }
}
```

## Local stdio setup

For clients running on the same machine as this repository:

```json
{
  "mcpServers": {
    "supremeai-control-tower": {
      "command": "node",
      "args": ["/absolute/path/to/infrastructure/mcp-control-plane/dist/index.js"],
      "env": {
        "MCP_TRANSPORT": "stdio",
        "MCP_VIEWER_KEY": "<LOCAL_VIEWER_KEY>"
      }
    }
  }
}
```

Build the server before using the stdio configuration:

```bash
cd infrastructure/mcp-control-plane
npm install
npm run build
```

## Lifecycle operations

List clients without exposing token material:

```bash
curl -H "Authorization: Bearer $MCP_ADMIN_KEY" \
  "https://<MCP_HOST>/clients"
```

Rotate a token after suspected exposure:

```bash
curl -X POST \
  -H "Authorization: Bearer $MCP_ADMIN_KEY" \
  "https://<MCP_HOST>/clients/<CLIENT_ID>/rotate"
```

Revoke a client immediately:

```bash
curl -X DELETE \
  -H "Authorization: Bearer $MCP_ADMIN_KEY" \
  "https://<MCP_HOST>/clients/<CLIENT_ID>"
```

Verify the server before connecting an AI client:

```bash
curl "https://<MCP_HOST>/health"
curl -H "Authorization: Bearer $CLIENT_TOKEN" \
  "https://<MCP_HOST>/mcp"
```

A production deployment must define `MCP_ADMIN_KEY` or `MCP_API_KEY`. For safer separation of duties, define dedicated `MCP_VIEWER_KEY` and `MCP_AGENT_KEY`, and issue external clients through the admin-protected `/clients` endpoint.

## Role guidance

- `viewer`: health, system, and audit read access.
- `agent`: viewer access plus approved tool execution and approval requests.
- `admin`: client lifecycle, approvals, and emergency controls.

Provider names such as `claude`, `cursor`, `openai`, and `gemini` are labels only. Never use the provider field as an authorization mechanism.
