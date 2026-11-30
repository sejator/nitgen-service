"""Tab Finger: KPI, filter, daftar user & terminal (theme-aware)."""
from __future__ import annotations

import csv
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from src import theme
from src.finger_db import FingerDB, describe_authtype


class FingerTabMixin:
    def _pal(self):
        return theme.active()

    def _build_finger(self, parent):
        p = self._pal()
        self._finger_groups = {}
        self._finger_users_all = []
        self._finger_terms_all = []
        self._finger_view = tk.StringVar(value="user")
        self._finger_only = tk.BooleanVar(value=False)
        self._finger_search = tk.StringVar()
        self._finger_group = tk.StringVar(value="(semua grup)")
        self._finger_auth = tk.StringVar(value="(semua verifikasi)")

        wrap = ttk.Frame(parent, style="Bg.TFrame", padding=(4, 8))
        wrap.pack(fill="both", expand=True)

        self._build_finger_kpi(wrap, p)
        self._build_finger_toolbar(wrap, p)
        self._build_finger_subnav(wrap, p)
        self._build_finger_body(wrap, p)
        self._finger_status = tk.StringVar(value="Klik Muat untuk memuat data dari MDB.")
        self._finger_status_lbl = tk.Label(
            wrap, textvariable=self._finger_status, bg=p["bg"], fg=p["dim"],
            font=("Segoe UI", 9), anchor="w", padx=4, pady=4,
        )
        self._finger_status_lbl.pack(fill="x", pady=(6, 0))

    def _build_finger_kpi(self, parent, p):
        bar = tk.Frame(parent, bg=p["bg"])
        bar.pack(fill="x", pady=(0, 8))
        self._kpi_vars = {}
        cards = (
            ("users", "TOTAL USER"),
            ("finger", "PUNYA FINGER"),
            ("card", "KARTU (CARD)"),
            ("online", "TERMINAL ONLINE"),
            ("registered", "TERMINAL TERDAFTAR"),
            ("groups", "GRUP"),
        )
        for i, (key, label) in enumerate(cards):
            c = tk.Frame(bar, bg=p["card"], highlightthickness=1,
                         highlightbackground=p["border"])
            c.grid(row=0, column=i, sticky="nsew", padx=(0 if i == 0 else 6, 0))
            bar.columnconfigure(i, weight=1)
            tk.Label(c, text=label, bg=p["card"], fg=p["dim"],
                     font=("Segoe UI Semibold", 8), anchor="w").pack(
                anchor="w", padx=12, pady=(8, 0))
            v = tk.StringVar(value="-")
            self._kpi_vars[key] = v
            tk.Label(c, textvariable=v, bg=p["card"], fg=p["fg"],
                     font=("Segoe UI", 16, "bold"), anchor="w").pack(
                anchor="w", padx=12, pady=(0, 8))

    def _build_finger_toolbar(self, parent, p):
        tb = tk.Frame(parent, bg=p["card"], highlightthickness=1,
                      highlightbackground=p["border"])
        tb.pack(fill="x", pady=(0, 8))
        inner = tk.Frame(tb, bg=p["card"])
        inner.pack(fill="x", padx=12, pady=10)

        tk.Label(inner, text="Cari", bg=p["card"], fg=p["dim"],
                 font=("Segoe UI", 9)).pack(side="left", padx=(0, 6))
        e = tk.Entry(inner, textvariable=self._finger_search, width=24,
                     bg=p["card2"], fg=p["fg"], insertbackground=p["fg"],
                     relief="flat", highlightthickness=1,
                     highlightbackground=p["border"], highlightcolor=p["accent"])
        e.pack(side="left", ipady=4, padx=(0, 12))
        e.bind("<Return>", lambda ev: self._apply_finger_filter())

        tk.Label(inner, text="Grup", bg=p["card"], fg=p["dim"],
                 font=("Segoe UI", 9)).pack(side="left", padx=(0, 6))
        self._finger_group_cb = ttk.Combobox(
            inner, textvariable=self._finger_group, state="readonly", width=22,
            values=["(semua grup)"])
        self._finger_group_cb.pack(side="left", padx=(0, 12))
        self._finger_group_cb.bind("<<ComboboxSelected>>",
                                    lambda ev: self._apply_finger_filter())

        tk.Label(inner, text="Verifikasi", bg=p["card"], fg=p["dim"],
                 font=("Segoe UI", 9)).pack(side="left", padx=(0, 6))
        self._finger_auth_cb = ttk.Combobox(
            inner, textvariable=self._finger_auth, state="readonly", width=16,
            values=["(semua verifikasi)", "Finger", "Card", "Password"])
        self._finger_auth_cb.pack(side="left", padx=(0, 12))
        self._finger_auth_cb.bind("<<ComboboxSelected>>",
                                   lambda ev: self._apply_finger_filter())

        cb = tk.Checkbutton(
            inner, text="Hanya finger", variable=self._finger_only,
            command=self._apply_finger_filter, bg=p["card"], fg=p["fg"],
            selectcolor=p["card2"], activebackground=p["card"],
            activeforeground=p["fg"], font=("Segoe UI", 9))
        cb.pack(side="left", padx=(0, 12))

        ttk.Button(inner, text="Muat", style="Primary.TButton",
                   command=self._finger_load).pack(side="right")
        ttk.Button(inner, text="Export CSV", style="Action.TButton",
                   command=self._finger_export).pack(side="right", padx=(0, 8))

    def _build_finger_subnav(self, parent, p):
        seg = tk.Frame(parent, bg=p["card2"], highlightthickness=1,
                       highlightbackground=p["border"])
        seg.pack(fill="x", pady=(0, 8))
        self._finger_subbtns = {}
        for key, label in (("user", "User"), ("terminal", "Terminal")):
            b = tk.Label(seg, text=label, bg=p["card2"], fg=p["dim"],
                         font=("Segoe UI Semibold", 10), padx=20, pady=8,
                         cursor="hand2")
            b.pack(side="left")
            b.bind("<Button-1>", lambda e, k=key: self._finger_switch_view(k))
            self._finger_subbtns[key] = b

    def _finger_switch_view(self, key):
        self._finger_view.set(key)
        p = self._pal()
        for k, b in self._finger_subbtns.items():
            if k == key:
                b.configure(bg=p["accent"], fg="#ffffff")
            else:
                b.configure(bg=p["card2"], fg=p["dim"])
        if key == "user":
            self._finger_term_pane.pack_forget()
            self._finger_user_pane.pack(fill="both", expand=True)
        else:
            self._finger_user_pane.pack_forget()
            self._finger_term_pane.pack(fill="both", expand=True)

    def _build_finger_body(self, parent, p):
        self._finger_user_pane = tk.Frame(parent, bg=p["bg"])
        self._finger_term_pane = tk.Frame(parent, bg=p["bg"])
        self._build_finger_user_pane(self._finger_user_pane, p)
        self._build_finger_term_pane(self._finger_term_pane, p)
        self._finger_switch_view("user")

    def _mk_tree(self, parent, cols, p, height=14):
        frame = tk.Frame(parent, bg=p["card"], highlightthickness=1,
                         highlightbackground=p["border"])
        tree = ttk.Treeview(frame, columns=[c[0] for c in cols],
                            show="headings", height=height)
        for c, t, w in cols:
            tree.heading(c, text=t)
            tree.column(c, width=w, anchor="w", stretch=(c in ("name", "desc")))
        sb = ttk.Scrollbar(frame, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=sb.set)
        tree.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        return frame, tree

    def _build_finger_user_pane(self, parent, p):
        split = tk.PanedWindow(parent, orient="vertical", bg=p["bg"],
                               sashwidth=6, bd=0, sashrelief="flat")
        split.pack(fill="both", expand=True)
        top = tk.Frame(split, bg=p["bg"])
        cols = (
            ("pin", "PIN", 90), ("name", "Nama", 180), ("group", "Grup", 150),
            ("dept", "Dept", 130), ("auth", "Verifikasi", 130),
            ("exp", "Expired", 90),
        )
        frame, tree = self._mk_tree(top, cols, p, height=12)
        frame.pack(fill="both", expand=True)
        tree.bind("<<TreeviewSelect>>", lambda e: self._finger_load_terms(tree))
        self._finger_users_tree = tree
        split.add(top, minsize=200)

        bottom = tk.Frame(split, bg=p["bg"])
        detail = tk.Frame(bottom, bg=p["card"], highlightthickness=1,
                          highlightbackground=p["border"])
        detail.pack(fill="both", expand=True, pady=(6, 0))
        tk.Label(detail, text="DETAIL USER  &  TERMINAL", bg=p["card"],
                 fg=p["dim"], font=("Segoe UI Semibold", 9),
                 anchor="w").pack(anchor="w", padx=12, pady=(8, 4))
        body = tk.Frame(detail, bg=p["card"])
        body.pack(fill="both", expand=True, padx=12, pady=(0, 8))
        self._finger_detail_lbl = tk.Label(
            body, text="Pilih user di tabel atas untuk melihat detail.",
            bg=p["card"], fg=p["fg"], font=("Segoe UI", 9),
            anchor="w", justify="left",
        )
        self._finger_detail_lbl.pack(anchor="w", pady=(0, 4))
        tcols = (("id", "ID", 50), ("name", "Terminal", 260),
                 ("status", "Status", 110))
        tframe, ttree = self._mk_tree(body, tcols, p, height=5)
        tframe.pack(fill="both", expand=True)
        self._finger_user_terms = ttree
        split.add(bottom, minsize=180)

    def _build_finger_term_pane(self, parent, p):
        cols = (
            ("id", "ID", 60), ("name", "Nama Terminal", 260),
            ("desc", "Deskripsi", 200), ("status", "Status", 120),
            ("users", "Jumlah User", 100),
        )
        frame, tree = self._mk_tree(parent, cols, p, height=18)
        frame.pack(fill="both", expand=True)
        self._finger_terms_tree = tree

    def _finger_load(self):
        self._finger_status.set("Memuat data dari MDB...")

        def worker():
            try:
                users = FingerDB.list_users(search="", limit=10000)
                terms = FingerDB.list_terminals()
                groups = FingerDB.list_groups()
                err = None
            except Exception as e:
                users = []
                terms = []
                groups = {}
                err = str(e)

            def done():
                self._finger_users_all = users
                self._finger_terms_all = terms
                self._finger_groups = groups
                if err:
                    self._finger_status.set("Gagal memuat: " + err)
                    return
                self._finger_update_groups()
                self._finger_update_kpi()
                self._apply_finger_filter()
                self._finger_fill_terminals()
                self._finger_status.set(
                    f"{len(users)} user, {len(terms)} terminal, {len(groups)} grup dimuat."
                )
                try:
                    self._flash_widget(self._finger_status_lbl)
                except Exception:
                    pass

            try:
                self.root.after(0, done)
            except Exception:
                pass

        threading.Thread(target=worker, daemon=True, name="finger-load").start()

    def _finger_update_groups(self):
        values = ["(semua grup)"]
        names = sorted(self._finger_groups.values())
        values += names
        try:
            self._finger_group_cb.configure(values=values)
        except Exception:
            pass

    def _finger_update_kpi(self):
        users = self._finger_users_all
        terms = self._finger_terms_all
        total = len(users)
        finger = sum(1 for u in users if u.finger)
        card = sum(1 for u in users if u.authtype & 2)
        online = sum(1 for t in terms if t.status == 0)
        registered = len(terms)
        for key, val in (
            ("users", total), ("finger", finger), ("card", card),
            ("online", online), ("registered", registered),
            ("groups", len(self._finger_groups)),
        ):
            v = self._kpi_vars.get(key)
            if v is not None:
                v.set(str(val))

    def _apply_finger_filter(self):
        search = self._finger_search.get().strip().lower()
        group_name = self._finger_group.get()
        auth = self._finger_auth.get()
        only = self._finger_only.get()
        group_id = None
        if group_name and group_name != "(semua grup)":
            for gid, gname in self._finger_groups.items():
                if gname == group_name:
                    group_id = str(gid)
                    break
        rows = []
        for u in self._finger_users_all:
            if only and not u.finger:
                continue
            if group_id is not None and u.group_id != group_id:
                continue
            if auth and auth != "(semua verifikasi)":
                if auth.lower() not in u.authtype_label.lower():
                    continue
            if search:
                hay = " ".join([u.pin or "", u.name or "", u.userid or "",
                                u.employee_no or "", u.department or ""]).lower()
                if search not in hay:
                    continue
            rows.append(u)
        tree = self._finger_users_tree
        for item in tree.get_children():
            tree.delete(item)
        for u in rows[:2000]:
            gname = self._finger_groups.get(int(u.group_id), u.group_id) if u.group_id.isdigit() else u.group_id
            tree.insert("", "end", iid=u.userid, values=(
                u.pin, u.name, gname or "-", u.department or "-",
                u.authtype_label, u.expdate or "-",
            ))
        self._finger_status.set(f"Menampilkan {len(rows)} user dari {len(self._finger_users_all)} total.")

    def _finger_fill_terminals(self):
        tree = self._finger_terms_tree
        for item in tree.get_children():
            tree.delete(item)
        for t in self._finger_terms_all:
            tree.insert("", "end", iid=str(t.nodeid), values=(
                t.nodeid, t.name, t.description or "-", t.status_label, t.user_count,
            ))

    def _finger_load_terms(self, utree):
        sel = utree.selection()
        if not sel:
            return
        userid = sel[0]
        user = next((u for u in self._finger_users_all if u.userid == userid), None)
        for item in self._finger_user_terms.get_children():
            self._finger_user_terms.delete(item)
        if user is not None:
            gname = self._finger_groups.get(int(user.group_id), user.group_id) if user.group_id.isdigit() else user.group_id
            self._finger_detail_lbl.configure(
                text=(f"PIN {user.pin}   .   {user.name}   .   {gname or '-'}"
                      f"   .   {user.authtype_label}   .   Exp {user.expdate or '-'}")
            )
        def worker():
            try:
                rows = FingerDB.user_terminals(userid)
            except Exception:
                rows = []
            def done():
                for nodeid, name, desc, status in rows:
                    self._finger_user_terms.insert("", "end", values=(nodeid, name, status))
            try:
                self.root.after(0, done)
            except Exception:
                pass
        threading.Thread(target=worker, daemon=True, name="finger-terms").start()

    def _finger_export(self):
        view = self._finger_view.get()
        if view == "terminal":
            if not self._finger_terms_all:
                messagebox.showinfo("Export", "Tidak ada data terminal.")
                return
            rows = [("ID", "Nama", "Deskripsi", "Status", "Jumlah User")]
            for t in self._finger_terms_all:
                rows.append((t.nodeid, t.name, t.description, t.status_label, t.user_count))
            default = "finger_terminals.csv"
        else:
            selected = self._finger_users_tree.get_children()
            if not selected:
                messagebox.showinfo("Export", "Tidak ada data user.")
                return
            rows = [("PIN", "Nama", "Grup", "Dept", "Verifikasi", "Expired")]
            for iid in selected:
                rows.append(tuple(self._finger_users_tree.item(iid, "values")))
            default = "finger_users.csv"
        path = filedialog.asksaveasfilename(
            title="Export ke CSV", defaultextension=".csv",
            initialfile=default, filetypes=[("CSV", "*.csv"), ("Semua file", "*.*")],
        )
        if not path:
            return
        try:
            with open(path, "w", newline="", encoding="utf-8-sig") as f:
                w = csv.writer(f, delimiter=";")
                w.writerows(rows)
            self._finger_status.set("Export selesai: " + path)
        except Exception as e:
            messagebox.showerror("Export gagal", str(e))
