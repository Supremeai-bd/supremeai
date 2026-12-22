# Google OAuth / sign-in setup — SupremeAI internal browser

## Why Google sign-in shows "Access blocked: Authorisation error / Error 400: invalid_request"

That error comes from **Google**, not from our frontend. It means the OAuth app the
internal browser points at is not in a state Google's OAuth 2.0 policy accepts. The
common causes, in order of likelihood:

1. **OAuth consent screen** is not saved / is still in "testing" mode with the user
   not added as a test user.
2. **Unverified sensitive scopes.** `gmail.readonly` is a sensitive scope. Google
   requires OAuth verification (and eventually security assessment) before an app can
   request it for normal users.
3. **Authorized origins / redirect URIs** in the OAuth client do not match the
   origin the internal browser runs on (e.g. a preview domain such as
   `supremeai-studio.pages.dev`, `tauri.localhost`, or a local URL).
4. The OAuth client and the Firebase web app are mismatched (wrong `client_id`) or the
   `firebase-applet-config.json` file is missing so GIS is used with an unset/wrong
   `VITE_GOOGLE_OAUTH_CLIENT_ID`.

## What the internal browser does on a sign-in click

- If **Firebase API key** is configured (`VITE_FIREBASE_API_KEY` or the private
  `firebase-applet-config.json`), it uses **Firebase Auth popup**
  (`signInWithPopup` with the Gmail scope).
- Otherwise it falls back to **Google Identity Services (GIS) token client** with
  `VITE_GOOGLE_OAUTH_CLIENT_ID`.
- Both render Google's own OAuth page. When Google blocks the app, that Google page
  is what the internal browser shows — the client cannot bypass it.

## Fix checklist (Google Cloud Console — do this before standard sign-in)

1. **Google Cloud Console → APIs & Services → OAuth consent screen**
   - Configure branding, scopes, test users.
   - Add the internal browser origin to the authorized origins for the OAuth client
     (add `tauri.localhost` / your preview domain / the real prod domain).
   - Add yourself (and your team) as **test users** while in testing mode.
   - After going beyond that — and for `gmail.readonly` — request **OAuth verification**.

2. **OAuth client** (APIs & Services → Credentials)
   - Add the **Authorized JavaScript origins** for every origin the app runs on
     (internal browser embedded origin + prod + preview domains).
   - Add the same for the **Authorized redirect URIs** if the app uses redirect flow.

3. **Config hygiene (client side)**
   - Firebase + Google OAuth are configured consistently. The private
     `firebase-applet-config.json` (never committed) holds real URLs; if you do not
     create it, use `VITE_GOOGLE_OAUTH_CLIENT_ID` (GIS) or `VITE_FIREBASE_API_KEY`
     (Firebase popup) in your environment — both are honored.
   - Do **not** commit real config files — see `ops/ci/repo_sync_manifest.yml` (Zone 1).

4. **Internal browser**
   - Let popups/iframes for the configured origins open (the internal browser does not
     render Google OAuth pages unless the origin is authorized and frames are allowed
     — see `public-mirror/public/_headers` and `src-tauri/tauri.conf.json` CSP).
   - If `signInWithPopup` is blocked by the browser/OS in the Tauri or embedded
     context, GIS (`VITE_GOOGLE_OAUTH_CLIENT_ID`) is the fallback path; Firebase popup
     requires popups to be allowed.

## Files involved

- `public-mirror/src/services/gmailOAuthService.ts` — the sign-in flow (Firebase popup
  + GIS fallback + error mapping).
- `public-mirror/src/components/inbox/UniversalInboxPanel.tsx` — UI + error display.
- `public-mirror/public/_headers` and `public-mirror/src-tauri/tauri.conf.json` — CSP
  that permits Google domains.
- `firebase-applet-config.json` (not committed) / `VITE_FIREBASE_API_KEY` or
  `VITE_GOOGLE_OAUTH_CLIENT_ID` — the actual client configuration.

## Honest scope

The repo can only do the client side: keep the sign-in flow honest, fail clearly with
the real reason, and keep the config path resilient when the private file is missing.
The "Access blocked" fix lives in Google Cloud Console (steps 1–3).
