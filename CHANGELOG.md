# Changelog

All notable changes to y360-tools. Versions are stamped in `APP`
(`y360_tui.py`).

## [1.3] - 2026-12-24

### Fixed
- **Statistics button now reports the selected user.** The API silently
  ignores `user_id=`/`ids=`/`nickname=` filters on `/users/statistics`.
  Its pagination cursor (`iteration_key`) is base64 JSON carrying
  `user_id`, so `fetch_user_stats()` forges a cursor at the wanted id
  and pages forward with a client-side id check (~1.5 s per user).
  No selection still means "everyone".
- **Ctrl+C/V/A/X and mouse selection on Windows.** Root cause: output
  panes were `state="disabled"`; on Windows a disabled Text refuses
  focus (`focus_get()` returns None), so no binding or mouse drag ever
  reached it. Panes stay normal now (only the code writes them); Text
  also got Ctrl+V/Ctrl+X bindings.
- **Per-user statistics window** now derives from the requested `days`
  instead of a hardcoded 8; `org_stats_view` keeps a 7-day window.

### Changed
- User card and statistics render as human-readable RU tables
  (dd.mm.yyyy dates), not JSON dumps.
- Search on the users tab filters the loaded tree locally; the API is
  queried only on zero local hits.

### Docs
- **File → Configuration (masks) and Session call log appeared to do
  nothing**: they wrote into the Utilities tab's pane while that tab was
  not selected. Both now raise the Utilities tab first.
- README: step-by-step instructions for obtaining OAuth tokens (app
  accesses table, implicit and device-code flows, scope-freeze caveat,
  verification requests) and the SCIM connector token.

## [1.2] - 2026-12-23

### Added
- **Account merge wizard (SCIM steps 0-7) restored** in both interfaces:
  - TUI: section 2 "Account merge (wizard 0-7)" (`menu_merge`) - asks
    old/new login and optional display_name, runs read-only pre-checks
    (find the old account and a duplicate in SCIM, detect the address
    collision in the catalog, scan foreign accounts holding the new
    address in their `emails`), then prints the ordered plan. With
    `--write` each step is applied one by one behind `write_guard`
    confirmation: DELETE duplicate -> clean stray emails -> replace
    `userName` -> replace `emails` -> v1 `nickname` PATCH -> v2
    `default_email`/`display_name` PATCH -> POST alias.
  - GUI: "Merge accounts" tab (`MergeTab`) - same checks via
    "Build plan", the step list on the left, results on the right,
    "Run selected step" only in Write mode.
  - Manual steps (stop/enable the SCIM sync connector, post-merge AD
    attribute update) are printed as reminders, never automated.
- `--selftest` now also exercises `merge_plan` (4 merge checks).

### Fixed
- Mock user fixtures: `emails` are now SCIM-shaped objects
  (`{"value": ..., "primary": true}`) instead of bare strings - the
  SCIM list view and the merge wizard no longer crash in `--mock`.
- Mock v1 `/users` honors the `?email=` filter like the real directory
  API (needed for the merge collision check).

### Notes
- TUI top-level sections renumbered 1-8 (merge inserted as 2).
- Domain change is out of scope: the wizard refuses old/new logins on
  different domains (that is a cross-organization migration).

## [1.1] - 2026-12-23

Verified against API docs revision r22843914 (Yandex 360).

### Fixed
- **Audit log was broken since November**: the API requires `count`
  (1-100, not `limit`) and `ended_at` (ISO 8601 with offset) as
  mandatory query parameters. `audit_events` and the GUI audit tab now
  send both, default to a 7-day window, and render the actual response
  shape (`items[].event` with `occurred_at`/`type`/`uid`).
- **Organization statistics was broken**: `start_date`/`end_date` are
  required and must be strictly in the past ("cannot retrieve data for
  today"). TUI and GUI now request a past-dated window automatically.
- Doc index refresh: `settings-hub`, `limits` and `sessions` endpoints
  existed in the API before but were missing from our pinned index
  snapshot; the index has been regenerated (docs content unchanged).

### Added
- **Section 6 "Sessions, quotas, settings-hub"** in the TUI (mirrored
  where applicable in the GUI):
  - list active sessions of a user
    (`GET /v1/directory/organizations/{org}/users/{uid}/sessions`);
  - revoke all organization sessions
    (`POST .../sessions/revoke-all`) - guarded by `write_guard`, needs
    `--write`;
  - organization limits and per-limit consumption
    (`GET .../limits`, `GET .../limits/{limit}/consumption`);
  - settings-hub browser: policy types, policies, settings catalog,
    values of a single setting (14 read endpoints under
    `/v1/settings-hub/organizations/{org}/...`).
- Mock fixtures for all new endpoints; `--selftest` extended (9 checks).

### Known limitations
- The bundled OAuth app token is not granted the `ya360_security:domain_*`
  and settings-hub scopes yet, so section 6 returns HTTP 403 until the
  application token is reissued with those scopes (endpoint shapes are
  built from the specification, not from live responses).

## [1.0] - 2026-11-15

- Initial release: ANSI TUI console (users, aliases, departments,
  groups, offices/rooms, mail domains/DKIM/DNS, routing, audit log,
  statistics, raw probe, call log, host check), Tkinter GUI on top of
  the same API layer, mock mode and selftests.
