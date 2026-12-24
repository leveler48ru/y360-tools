#!/usr/bin/env python3
r"""
y360_gui.py — graphical interface (Windows/Linux/macOS) for managing a
Yandex 360 organization. Tkinter is part of the Python standard library;
on Windows nothing extra is needed (the python.org build includes Tcl/Tk).

Usage:
  python y360_gui.py            — read .env next to the script, read-only
  python y360_gui.py --mock     — demo data of the fictional "Romashka", network untouched
  python y360_gui.py --env C:\path\.env
  python y360_gui.py --selftest-gui   — smoke test without showing a window (xvfb/headless)

The API layer (env, masks, retries, mock data, endpoints) is reused from
y360_tui.py — both files must sit side by side. Writes are disabled by
default; enable them with the "Write mode" checkbox — every
action then asks for confirmation. Token values are never shown, only masks.
"""
import argparse
import json
import os
import queue
import sys
import threading
import time
import urllib.parse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import y360_tui as core

try:
    import tkinter as tk
    from tkinter import ttk, messagebox, filedialog
except ImportError as exc:
    sys.exit("tkinter required: %s\nWindows: install Python from python.org "
             "(with the tcl/tk option), Linux: apt install python3-tk" % exc)

APP_TITLE = "Yandex 360 — admin console"
SERVICES = ["(all)", "Synchronization", "Directory", "Mail", "Disk",
            "Portal", "Calendar"]


# ---------------------------------------------------------------- helpers
def jdump(data):
    return json.dumps(data, ensure_ascii=False, indent=1, default=str)


def rows_of(data, *list_keys):
    return core.items_of(data, *list_keys) if isinstance(data, (dict, list)) else []


# ---------------------------------------------------------------- application
class App:
    def __init__(self, root, mock=False, env_file=None):
        self.root = root
        self.q = queue.Queue()
        self.write_mode = tk.BooleanVar(value=False)
        self.busy_count = 0
        if mock:
            core.MOCK = True
        root.title(APP_TITLE + (" — MOCK" if core.MOCK else ""))
        root.geometry("1120x720")
        root.minsize(880, 560)
        self.build_statusbar()
        self.nb = ttk.Notebook(root)
        self.nb.pack(fill="both", expand=True, padx=6, pady=(6, 0))
        self.tab_users = UsersTab(self)
        self.tab_merge = MergeTab(self)
        self.tab_dirs = DirsTab(self)
        self.tab_mail = MailTab(self)
        self.tab_audit = AuditTab(self)
        self.tab_util = UtilTab(self)
        self.build_menu()
        for tab, title in ((self.tab_users, "Users"),
                           (self.tab_merge, "Merge accounts"),
                           (self.tab_dirs, "Departments and groups"),
                           (self.tab_mail, "Mail and domains"),
                           (self.tab_audit, "Audit"),
                           (self.tab_util, "Utilities")):
            self.nb.add(tab, text=title)
        core.WRITE = False
        self.setup_clipboard()
        self.poll()

    def setup_clipboard(self):
        """Windows-style Ctrl+A/C/V/X: ttk widgets on Linux Tk lack them."""
        root = self.root

        def do_copy(w):
            try:
                sel = w.selection_get()
            except Exception:
                sel = ""
            if sel:
                root.clipboard_clear()
                root.clipboard_append(sel)
            return "break"

        def do_paste(w):
            try:
                chunk = root.clipboard_get()
            except Exception:
                return "break"
            try:
                if w.selection_present():
                    w.delete("sel.first", "sel.last")
                w.insert("insert", chunk)
            except Exception:
                pass
            return "break"

        def do_cut(w):
            do_copy(w)
            try:
                if w.selection_present():
                    w.delete("sel.first", "sel.last")
            except Exception:
                pass
            return "break"

        def sel_all_entry(w):
            try:
                w.select_range(0, "end")
                w.icursor("end")
            except Exception:
                pass
            return "break"

        for cls in ("TEntry", "Entry", "TCombobox"):
            root.bind_class(cls, "<Control-a>", lambda e: sel_all_entry(e.widget))
            root.bind_class(cls, "<Control-A>", lambda e: sel_all_entry(e.widget))
            root.bind_class(cls, "<Control-c>", lambda e: do_copy(e.widget))
            root.bind_class(cls, "<Control-C>", lambda e: do_copy(e.widget))
            root.bind_class(cls, "<Control-v>", lambda e: do_paste(e.widget))
            root.bind_class(cls, "<Control-V>", lambda e: do_paste(e.widget))
            root.bind_class(cls, "<Control-x>", lambda e: do_cut(e.widget))
            root.bind_class(cls, "<Control-X>", lambda e: do_cut(e.widget))

        def sel_all_text(w):
            try:
                w.tag_add("sel", "1.0", "end-1c")
                w.mark_set("insert", "end-1c")
            except Exception:
                pass
            return "break"

        def copy_text(w):
            sel = w.tag_ranges("sel")
            chunk = w.get(*sel) if sel else w.get("1.0", "end-1c")
            if chunk:
                root.clipboard_clear()
                root.clipboard_append(chunk)
                self.status("copied %d chars" % len(chunk))
            return "break"

        root.bind_class("Text", "<Control-a>", lambda e: sel_all_text(e.widget))
        root.bind_class("Text", "<Control-A>", lambda e: sel_all_text(e.widget))
        root.bind_class("Text", "<Control-c>", lambda e: copy_text(e.widget))
        root.bind_class("Text", "<Control-C>", lambda e: copy_text(e.widget))

        def paste_text(w):
            try:
                chunk = root.clipboard_get()
            except Exception:
                return "break"
            try:
                if w.tag_ranges("sel"):
                    w.delete("sel.first", "sel.last")
                w.insert("insert", chunk)
            except Exception:
                pass
            return "break"

        def cut_text(w):
            copy_text(w)
            try:
                if w.tag_ranges("sel"):
                    w.delete("sel.first", "sel.last")
            except Exception:
                pass
            return "break"

        root.bind_class("Text", "<Control-v>", lambda e: paste_text(e.widget))
        root.bind_class("Text", "<Control-V>", lambda e: paste_text(e.widget))
        root.bind_class("Text", "<Control-x>", lambda e: cut_text(e.widget))
        root.bind_class("Text", "<Control-X>", lambda e: cut_text(e.widget))

    # -- menu/status
    def build_menu(self):
        menubar = tk.Menu(self.root)
        m_file = tk.Menu(menubar, tearoff=0)
        m_file.add_command(label="Reload .env", command=self.reload_env)
        m_file.add_command(label="Configuration (masks)…",
                           command=self.tab_util.show_config)
        m_file.add_separator()
        m_file.add_command(label="Exit", command=self.root.destroy)
        m_mode = tk.Menu(menubar, tearoff=0)
        m_mode.add_checkbutton(label="Write mode (--write)",
                               variable=self.write_mode,
                               command=self.mode_changed)
        m_help = tk.Menu(menubar, tearoff=0)
        m_help.add_command(label="About", command=self.about)
        menubar.add_cascade(label="File", menu=m_file)
        menubar.add_cascade(label="Mode", menu=m_mode)
        menubar.add_cascade(label="Help", menu=m_help)
        self.root.config(menu=menubar)

    def build_statusbar(self):
        bar = ttk.Frame(self.root)
        bar.pack(fill="x", side="bottom", padx=6, pady=4)
        self.mode_lbl = ttk.Label(bar, text="READ-ONLY", foreground="#0a7d00")
        self.mode_lbl.pack(side="left")
        ttk.Label(bar, text="  |  org=%s  |  " % (core.org() or "?")).pack(side="left")
        self.busy_lbl = ttk.Label(bar, text="ready")
        self.busy_lbl.pack(side="left")
        self.status_lbl = ttk.Label(bar, text="", anchor="e")
        self.status_lbl.pack(side="right", fill="x", expand=True)

    def mode_changed(self):
        core.WRITE = self.write_mode.get()
        if core.WRITE:
            self.mode_lbl.config(text="WRITE ENABLED", foreground="#b00020")
            self.status("Write mode enabled. Every action will ask "
                        "for confirmation.")
        else:
            self.mode_lbl.config(text="READ-ONLY", foreground="#0a7d00")
            self.status("Write mode disabled.")

    def about(self):
        messagebox.showinfo(
            "About",
            "%s\n%s\n\nAPI layer: y360_tui.py (stdlib+urllib)\n"
            "Hosts:\n  v1 %s (deprecated, nickname)\n  v2 %s\n"
            "  SCIM https://{domain_id}.scim-api.passport.yandex.net\n\n"
            "Tokens: only from .env/environment; shown as masks."
            % (APP_TITLE, core.APP, core.HOST_V1, core.HOST_V2))

    def reload_env(self):
        path = filedialog.askopenfilename(
            title=".env file", filetypes=[("env", ".env*"), ("all", "*.*")])
        if path and core.load_env_file(path):
            self.status(".env loaded: %s" % os.path.basename(path))
            self.tab_util.show_config()
        elif path:
            messagebox.showwarning(".env", "File not found/unreadable")

    def status(self, text):
        self.status_lbl.config(text=text[:160])

    # -- background API calls
    def call(self, kind, method, path, body=None, done=None,
             allow=(200, 201, 204), what=None):
        """Non-blocking request; the result arrives via the queue and done(data)."""
        self.busy_count += 1
        self.busy_lbl.config(text="request: %s" % (what or path[:60]))

        def worker():
            try:
                out = core.api(kind, method, path, body, allow=allow)
                err = None
            except core.ApiError as exc:
                out, err = None, str(exc)
            except Exception as exc:
                out, err = None, "%s: %s" % (type(exc).__name__, exc)
            self.q.put((done, out, err, what or "%s %s" % (method, path)))
        threading.Thread(target=worker, daemon=True).start()

    def poll(self):
        try:
            while True:
                done, out, err, what = self.q.get_nowait()
                self.busy_count = max(0, self.busy_count - 1)
                if self.busy_count == 0:
                    self.busy_lbl.config(text="ready")
                if err:
                    self.status("%s → ERROR: %s" % (what, err))
                    if done:
                        done(None, err)
                else:
                    self.status("%s → ok" % what)
                    if done:
                        done(out, None)
        except queue.Empty:
            pass
        self.root.after(120, self.poll)

    def guard_write(self, desc, fn):
        """Writes only in write mode and with explicit confirmation."""
        if not self.write_mode.get():
            messagebox.showinfo(
                "Read-only",
                "Action blocked (read-only mode):\n%s\n\n"
                "Enable Mode → Write mode if you are sure." % desc)
            return False
        if not messagebox.askyesno("Write confirmation", desc,
                                   icon="warning", default="no"):
            self.status("cancelled: %s" % desc)
            return False
        fn()
        return True


# ---------------------------------------------------------------- base tab
class Tab(ttk.Frame):
    def __init__(self, app):
        super().__init__(app.nb)
        self.app = app

    def _put_text(self, text, err=None):
        self.out.delete("1.0", "end")
        self.out.insert("end", ("ERROR: %s\n" % err) if err else (text or ""))

    def _put_lines(self, lines):
        self._put_text("\n".join(lines) + "\n")

    def output_pane(self, master, height=18):
        # never state="disabled": on Windows a disabled Text refuses focus,
        # so mouse selection and Ctrl+C/V/X silently die there
        txt = tk.Text(master, wrap="word", height=height, font=("Consolas", 10),
                      background="#f6f6f6")
        txt.pack(fill="both", expand=True)
        return txt

    def put(self, txt, data, err=None):
        txt.delete("1.0", "end")
        if err:
            txt.insert("end", "ERROR: %s\n" % err)
        elif data is None:
            txt.insert("end", "(empty response)\n")
        else:
            txt.insert("end", jdump(data) + "\n")


def run_bg(app, fn, done, what):
    """Run an arbitrary synchronous function (a series of requests) in a background thread."""
    app.busy_count += 1
    app.busy_lbl.config(text=what[:60])

    def worker():
        try:
            out, err = fn(), None
        except core.ApiError as exc:
            out, err = None, str(exc)
        except Exception as exc:
            out, err = None, "%s: %s" % (type(exc).__name__, exc)
        app.q.put((done, out, err, what))
    threading.Thread(target=worker, daemon=True).start()


# ================================================================ USERS
class UsersTab(Tab):
    def __init__(self, app):
        super().__init__(app)
        top = ttk.Frame(self)
        top.pack(fill="x", padx=6, pady=6)
        ttk.Button(top, text="Refresh (v2)", command=self.refresh).pack(side="left")
        ttk.Label(top, text="  Search (nickname/email, v1):").pack(side="left")
        self.search_var = tk.StringVar()
        ent = ttk.Entry(top, textvariable=self.search_var, width=26)
        ent.pack(side="left")
        ent.bind("<Return>", lambda e: self.search())
        ttk.Button(top, text="Find", command=self.search).pack(side="left")
        ttk.Button(top, text="Card v2", command=lambda: self.card("v2")
                   ).pack(side="left", padx=(14, 0))
        ttk.Button(top, text="Card SCIM", command=lambda: self.card("scim")
                   ).pack(side="left")
        ttk.Button(top, text="Aliases", command=self.aliases).pack(side="left")
        ttk.Button(top, text="Statistics", command=self.stats).pack(side="left")

        mid = ttk.Panedwindow(self, orient="vertical")
        mid.pack(fill="both", expand=True, padx=6, pady=(0, 6))
        frame = ttk.Frame(mid)
        mid.add(frame, weight=3)
        cols = ("id", "userName", "displayName")
        self.tree = ttk.Treeview(frame, columns=cols, show="headings",
                                 selectmode="browse")
        for cid, title, w in (("id", "user_id", 160),
                              ("userName", "login", 280),
                              ("displayName", "name", 240)):
            self.tree.heading(cid, text=title)
            self.tree.column(cid, width=w, anchor="w")
        vsb = ttk.Scrollbar(frame, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=vsb.set)
        self.tree.pack(side="left", fill="both", expand=True)
        vsb.pack(side="left", fill="y")
        self.tree.bind("<<TreeviewSelect>>", self.on_select)
        self.tree.bind("<Double-1>", lambda e: self.card("v2"))
        self.out = self.output_pane(mid)
        mid.add(self.out, weight=2)
        self.uid = None
        self.all_users = []

    def on_select(self, _event=None):
        sel = self.tree.selection()
        self.uid = str(self.tree.item(sel[0], "values")[0]) if sel else None

    def refresh(self):
        def done(data, err):
            if err:
                self.put(self.out, None, err)
                return
            self.all_users = data or []
            self._populate(self.all_users)
            self.put(self.out, {"loaded": len(self.all_users),
                                "hint": "double click — v2 card"})
        run_bg(self.app, core.fetch_users_v2, done, "v2 user list")

    def _populate(self, users):
        self.tree.delete(*self.tree.get_children())
        for u in users:
            self.tree.insert("", "end", values=(
                core.first(u, "id", "userId", default="?"),
                core.first(u, "userName", "login", "email", default=""),
                core.first(u, "displayName", "name", default="")))
        self.app.status("users: %d" % len(users))

    def search(self):
        needle = self.search_var.get().strip()
        if not needle:
            self._populate(self.all_users)
            self.put(self.out, {"hint": "empty box — full list restored"})
            return
        low = needle.lower()
        local = [u for u in self.all_users
                 if low in " ".join(
                     str(core.first(u, k, default="") or "")
                     for k in ("userName", "login", "email", "nickname",
                               "displayName", "name",
                               "defaultEmail", "default_email"
                           )).lower()]
        if local:
            self._populate(local)
            self.put(self.out, {"search": "%s — %d in list" % (needle, len(local))})
            return
        params = ({"nickname": needle} if "@" not in needle
                  else {"email": needle})

        def work():
            path = "/v1/directory/organizations/%s/users?%s" % (
                core.org(), urllib.parse.urlencode(params))
            data = core.get("v2", path)
            return core.items_of(data, "items", "users")
        run_bg(self.app, work,
               lambda rows, err: (self._populate(rows or []) if not err
                                  else self.put(self.out, None, err)),
               "search %s" % needle)

    def _uid_or_ask(self):
        if self.uid:
            return self.uid
        from tkinter import simpledialog
        val = simpledialog.askstring("user_id", "Enter user_id:",
                                     parent=self)
        return str(val).strip() if val else None

    def card(self, src):
        uid = self._uid_or_ask()
        if not uid:
            return

        def work():
            return "\n".join(core.user_card(uid, src=src))
        run_bg(self.app, work,
               lambda d, e: self._put_text(d, e),
               "card %s %s" % (src, uid))

    def aliases(self):
        uid = self._uid_or_ask()
        if not uid:
            return

        def work():
            try:
                rows = core.fetch_aliases(uid)
                return "\n".join("%s" % a for a in rows) or "none"
            except core.ApiError as err:
                raise err
        run_bg(self.app, work,
               lambda d, e: self._put_text(d, e),
               "aliases %s" % uid)

    def stats(self):
        uid = self.uid  # selected tree row; empty = everyone

        def work():
            if uid:
                rows = core.fetch_user_stats(uid)
                return "\n".join(core.user_stats_lines({"items": rows},
                                                       uid=uid))
            start = time.strftime("%Y-%m-%d",
                                  time.gmtime(time.time() - 8 * 86400))
            end = time.strftime("%Y-%m-%d",
                                time.gmtime(time.time() - 86400))
            data = core.get("v2", "/v1/directory/organizations/%s/users/"
                                  "statistics?start_date=%s&end_date=%s"
                            % (core.org(), start, end))
            return "\n".join(core.user_stats_lines(data, days=8))
        run_bg(self.app, work, self._put_text,
               "statistics %s" % ("uid=" + uid if uid else "all (select a "
                                  "row for a personal report)"))


# ================================================================ MERGE
class MergeTab(Tab):
    """Account merge wizard (SCIM steps 0-7), order-critical."""

    def __init__(self, app):
        super().__init__(app)
        top = ttk.LabelFrame(self, text="Merge account (rename without "
                                        "losing mail/files)")
        top.pack(fill="x", padx=6, pady=6)
        grid = ttk.Frame(top)
        grid.pack(fill="x", padx=6, pady=4)
        self.old_var = tk.StringVar()
        self.new_var = tk.StringVar()
        self.disp_var = tk.StringVar()
        for row, (label, var, hint) in enumerate((
                ("old login:", self.old_var, "dorohina-ol@romashka.ru"),
                ("new login:", self.new_var, "sokolov-ai@romashka.ru"),
                ("display_name:", self.disp_var, "optional"))):
            ttk.Label(grid, text=label).grid(row=row, column=0, sticky="e",
                                             padx=(0, 4), pady=2)
            ent = ttk.Entry(grid, textvariable=var, width=36)
            ent.grid(row=row, column=1, sticky="w", pady=2)
            ttk.Label(grid, text="  e.g. %s" % hint, foreground="#777"
                      ).grid(row=row, column=2, sticky="w")
        btns = ttk.Frame(top)
        btns.pack(fill="x", padx=6, pady=(0, 6))
        ttk.Button(btns, text="1. Build plan", command=self.plan
                   ).pack(side="left")
        ttk.Button(btns, text="2. Run selected step",
                   command=self.run_step).pack(side="left", padx=8)
        ttk.Label(btns, foreground="#777",
                  text="steps run strictly one by one, each with "
                       "confirmation; requires Write mode"
                  ).pack(side="left")

        mid = ttk.Panedwindow(self, orient="vertical")
        mid.pack(fill="both", expand=True, padx=6, pady=(0, 6))
        plan_frame = ttk.Frame(mid)
        mid.add(plan_frame, weight=3)
        self.steps_list = tk.Listbox(plan_frame, font=("Consolas", 10),
                                     activestyle="dotbox")
        psb = ttk.Scrollbar(plan_frame, orient="vertical",
                            command=self.steps_list.yview)
        self.steps_list.configure(yscrollcommand=psb.set)
        self.steps_list.pack(side="left", fill="both", expand=True)
        psb.pack(side="left", fill="y")
        self.out = self.output_pane(mid)
        mid.add(self.out, weight=2)
        self.steps = []        # [(description, fn or None)]
        self.ctx = {}

    # -- analysis (read-only)
    def plan(self):
        old = self.old_var.get().strip().lower()
        new = self.new_var.get().strip().lower()
        disp = self.disp_var.get().strip()
        if not old or not new:
            messagebox.showwarning("Merge", "Fill in old and new login")
            return
        if old.split("@")[-1] != new.split("@")[-1]:
            messagebox.showwarning(
                "Merge",
                "Different domains - that is another scenario (migration "
                "between organizations). Only the local part of the "
                "address can be changed here.")
            return

        def work():
            ctx = {"old": old, "new": new, "display": disp,
                   "old_nick": old.split("@")[0],
                   "new_nick": new.split("@")[0]}
            ctx["u_old"] = core.scim_find_user(old)
            ctx["u_dup"] = core.scim_find_user(new)
            ctx["clash"] = core.catalog_find_email(new) if ctx["u_dup"] else []
            stray = []
            data = core.get("scim", "/v2/Users?startIndex=1&count=100")
            for user in core.items_of(data, "Resources"):
                if ctx["u_old"] and user.get("id") == ctx["u_old"]["id"]:
                    continue
                if any((e.get("value") or "").lower() == new
                       for e in user.get("emails", [])):
                    stray.append(user)
            ctx["stray"] = stray
            return ctx
        run_bg(self.app, work, self._plan_done, "merge pre-checks")

    def _plan_done(self, ctx, err):
        if err or not ctx:
            self.put(self.out, None, err or "empty response")
            return
        self.ctx = ctx
        self.steps = []
        lines = []
        u_old, u_dup = ctx["u_old"], ctx["u_dup"]
        if not u_old:
            self.put(self.out, None,
                     "SCIM: account %s not found - check the login, stop"
                     % ctx["old"])
            return
        add = self._add_step
        add("0. MANUAL: stop the SCIM sync service in admin UI "
            "(otherwise the connector rolls the rename back)", None)
        lines.append("old account: uid=%s" % u_old["id"])
        if u_dup:
            clash = [core.first(c, "id", "userId", default="?")
                     for c in ctx["clash"]]
            lines.append("!! duplicate %s exists: uid=%s; catalog has the "
                         "address assigned to: %s"
                         % (ctx["new"], u_dup["id"], clash))
            if clash:
                lines.append("!! mail of the duplicate cannot be "
                             "\"merged\": copy via IMAP or keep it as a "
                             "shared mailbox")
            add("1. DELETE duplicate SCIM uid=%s (BEFORE renaming)"
                % u_dup["id"], lambda: core.api(
                    "scim", "DELETE", "/v2/Users/%s" % u_dup["id"],
                    allow=(200, 204, 404)))
        else:
            lines.append("no duplicate - plain rename, step 1 skipped")
        if ctx["stray"]:
            for user in ctx["stray"]:
                keep = [e for e in user.get("emails", [])
                        if (e.get("value") or "").lower() != ctx["new"]]
                lines.append("!! %s hangs in emails of foreign uid=%s"
                             % (ctx["new"], user["id"]))
                add("2. Clean emails of foreign uid=%s" % user["id"],
                    lambda u=user["id"], k=keep: core.api(
                        "scim", "PATCH", "/v2/Users/%s" % u,
                        core.patch_ops([{"op": "replace", "path": "emails",
                                         "value": k}])))
        else:
            lines.append("2. %s is not on any foreign account - ok" % ctx["new"])
        add("3. SCIM replace userName: %s -> %s (uid=%s)"
            % (ctx["old"], ctx["new"], u_old["id"]),
            lambda: core.api("scim", "PATCH", "/v2/Users/%s" % u_old["id"],
                             core.patch_ops([{"op": "replace",
                                              "path": "userName",
                                              "value": ctx["new"]}])))
        add("4. SCIM replace emails array: %s -> %s"
            % (ctx["old"], ctx["new"]), self._emails_fn)
        add("5. v1 PATCH nickname=%s (deprecated api360: the nick lives "
            "only there)" % ctx["new_nick"],
            lambda: core.api(
                "v1", "PATCH",
                "/directory/v1/org/%s/users/%s" % (core.org(), u_old["id"]),
                {"nickname": ctx["new_nick"]}))
        body = {"default_email": ctx["new"]}
        if ctx["display"]:
            body["display_name"] = ctx["display"]
        add("6. v2 PATCH default_email=%s%s"
            % (ctx["new"],
               (", display_name=%s" % ctx["display"]) if ctx["display"] else ""),
            lambda: core.api(
                "v2", "PATCH",
                "/v1/directory/organizations/%s/users/%s"
                % (core.org(), u_old["id"]), dict(body)))
        add("7. POST alias %s (old address keeps receiving mail)"
            % ctx["old_nick"],
            lambda: core.api(
                "v2", "POST",
                "/v1/api360/directory/org/%s/users/%s/aliases"
                % (core.org(), u_old["id"]), {"alias": ctx["old_nick"]}))
        add("8. MANUAL: enable SCIM sync; then check the Audit tab "
            "service=Synchronization - the connector should match uid=%s, "
            "not create a new user" % u_old["id"], None)
        self.steps_list.delete(0, "end")
        for desc, fn in self.steps:
            mark = "" if fn else "  [manual]"
            self.steps_list.insert("end", desc + mark)
        self.put(self.out, {"pre-checks": lines,
                            "mode": "WRITE" if self.app.write_mode.get()
                            else "read-only (steps 1-7 blocked)",
                            "order": "critical; run steps one by one"})

    def _add_step(self, desc, fn):
        self.steps.append((desc, fn))

    def _emails_fn(self):
        uid = self.ctx["u_old"]["id"]
        me = core.get("scim", "/v2/Users/%s" % uid) or {}
        emails = [dict(e) for e in me.get("emails", [])]
        for entry in emails:
            if (entry.get("value") or "").lower() == self.ctx["old"]:
                entry["value"], entry["primary"] = self.ctx["new"], True
        return core.api("scim", "PATCH", "/v2/Users/%s" % uid,
                        core.patch_ops([{"op": "replace", "path": "emails",
                                         "value": emails}]))

    def run_step(self):
        sel = self.steps_list.curselection()
        if not sel:
            messagebox.showinfo("Merge", "First \"Build plan\", then pick "
                                         "a step in the list")
            return
        idx = sel[0]
        if idx >= len(self.steps):
            return
        desc, fn = self.steps[idx]
        if fn is None:
            messagebox.showinfo("Step runs manually", desc)
            return
        if not self.app.guard_write(desc, lambda: run_bg(
                self.app, fn,
                lambda d, e: self.put(self.out, d, e),
                "step %d" % idx)):
            return


# ================================================================ DEPARTMENTS/GROUPS
class DirsTab(Tab):
    """Generic tab: endpoint dropdown + button."""
    ENDPOINTS = [
        ("departments (v2)", "v2", "/v1/directory/organizations/%s/departments"),
        ("departments (v1 api360)", "v1", "/directory/v1/org/%s/departments"),
        ("groups (v2)", "v2", "/v1/directory/organizations/%s/groups"),
        ("groups (v1)", "v1", "/directory/v1/org/%s/groups"),
        ("offices (v2)", "v2", "/v1/directory/organizations/%s/offices"),
        ("rooms (v2)", "v2", "/v1/directory/organizations/%s/rooms"),
        ("external contacts (v1)", "v1",
         "/directory/v1/org/%s/external_contacts"),
        ("organization logo (v2)", "v2",
         "/v1/directory/organizations/%s/logo"),
    ]

    def __init__(self, app):
        super().__init__(app)
        top = ttk.Frame(self)
        top.pack(fill="x", padx=6, pady=6)
        self.combo = ttk.Combobox(top, state="readonly", width=34,
                                  values=[e[0] for e in self.ENDPOINTS])
        self.combo.current(0)
        self.combo.pack(side="left")
        ttk.Button(top, text="Show", command=self.fetch).pack(side="left",
                                                                  padx=6)
        ttk.Button(top, text="Group members (gid)…",
                   command=self.members).pack(side="left", padx=(14, 0))
        self.gid_var = tk.StringVar()
        ttk.Entry(top, textvariable=self.gid_var, width=10).pack(side="left",
                                                                 padx=4)
        self.out = self.output_pane(self, height=30)
        self.out.pack(fill="both", expand=True, padx=6, pady=(0, 6))

    def fetch(self):
        label, kind, path = self.ENDPOINTS[self.combo.current()]
        path = path % core.org()
        self.app.call(kind, "GET", path,
                      done=lambda d, e: self.put(self.out, d, e),
                      what=label)

    def members(self):
        gid = self.gid_var.get().strip()
        if not gid:
            messagebox.showinfo("Group", "Enter group id next to the button")
            return
        path = "/directory/v2/org/%s/groups/%s/members" % (core.org(), gid)
        self.app.call("v1", "GET", path,
                      done=lambda d, e: self.put(self.out, d, e),
                      what="group members %s" % gid)


# ================================================================ MAIL
class MailTab(Tab):
    def __init__(self, app):
        super().__init__(app)
        top = ttk.Frame(self)
        top.pack(fill="x", padx=6, pady=6)
        for text, cmd in (("domains", self.domains),
                          ("DKIM…", self.dkim), ("DNS…", self.dns),
                          ("mail-settings", self.mail_settings),
                          ("routes…", self.routes),
                          ("rules (v1)", self.routing_rules),
                          ("antispam allowlist", self.antispam),
                          ("shared mailboxes", self.shared),
                          ("delegated", self.delegated),
                          ("aliases (uid)…", self.aliases)):
            ttk.Button(top, text=text, command=cmd).pack(side="left", padx=2)
        ask = ttk.Frame(self)
        ask.pack(fill="x", padx=6)
        ttk.Label(ask, text="argument (domain / email / uid):").pack(side="left")
        self.arg_var = tk.StringVar()
        ttk.Entry(ask, textvariable=self.arg_var, width=34).pack(side="left",
                                                                 padx=4)
        self.out = self.output_pane(self, height=30)
        self.out.pack(fill="both", expand=True, padx=6, pady=6)

    def _arg(self, hint):
        val = self.arg_var.get().strip()
        if not val:
            messagebox.showinfo("Argument required",
                                "Enter %s in the argument field" % hint)
            return None
        return val

    def domains(self):
        self.app.call("v1", "GET", "/directory/v1/org/%s/domains" % core.org(),
                      done=lambda d, e: self.put(self.out, d, e),
                      what="domains")

    def dkim(self):
        dom = self._arg("domain (romashka.ru)")
        if dom:
            self.app.call("v1", "GET",
                          "/directory/v1/org/%s/domains/%s/dkim"
                          % (core.org(), urllib.parse.quote(dom)),
                          done=lambda d, e: self.put(self.out, d, e),
                          what="DKIM %s" % dom)

    def dns(self):
        dom = self._arg("domain")
        if dom:
            self.app.call("v1", "GET",
                          "/directory/v1/org/%s/domains/%s/dns"
                          % (core.org(), urllib.parse.quote(dom)),
                          done=lambda d, e: self.put(self.out, d, e),
                          what="DNS %s" % dom)

    def mail_settings(self):
        self.app.call("v2", "GET",
                      "/v1/admin/org/%s/mail-settings" % core.org(),
                      done=lambda d, e: self.put(self.out, d, e),
                      what="mail-settings")

    def routes(self):
        email = self._arg("email address")
        if email:
            self.app.call("v2", "POST",
                          "/v1/mail/organizations/%s/routes/search"
                          % core.org(), {"email": email},
                          done=lambda d, e: self.put(self.out, d, e),
                          what="routes %s" % email)

    def routing_rules(self):
        self.app.call("v1", "GET",
                      "/admin/v1/org/%s/mail/routing/rules" % core.org(),
                      done=lambda d, e: self.put(self.out, d, e),
                      what="routing rules")

    def antispam(self):
        self.app.call("v1", "GET",
                      "/admin/v1/org/%s/mail/antispam/allowlist/ips"
                      % core.org(),
                      done=lambda d, e: self.put(self.out, d, e),
                      what="antispam allowlist")

    def shared(self):
        self.app.call("v1", "GET",
                      "/admin/v1/org/%s/mailboxes/shared" % core.org(),
                      done=lambda d, e: self.put(self.out, d, e),
                      what="shared mailboxes")

    def delegated(self):
        self.app.call("v1", "GET",
                      "/admin/v1/org/%s/mailboxes/delegated" % core.org(),
                      done=lambda d, e: self.put(self.out, d, e),
                      what="delegated")

    def aliases(self):
        uid = self._arg("user_id")
        if not uid:
            return
        base = "/v1/api360/directory/org/%s/users/%s/aliases" % (core.org(),
                                                                 uid)
        self.app.call("v2", "GET", base,
                      done=lambda d, e: self.put(self.out, d, e),
                      what="aliases %s" % uid)


# ================================================================ AUDIT
class AuditTab(Tab):
    def __init__(self, app):
        super().__init__(app)
        top = ttk.Frame(self)
        top.pack(fill="x", padx=6, pady=6)
        ttk.Label(top, text="service:").pack(side="left")
        self.svc = ttk.Combobox(top, state="readonly", width=16,
                                values=SERVICES)
        self.svc.current(0)
        self.svc.pack(side="left", padx=4)
        ttk.Label(top, text="limit:").pack(side="left")
        self.lim_var = tk.StringVar(value="50")
        ttk.Entry(top, textvariable=self.lim_var, width=6).pack(side="left",
                                                                padx=4)
        ttk.Button(top, text="Fetch events", command=self.fetch).pack(
            side="left", padx=6)
        ttk.Button(top, text="Synchronization only",
                   command=lambda: self.fetch("Synchronization")).pack(
            side="left")
        ttk.Button(top, text="Organization statistics",
                   command=self.stats).pack(side="left", padx=14)
        self.out = self.output_pane(self, height=10)
        self.out.pack(side="bottom", fill="x", padx=6, pady=(0, 6))
        cols = ("ts", "service", "actor", "action")
        self.tree = ttk.Treeview(self, columns=cols, show="headings")
        for cid, title, w in (("ts", "time", 150), ("service", "service", 120),
                              ("actor", "actor", 160),
                              ("action", "action/target", 420)):
            self.tree.heading(cid, text=title)
            self.tree.column(cid, width=w, anchor="w")
        vsb = ttk.Scrollbar(self, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=vsb.set)
        self.tree.pack(side="left", fill="both", expand=True, padx=(6, 0),
                       pady=6)
        vsb.pack(side="left", fill="y", pady=6)
        self.tree.bind("<Double-1>", self.on_dbl)
        self.events = []

    def fetch(self, service=None):
        if service is None:
            sel = self.svc.get()
            service = None if sel == "(all)" else sel
        # API (r22843914): count + ended_at are mandatory
        try:
            cnt = max(1, min(100, int(self.lim_var.get().strip() or "50")))
        except ValueError:
            cnt = 50
        now = time.time()
        params = {"count": cnt,
                  "ended_at": time.strftime("%Y-%m-%dT%H:%M:%S+00:00",
                                            time.gmtime(now)),
                  "started_at": time.strftime("%Y-%m-%dT%H:%M:%S+00:00",
                                              time.gmtime(now - 7 * 86400))}
        if service:
            params["service"] = service
        path = "/v1/auditlog/organizations/%s/events?%s" % (
            core.org(), urllib.parse.urlencode(params))

        def done(data, err):
            self.tree.delete(*self.tree.get_children())
            raw = rows_of(data, "events", "items") if not err else []
            self.events = [e.get("event", e) if isinstance(e, dict) else {}
                           for e in raw]
            for ev in self.events:
                actor = core.first(ev, "actor.user", "actor.source",
                                   default="?")
                target = core.first(ev, "target.user", "target.group",
                                    "target.domain", default="")
                self.tree.insert("", "end", values=(
                    str(core.first(ev, "occurred_at", "timestamp", default=""))[:19],
                    core.first(ev, "service", default=""),
                    str(actor)[:24],
                    (str(core.first(ev, "type", "action", default="")) + " "
                     + str(target))[:110]))
            self.app.status("audit: %d events (service=%s)"
                            % (len(self.events), service or "all"))
        self.app.call("v2", "GET", path, done=done,
                      what="audit service=%s" % (service or "all"))

    def on_dbl(self, _event):
        sel = self.tree.selection()
        if sel:
            idx = self.tree.index(sel[0])
            if idx < len(self.events):
                messagebox.showinfo("Event", jdump(self.events[idx]))

    def stats(self):
        # API requires dates strictly in the past
        now = time.time()
        path = ("/v1/directory/organizations/%s/statistics?start_date=%s"
                "&end_date=%s" % (
                    core.org(),
                    time.strftime("%Y-%m-%d", time.gmtime(now - 8 * 86400)),
                    time.strftime("%Y-%m-%d", time.gmtime(now - 86400))))
        self.app.call("v2", "GET", path,
                      done=lambda d, e: self._put_lines(
                          core.org_stats_lines(d)) if not e else
                      self._put_lines(["ERROR: %s" % e]),
                      what="organization statistics")


# ================================================================ UTILITIES
class UtilTab(Tab):
    def __init__(self, app):
        super().__init__(app)
        top = ttk.Frame(self)
        top.pack(fill="x", padx=6, pady=6)
        for text, cmd in (("Configuration (masks)", self.show_config),
                          ("Session call log", self.show_log),
                          ("Organization overview", self.org_overview)):
            ttk.Button(top, text=text, command=cmd).pack(side="left", padx=2)
        ask = ttk.Frame(self)
        ask.pack(fill="x", padx=6)
        ttk.Label(ask, text="raw GET (kind, path):").pack(side="left")
        self.kind = ttk.Combobox(ask, state="readonly", width=6,
                                 values=("v1", "v2", "scim"))
        self.kind.current(1)
        self.kind.pack(side="left", padx=4)
        self.path_var = tk.StringVar(
            value="/v1/directory/organizations/ORG_ID/departments")
        ttk.Entry(ask, textvariable=self.path_var, width=60).pack(side="left",
                                                                  padx=4)
        ttk.Button(ask, text="GET", command=self.raw_get).pack(side="left")
        self.out = self.output_pane(self, height=28)
        self.out.pack(fill="both", expand=True, padx=6, pady=6)

    def _reveal(self):
        # menu items call us from any tab: switch to Utilities first,
        # otherwise the output pane is hidden and the click looks dead
        try:
            self.app.nb.select(self)
        except Exception:
            pass

    def show_config(self, _=None):
        self._reveal()
        lines = ["Configuration (token values are not shown):", ""]
        for key in core.REQUIRED + core.OPTIONAL:
            lines.append("  %-22s = %s" % (key, core.mask(core.ENV.get(key,
                                                                        ""))))
        lines += ["",
                  "  hosts: v1 %s" % core.HOST_V1,
                  "         v2 %s" % core.HOST_V2,
                  "         scim https://%s.scim-api.passport.yandex.net"
                  % (core.ENV.get("Y360_SCIM_DOMAIN_ID") or "{domain_id}"),
                  "  MOCK=%s  WRITE=%s" % (core.MOCK, core.WRITE)]
        self._put_lines(lines)

    def show_log(self):
        self._reveal()
        lines = ["Session call log (%d):" % len(core.LOG), ""]
        lines += ["  %s  %s" % row for row in core.LOG[-200:]]
        self._put_lines(lines)

    def org_overview(self):
        run_bg(self.app, core.org_summary,
               lambda d, e: self._put_lines((d or "").splitlines())
               if not e else self.put(self.out, None, e),
               "organization overview")

    def raw_get(self):
        path = self.path_var.get().strip().replace("ORG_ID", core.org() or "")
        if not path:
            return
        self.app.call(self.kind.get(), "GET", path,
                      done=lambda d, e: self.put(self.out, d, e),
                      what="raw %s %s" % (self.kind.get(), path))


# ================================================================ main
def selftest_gui():
    """Smoke test without showing a window: build App and exercise the key paths."""
    import tempfile
    core.MOCK = True
    core.ENV.update({"Y360_ORG_ID": "1000",
                     "Y360_SCIM_DOMAIN_ID": "1234567"})
    # token-bearing env keys get values only in process memory
    core.ENV["Y360_OAUTH_TOKEN"] = "test-oauth-0123456789"
    core.ENV["Y360_SCIM_TOKEN"] = "y0_test-scim-0123456789"
    root = tk.Tk()
    root.withdraw()
    app = App(root, mock=True)
    ok = []
    # 1. mock user data loads synchronously (MOCK — the network stays silent)
    users = core.fetch_users_v2()
    ok.append(("fetch_users_v2 mock: %d" % len(users), len(users) >= 4))
    # 2. writes are blocked without --write
    guard = core.write_guard("read-only selftest", lambda: None)
    ok.append(("read-only guard", "read-only" in guard))
    # 3. masking
    ok.append(("mask does not print the token",
               "test-oauth" not in core.mask(core.ENV["Y360_OAUTH_TOKEN"])))
    # 4. tabs are created
    ok.append(("all tabs present",
               all(t is not None for t in (app.tab_users,
                                           app.tab_dirs, app.tab_mail,
                                           app.tab_audit,
                                           app.tab_util))))
    root.update_idletasks()
    root.destroy()
    fails = [name for name, good in ok if not good]
    for name, good in ok:
        print("%s %s" % ("ok  " if good else "FAIL", name))
    print("selftest-gui: %d checks, %d failures" % (len(ok), len(fails)))
    return 1 if fails else 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=APP_TITLE)
    parser.add_argument("--env", help="path to .env (default: next to "
                                      "the script)")
    parser.add_argument("--mock", action="store_true",
                        help="demo data of the fictional Romashka, no network")
    parser.add_argument("--write", action="store_true",
                        help="allow writes (each with confirmation); "
                             "in the GUI also toggled via the Mode menu")
    parser.add_argument("--check", action="store_true",
                        help="print the loaded config (masked) and exit")
    parser.add_argument("--selftest-gui", action="store_true",
                        help="GUI smoke test without showing a window")
    args = parser.parse_args(argv)

    env_path = args.env or os.path.join(
        os.path.dirname(os.path.abspath(__file__)), ".env")
    if not args.env:
        home_env = os.path.expanduser("~/.y360.env")
        core.load_env_file(env_path)
        core.load_env_file(home_env)
    else:
        if not core.load_env_file(args.env):
            sys.exit("failed to read %s" % args.env)

    if args.mock:
        core.MOCK = True
    core.WRITE = args.write

    missing = [k for k in core.REQUIRED if not core.ENV.get(k)]
    if missing and not core.MOCK:
        sys.exit("not set in .env: %s\n(example: y360.env.example next "
                 "to the script)" % ", ".join(missing))

    if args.selftest_gui:
        return selftest_gui()
    if args.check:
        for key in core.REQUIRED + core.OPTIONAL:
            print("%s = %s" % (key, core.mask(core.ENV.get(key, ""))))
        return 0

    root = tk.Tk()
    try:
        style = ttk.Style(root)
        if "vista" in style.theme_names():
            style.theme_use("vista")
        elif "clam" in style.theme_names():
            style.theme_use("clam")
    except tk.TclError:
        pass
    App(root, mock=args.mock, env_file=args.env)
    root.mainloop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
