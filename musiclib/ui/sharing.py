"""Showing and sending what you listen to: Discord "now playing", links, the Discord webhook and M3U export."""
import threading
import tkinter as tk
import webbrowser
from tkinter import filedialog, messagebox, simpledialog

from .. import art, export, pick, presence, share


class Sharing:
    """Methods of gui.App for this part of the window; they run on the App and share its state."""

    def _init_presence(self):
        self.presence = presence.Presence(
            client_id=presence.default_client_id(self.lib),
            large_image=presence.default_image(self.lib))
        self._presence_shown = None
        on = self.lib.get_setting("presence_enabled") == "1" and bool(self.presence.client_id)
        self.presence_on = tk.BooleanVar(value=on)
        self.presence_art = tk.BooleanVar(value=self.lib.get_setting("presence_art", "1") == "1")
        self.presence.art_lookup = art.lookup if self.presence_art.get() else None
        if on:
            self.presence.start()

    def _toggle_presence_art(self):
        on = self.presence_art.get()
        self.lib.set_setting("presence_art", "1" if on else "0")
        self.presence.art_lookup = art.lookup if on else None
        cur = self.player.current
        if cur is not None and self.presence_on.get():  # show/hide the picture on the current track right away
            self.presence.update(cur, "paused" if self.player.paused else "playing",
                                 self.player.position(), self.player.duration)
        self.status.set("Discord: the cover of the playing song is looked up by artist and title (Spotify/Apple, "
                        "public)" if on else "Discord: no album art, nothing is looked up")

    def _toggle_presence(self):
        if self.presence_on.get():
            if not self.presence.client_id and not self._ask_client_id(ask_only=True):
                self.presence_on.set(False)
                return
            self.lib.set_setting("presence_enabled", "1")
            self.presence.start()
            cur = self.player.current
            if cur is not None:
                self.presence.update(cur, "paused" if self.player.paused else "playing",
                                     self.player.position(), self.player.duration)
            self.status.set("Discord: showing the title and artist of what you play (View menu turns it off)")
        else:
            self.lib.set_setting("presence_enabled", "0")
            threading.Thread(target=self.presence.stop, daemon=True).start()  # may wait on a dead pipe
            self._presence_shown = None
            self.status.set("Discord: no longer showing what you play")

    def _ask_client_id(self, ask_only=False):
        """Ask for the Discord Application ID. Returns True when one is saved."""
        current = self.presence.client_id or ""
        value = simpledialog.askstring(
            "Discord Application ID",
            "To show what you play on your Discord profile you need a free Discord application:\n"
            "1. Open https://discord.com/developers/applications and click New Application.\n"
            "   Its name is what friends see: 'Listening to <name>'.\n"
            "2. On General Information, copy the Application ID (a long number; it is not a secret).\n"
            "\n"
            "Only the title and artist are shared, and only while this is switched on.\n"
            "Discord's desktop app must be running.", initialvalue=current, parent=self)
        value = (value or "").strip()
        if not value:
            return False
        if not (value.isdigit() and 15 <= len(value) <= 21):
            messagebox.showerror("Discord Application ID", "That does not look like an Application ID "
                                 "(it is only digits, about 18 of them).")
            return False
        self.lib.set_setting("presence_client_id", value)
        self.presence.set_client_id(value)
        return True

    def _presence_status(self):
        """Tell the user when the connection state changes (Discord closed, bad ID...)."""
        if not self.presence_on.get():
            return
        st = self.presence.status
        if st != self._presence_shown:
            self._presence_shown = st
            if st != presence.OFF:
                self.status.set(f"Discord: {st}")

    def copy_links(self, rows=None):
        rows = self._selected_rows() if rows is None else rows
        links = [pick.song_link(r) for r in rows if pick.song_link(r)]
        if links:
            self.clipboard_clear()
            self.clipboard_append("\n".join(links))
            self.status.set(f"Copied {len(links)} song link(s)" + (f" ({len(rows) - len(links)} had no link)" if len(links) < len(rows) else ""))
        else:
            self.status.set("No link for the selected song(s)")

    def _target_playlist(self, name=None):
        """Playlist row to act on: `name`, else the dropdown choice, else the selected song's playlist."""
        name = name or self._playlist_arg()
        if not name:
            sel = self.tree.selection()
            if sel:
                m = self._relevant(int(sel[0]))
                name = m[0][0] if m else None
        if not name:
            messagebox.showinfo("Playlist", "Choose a playlist in the dropdown, or select a song first.")
            return None
        row = self.lib.conn.execute("SELECT * FROM playlists WHERE name=?", (name,)).fetchone()
        if not row or not row["url"]:
            messagebox.showinfo("Playlist", f"'{name}' has no saved URL.")
            return None
        return row

    def open_song_online(self, rows=None):
        rows = self._selected_rows() if rows is None else rows
        links = [pick.song_link(r) for r in rows if pick.song_link(r)]
        if not links:
            return messagebox.showinfo("Open", "No Spotify/YouTube link for the selected song.")
        for u in links[:5]:
            webbrowser.open(u)

    def open_playlist_online(self, name=None):
        row = self._target_playlist(name)
        if row:
            webbrowser.open(row["url"])

    def copy_playlist_link(self, name=None):
        row = self._target_playlist(name)
        if row:
            self.clipboard_clear()
            self.clipboard_append(row["url"])
            self.status.set(f"Copied playlist link: {row['name']}")

    def _chosen_list(self):
        """(name, smart) of the playlist in the Playlist box: a smart one shows with a star."""
        return (self._smart_name(), True) if self._smart_name() else (self._playlist_arg(), False)

    def discord(self, name=None, smart=None):
        """Post playlist `name` (a smart playlist if `smart`), else the one in the Playlist box, else the selected
        song's playlist."""
        if name is None:
            name, smart = self._chosen_list()
        if not name:
            sel = self.tree.selection()
            m = self._relevant(int(sel[0])) if sel else []
            name, smart = (m[0][0] if m else None), False
        if not name:
            return messagebox.showinfo("Discord", "Choose a playlist (or smart playlist) in the dropdown first.")
        rows = export.playlist_rows(self.lib, name, smart)
        if not rows:
            return messagebox.showinfo("Discord", f"'{name}' has no songs.")
        hook = share.get_webhook(self.lib)
        if not hook:
            hook = simpledialog.askstring(
                "Discord webhook", "Paste the channel's webhook URL\n(Channel settings > Integrations > Webhooks):",
                parent=self, show="*")
            if not hook:
                return
            hook = hook.strip()
            if not share.valid_webhook(hook):
                return messagebox.showerror("Discord", "That does not look like a Discord webhook URL.")
            if messagebox.askyesno("Discord", "Remember this webhook in the library database for next time?"):
                self.lib.set_setting("discord_webhook", hook)
        prow = None if smart else self.lib.conn.execute("SELECT url FROM playlists WHERE name=?", (name,)).fetchone()
        messages = share.format_messages(name, prow["url"] if prow else None, rows)
        if not messagebox.askyesno(
                "Post to Discord",
                f"Post '{name}' ({len(rows)} songs, {len(messages)} message(s)) to\n{share.mask(hook)} ?\n\n"
                "This sends the song list publicly to that channel."):
            return
        self.run_bg("Posting to Discord", lambda lib, log: f"Sent {share.post(hook, messages)} message(s).")

    def export_m3u(self, name=None, smart=None, relative=False, default_ext=".m3u"):
        """Export playlist `name` (a smart playlist if `smart`), else the one in the Playlist box."""
        if name is None:
            name, smart = self._chosen_list()
        if not name:
            return messagebox.showinfo("Export", "Choose a playlist first.")
        filetypes = [("UTF-8 Playlist (.m3u8)", "*.m3u8"), ("M3U Playlist (.m3u)", "*.m3u")]
        if default_ext == ".m3u":
            filetypes.reverse()
        out = filedialog.asksaveasfilename(
            defaultextension=default_ext,
            initialfile=f"{name}{default_ext}",
            filetypes=filetypes,
        )
        if out:
            use_rel = relative or out.lower().endswith(".m3u8")
            w, s = export.export_m3u(self.lib, name, out, smart, relative=use_rel)
            messagebox.showinfo("Export", f"Wrote {w} tracks ({s} skipped without files).")

    def export_m3u8(self, name=None, smart=None):
        """Export playlist as UTF-8 .m3u8 with relative paths for portable players."""
        return self.export_m3u(name=name, smart=smart, relative=True, default_ext=".m3u8")
