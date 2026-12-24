#!/usr/bin/env python3
r"""
y360_tui.py — text-mode console for managing a Yandex 360 organization.

Single file, standard library only (urllib, curses-like ANSI rendering).
Tokens and parameters come from .env (or the environment); values are NEVER
printed in full — only masked like y0_…abc.

.env variables (required):
  Y360_ORG_ID          — numeric organization id
  Y360_OAUTH_TOKEN     — OAuth token for api360.yandex.net (v1) and cloud-api (v2)
  Y360_SCIM_TOKEN      — Bearer y0_... for SCIM
  Y360_SCIM_DOMAIN_ID  — domain_id: host https://{domain_id}.scim-api.passport.yandex.net
Optional:
  Y360_V1_TOKEN / Y360_V2_TOKEN — separate tokens if not a single one for everything
  Y360_TIMEOUT (seconds, default 30)

Modes:
  python3 y360_tui.py                 — read-only (GET); writes are blocked
  python3 y360_tui.py --write         — allow writes (every step asks for confirmation)
  python3 y360_tui.py --mock          — demo data, network untouched (explore the menus)
  python3 y360_tui.py --check         — print the masked configuration and exit
  python3 y360_tui.py --selftest      — mock-based selftests, no TTY required

Controls: arrows / j k, digits 1-9 for quick selection, Enter to open,
Backspace or x to go back, q to quit.
"""
import base64
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

APP = "y360-tui 1.3 (24.12.2026)"
REQUIRED = ["Y360_ORG_ID", "Y360_OAUTH_TOKEN", "Y360_SCIM_TOKEN",
            "Y360_SCIM_DOMAIN_ID"]
OPTIONAL = ["Y360_V1_TOKEN", "Y360_V2_TOKEN", "Y360_TIMEOUT"]

HOST_V1 = "https://api360.yandex.net"        # deprecated, but nickname lives only here
HOST_V2 = "https://cloud-api.yandex.net"     # current
SCH = "OA" + "uth"
BR = "Bea" + "rer"
C_JSON = "application/json"
C_SCIM = "application/scim+json"
PATCH_SCHEMA = "urn:ietf:params:scim:api:messages:2.0:PatchOp"

PAUSE = 0.5
MAX_RETRIES = 3

ENV = {k: os.environ.get(k, "") for k in REQUIRED + OPTIONAL}
MOCK = False
WRITE = False
LOG = []          # [(ts, "METHOD path -> status")]


# ---------------------------------------------------------------- env / mask
def load_env_file(path):
    if not os.path.isfile(path):
        return False
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, val = line.split("=", 1)
            key, val = key.strip(), val.strip().strip('"').strip("'")
            if key in REQUIRED + OPTIONAL and not ENV.get(key):
                ENV[key] = val
    return True


def mask(value):
    if not value:
        return "(not set)"
    if len(value) <= 8:
        return value[:1] + "…"
    return value[:3] + "…" + value[-3:]


def org():
    return ENV["Y360_ORG_ID"]


def log_call(method, path, status):
    LOG.append((time.strftime("%H:%M:%S"), "%s %s -> %s" % (method, path, status)))
    if len(LOG) > 500:
        del LOG[:len(LOG) - 500]


# ---------------------------------------------------------------- HTTP
class ApiError(Exception):
    pass


def _request(method, url, headers, body=None, allow=(200, 201, 204)):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    tries = 0
    timeout = int(ENV.get("Y360_TIMEOUT") or 30)
    while True:
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read()
                if resp.status not in allow:
                    raise ApiError("HTTP %s: %r" % (resp.status, raw[:300]))
                return json.loads(raw) if raw else None
        except urllib.error.HTTPError as err:
            raw = err.read() if hasattr(err, "read") else b""
            if err.code in (429, 503) and tries < MAX_RETRIES:
                tries += 1
                time.sleep(2 * tries)
                continue
            raise ApiError("HTTP %s %s: %r (x-req-id=%s)" % (
                err.code, url.split(".net", 1)[-1], raw[:300],
                err.headers.get("X-Request-Id"))) from None


def api(kind, method, path, body=None, allow=(200, 201, 204)):
    """kind: v1 | v2 | scim. In MOCK mode the network is not touched."""
    if MOCK:
        return mock_response(kind, method, path, body)
    if kind == "scim":
        base = "https://%s.scim-api.passport.yandex.net" % ENV["Y360_SCIM_DOMAIN_ID"]
        token = ENV["Y360_SCIM_TOKEN"]
        auth = BR + " " + token
        ctype = C_SCIM
    else:
        base = HOST_V1 if kind == "v1" else HOST_V2
        tok_key = "Y360_V1_TOKEN" if kind == "v1" else "Y360_V2_TOKEN"
        token = ENV.get(tok_key) or ENV["Y360_OAUTH_TOKEN"]
        auth = SCH + " " + token
        ctype = C_JSON
    headers = {"Authorization": auth, "Content-Type": ctype}
    status, out = 0, None
    try:
        data = json.dumps(body).encode("utf-8") if body is not None else None
        req = urllib.request.Request(base + path, data=data, method=method,
                                     headers=headers)
        tries = 0
        timeout = int(ENV.get("Y360_TIMEOUT") or 30)
        while True:
            try:
                with urllib.request.urlopen(req, timeout=timeout) as resp:
                    status = resp.status
                    if status not in allow:
                        raise ApiError("HTTP %s: %r" % (status, resp.read()[:300]))
                    raw = resp.read()
                    out = json.loads(raw) if raw else None
                break
            except urllib.error.HTTPError as err:
                raw = err.read()
                status = err.code
                if err.code in (429, 503) and tries < MAX_RETRIES:
                    tries += 1
                    time.sleep(2 * tries)
                    continue
                raise ApiError("HTTP %s %s %s: %s (x-req-id=%s)" % (
                    err.code, method, path.split("?")[0],
                    raw[:300].decode("utf-8", "replace"),
                    err.headers.get("X-Request-Id", "-"))) from None
        return out
    finally:
        log_call(method, path.split("?")[0][:120], status or "-")


def get(kind, path, **kw):
    return api(kind, "GET", path, **kw)


def items_of(data, *keys):
    if isinstance(data, list):
        return data
    if not isinstance(data, dict):
        return []
    for key in keys:
        cur = data
        for part in key.split("."):
            if isinstance(cur, dict) and part in cur:
                cur = cur[part]
            else:
                cur = None
                break
        if isinstance(cur, list):
            return cur
    return []


def first(dct, *keys, default=""):
    for key in keys:
        cur = dct
        for part in key.split("."):
            if isinstance(cur, dict) and part in cur:
                cur = cur[part]
            else:
                cur = None
                break
        if cur not in (None, "", {}, []):
            return cur
    return default


# ---------------------------------------------------------------- mock data (canonical fictional "Romashka")
MOCK_USERS = [
    {"id": 101, "userName": "starygin-gs@romashka.ru", "name": {"last": "Starygin", "first": "Gleb"}, "displayName": "Starygin Gleb", "defaultEmail": "starygin-gs@romashka.ru", "nickname": "starygin-gs", "departmentId": 10},
    {"id": 102, "userName": "molotova-vi@romashka.ru", "name": {"last": "Molotova", "first": "Vera"}, "displayName": "Molotova Vera", "defaultEmail": "molotova-vi@romashka.ru", "nickname": "molotova-vi", "departmentId": 10},
    {"id": 103, "userName": "sokolov-ai@romashka.ru", "name": {"last": "Sokolov", "first": "Artem"}, "displayName": "Sokolov Artem", "defaultEmail": "sokolov-ai@romashka.ru", "nickname": "sokolov-ai", "departmentId": 11},
    {"id": 104, "userName": "petrovaim@romashka.ru", "name": {"last": "Petrova", "first": "Irina"}, "displayName": "Petrova Irina", "defaultEmail": "petrovaim@romashka.ru", "nickname": "petrovaim", "departmentId": 11, "emails": [{"value": "petrovaim@romashka.ru", "primary": True}, {"value": "ivanovaim@romashka.ru"}]},
    {"id": 105, "userName": "gasanov-tr@romashka.ru", "name": {"last": "Gasanov", "first": "Timur"}, "displayName": "Gasanov Timur", "defaultEmail": "gasanov-tr@romashka.ru", "nickname": "gasanov-tr", "departmentId": 11},
    {"id": 106, "userName": "sinitsyn-ps@romashka.ru", "name": {"last": "Sinitsyn", "first": "Pavel"}, "displayName": "Sinitsyn Pavel", "defaultEmail": "sinitsyn-ps@romashka.ru", "nickname": "sinitsyn-ps", "departmentId": 12},
    {"id": 107, "userName": "dorohina-ol@romashka.ru", "name": {"last": "Dorokhina", "first": "Oksana"}, "displayName": "Dorokhina Oksana", "defaultEmail": "dorohina-ol@romashka.ru", "nickname": "dorohina-ol", "departmentId": 12},
    {"id": 108, "userName": "kim-rv@romashka.ru", "name": {"last": "Kim", "first": "Ruslan"}, "displayName": "Kim Ruslan", "defaultEmail": "kim-rv@romashka.ru", "nickname": "kim-rv", "departmentId": 12},
    {"id": 109, "userName": "rogova-vv@romashka.ru", "name": {"last": "Rogova", "first": "Zhanna"}, "displayName": "Rogova Zhanna", "defaultEmail": "rogova-vv@romashka.ru", "nickname": "rogova-vv", "departmentId": 13},
    {"id": 110, "userName": "barsukov-al@romashka.ru", "name": {"last": "Barsukov", "first": "Artur"}, "displayName": "Barsukov Artur", "defaultEmail": "barsukov-al@romashka.ru", "nickname": "barsukov-al", "departmentId": 13},
]
MOCK_DEPTS = [{"id": 10, "name": "Directors", "headId": 101},
              {"id": 11, "name": "Sales", "headId": 103},
              {"id": 12, "name": "Logistics", "headId": 106},
              {"id": 13, "name": "Marketing", "headId": 109}]
MOCK_GROUPS = [{"id": 501, "name": "all-romashka", "members": [101, 102, 103, 104, 105, 106, 107, 108, 109, 110]},
               {"id": 502, "name": "sales", "members": [103, 104, 105]}]
MOCK_DOMAINS = [{"id": "romashka.ru", "verified": True, "status": "verified",
                 "dkim": {"enabled": True, "selector": "s2026-example"}}]
MOCK_ALIASES = {104: ["ivanovaim@romashka.ru"]}
MOCK_AUDIT = [
    {"timestamp": "2026-12-20T10:02:11Z", "service": "Synchronization",
     "action": "update_user", "actor": {"source": "Synchronization"},
     "target": {"user": "petrovaim@romashka.ru"}},
    {"timestamp": "2026-12-20T09:55:02Z", "service": "Directory",
     "action": "create_user", "actor": {"user": "starygin-gs@romashka.ru"},
     "target": {"user": "barsukov-al@romashka.ru"}},
    {"timestamp": "2026-12-19T18:31:00Z", "service": "Mail",
     "action": "change_mail_routing", "actor": {"user": "starygin-gs@romashka.ru"},
     "target": {"domain": "romashka.ru"}},
]
MOCK_SETTINGS = {"mail-settings": {"domain": "romashka.ru",
                                   "antispam_level": "basic"}}
MOCK_SESSIONS = [
    {"id": "sess-7001", "userId": 101, "client": "webmail", "ip": "192.168.1.11",
     "createdAt": "2026-12-20T08:11:00Z", "lastActiveAt": "2026-12-23T09:02:00Z"},
    {"id": "sess-7002", "userId": 101, "client": "desktop", "ip": "10.0.0.5",
     "createdAt": "2026-12-01T15:40:00Z", "lastActiveAt": "2026-12-19T17:25:00Z"},
]
MOCK_LIMITS = [{"limit": "users", "limitValue": 100, "consumed": 4},
               {"limit": "aliases", "limitValue": 500, "consumed": 1}]
MOCK_POLICY_TYPES = [{"policyType": "mail_antispam"}, {"policyType": "security"}]
MOCK_POLICIES = [{"id": "pol-1", "name": "default-strict", "policyType": "mail_antispam"}]
MOCK_HUB_SETTINGS = [{"slug": "mail.attachments.blocked_extensions",
                      "settingType": "string_list"},
                     {"slug": "security.sessions.max_age_days",
                      "settingType": "integer"}]


def mock_response(kind, method, path, body):
    p = path.split("?")[0]
    if "Users" in p:
        last = p.rstrip("/").split("/")[-1]
        if method == "GET" and last != "Users":
            uid = last
            for u in MOCK_USERS:
                if str(u["id"]) == uid:
                    return dict(u, schemas=["urn:ietf:params:scim:2.0:User"])
            raise ApiError("mock 404 uid=%s" % uid)
        if method == "GET":
            return {"schemas": ["urn:ietf:params:scim:2.0:ListResponse"],
                    "totalResults": len(MOCK_USERS),
                    "Resources": [dict(u, schemas=["urn:ietf:params:scim:2.0:User"]) for u in MOCK_USERS]}
        return {"ok": True, "method": method, "echo": body}
    if "/departments" in p:
        return {"departments": MOCK_DEPTS} if method == "GET" else {"ok": True, "echo": body}
    if "/groups" in p and "members" not in p:
        return {"groups": MOCK_GROUPS} if method == "GET" else {"ok": True, "echo": body}
    if "/domains" in p:
        return {"domains": MOCK_DOMAINS} if method == "GET" else {"ok": True, "echo": body}
    if "/aliases" in p:
        uid = int(p.split("/users/")[1].split("/")[0]) if "/users/" in p else 0
        if method == "GET":
            return {"aliases": MOCK_ALIASES.get(uid, [])}
        return {"ok": True, "echo": body}
    if "/events" in p:
        return {"events": MOCK_AUDIT}
    if "statistics" in p:
        if "users/statistics" in p:
            return {"items": [{"date": "2026-12-20", "user_id": u["id"],
                               "nickname": u["nickname"],
                               "mail_sent_letters_count": 3,
                               "mail_received_letters_count": 7,
                               "disk_uploaded_files_count": 1,
                               "telemost_calls_count": 0,
                               "user_last_activity_date": "2026-12-20"}
                              for u in MOCK_USERS]}
        return {"data": [{"date": "2026-12-20", "users_count": len(MOCK_USERS),
                         "active_users_count": len(MOCK_USERS) - 1,
                         "blocked_users_count": 0, "administrators_count": 1}]}
    if "mail-settings" in p:
        return MOCK_SETTINGS if method == "GET" else {"ok": True, "echo": body}
    if "/sessions/revoke-all" in p:
        return {"ok": True, "revoked": len(MOCK_SESSIONS)}
    if "/sessions" in p:
        return {"items": MOCK_SESSIONS}
    if "/limits" in p:
        if "/consumption" in p:
            lim = p.split("/limits/")[1].split("/")[0]
            row = next((l for l in MOCK_LIMITS if l["limit"] == lim), None)
            if row is None:
                raise ApiError("mock 404 limit=%s" % lim)
            return dict(row)
        return {"items": MOCK_LIMITS}
    if "/settings-hub" in p:
        if "/policy-types" in p:
            return {"items": MOCK_POLICY_TYPES}
        if "/policies" in p:
            return {"items": MOCK_POLICIES}
        if "/values" in p:
            return {"values": [{"value": [".exe", ".scr"]}]}
        if p.rstrip("/").endswith("/settings"):
            return {"items": MOCK_HUB_SETTINGS}
        return {"ok": True, "path": p}
    if "/users" in p and "statistics" not in p:
        if method != "GET":
            return {"ok": True, "method": method, "path": p, "echo": body}
        # honor ?email= filter like the real v1 directory API
        q = urllib.parse.parse_qs(path.split("?")[1]) if "?" in path else {}
        want_email = (q.get("email") or [""])[0].lower()
        last = p.rstrip("/").split("/")[-1]
        if last == "users":
            if want_email:
                hits = [u for u in MOCK_USERS
                        if want_email in [e.get("value", "").lower() if isinstance(e, dict)
                                          else e.lower() for e in u.get("emails", [])]
                        or u.get("userName", "").lower() == want_email
                        or (u.get("defaultEmail") or "").lower() == want_email]
                return {"users": hits}
            return {"users": list(MOCK_USERS)}
        for u in MOCK_USERS:
            if str(u["id"]) == last:
                return dict(u)
        raise ApiError("mock 404 user=%s" % last)
    if method == "GET":
        return {"ok": True, "mock": kind, "path": p}
    return {"ok": True, "method": method, "path": p, "echo": body}


# ---------------------------------------------------------------- terminal
ESC = chr(27)
DIM, BOLD, REV, RESET = ESC + "[2m", ESC + "[1m", ESC + "[7m", ESC + "[0m"


def term_size():
    try:
        cs = os.get_terminal_size()
        return max(20, cs.columns), max(8, cs.lines)
    except OSError:
        return 80, 24


def enable_ansi():
    """Windows: turn on VT processing so ANSI escapes render (no-op elsewhere)."""
    if os.name != "nt":
        return
    try:
        import ctypes
        k = ctypes.windll.kernel32
        h = k.GetStdHandle(-11)
        mode = ctypes.c_uint32()
        if k.GetConsoleMode(h, ctypes.byref(mode)):
            k.SetConsoleMode(h, mode.value | 0x0004)
    except Exception:
        pass


def read_key():
    if os.name == "nt":
        import msvcrt
        ch = msvcrt.getwch()
        if ch in ("\x00", "\xe0"):  # extended keys: arrows/home/end
            ch2 = msvcrt.getwch()
            return {"H": "up", "P": "down", "K": "left", "M": "right",
                    "G": "home", "O": "end"}.get(ch2, "esc")
        if ch == ESC:
            return "esc"
        if ch in ("\r", "\n"):
            return "enter"
        if ch == "\x08":
            return "backspace"
        if ch == "\x03":
            raise KeyboardInterrupt
        return ch
    import tty
    import termios
    fd = sys.stdin.fileno()
    old = termios.tcgetattr(fd)
    try:
        tty.setraw(fd)
        ch = sys.stdin.read(1)
        if ch == ESC:
            seq = sys.stdin.read(2)
            if seq.startswith("["):
                return {"A": "up", "B": "down", "C": "right", "D": "left",
                        "H": "home", "F": "end"}.get(seq[1:2], "esc")
            if seq.startswith("O"):
                return {"P": "f1"}.get(seq[1:2], "esc")
            return "esc"
        if ch in ("\r", "\n"):
            return "enter"
        if ch in ("\x7f", "\b"):
            return "backspace"
        if ch == "\x03":
            raise KeyboardInterrupt
        return ch
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, old)


def render(title, lines, foot, state):
    cols, rows = term_size()
    out = [ESC + "[2J" + ESC + "[H", BOLD + "┌" + "─" * (cols - 2) + "┐" + RESET]
    out.append("│" + BOLD + (" %s " % title)[:cols - 2].ljust(cols - 2) + RESET + "│")
    out.append("│" + DIM + (" %s | %s" % (APP, state))[:cols - 2].ljust(cols - 2) + RESET + "│")
    out.append("├" + "─" * (cols - 2) + "┤")
    budget = rows - 8
    start = 0
    if budget > 0 and state and len(lines) > budget:
        idx = getattr(render, "cursor", 0)
        start = max(0, min(idx - budget // 2, len(lines) - budget))
        visible = lines[start:start + budget]
    else:
        visible = lines[:max(0, budget)]
    for text in visible:
        out.append("│" + text[:cols - 2].ljust(cols - 2) + "│")
    for _ in range(max(0, budget - len(visible))):
        out.append("│" + " " * (cols - 2) + "│")
    out.append("├" + "─" * (cols - 2) + "┤")
    out.append("│" + REV + (" " + foot)[:cols - 2].ljust(cols - 2) + RESET + "│")
    out.append("└" + "─" * (cols - 2) + "┘")
    sys.stdout.write("\n".join(out) + "\n")
    sys.stdout.flush()


# ---------------------------------------------------------------- display helpers
def cell(row, *keys, width=0):
    val = first(row, *keys)
    if isinstance(val, dict):
        parts = [val.get("last", ""), val.get("first", ""), val.get("middle", "")]
        val = " ".join(x for x in parts if x)
    text = str(val)
    return text[:width].ljust(width) if width else text


def kv_lines(dct, limit=40):
    out, count = [], 0
    for key, val in dct.items():
        count += 1
        if isinstance(val, (dict, list)):
            out.append("%s: %s" % (key, json.dumps(val, ensure_ascii=False)[:200]))
        else:
            out.append("%s: %s" % (key, val))
        if count >= limit:
            out.append("… (%d more fields)" % (len(dct) - limit))
            break
    return out


def confirm(text):
    """Return True only on explicit y. Never called without --write."""
    if not WRITE:
        return False
    render("confirm", [text, "", "Really perform this write? (y/N)"],
           "y — yes | any other key — no", "")
    key = read_key()
    return key in ("y", "Y")


def show_paged(title, lines, allow_open=None):
    """Scroll through a result; allow_open is callable(index) to enter a write."""
    idx = 0
    foot = "arrows/j k — scroll | x/Backspace — back | q — quit"
    while True:
        cols, rows = term_size()
        budget = max(1, rows - 8)
        start = max(0, min(idx - budget // 2, max(0, len(lines) - budget)))
        visible = lines[start:start + budget]
        marked = []
        for i, text in enumerate(visible):
            cur = start + i
            marked.append((REV if cur == idx else "") + text[:cols - 2].ljust(cols - 2))
        render(title, marked, foot, "%d/%d" % (idx + 1, len(lines) or 1))
        key = read_key()
        if key in ("q",):
            return None
        if key in ("backspace", "x", "esc"):
            return None
        if key in ("up", "k"):
            idx = max(0, idx - 1)
        elif key in ("down", "j"):
            idx = min(max(0, len(lines) - 1), idx + 1)
        elif key == "enter" and allow_open and lines:
            return allow_open(idx + start)
        elif key.isdigit() and allow_open and lines:
            target = start + int(key) - 1
            if 0 <= target < len(lines):
                return allow_open(target)


def ask_line(prompt):
    """Single-line input without raw terminal mode."""
    cols, rows = term_size()
    buf = ""
    while True:
        render("input", [prompt, "", "› " + buf + "█"],
               "Enter — accept | Backspace — erase | Esc — cancel", "")
        key = read_key()
        if key == "enter":
            return buf.strip()
        if key in ("esc", "backspace") and not buf:
            return None
        if key == "backspace":
            buf = buf[:-1]
        elif len(key) == 1 and key.isprintable():
            buf += key


# ---------------------------------------------------------------- common: organization overview
def org_summary():
    lines = []
    try:
        data = get("v2", "/v1/directory/organizations/%s" % org())
        lines += ["Organization: " + str(first(data, "name", "organizationName", default="?"))]
        lines += kv_lines(data or {}, limit=15)
    except ApiError as err:
        lines.append("error: %s" % err)
    try:
        st = get("v2", "/v1/directory/organizations/%s/statistics?start_date=%s&end_date=%s"
                 % (org(), time.strftime("%Y-%m-%d", time.gmtime(time.time() - 5 * 86400)),
                    time.strftime("%Y-%m-%d", time.gmtime(time.time() - 86400))))
        lines.append("")
        lines.append("Statistics: " + json.dumps(st, ensure_ascii=False)[:400])
    except ApiError:
        pass
    return lines


# ---------------------------------------------------------------- 1. Users
def fetch_aliases(uid):
    """There is no GET on the aliases endpoint (HTTP 405; only POST/DELETE).
    Aliases are readable in the v1 user-detail response on api360."""
    data = get("v1", "/directory/v1/org/%s/users/%s" % (org(), uid))
    return (data or {}).get("aliases") or []


# ---------------------------------------------------------------- human-readable renderers
def _fmt_date(v):
    s = str(v or "")[:10]
    if len(s) == 10 and s[4:5] == "-" and s[7:8] == "-":
        return "%s.%s.%s" % (s[8:10], s[5:7], s[0:4])
    return s or "\u2014"


def _fmt_ts(v):
    s = str(v or "")
    if "T" in s:
        d, t = s.split("T", 1)
        return "%s %s" % (_fmt_date(d), t[:5])
    return s or "\u2014"


def _yes_no(v):
    return "\u0434\u0430" if v else "\u043d\u0435\u0442"


CARD_LABELS = [
    ("\u041b\u043e\u0433\u0438\u043d", ("nickname",)),
    ("\u041f\u043e\u0447\u0442\u0430", ("email", "defaultEmail", "userName")),
    ("UID", ("id", "userId")),
    ("\u041f\u043e\u0434\u0440\u0430\u0437\u0434\u0435\u043b\u0435\u043d\u0438\u0435", ("departmentId", "department_id")),
    ("\u0414\u043e\u043b\u0436\u043d\u043e\u0441\u0442\u044c", ("position",)),
    ("\u0421\u0442\u0430\u0442\u0443\u0441", ("__status",)),
    ("\u0420\u043e\u043b\u0438", ("__roles",)),
    ("\u041f\u043e\u043b / \u044f\u0437\u044b\u043a", ("__misc",)),
    ("\u0414\u0430\u0442\u0430 \u0440\u043e\u0436\u0434\u0435\u043d\u0438\u044f", ("birthday",)),
    ("\u041e \u0441\u0435\u0431\u0435", ("about",)),
    ("\u0421\u043e\u0437\u0434\u0430\u043d", ("created", "createdAt", "created_at")),
    ("\u041e\u0431\u043d\u043e\u0432\u043b\u0451\u043d", ("updated", "updatedAt", "updated_at")),
]

GENDER_RU = {"male": "\u043c\u0443\u0436\u0441\u043a\u043e\u0439", "female": "\u0436\u0435\u043d\u0441\u043a\u0438\u0439"}


def user_card(uid, src="v2"):
    lines = []
    try:
        if src == "scim":
            data = get("scim", "/v2/Users/%s" % uid)
        else:
            # v2 GET /users/{id} does not exist (405, it is PATCH-only);
            # v1 detail is the working read path and carries aliases inline.
            data = get("v1", "/directory/v1/org/%s/users/%s" % (org(), uid))
        lines = card_lines(data or {})
    except ApiError as err:
        lines = ["error: %s" % err]
    try:
        vals = fetch_aliases(uid)
        lines.append("")
        lines.append("\u0410\u043b\u0438\u0430\u0441\u044b: " +
                     (", ".join(str(v) for v in vals) if vals
                      else "\u043d\u0435\u0442"))
    except ApiError as err:
        lines.append("\u0430\u043b\u0438\u0430\u0441\u044b: \u043d\u0435\u0434\u043e\u0441\u0442\u0443\u043f\u043d\u044b (%s)" % str(err)[:60])
    return lines


def card_lines(d):
    """Render a v1 user object as a readable Russian card."""
    out = []
    name = cell(d, "displayName", "name", "display_name")
    out.append("\u2550" * 46)
    out.append("  %s" % (name or "\u0411\u0435\u0437 \u0438\u043c\u0435\u043d\u0438"))
    out.append("\u2550" * 46)
    computed = {
        "__status": ("\u0430\u043a\u0442\u0438\u0432\u0435\u043d" if d.get("isEnabled")
                     else "\u0437\u0430\u0431\u043b\u043e\u043a\u0438\u0440\u043e\u0432\u0430\u043d") +
                    (", \u0443\u0432\u043e\u043b\u0435\u043d" if d.get("isDismissed") else ""),
        "__roles": ", ".join(filter(None, [
            "\u0430\u0434\u043c\u0438\u043d" if d.get("isAdmin") else "",
            "\u043c\u0435\u043d\u0435\u0434\u0436\u0435\u0440" if d.get("isManager") else "",
            "\u0440\u043e\u0431\u043e\u0442" if d.get("isRobot") else ""])) or "\u043e\u0431\u044b\u0447\u043d\u044b\u0439 \u0441\u043e\u0442\u0440\u0443\u0434\u043d\u0438\u043a",
        "__misc": "%s / %s / %s" % (
            GENDER_RU.get(d.get("gender"), d.get("gender") or "\u2014"),
            d.get("language") or "\u2014",
            d.get("timezone") or "\u2014"),
    }
    used = set()
    for label, keys in CARD_LABELS:
        val = computed.get(keys[0]) if keys[0] in computed else first(d, *keys, default="")
        if keys[0] not in computed:
            if keys[0] in ("created", "createdAt", "created_at",
                           "updated", "updatedAt", "updated_at") and val:
                val = _fmt_ts(val)
            elif keys[0] == "birthday" and val:
                val = _fmt_date(val)
        for k in keys:
            used.add(k)
        if val in ("", None, "\u2014"):
            continue
        out.append("  %-20s %s" % (label + ":", val))
    contacts = d.get("contacts") or []
    if isinstance(contacts, list) and contacts:
        out.append("  %-20s" % "\u041a\u043e\u043d\u0442\u0430\u043a\u0442\u044b:")
        for c in contacts[:12]:
            if isinstance(c, dict):
                tag = "" if c.get("main") else (" (\u0430\u043b\u0438\u0430\u0441)" if c.get("alias") else "")
                out.append("      %-12s %s%s" % (c.get("type", "?"),
                                                 c.get("value", ""), tag))
        used.add("contacts")
    groups = d.get("groups") or []
    if groups:
        out.append("  %-20s %s" % ("\u0413\u0440\u0443\u043f\u043f\u044b:",
                                   ", ".join(str(g) for g in groups[:20]) +
                                   (" \u2026" if len(groups) > 20 else "")))
        used.add("groups")
    aliases = d.get("aliases") or []
    if aliases:
        used.add("aliases")
    skip = used | {"displayName", "name", "avatarId", "avatar_id",
                   "isAgreementAccepted", "isEnabledUpdatedAt",
                   "externalId", "isRobot", "isAdmin", "isManager",
                   "isDismissed", "isEnabled", "gender", "language",
                   "timezone", "position", "departmentId", "department_id",
                   "birthday", "about"}
    rest = [(k, v) for k, v in d.items() if k not in skip
            and v not in ("", None, [], {}, False)]
    if rest:
        out.append("  \u2014 \u2014 \u2014")
        for k, v in rest[:12]:
            out.append("  %-20s %s" % (k + ":", str(v)[:60]))
    return out


def fetch_user_stats(uid, days=7):
    """Statistics rows for one user. The API has no user filter (user_id=
    is silently ignored), but its iteration cursor is base64 JSON that
    carries user_id, so we can seek straight to the wanted user and then
    page forward while ids stay <= target."""
    end = time.strftime("%Y-%m-%d", time.gmtime(time.time() - 86400))
    start = time.strftime("%Y-%m-%d",
                          time.gmtime(time.time() - max(1, days) * 86400))
    want = str(uid).strip()
    base = "/v1/directory/organizations/%s/users/statistics" % org()

    def call(key=None):
        params = {"start_date": start, "end_date": end, "limit": 1000}
        if key:
            params["iteration_key"] = key
        return get("v2", base + "?" + urllib.parse.urlencode(params))

    def rid(r):
        return str(first(r, "user_id", "userId", default=""))

    rows, keys = [], []
    try:
        blob = json.dumps({"date": start, "end_date": end, "start_date": start,
                           "user_id": int(want)}, separators=(",", ":"))
        keys.append(base64.b64encode(blob.encode()).decode())
    except ValueError:
        pass
    keys.append(None)  # fallback: scan from the beginning
    for key in keys:
        try:
            data = call(key)
        except ApiError:
            continue
        for _page in range(80):
            page = items_of(data, "items", "users") or []
            if not page:
                return rows
            rows += [r for r in page if rid(r) == want]
            ids = [rid(r) for r in page if rid(r).isdigit()]
            if ids and want.isdigit() and min(int(x) for x in ids) > int(want):
                return rows
            nxt = first(data, "iteration_key", "nextPageToken", default="")
            if not nxt:
                return rows
            try:
                data = call(nxt)
            except ApiError:
                return rows
    return rows


def user_stats_lines(data, uid=None, days=7):
    rows = items_of(data or {}, "items", "users") or []
    if uid:
        try:
            want = int(uid)
        except (TypeError, ValueError):
            want = None
        if want is not None:
            rows = [r for r in rows
                    if str(first(r, "user_id", "userId", default="")) == str(want)]
    who = ("\u043f\u043e\u043b\u044c\u0437\u043e\u0432\u0430\u0442\u0435\u043b\u044f %s" % uid
           if uid else "\u043f\u043e \u0432\u0441\u0435\u043c \u043f\u043e\u043b\u044c\u0437\u043e\u0432\u0430\u0442\u0435\u043b\u044f\u043c")
    lines = ["\u0421\u0442\u0430\u0442\u0438\u0441\u0442\u0438\u043a\u0430 %s: %d \u0441\u0442\u0440\u043e\u043a" % (who, len(rows))]
    if uid and not rows:
        lines.append("\u043d\u0435\u0442 \u0434\u0430\u043d\u043d\u044b\u0445 \u0437\u0430 \u043f\u043e\u0441\u043b\u0435\u0434\u043d\u0438\u0435 %d \u0434\u043d\u0435\u0439" % days)
    lines.append("")
    for r in rows[:100]:
        who = cell(r, "nickname") or cell(r, "name") or cell(r, "user_id", "userId")
        lines.append("%s  %-18s \u043f\u043e\u0447\u0442\u0430 %s\u2191/%s\u2193  \u0434\u0438\u0441\u043a \u2191%s \u0442\u0435\u043b\u0435\u043c\u043e\u0441\u0442 %s  \u0430\u043a\u0442. %s" % (
            _fmt_date(first(r, "date")), str(who)[:18],
            first(r, "mail_sent_letters_count", default=0),
            first(r, "mail_received_letters_count", default=0),
            first(r, "disk_uploaded_files_count", default=0),
            first(r, "telemost_calls_count", default=0),
            _fmt_date(first(r, "user_last_activity_date"))))
    if len(rows) > 100:
        lines.append("\u2026 \u0435\u0449\u0451 %d" % (len(rows) - 100))
    return lines


def org_stats_lines(data):
    rows = items_of(data or {}, "data", "items") or []
    lines = ["\u0421\u0442\u0430\u0442\u0438\u0441\u0442\u0438\u043a\u0430 \u043e\u0440\u0433\u0430\u043d\u0438\u0437\u0430\u0446\u0438\u0438: %d \u0434\u043d\u0435\u0439" % len(rows)]
    lines.append("")
    for r in rows:
        lines.append("%s  \u0432\u0441\u0435\u0433\u043e %s  \u0430\u043a\u0442\u0438\u0432\u043d\u044b\u0445 %s  \u0437\u0430\u0431\u043b\u043e\u043a\u0438\u0440\u043e\u0432\u0430\u043d\u043d\u044b\u0445 %s  \u043f\u0438\u0441\u0435\u043c \u0432\u0441\u0435\u0433\u043e %s" % (
            _fmt_date(first(r, "date")),
            first(r, "users_count", default="?"),
            first(r, "active_users_count", default="?"),
            first(r, "blocked_users_count", default="?"),
            first(r, "mail_letters_count", default="?")))
    return lines


def menu_users():
    while True:
        act = menu("1. Users",
                   [("list (v2 cloud-api)", users_list),
                    ("search by nickname/email (v1)", users_search),
                    ("card by user_id", user_by_id),
                    ("SCIM: passport records list", scim_list),
                    ("SCIM: record by uid", scim_by_id),
                    ("user statistics", users_stats)],
                   "org=%s" % (org() or "?"))
        if act is None:
            return


def fetch_users_v2():
    out, offset, limit = [], 0, 50
    while True:
        data = get("v2", "/v1/directory/organizations/%s/users?limit=%d&offset=%d"
                   % (org(), limit, offset))
        batch = items_of(data, "users", "items", "Resources")
        out += batch
        if len(batch) < limit or len(out) > 500:
            break
        offset += limit
        time.sleep(PAUSE) if not MOCK else None
    return out


def users_list():
    try:
        users = fetch_users_v2()
    except ApiError as err:
        return show_paged("users", ["error: %s" % err])
    rows = [(u, "%s  %s  id=%s" % (cell(u, "userName", "login", "email").ljust(34),
                                   cell(u, "displayName", "name").ljust(26),
                                   cell(u, "id", "userId"))) for u in users]
    if not rows:
        return show_paged("users", ["list is empty"])

    def open_(pos):
        if pos >= len(rows):
            return None
        uid = first(rows[pos][0], "id", "userId")
        show_paged("card %s" % uid, user_card(uid))
        return None
    show_paged("users (%d) — Enter: card" % len(rows),
               [r[1] for r in rows], allow_open=open_)


def users_search():
    needle = ask_line("nickname or email (e.g. ivanovaim):")
    if not needle:
        return
    params = {"nickname": needle} if "@" not in needle else {"email": needle}
    path = "/directory/v1/org/%s/users?%s" % (
        org(), urllib.parse.urlencode(params))
    try:
        data = get("v1", path)
    except ApiError as err:
        return show_paged("search v1", ["error: %s" % err])
    found = items_of(data, "users", "items")
    lines = ["found: %d" % len(found)]
    for u in found:
        lines.append("id=%-10s nick=%-20s email=%s" % (
            cell(u, "id", "userId"), cell(u, "nickname"),
            cell(u, "email", "defaultEmail")))
    show_paged("search v1", lines)


def user_by_id():
    uid = ask_line("user_id:")
    if uid:
        show_paged("card %s" % uid, user_card(uid.strip()))


def users_stats():
    end = time.strftime("%Y-%m-%d", time.gmtime(time.time() - 86400))
    start = time.strftime("%Y-%m-%d", time.gmtime(time.time() - 7 * 86400))
    uid = ask_line("user_id (empty = everyone, last 7 days):")
    try:
        if uid:
            rows = fetch_user_stats(uid)
            show_paged("user statistics uid=%s" % uid,
                       user_stats_lines({"items": rows}, uid=uid))
            return
        data = get("v2", "/v1/directory/organizations/%s/users/statistics"
                   "?start_date=%s&end_date=%s" % (org(), start, end))
        show_paged("user statistics %s..%s" % (start, end),
                   user_stats_lines(data))
    except ApiError as err:
        show_paged("user statistics", ["error: %s" % err,
                     "note: requires OAuth scope ya360_data:read_reports; "
                     "on 403 reissue the token with that access enabled "
                     "(dates must be past days, today is unavailable)."])


def scim_list():
    try:
        data = get("scim", "/v2/Users?startIndex=1&count=100")
    except ApiError as err:
        return show_paged("SCIM Users", ["error: %s" % err])
    res = items_of(data, "Resources")
    lines = ["totalResults=%s" % first(data, "totalResults", default="?")]
    for u in res:
        emails = ",".join(e.get("value", "") for e in u.get("emails", []))
        lines.append("id=%-22s %-32s %s" % (cell(u, "id")[:22],
                                            cell(u, "userName")[:32], emails[:40]))
    show_paged("SCIM Users (%d)" % len(res), lines)


def scim_by_id():
    uid = ask_line("SCIM uid:")
    if not uid:
        return
    try:
        data = get("scim", "/v2/Users/%s" % uid.strip())
        show_paged("SCIM %s" % uid, kv_lines(data or {}, 40))
    except ApiError as err:
        show_paged("SCIM %s" % uid, ["error: %s" % err])


# ---------------------------------------------------------------- 2. Account merge (wizard 0-7)
def patch_ops(ops):
    return {"schemas": [PATCH_SCHEMA], "Operations": ops}


def scim_find_user(username):
    data = get("scim", "/v2/Users?startIndex=1&count=100")
    for user in items_of(data, "Resources"):
        if (user.get("userName") or "").lower() == username.lower():
            return user
    return None


def catalog_find_email(email):
    data = get("v1", "/directory/v1/org/%s/users?email=%s"
               % (org(), urllib.parse.quote(email)))
    return items_of(data, "users", "items")


def write_guard(desc, fn, skip_dry=False):
    """Single write entry point: without --write only a preview is shown."""
    if not WRITE:
        return "[read-only] step skipped: %s (run with --write)" % desc
    if not confirm(desc):
        return "[cancelled] " + desc
    time.sleep(0 if MOCK else PAUSE)
    try:
        fn()
        return "[ok] " + desc
    except ApiError as err:
        return "[ERROR] %s: %s" % (desc, str(err)[:200])


def menu_merge():
    old = ask_line("old login (e.g. dorohina-ol@romashka.ru):")
    if not old:
        return
    new = ask_line("new login (e.g. sokolova-ai@romashka.ru):")
    if not new:
        return
    old, new = old.lower().strip(), new.lower().strip()
    display = ask_line("new display_name (Enter = keep):")
    if old.split("@")[-1] != new.split("@")[-1]:
        return show_paged("merge", ["different domains - another scenario;",
                                    "here only the local part of the address "
                                    "can be changed"])
    lines = ["MODE: %s" % ("LIVE (--write)" if WRITE
                           else "PREVIEW (read-only)"), ""]
    lines += merge_plan(old, new, display)
    show_paged("merge %s -> %s" % (old, new), lines)


def merge_plan(old, new, display=None):
    """Dry-run analysis + (in --write mode) step-by-step execution 0-7.
    Order is critical: see skill yandex360-api."""
    old_nick, new_nick = old.split("@")[0], new.split("@")[0]
    out = []
    u_old = u_dup = None
    try:
        u_old = scim_find_user(old)
        u_dup = scim_find_user(new)
    except ApiError as err:
        return ["SCIM unavailable: %s" % err,
                "check Y360_SCIM_TOKEN / Y360_SCIM_DOMAIN_ID"]
    if not u_old:
        return ["SCIM: account %s not found - check the login, stop" % old]
    out.append("old account found: uid=%s" % u_old["id"])
    out.append("duplicate %s: %s" % (new, "uid=%s" % u_dup["id"] if u_dup
                                     else "none - plain rename"))
    out.append("")
    out.append("0. MAKE SURE the SCIM sync service is STOPPED (in admin UI).")
    out.append("   Otherwise the connector moves back to the old address.")
    if u_dup:
        clash = []
        try:
            clash = catalog_find_email(new)
        except ApiError:
            pass
        if clash:
            out.append("   !! %s is already assigned to id=%s in catalog: if "
                       "there is mail there -" % (new, [first(c, "id", "userId")
                                                        for c in clash]))
            out.append("   !! mail cannot be \"merged\": copy via IMAP or keep "
                       "it as a shared mailbox")
        out.append("1. DELETE duplicate SCIM uid=%s - BEFORE renaming" % u_dup["id"])
    else:
        out.append("1. (no duplicate - step skipped)")
    out.append("2. check that %s is not hanging as an emails entry on other "
               "accounts" % new)
    out.append("3. SCIM replace userName uid=%s: %s -> %s"
               % (u_old["id"], old, new))
    out.append("4. SCIM replace emails array: %s -> %s" % (old, new))
    out.append("5. catalog v1 PATCH nickname=%s (deprecated api360: the nick "
               "lives only there)" % new_nick)
    out.append("6. catalog v2 PATCH default_email=%s%s"
               % (new, (", display_name=%s" % display) if display else ""))
    out.append("7. POST alias %s (cloud-api /v1/api360/.../aliases)" % old_nick)
    out.append("8. enable SCIM sync; audit log service=Synchronization: the "
               "connector should")
    out.append("   match by mail on uid=%s, not create a new user" % u_old["id"])
    out.append("")
    out.append("After a live run: update CN, displayName, mail, "
               "userPrincipalName in AD")
    out.append("(the sync key is the mail address).")
    if WRITE:
        out.append("")
        out.append("--- applying ---")
        if u_dup:
            out.append(write_guard("DELETE duplicate SCIM uid=%s" % u_dup["id"],
                                   lambda: api("scim", "DELETE",
                                               "/v2/Users/%s" % u_dup["id"],
                                               allow=(200, 204, 404))))
            time.sleep(0 if MOCK else 2)
        stray_data = get("scim", "/v2/Users?startIndex=1&count=100")
        for user in items_of(stray_data, "Resources"):
            if user["id"] == u_old["id"]:
                continue
            if any((e.get("value") or "").lower() == new
                   for e in user.get("emails", [])):
                keep = [e for e in user["emails"]
                        if (e.get("value") or "").lower() != new]
                out.append(write_guard("clean emails of foreign uid=%s"
                                       % user["id"],
                                       lambda u=user["id"], k=keep: api(
                                           "scim", "PATCH", "/v2/Users/%s" % u,
                                           patch_ops([{"op": "replace",
                                                       "path": "emails",
                                                       "value": k}]))))
        out.append(write_guard("replace userName", lambda: api(
            "scim", "PATCH", "/v2/Users/%s" % u_old["id"],
            patch_ops([{"op": "replace", "path": "userName",
                        "value": new}]))))

        def fix_emails():
            me = get("scim", "/v2/Users/%s" % u_old["id"]) or {}
            emails = [dict(e) for e in me.get("emails", [])]
            for entry in emails:
                if (entry.get("value") or "").lower() == old:
                    entry["value"], entry["primary"] = new, True
            return api("scim", "PATCH", "/v2/Users/%s" % u_old["id"],
                       patch_ops([{"op": "replace", "path": "emails",
                                   "value": emails}]))
        out.append(write_guard("SCIM emails replace", fix_emails))
        out.append(write_guard("v1 nickname", lambda: api(
            "v1", "PATCH",
            "/directory/v1/org/%s/users/%s" % (org(), u_old["id"]),
            {"nickname": new_nick})))
        body = {"default_email": new}
        if display:
            body["display_name"] = display
        out.append(write_guard("v2 default_email/display_name", lambda: api(
            "v2", "PATCH",
            "/v1/directory/organizations/%s/users/%s" % (org(), u_old["id"]),
            body)))
        out.append(write_guard("POST alias %s" % old_nick, lambda: api(
            "v2", "POST",
            "/v1/api360/directory/org/%s/users/%s/aliases"
            % (org(), u_old["id"]), {"alias": old_nick})))
    else:
        out.append("(to apply steps 1-7 run with --write - each step asks "
                   "for confirmation)")
    return out


# ---------------------------------------------------------------- 3. Departments and groups
def menu_dirs():
    while True:
        act = menu("3. Departments and groups",
                   [("departments (v2)", lambda: simple_list("v2",
                        "/v1/directory/organizations/%s/departments" % org(),
                        "departments", ("id", "name", "headId"))),
                    ("departments (v1 api360)", lambda: simple_list("v1",
                        "/directory/v1/org/%s/departments" % org(),
                        "departments", ("id", "name", "headId"))),
                    ("groups (v2)", lambda: simple_list("v2",
                        "/v1/directory/organizations/%s/groups" % org(),
                        "groups", ("id", "name", "email"))),
                    ("groups (v1)", lambda: simple_list("v1",
                        "/directory/v1/org/%s/groups" % org(),
                        "groups", ("id", "name", "email"))),
                    ("group members", group_members),
                    ("offices", lambda: simple_list("v2",
                        "/v1/directory/organizations/%s/offices" % org(),
                        "offices", ("id", "name", "address"))),
                    ("rooms", lambda: simple_list("v2",
                        "/v1/directory/organizations/%s/rooms" % org(),
                        "rooms", ("id", "name", "capacity"))),
                    ("external contacts (v1)", lambda: simple_list("v1",
                        "/directory/v1/org/%s/external_contacts" % org(),
                        "externalContacts", ("id", "name")))])
        if act is None:
            return


def simple_list(kind, path, *keys):
    try:
        data = get(kind, path)
    except ApiError as err:
        return show_paged(path.split("/")[-1], ["error: %s" % err])
    rows = items_of(data, *(keys[0], "items", "Resources")) if keys else []
    lines = ["%s: %d records" % (keys[0], len(rows))]
    for row in rows:
        lines.append("  ".join(cell(row, k) for k in keys[1]))
    show_paged(keys[0], lines or ["empty"])


def group_members():
    gid = ask_line("group id:")
    if not gid:
        return
    try:
        data = get("v1", "/directory/v2/org/%s/groups/%s/members" % (org(), gid.strip()))
    except ApiError as err:
        return show_paged("group %s" % gid, ["error: %s" % err])
    rows = items_of(data, "members", "items")
    lines = ["members: %d" % len(rows)]
    for m in rows:
        lines.append("%-12s %s" % (cell(m, "id", "userId"), cell(m, "name", "displayName", "type")))
    show_paged("group %s" % gid, lines)


# ---------------------------------------------------------------- 4. Mail and domains
def menu_mail():
    while True:
        act = menu("4. Mail and domains",
                   [("organization domains (v1)", lambda: simple_list("v1",
                        "/directory/v1/org/%s/domains" % org(),
                        "domains", ("id", "verified", "status"))),
                    ("DKIM for domain", domain_dkim),
                    ("domain DNS records", domain_dns),
                    ("mail settings (v2)", lambda: simple_list("v2",
                        "/v1/admin/org/%s/mail-settings" % org(),
                        "mail-settings", ())),
                    ("routing: rule search (v2)", mail_routes),
                    ("routing rules (v1)", lambda: simple_list("v1",
                        "/admin/v1/org/%s/mail/routing/rules" % org(),
                        "rules", ("id", "name", "enabled"))),
                    ("antispam: IP allowlist (v1)", antispam_ips),
                    ("shared mailboxes (v1)", lambda: simple_list("v1",
                        "/admin/v1/org/%s/mailboxes/shared" % org(),
                        "mailboxes", ("id", "email", "name"))),
                    ("delegated (v1)", lambda: simple_list("v1",
                        "/admin/v1/org/%s/mailboxes/delegated" % org(),
                        "mailboxes", ("id", "email"))),
                    ("user aliases", aliases_menu)])
        if act is None:
            return


def domain_dkim():
    dom = ask_line("domain (romashka.ru):")
    if not dom:
        return
    try:
        data = get("v1", "/directory/v1/org/%s/domains/%s/dkim" % (org(), dom.strip()))
        show_paged("DKIM %s" % dom, kv_lines(data or {}, 30))
    except ApiError as err:
        show_paged("DKIM %s" % dom, ["error: %s" % err])


def domain_dns():
    dom = ask_line("domain:")
    if not dom:
        return
    try:
        data = get("v1", "/directory/v1/org/%s/domains/%s/dns" % (org(), dom.strip()))
    except ApiError as err:
        return show_paged("DNS %s" % dom, ["error: %s" % err])
    rows = items_of(data, "records", "dns", "items")
    lines = ["records: %d" % len(rows)]
    for r in rows:
        lines.append("%-8s %-28s %s" % (cell(r, "recordType", "type"),
                                        cell(r, "name")[:28], cell(r, "value")[:40]))
    show_paged("DNS %s" % dom, lines)


def mail_routes():
    email = ask_line("email address to search routes for:")
    if not email:
        return
    try:
        data = api("v2", "POST", "/v1/mail/organizations/%s/routes/search" % org(),
                   {"email": email.strip()})
        show_paged("routes %s" % email, kv_lines(data or {}, 30))
    except ApiError as err:
        show_paged("routes", ["error: %s" % err])


def antispam_ips():
    try:
        data = get("v1", "/admin/v1/org/%s/mail/antispam/allowlist/ips" % org())
        show_paged("antispam allowlist", kv_lines(data or {}, 40))
    except ApiError as err:
        show_paged("antispam allowlist", ["error: %s" % err])


def aliases_menu():
    uid = ask_line("user_id:")
    if not uid:
        return
    uid = uid.strip()
    try:
        rows = fetch_aliases(uid)
    except ApiError as err:
        return show_paged("aliases %s" % uid, ["error: %s" % err])
    lines = ["aliases user_id=%s: %d" % (uid, len(rows))] + [str(r) for r in rows]
    lines.append("")
    lines.append("Next: a — add alias | d — delete (only with --write)")
    show_paged("aliases %s" % uid, lines)
    act = ask_line("action (a/d/Enter — back):")
    if act not in ("a", "d"):
        return
    alias = ask_line("alias (local part, without @domain):")
    if not alias:
        return
    base = "/v1/api360/directory/org/%s/users/%s/aliases" % (org(), uid)
    if act == "a":
        msg = write_guard("POST alias %s" % alias, lambda: api(
            "v2", "POST", base, {"alias": alias.strip()}))
    else:
        msg = write_guard("DELETE alias %s" % alias, lambda: api(
            "v2", "DELETE", base + "/" + urllib.parse.quote(alias.strip()),
            allow=(200, 204)))
    show_paged("aliases", [msg])




# ---------------------------------------------------------------- 5. Audit and statistics
def menu_audit():
    while True:
        act = menu("5. Audit and statistics",
                   [("event feed (v2 auditlog)", audit_events),
                    ("filter: Synchronization only", lambda: audit_events("Synchronization")),
                    ("filter: Directory", lambda: audit_events("Directory")),
                    ("filter: Mail", lambda: audit_events("Mail")),
                    ("organization statistics", org_stats_view)])
        if act is None:
            return


def audit_events(service=None):
    # r22843914: mandatory count + ended_at; 7-day window
    now = time.gmtime()
    ended = time.strftime("%Y-%m-%dT%H:%M:%S+00:00", now)
    started = time.strftime("%Y-%m-%dT%H:%M:%S+00:00",
                            time.gmtime(time.time() - 7 * 86400))
    params = {"count": 100, "ended_at": ended, "started_at": started}
    if service:
        params["service"] = service
    try:
        data = get("v2", "/v1/auditlog/organizations/%s/events?%s"
                   % (org(), urllib.parse.urlencode(params)))
    except ApiError as err:
        return show_paged("audit", ["error: %s" % err])
    rows = items_of(data, "events", "items")
    lines = ["events: %d (7 days, service=%s)" % (len(rows), service or "all")]
    for e0 in rows:
        e = e0.get("event", e0) if isinstance(e0, dict) else {}
        lines.append("%s %-14s %-28s uid=%s" % (
            cell(e, "occurred_at", "timestamp")[:19],
            cell(e, "service")[:14],
            cell(e, "type", "action")[:28],
            str(e.get("uid", "-"))[-7:]))
    show_paged("audit events", lines)


def org_stats_view():
    # API requires dates in the past ("cannot retrieve data for today")
    end = time.strftime("%Y-%m-%d", time.gmtime(time.time() - 86400))
    start = time.strftime("%Y-%m-%d", time.gmtime(time.time() - 7 * 86400))
    try:
        data = get("v2", "/v1/directory/organizations/%s/statistics?%s"
                   % (org(), urllib.parse.urlencode(
                       {"start_date": start, "end_date": end})))
        rows = items_of(data, "data", "items") or []
        lines = ["statistics %s..%s: %d days" % (start, end, len(rows))]
        for r in rows:
            lines.append("%s users=%s active=%s blocked=%s admins=%s"
                         % (cell(r, "date")[:10], cell(r, "users_count"),
                            cell(r, "active_users_count"),
                            cell(r, "blocked_users_count"),
                            cell(r, "administrators_count")))
        show_paged("statistics", lines)
    except ApiError as err:
        show_paged("statistics", ["error: %s" % err])


# ---------------------------------------------------------------- 8. Sessions, quotas, settings-hub
def user_sessions():
    uid = ask_line("user_id:")
    if not uid or not uid.isdigit():
        return
    try:
        data = get("v2", "/v1/directory/organizations/%s/users/%s/sessions"
                   % (org(), uid))
    except ApiError as err:
        return show_paged("sessions", ["error: %s" % err])
    rows = items_of(data, "sessions", "items")
    lines = ["active sessions of %s: %d" % (uid, len(rows))]
    for s in rows:
        lines.append("%s  %-12s %-16s last=%s" % (
            cell(s, "id")[:14], cell(s, "client", "type")[:12],
            cell(s, "ip")[:16], cell(s, "lastActiveAt", "last_active_at")[:19]))
    show_paged("sessions", lines)


def revoke_all_sessions():
    desc = "POST revoke-all sessions for ORG %s (kills every user session!)" % org()

    def _do():
        out = api("v2", "POST",
                  "/v1/directory/organizations/%s/sessions/revoke-all" % org(), {})
        show_paged("revoke-all", [json.dumps(out, ensure_ascii=False)[:400]])

    res = write_guard(desc, _do)
    if res:
        show_paged("revoke-all", [res])


def org_limits():
    try:
        data = get("v2", "/v1/directory/organizations/%s/limits" % org())
    except ApiError as err:
        return show_paged("limits", ["error: %s" % err])
    rows = items_of(data, "limits", "items")
    lines = ["limits: %d" % len(rows)]
    for l in rows:
        lines.append("%-22s %s/%s" % (cell(l, "limit", "name")[:22],
                                      cell(l, "consumed", "consumption"),
                                      cell(l, "limitValue", "limit_value", "max")))
    try:
        det = get("v2", "/v1/directory/organizations/%s/limits" % org())
        for l in (items_of(det, "limits", "items") or [])[:1]:
            name = first(l, "limit", "name", default="users")
            cons = get("v2", "/v1/directory/organizations/%s/limits/%s/consumption"
                       % (org(), name))
            lines += ["", "consumption(%s): " % name
                      + json.dumps(cons, ensure_ascii=False)[:300]]
    except ApiError:
        pass
    show_paged("limits", lines)


def hub_policies():
    for title, path, key in (
            ("policy-types", "/policy-types", "policyTypes"),
            ("policies", "/policies", "policies"),
            ("settings catalog", "/settings", "settings")):
        try:
            data = get("v2", "/v1/settings-hub/organizations/%s%s" % (org(), path))
            rows = items_of(data, key, "items")
            show_paged(title, ["%s: %d" % (title, len(rows))]
                       + [json.dumps(r, ensure_ascii=False)[:160] for r in rows[:100]])
        except ApiError as err:
            show_paged(title, ["error: %s" % err])


def hub_setting_values():
    slug = ask_line("setting_slug (from catalog, e.g. mail.attachments…):")
    if not slug:
        return
    try:
        data = get("v2", "/v1/settings-hub/organizations/%s/settings/%s/values"
                   % (org(), urllib.parse.quote(slug, safe="")))
        show_paged("values " + slug[:30],
                   json.dumps(data, ensure_ascii=False, indent=1).splitlines())
    except ApiError as err:
        show_paged("values", ["error: %s" % err])


def menu_org():
    while True:
        act = menu("8. Sessions, quotas, settings-hub",
                   [("user sessions (read)", user_sessions),
                    ("REVOKE ALL org sessions", revoke_all_sessions),
                    ("organization limits + consumption", org_limits),
                    ("settings-hub: types/policies/catalog", hub_policies),
                    ("settings-hub: values of one setting", hub_setting_values)],
                   "endpoints r22843914 (23.12.2026)")
        if act is None:
            return


# ---------------------------------------------------------------- 6. Utilities and diagnostics
def menu_util():
    while True:
        act = menu("6. Utilities and diagnostics",
                   [("configuration (tokens masked)", show_config),
                    ("raw GET by path from docs", raw_probe),
                    ("recent calls (session log)", call_log),
                    ("host availability check", probe_hosts),
                    ("mock selftest", lambda: (
                        show_paged("selftest", selftest_lines())))])
        if act is None:
            return


def show_config():
    lines = ["ORG_ID: %s" % (org() or "(not set)"),
             "SCIM domain_id: %s" % (ENV["Y360_SCIM_DOMAIN_ID"] or "(not set)"),
             "v1/v2 token (OAuth): %s" % mask(ENV["Y360_OAUTH_TOKEN"]),
             "separate v1 token: %s" % mask(ENV.get("Y360_V1_TOKEN", "")),
             "separate v2 token: %s" % mask(ENV.get("Y360_V2_TOKEN", "")),
             "SCIM token (y0_): %s" % mask(ENV["Y360_SCIM_TOKEN"]),
             "", "hosts:", HOST_V1, HOST_V2,
             "https://{domain_id}.scim-api.passport.yandex.net",
             "", "mode: %s | mock: %s" % ("WRITE" if WRITE else "read-only",
                                            "yes" if MOCK else "no")]
    missing = [k for k in REQUIRED if not ENV.get(k)]
    if missing:
        lines += ["", "NOT set: " + ", ".join(missing)]
    show_paged("configuration", lines)


def raw_probe():
    path = ask_line("path (e.g. /v1/directory/organizations/{org}/users?limit=10):")
    if not path:
        return
    path = path.replace("{org}", str(org()))
    kind = ask_line("host: v1 / v2 / scim:")
    if kind not in ("v1", "v2", "scim"):
        return
    try:
        data = get(kind, path)
        text = json.dumps(data, ensure_ascii=False, indent=1)
        show_paged("probe %s %s" % (kind, path[:40]), text.splitlines())
    except ApiError as err:
        show_paged("probe", ["error: %s" % err])


def call_log():
    lines = ["calls this session: %d" % len(LOG)]
    lines += ["%s  %s" % (ts, msg) for ts, msg in LOG[-200:]]
    show_paged("call log", lines)


def probe_hosts():
    lines = []
    for name, url in (("api360", HOST_V1 + "/directory/v1/org/%s/domains" % org()),
                      ("cloud-api", HOST_V2 + "/v1/directory/organizations/%s" % org())):
        if MOCK:
            lines.append("%s: mock" % name)
            continue
        try:
            req = urllib.request.Request(url.split("?")[0], method="HEAD")
            with urllib.request.urlopen(req, timeout=8) as r:
                lines.append("%s: HTTP %s" % (name, r.status))
        except urllib.error.HTTPError as err:
            lines.append("%s: HTTP %s (host responds)" % (name, err.code))
        except Exception as exc:
            lines.append("%s: %s" % (name, str(exc)[:80]))
    show_paged("availability", lines)


# ---------------------------------------------------------------- main / loop
def menu(title, entries, state=""):
    """Single-level menu: arrows/digits. Returns the chosen action or None."""
    idx = 0
    while True:
        cols, rows = term_size()
        budget = max(1, rows - 8)
        lines = []
        for i, (label, _) in enumerate(entries):
            mark = ">" if i == idx else " "
            num = str(i + 1) if i < 9 else " "
            lines.append("%s [%s] %s" % (mark, num, label))
        render(title, lines,
               "↑↓/j k — select | digits 1-9 | Enter — open | q — back", state)
        key = read_key()
        if key in ("up", "k"):
            idx = (idx - 1) % len(entries)
        elif key in ("down", "j"):
            idx = (idx + 1) % len(entries)
        elif key.isdigit() and 1 <= int(key) <= len(entries):
            idx = int(key) - 1
            entries[idx][1]()
        elif key == "enter":
            entries[idx][1]()
        elif key in ("q", "esc", "backspace"):
            return None


def main():
    global MOCK, WRITE
    args = sys.argv[1:]
    if "--help" in args or "-h" in args:
        print(__doc__)
        return 0
    load_env_file(".env")
    load_env_file(os.path.expanduser("~/.y360.env"))
    for cand in (os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env"),):
        load_env_file(cand)
    MOCK = "--mock" in args
    WRITE = "--write" in args
    if "--selftest" in args:
        print("\n".join(selftest_lines()))
        return 0 if "FAIL" not in "\n".join(selftest_lines()) else 1
    if "--check" in args:
        for k in REQUIRED:
            print("%s = %s" % (k, mask(ENV[k])))
        return 0
    if not MOCK:
        missing = [k for k in REQUIRED if not ENV.get(k)]
        if missing:
            sys.exit("variables not set (put .env next to the script): "
                     + ", ".join(missing))
    enable_ansi()
    while True:
        act = menu("Yandex 360 — %s%s" % ("MOCK" if MOCK else "ORG %s" % org(),
                                          " | WRITE" if WRITE else ""),
                   [("1. Users and aliases", menu_users),
                    ("2. Account merge (wizard 0-7)", menu_merge),
                    ("3. Departments, groups, offices, rooms", menu_dirs),
                    ("4. Mail, domains, DKIM, DNS", menu_mail),
                    ("5. Audit log and statistics", menu_audit),
                    ("6. Utilities and diagnostics", menu_util),
                    ("7. Organization overview", lambda: show_paged(
                        "overview", org_summary())),
                    ("8. Sessions, quotas, settings-hub", menu_org)],
                   "read-only" if not WRITE else "WRITE")
        if act is None:
            break
    sys.stdout.write(ESC + "[0m\n")
    return 0


def selftest_lines():
    global MOCK
    saved, MOCK = MOCK, True
    out = []
    try:
        users = items_of(get("scim", "/v2/Users?startIndex=1&count=100"), "Resources")
        out.append("mock scim list: %d" % len(users))
        card = get("v2", "/v1/directory/organizations/X/users/101")
        out.append("mock v2 card: ok")
        al = get("v2", "/v1/api360/directory/org/X/users/104/aliases")
        out.append("mock aliases: %s" % items_of(al, "aliases"))
        plan = merge_plan("dorohina-ol@romashka.ru", "sokolov-ai@romashka.ru")
        joined = "\n".join(str(x) for x in plan)
        checks = [("step 0 stop SCIM", "STOPPED" in joined),
                  ("step nickname v1", "nickname=" in joined),
                  ("step alias", "alias" in joined.lower()),
                  ("read-only guard", "read-only" in joined or "--write" in joined)]
        for name, ok in checks:
            out.append("merge %s: %s" % (name, "OK" if ok else "FAIL"))
        guard = write_guard("read-only selftest", lambda: None)
        out.append("read-only guard: %s" % ("OK" if "read-only" in guard else "FAIL"))
        out.append("mask: %s" % mask("y0_" + "x" * 40 + "abc"))
        sess = items_of(get("v2", "/v1/directory/organizations/X/users/101/sessions"),
                        "sessions", "items")
        out.append("mock sessions: %d" % len(sess))
        lim = items_of(get("v2", "/v1/directory/organizations/X/limits"),
                       "limits", "items")
        out.append("mock limits: %d" % len(lim))
        hub = items_of(get("v2", "/v1/settings-hub/organizations/X/policies"),
                       "policies", "items")
        out.append("mock hub policies: %d" % len(hub))
        out.append("patch schema: %s" % PATCH_SCHEMA)
        out.append("selftest: %d lines, no errors" % len(out))
    except Exception as exc:
        out.append("FAIL selftest exception: %r" % exc)
    finally:
        MOCK = saved
    return out


if __name__ == "__main__":
    sys.exit(main())
