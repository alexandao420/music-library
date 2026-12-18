"""The main area: the song list with its Playlist, Owner and Show filters, the search and the sort, and the switch to
the Playlists page (playlist_page.py)."""
from tkinter import messagebox

from .. import smart, tool_history
from ..normalize import fold, has_words, search_words
from .common import SEARCH_PAUSE_MS, SMART, WARM_BATCH, WARM_EVERY_MS, YOURS, _mmss


class MainArea:
    """Methods of gui.App for this part of the window; they run on the App and share its state."""

    def set_view(self, name):
        self.view.set(name)
        self._show_view()
        return "break"

    def _show_view(self, save=True, fill=True):
        """Fill the main area with Songs, Playlists, Artists, or Albums, each with its own bar of filters."""
        pages = {
            "playlists": self.pl_page,
            "artists": self.artists_page,
            "albums": self.albums_page,
            "visualizer": self.visualizer_page,
        }
        for w in (
            self._songs_bar, self._songs_view,
            self.pl_page.bar, self.pl_page.frame,
            self.artists_page.bar, self.artists_page.frame,
            self.albums_page.bar, self.albums_page.frame,
            self.visualizer_page.bar, self.visualizer_page.frame,
        ):
            w.pack_forget()

        cur = self.view.get()
        if cur != "visualizer":
            self.visualizer_page.refresh()
        if cur in pages:
            page = pages[cur]
            page.bar.pack(side="left", fill="x", expand=True)
            page.frame.pack(fill="both", expand=True)
            page.refresh()
            page.tree.focus_set()
        else:
            self._songs_bar.pack(side="left", fill="x", expand=True)
            self._songs_view.pack(fill="both", expand=True)
            if fill:
                self.refresh()
            self.show_detail()
            self.tree.focus_set()
        if save:
            self.lib.set_setting("view", cur)

    def _focus_playlist(self, r):
        """Make playlist `r` of the Playlists page the one the Playlist box (and the song list) has."""
        self.owner.set("(all)")
        self._update_playlist_values()
        self.playlist.set(SMART + r["name"] if r["kind"] == "smart" else r["name"])
        self.refresh()

    def open_playlist_page_item(self, r):
        """Show a playlist of the Playlists page in the song list, all of it: no search, no Local/Missing filter."""
        self.search.set("")
        self.show.set("all")
        if hasattr(self, "match_filter"):
            self.match_filter.set("Both")
        self.view.set("songs")
        self._focus_playlist(r)
        self._show_view()

    def _page_tracks(self, r):
        if r["kind"] == "smart":
            return smart.run_named(self.lib, r["name"])
        return self.lib.tracks(playlist=r["name"])  # in the playlist's order

    def play_playlist(self, r, where=None):
        """Play a playlist of the Playlists page from its first song, or add it to the queue (where="last")."""
        try:
            rows = self._page_tracks(r)
        except ValueError as exc:
            return messagebox.showerror("Play", f"Smart playlist '{r['name']}': {exc}")
        if where:
            return self._queue_add(rows, where)
        local = [t for t in rows if t["local_path"]]
        if not local:
            return messagebox.showinfo("Play", f"'{r['name']}' has no downloaded songs yet.")
        self._start_queue(local, 0)

    def download_page_item(self, r):
        """The missing songs of a playlist of the Playlists page, through the usual chooser."""
        self._focus_playlist(r)
        self.download()

    def _smart_name(self):
        v = self.playlist.get()
        return v[len(SMART):] if v.startswith(SMART) else None

    def _playlist_arg(self):
        v = self.playlist.get()
        return None if v == "(all)" or v.startswith(SMART) else v

    def refresh_playlists(self):
        cur = self.lib.conn
        # the owner of a playlist you made is YOURS (in the database it has none)
        owner = "CASE WHEN p.source=? THEN ? ELSE COALESCE(p.owner,'') END owner"
        mine = (self.lib.MANUAL, YOURS)
        pls = cur.execute(f"SELECT p.id,p.name,{owner},COUNT(pt.track_id) n "
                          "FROM playlists p LEFT JOIN playlist_tracks pt ON pt.playlist_id=p.id GROUP BY p.id",
                          mine).fetchall()
        self.pl_info = {r["name"]: (r["owner"], r["n"]) for r in pls}
        owners = {r["owner"] or "(unknown)" for r in pls}
        self.owner_box["values"] = ["(all)"] + ([YOURS] if YOURS in owners else []) + sorted(
            owners - {YOURS}, key=str.lower)
        if self.owner.get() not in self.owner_box["values"]:  # its last playlist is gone
            self.owner.set("(all)")
        self._update_playlist_values()
        # track -> [(playlist, owner)]
        self.membership = {}
        for r in cur.execute(f"SELECT pt.track_id tid,p.name,{owner} "
                             "FROM playlist_tracks pt JOIN playlists p ON p.id=pt.playlist_id ORDER BY p.name", mine):
            self.membership.setdefault(r["tid"], []).append((r["name"], r["owner"]))
        self._pl_fold = {n: fold(f"{n} {o}") for n, (o, _) in self.pl_info.items()}
        self._hay = {}
        self._base = None
        self._refresh_pl_list()

    def _update_playlist_values(self):
        names = sorted((n for n, (o, _) in self.pl_info.items() if self._owner_match(o)), key=str.lower)
        smarts = [SMART + r["name"] for r in self.lib.smart_playlists()]
        self.pl_box["values"] = ["(all)"] + names + smarts
        if self.playlist.get() not in self.pl_box["values"]:
            self.playlist.set("(all)")

    def _owner_match(self, owner):
        v = self.owner.get()
        return v == "(all)" or (owner or "(unknown)") == v

    def _owner_changed(self):
        self._update_playlist_values()
        self.refresh()

    def _rows(self):
        """The songs the filters and the search choose (unsorted)."""
        return self._search_filter(self._base_rows())

    def _base_rows(self):
        """The songs the Playlist, Owner, Show and Match choices give, before the search narrows them."""
        mode = self.show.get()
        match_mode = self.match_filter.get() if hasattr(self, "match_filter") else "Both"
        if mode == "unmatched":
            match_mode = "Unmatched"
        local = {"all": None, "local": True, "missing": False, "unmatched": True}.get(mode)
        sm = self._smart_name()
        if sm:
            try:
                rows = smart.run_named(self.lib, sm)
            except ValueError as exc:
                self.status.set(f"Smart playlist '{sm}': {exc}")
                rows = []
            if local is not None:
                rows = [r for r in rows if bool(r["local_path"]) == local]
        else:
            rows = self.lib.tracks(playlist=self._playlist_arg(), local=local)
        if match_mode and match_mode.lower() not in ("both", "all"):
            rows = tool_history.filter_by_match_mode(self.lib, "fix_tags", rows, match_mode)
        if self.owner.get() != "(all)":
            rows = [r for r in rows if any(self._owner_match(o) for _, o in self.membership.get(r["id"], []))]
        return rows

    def _search_filter(self, rows):
        """The rows matching search terms (case/accent-insensitive), `-term` exclusions, and artist filters
        (`-noartist` / `has:artist` to skip songs without an artist, `noartist` / `missing:artist` to show only them)."""
        raw_words = search_words(self.search.get())
        if not raw_words:
            return rows
        require_artist = False
        require_no_artist = False
        words = []
        for w in raw_words:
            if w in ("-noartist", "has:artist"):
                require_artist = True
            elif w in ("noartist", "missing:artist"):
                require_no_artist = True
            else:
                words.append(w)
        if require_artist and require_no_artist:
            return []
        out = rows
        if require_artist:
            out = [r for r in out if (r["artist"] or "").strip()]
        elif require_no_artist:
            out = [r for r in out if not (r["artist"] or "").strip()]
        if words:
            out = [r for r in out if has_words(self._hay_of(r), words)]
        return out

    def _hay_of(self, r):
        h = self._hay.get(r["id"])
        if h is None or h[0] != r["artist"] or h[1] != r["title"]:
            text = fold(f"{r['artist']} {r['title']}") + "".join(
                " " + self._pl_fold.get(n, "") for n, _ in self.membership.get(r["id"], ()))
            h = self._hay[r["id"]] = (r["artist"], r["title"], text)
        return h[2]

    def _warm_search(self, start=0):
        """Make the search text of the songs listed while the app is idle, a few thousand at a time, so the first key
        typed in Search does not have to make it for every song of a big library."""
        self._warm_after = None
        rows = self._base[1] if self._base else []
        for r in rows[start:start + WARM_BATCH]:
            self._hay_of(r)
        if start + WARM_BATCH < len(rows):
            self._warm_after = self.after(WARM_EVERY_MS, lambda: self._warm_search(start + WARM_BATCH))

    def _search_soon(self, event=None):
        """A key in the search box: search once typing pauses (keys that change nothing, like arrows, are ignored)."""
        if self.search.get() == self._searched:
            return
        if self._search_after:
            self.after_cancel(self._search_after)
        self._search_after = self.after(SEARCH_PAUSE_MS, self._search_now)

    def _search_now(self):
        if self._search_after:
            self.after_cancel(self._search_after)
        self._search_after = None
        self.refresh(typed=True)

    def _sort_by(self, col):
        self._sort = (col, not self._sort[1] if self._sort[0] == col else False)
        self.refresh(typed=True)  # the same songs in another order: no need to read them again

    def _sorted(self, rows):
        col, rev = self._sort
        key = {
            "order": lambda r: self._rank.get(r["id"], 0),
            "artist": lambda r: (r["artist"].lower(), r["title"].lower()),
            "title": lambda r: (r["title"].lower(), r["artist"].lower()),
            "plays": lambda r: (r["play_count"] or 0),
            "local": lambda r: (r["local_path"] is not None),
            "sources": lambda r: ((r["spotify_url"] is not None) + (r["youtube_url"] is not None)),
            "playlist": lambda r: (self.membership.get(r["id"], [("", "")])[0][0].lower()),
            "owner": lambda r: (self.membership.get(r["id"], [("", "")])[0][1].lower()),
        }[col]
        return sorted(rows, key=key, reverse=rev)

    def refresh(self, typed=False):
        """Fill the song list, all of it: the table draws only the rows on screen (song_table.py), so its length
        costs nothing. `typed`: only the search or the sort changed since the last time, so the rows read then are
        searched and sorted again instead of being read anew (a key in Search or a click on a column heading stays
        quick in a big library)."""
        selected = self.tree.selection()
        cur = self.playlist.get()
        if cur != getattr(self, "_sort_for", None):  # a playlist opens in its own order, the rest by artist
            self._sort_for = cur
            self._sort = ("order", False) if self._playlist_arg() else ("artist", False)
        key = (cur, self.owner.get(), self.show.get(), self.match_filter.get() if hasattr(self, "match_filter") else "Both")
        if not (typed and self._base is not None and self._base[0] == key):
            pl = self._playlist_arg()
            self._rank = {tid: n for n, tid in enumerate(self.lib.playlist_order(pl), 1)} if pl else {}
            self._base = (key, self._base_rows(), None, None)
            self._stats = self.lib.stats()
            if self._warm_after is None:
                self._warm_after = self.after(WARM_EVERY_MS, self._warm_search)
        if self._base[2] != self._sort:
            self._base = (*self._base[:2], self._sort, self._sorted(self._base[1]))
        rows = self._search_filter(self._base[3])
        self._searched = self.search.get()
        self._shown = rows
        self.tree.set_rows([str(r["id"]) for r in rows], lambda i: self._row_values(rows[i]))
        self._mark_playing(self.player.current)
        keep = [i for i in selected if self.tree.exists(i)]
        if keep:
            self.tree.selection_set(keep)
        s = self._stats
        self.status.set(f"{len(rows)} shown | {s['tracks']} tracks, {s['playlists']} playlists, "
                        f"{s['local']} local, {s['missing']} missing")
        cur_view = self.view.get()
        if cur_view == "playlists":
            self.pl_page.refresh()  # its counts follow plays, downloads and edits too
        elif cur_view == "artists":
            self.artists_page.refresh()
        elif cur_view == "albums":
            self.albums_page.refresh()

    def _row_values(self, r):
        """The columns of a song's row, made when it first comes on screen."""
        src = "/".join(n for n, v in (("S", r["spotify_url"]), ("Y", r["youtube_url"])) if v)
        m = self._relevant(r["id"])
        first = m[0] if m else ("", "")
        more = f" (+{len(m) - 1})" if len(m) > 1 else ""
        return (self._rank.get(r["id"], ""), r["artist"], r["title"], r["play_count"] or "",
                "yes" if r["local_path"] else "", src, first[0] + more, first[1])

    def _relevant(self, tid):
        """Playlists of this track, narrowed to the active playlist/owner filter."""
        m = self.membership.get(tid, [])
        pl = self._playlist_arg()
        if pl:
            m = [x for x in m if x[0] == pl] or m
        elif self.owner.get() != "(all)":
            m = [x for x in m if self._owner_match(x[1])] or m
        return m

    def show_detail(self, row=None):
        if row is not None:
            self._update_preview(row)
            tid = int(row["id"])
        else:
            self._update_preview()
            sel = self.tree.selection()
            if len(sel) != 1:
                self.detail.set("")
                return
            tid = int(sel[0])
        m = self.membership.get(tid, [])
        r = self.lib.conn.execute("SELECT play_count,last_played,duration FROM tracks WHERE id=?", (tid,)).fetchone()
        bits = []
        if r:
            if r["duration"]:
                bits.append(_mmss(r["duration"]))
            if r["play_count"]:
                import time
                bits.append(f"played {r['play_count']}x, last {time.strftime('%Y-%m-%d', time.localtime(r['last_played']))}")
            else:
                bits.append("never played")
        mine = {r[0] for r in self.lib.conn.execute("SELECT name FROM playlists WHERE source=?", (self.lib.MANUAL,))}
        self.detail.set(" · ".join(bits) + (" — " if bits else "") + f"In {len(m)} playlist(s): " + "; ".join(
            f"{n} (yours)" if n in mine else f"{n} (owner: {o or 'unknown'})" for n, o in m))

    def _selected_rows(self):
        """The selected songs as the library has them now, in list order (read a few hundred at a time: all of a
        big library can be selected)."""
        cur_view = self.view.get() if hasattr(self, "view") else "songs"
        if cur_view == "artists" and hasattr(self, "artists_page"):
            rows = self.artists_page._selected_rows()
            if rows:
                return rows
            sel = self.artists_page.tree.selection()
            return list(self.artists_page._node_tracks.get(sel[0], [])) if sel else []
        if cur_view == "albums" and hasattr(self, "albums_page"):
            rows = self.albums_page._selected_rows()
            if rows:
                return rows
            sel = self.albums_page.tree.selection()
            return list(self.albums_page._node_tracks.get(sel[0], [])) if sel else []
        ids = [int(i) for i in self.tree.selection()]
        found = {}
        for k in range(0, len(ids), 500):
            part = ids[k:k + 500]
            for r in self.lib.conn.execute(f"SELECT * FROM tracks WHERE id IN ({','.join('?' * len(part))})", part):
                found[r["id"]] = r
        return [found[i] for i in ids if i in found]

    def open_search_dialog(self, initial_scope="all"):
        """Open (or focus) the unified Search Library dialog."""
        from .search_dialog import SearchDialog
        dlg = getattr(self, "_search_dialog", None)
        if dlg is not None and dlg.winfo_exists():
            if initial_scope in ("all", "songs", "playlists", "albums", "artists"):
                dlg.scope_var.set(initial_scope)
                dlg._on_scope_change()
            dlg.deiconify()
            dlg.lift()
            dlg.query_entry.focus_set()
            return dlg
        self._search_dialog = SearchDialog(self, initial_scope=initial_scope)
        return self._search_dialog

    def open_song_item(self, track_id):
        """Jump to a specific song in the Songs view, resetting filters if it is hidden."""
        self.search.set("")
        self.playlist.set("(all)")
        self.owner.set("(all)")
        self.show.set("all")
        if hasattr(self, "match_filter"):
            self.match_filter.set("Both")
        self.view.set("songs")
        self._show_view()
        iid = str(track_id)
        if self.tree.exists(iid):
            self.tree.selection_set(iid)
            self.tree.focus(iid)
            self.tree.see(iid)
            self.show_detail()
            return True
        return False

    def open_artist_item(self, artist_name):
        """Jump to a specific artist in the Artists tab."""
        self.view.set("artists")
        self._show_view()
        return self.artists_page.select_item(artist_name)

    def open_album_item(self, album_name, artist_name=""):
        """Jump to a specific album in the Albums tab."""
        self.view.set("albums")
        self._show_view()
        return self.albums_page.select_item(album_name, artist_name)

    def open_match_report(self, initial_mode="unmatched"):
        """Open (or focus) the Match & Effectiveness Report dialog."""
        from .match_report_dialog import MatchReportDialog
        dlg = getattr(self, "_match_report_dialog", None)
        if dlg is not None and dlg.winfo_exists():
            dlg.refresh()
            dlg.deiconify()
            dlg.lift()
            return dlg
        self._match_report_dialog = MatchReportDialog(self, initial_mode=initial_mode)
        return self._match_report_dialog
