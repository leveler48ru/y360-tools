# y360-tools — Yandex 360 administrator tools

A set of pure Python 3 scripts (standard library only) for managing a
Yandex 360 organization via REST API (Directory, Mail, Audit, Sessions,
Limits, Settings Hub) and SCIM.

## Contents

Changelog: see [CHANGELOG.md](CHANGELOG.md).

| File | Purpose |
|---|---|
| `y360_tui.py` | Text-mode console (ANSI terminal): users, account merge wizard (SCIM steps 0-7), departments, groups, mail, audit log, user sessions, org limits, settings-hub |
| `y360_gui.py` | The same functionality as a GUI (Tkinter, Windows/Linux/macOS). The API layer is reused from `y360_tui.py` — both files must sit side by side |
| `y360.env.example` | Configuration template |

## Setup

```bash
cp y360.env.example .env   # then fill in the values
```

- `Y360_ORG_ID` — numeric organization id
- `Y360_OAUTH_TOKEN` — OAuth token of an application with Directory/Mail permissions
- `Y360_SCIM_TOKEN` — SCIM connector Bearer token (`y0_...` format)
- `Y360_SCIM_DOMAIN_ID` — domain_id for the host `https://{domain_id}.scim-api.passport.yandex.net`
- optional: `Y360_V1_TOKEN` / `Y360_V2_TOKEN` (separate tokens for v1/v2), `Y360_TIMEOUT`

Tokens are read only from the environment / `.env`; on screen and in logs
they appear only in masked form like `y0_…abc`. `.env` never gets committed
to the repository.

## Getting the tokens

### 1. OAuth token (Directory / Mail / Audit / Statistics)

1. As the organization **admin or a manager role**, open
   [oauth.yandex.ru](https://oauth.yandex.ru) → create an app
   (“Яндекс 360 API” category). In **Доступ к данным / Data access** enable
   only what you need:

   | Section | Access names |
   |---|---|
   | Directory (users, departments, groups, domains) | `directory:read_users`, `directory:read_departments`, `directory:read_groups`, `directory:read_domains`, `directory:read_organization` (+ `directory:write_*` for changes) |
   | Mail settings | `ya360_admin:mail_read_user_settings`, `ya360_admin:mail_read_organization_settings`, `ya360_admin:mail_read_routing_rules` (+ `..._write_*`) |
   | Audit log | `ya360_security:read_auditlog` (+ `ya360_security:audit_log_mail`, `..._disk`) |
   | Sessions | `ya360_security:domain_sessions_read` (+ `..._write`) |
   | User/org statistics | `ya360_data:read_reports` |
   | Settings hub | `settings_hub:read_policies` (+ `..._write_policies`) |

2. Get the token. Two working routes:

   - **Browser (implicit):** open
     `https://oauth.yandex.ru/authorize?response_type=token&client_id=<ClientID>`
     while logged in as the admin account, copy `access_token` from the
     redirect URL. Note: Yandex does not store issued tokens — copy it
     immediately.
   - **Headless / no browser handover (device flow)** — works from a NAS
     or SSH session. Needs a non-public app with a `client_secret`:
     ```bash
     curl -s -X POST https://oauth.yandex.ru/device/code \
       -d client_id=<ClientID> -d client_secret=<SECRET>
     # -> {"device_code": "...", "user_code": "xxxxxx",
     #     "verification_url": "https://ya.ru/device"}   # lives 5 min
     # The user opens the URL and enters user_code AS THE ADMIN ACCOUNT.
     curl -s -X POST https://oauth.yandex.ru/token \
       -d client_id=<ClientID> -d client_secret=<SECRET> \
       -d grant_type=device_code -d code=<device_code>   # poll until 200
     # -> {"access_token": "...", "refresh_token": "..."}
     ```
     The exchange parameter is `code=` (not `device_code=`).

3. **Scopes are frozen at issuance.** If you add an access to the app
   later, `grant_type=refresh_token` still returns the old set — you must
   issue a fresh token (device/browser flow again).

4. Verify before putting it into `.env`:
   ```bash
   curl -s -H 'Authorization: OAuth <TOKEN>' https://login.yandex.ru/info?format=json | grep login
   curl -s -o /dev/null -w '%{http_code}\n' \
     -H 'Authorization: OAuth <TOKEN>' \
     'https://api360.yandex.net/directory/v1/org/<ORG_ID>/users?pageSize=1'   # expect 200
   ```
   A 403 “Проверьте права” means: wrong account approved the code, or the
   access is missing from the app.

   The token must be sent as `Authorization: OAuth <token>` (v1 host
   `api360.yandex.net`) — `Bearer` also works on `cloud-api.yandex.net`.

### 2. SCIM token (only for directory sync writes, merge wizard)

In the [admin console](https://admin.yandex.ru) → **Synchronization /
SCIM**: enable the connector, copy its generated token (`y0_...`) and the
`domain_id`. The API host is
`https://<domain_id>.scim-api.passport.yandex.net/v2/...` — note the
`/v2` prefix; without it even a live token returns 404. This token is a
different credential from the OAuth one and cannot be obtained via
oauth.yandex.ru.

### 3. Organization ID

In the admin console URL or via any Directory response; it is a plain
number (e.g. `1234567890`) used as `{org_id}` in all paths.

### Security notes

- Keep `.env` out of version control (this repo ships `y360.env.example`
  only), file mode `600`.
- The tools never print token values — only a mask like `y0_…abc`.
- Both consoles start in **read-only** mode; writes require `--write`
  plus per-step confirmation.

## Usage

```bash
python3 y360_tui.py --mock      # demo data of a fictional organization, no network access
python3 y360_tui.py --check     # print the masked configuration
python3 y360_tui.py             # read-only: GET only, writes are blocked
python3 y360_tui.py --write     # allow writes (every step asks for confirmation)
python3 y360_tui.py --selftest  # mock-based selftests, no TTY required

python y360_gui.py --mock       # GUI with demo data (Windows: the python.org build already includes Tcl/Tk)
```

TUI controls: arrow keys / `j` `k`, digits 1–9 for quick selection,
Enter to open, Backspace or `x` to go back, `q` to quit.

Requires Python 3.8+. No third-party dependencies.
