"""Match & Effectiveness Report dialog: inspect matched/unmatched/recovered tracks and act on them."""
from datetime import datetime
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from .. import theme, tool_history
from . import table_copy
from .tree_sort import enable_tree_sorting


class MatchReportDialog(tk.Toplevel):
    """Visual dashboard for tag-matching effectiveness, unmatched track treatment, and CSV export."""

    def __init__(self, app, initial_mode="unmatched"):
        super().__init__(app)
        self.app = app
        self.title("Match & Effectiveness Report")
        self.geometry("1100x660")
        self.minsize(860, 500)
        self.resizable(True, True)
        self.configure(bg=app.p["bg"])
        theme.title_bar(self, app.p)

        self.mode_var = tk.StringVar(value=initial_mode if initial_mode in ("both", "matched", "unmatched", "recovered") else "unmatched")
        self.query_var = tk.StringVar()
        self.summary_var = tk.StringVar()
        self.sources_var = tk.StringVar()
        self._items_by_iid = {}
        self._after_id = None

        self._build_ui()
        self.refresh()
        self.bind("<Escape>", lambda e: self.destroy())

    def _build_ui(self):
        p = self.app.p
        # Top KPI strip
        kpi_wrap = ttk.Frame(self, padding=(12, 10, 12, 6))
        kpi_wrap.pack(fill="x")

        self._kpi_vars = {}
        cards = (
            ("total_local", "Local tracks"),
            ("checked", "Checked"),
            ("matched", "Matched"),
            ("unmatched", "Unmatched"),
            ("match_rate", "Effectiveness"),
            ("recovered", "Recovered"),
        )
        for key, label in cards:
            card = ttk.Frame(kpi_wrap, style="Card.TFrame", padding=(12, 8))
            card.pack(side="left", fill="x", expand=True, padx=(0, 8))
            val_var = tk.StringVar(value="0")
            self._kpi_vars[key] = val_var
            ttk.Label(card, textvariable=val_var, style="Title.TLabel").pack(anchor="w")
            ttk.Label(card, text=label, style="CardDim.TLabel").pack(anchor="w")

        # Visual proportion bar
        bar_wrap = ttk.Frame(self, padding=(12, 2, 12, 4))
        bar_wrap.pack(fill="x")
        self.bar_canvas = tk.Canvas(bar_wrap, height=18, bg=p["surface2"], highlightthickness=1, highlightbackground=p["border"])
        self.bar_canvas.pack(fill="x")
        self.bar_canvas.bind("<Configure>", lambda e: self._draw_bar())

        legend = ttk.Frame(self, padding=(12, 2, 12, 6))
        legend.pack(fill="x")
        ttk.Label(legend, textvariable=self.sources_var, style="Dim.TLabel").pack(side="left")
        ttk.Label(legend, textvariable=self.summary_var, style="Dim.TLabel").pack(side="right")

        # Filter bar
        flt = ttk.Frame(self, padding=(12, 4, 12, 6))
        flt.pack(fill="x")
        ttk.Label(flt, text="Show:", style="Dim.TLabel").pack(side="left", padx=(0, 6))
        for label, val in (
            ("Both", "both"),
            ("Matched", "matched"),
            ("Unmatched", "unmatched"),
            ("Recovered (Unmatched → Matched)", "recovered"),
        ):
            ttk.Radiobutton(flt, text=label, value=val, variable=self.mode_var, command=self.refresh).pack(side="left", padx=4)

        ttk.Button(flt, text="Refresh", style="Side.TButton", command=self.refresh).pack(side="right")
        self.search_entry = ttk.Entry(flt, textvariable=self.query_var, width=28)
        self.search_entry.pack(side="right", padx=(0, 8))
        ttk.Label(flt, text="Filter:", style="Dim.TLabel").pack(side="right", padx=(0, 4))
        self.query_var.trace_add("write", lambda *a: self._schedule_refresh())

        # Table
        mid = ttk.Frame(self, padding=(12, 2, 12, 6))
        mid.pack(fill="both", expand=True)
        specs = (
            ("status", "Status", 130, "w", False),
            ("artist", "Artist", 190, "w", True),
            ("title", "Title", 220, "w", True),
            ("album", "Album", 170, "w", True),
            ("attempts", "Attempts", 74, "e", False),
            ("checked", "Last Checked", 125, "center", False),
            ("file", "File", 190, "w", True),
        )
        cols = tuple(c[0] for c in specs)
        self.tree = ttk.Treeview(mid, columns=cols, show="headings", selectmode="extended")
        for cid, title, width, anchor, stretch in specs:
            self.tree.heading(cid, text=title, anchor=anchor)
            self.tree.column(cid, width=width, anchor=anchor, stretch=stretch)
        enable_tree_sorting(self.tree, [(c[0], c[1]) for c in specs], numeric_cols=("attempts",))
        table_copy.enable_table_copy(self.tree, status_var=self.app.status, menu_factory=self.app._new_menu, bind_right_click=True)

        sb = ttk.Scrollbar(mid, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        self.tree.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")

        dark = theme.is_dark(p)
        self.tree.tag_configure("matched", foreground="#57d18c" if dark else "#1b7f46")
        self.tree.tag_configure("unmatched", foreground="#ff8a75" if dark else "#b83227")
        self.tree.tag_configure("recovered", foreground="#68b5ff" if dark else "#1565c0")
        self.tree.bind("<Double-1>", lambda e: self._open_in_songs())

        # Actions
        bot = ttk.Frame(self, padding=(12, 4, 12, 10))
        bot.pack(fill="x")
        ttk.Button(bot, text="Fix selected in Tag Fixer...", style="Accent.TButton", command=self._fix_selected).pack(side="left")
        ttk.Button(bot, text="Edit tags & cover...", command=self._edit_selected).pack(side="left", padx=(8, 0))
        ttk.Button(bot, text="Open in Songs", command=self._open_in_songs).pack(side="left", padx=(8, 0))
        ttk.Button(bot, text="Export CSV...", command=self._export_csv).pack(side="left", padx=(14, 0))
        ttk.Button(bot, text="Close", command=self.destroy).pack(side="right")

        self._last_summary = None

    def _schedule_refresh(self):
        if self._after_id is not None:
            self.after_cancel(self._after_id)
        self._after_id = self.after(160, self.refresh)

    def refresh(self):
        if self._after_id is not None:
            self.after_cancel(self._after_id)
            self._after_id = None

        s = tool_history.match_summary(self.app.lib, "fix_tags")
        self._last_summary = s
        self._kpi_vars["total_local"].set(str(s["total_local"]))
        self._kpi_vars["checked"].set(f"{s['checked']} ({s['unchecked']} pending)")
        self._kpi_vars["matched"].set(str(s["matched"]))
        self._kpi_vars["unmatched"].set(str(s["unmatched"]))
        self._kpi_vars["match_rate"].set(f"{s['match_rate']:.1f}%")
        self._kpi_vars["recovered"].set(str(s["recovered"]))

        src_parts = [f"{k}: {v}" for k, v in s["by_source"].items()]
        self.sources_var.set("Sources: " + (" · ".join(src_parts) if src_parts else "none yet"))
        self._draw_bar()

        items = tool_history.match_details(
            self.app.lib, "fix_tags", mode=self.mode_var.get(), query=self.query_var.get()
        )
        self.tree.delete(*self.tree.get_children())
        self._items_by_iid.clear()
        for it in items:
            iid = str(it["track_id"])
            self._items_by_iid[iid] = it
            if it["recovered"]:
                st_label = f"Recovered ({it['source']})"
                tag = "recovered"
            elif it["status"].startswith("verified:"):
                st_label = f"Matched ({it['source']})"
                tag = "matched"
            else:
                st_label = "Unmatched"
                tag = "unmatched"
            dt = datetime.fromtimestamp(it["last_ts"]).strftime("%Y-%m-%d %H:%M") if it["last_ts"] else ""
            fname = it["local_path"].replace("\\", "/").rsplit("/", 1)[-1]
            self.tree.insert(
                "",
                "end",
                iid=iid,
                values=(st_label, it["artist"], it["title"], it["album"], it["attempts"], dt, fname),
                tags=(tag,),
            )
        self.summary_var.set(f"{len(items)} track(s) listed")

    def _draw_bar(self):
        c = self.bar_canvas
        c.delete("all")
        s = self._last_summary
        w = max(1, c.winfo_width())
        h = max(1, c.winfo_height())
        if not s or s["total_local"] <= 0:
            return
        total = s["total_local"]
        w_matched = int(round(w * (s["matched"] / total)))
        w_unmatched = int(round(w * (s["unmatched"] / total)))
        dark = theme.is_dark(self.app.p)
        col_m = "#2ea043" if dark else "#2da44e"
        col_u = "#da5b4a" if dark else "#d94e41"
        col_p = "#3b4048" if dark else "#cfd4dc"
        x = 0
        if w_matched > 0:
            c.create_rectangle(x, 0, x + w_matched, h, fill=col_m, outline="")
            x += w_matched
        if w_unmatched > 0:
            c.create_rectangle(x, 0, x + w_unmatched, h, fill=col_u, outline="")
            x += w_unmatched
        if x < w:
            c.create_rectangle(x, 0, w, h, fill=col_p, outline="")

    def _selected_rows(self):
        return [self._items_by_iid[i]["row"] for i in self.tree.selection() if i in self._items_by_iid]

    def _fix_selected(self):
        rows = self._selected_rows()
        if not rows:
            rows = [it["row"] for it in self._items_by_iid.values()]
        if not rows:
            return messagebox.showinfo("Tag Fixer", "No tracks available in the current view.", parent=self)
        self.app.fix_tags_and_names(rows=rows)

    def _edit_selected(self):
        rows = self._selected_rows()
        if not rows:
            return messagebox.showinfo("Edit tags", "Select one or more tracks first.", parent=self)
        self.app.edit_tags(rows=rows)

    def _open_in_songs(self):
        sel = self.tree.selection()
        if not sel or sel[0] not in self._items_by_iid:
            return
        self.app.open_song_item(self._items_by_iid[sel[0]]["track_id"])
        self.app.lift()

    def _export_csv(self):
        mode = self.mode_var.get()
        path = filedialog.asksaveasfilename(
            parent=self,
            title="Export Match Report CSV",
            defaultextension=".csv",
            initialfile=f"match_report_{mode}.csv",
            filetypes=[("CSV files", "*.csv"), ("All files", "*.*")],
        )
        if not path:
            return
        n = tool_history.export_match_csv(self.app.lib, path, "fix_tags", mode=mode)
        messagebox.showinfo("Export CSV", f"Exported {n} track(s) to:\n{path}", parent=self)
