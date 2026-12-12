"""Background work: one task at a time on its own thread and database connection, reporting to the status bar's progress
bar through a queue."""
import queue
import threading
import time
from tkinter import messagebox

from ..db import Library
from .common import _Job, _eta


class Tasks:
    """Methods of gui.App for this part of the window; they run on the App and share its state."""

    def run_bg(self, label, fn, on_done=None, cancellable=False):
        """Run fn(lib, job) in a thread with its own DB connection; result shown when done.
        `job(message)` updates the status line, `job.count(done, total)` the progress bar (without it the
        bar just shows activity) and `job.cancel` is set when the user presses Cancel (if `cancellable`)."""
        if self.busy:
            messagebox.showinfo("Busy", "Another task is still running.")
            return
        self.busy = True
        self.status.set(label + " ...")
        job = self._job = _Job(self.q)
        self._progress_start(label, cancellable)

        def work():
            lib = Library(self.db_path)
            try:
                self.q.put(("done", label, fn(lib, job), on_done))
            except Exception as exc:
                self.q.put(("error", label, str(exc), None))
            finally:
                lib.close()

        threading.Thread(target=work, daemon=True).start()

    def _progress_start(self, label, cancellable):
        self._progress_label = label
        self._progress_t0 = time.monotonic()
        self._progress_paused_at = None
        self.progress_text.set(label)
        self.progress.configure(mode="indeterminate")
        self.progress.start(12)
        if hasattr(self, "pause_btn"):
            self.pause_btn.configure(text="Pause", state="normal")
            if cancellable:
                self.pause_btn.pack(side="left", padx=(0, 4), pady=1)
            else:
                self.pause_btn.pack_forget()
        self.cancel_btn.configure(state="normal")
        if cancellable:
            self.cancel_btn.pack(side="left", padx=(0, 6), pady=1)
        else:
            self.cancel_btn.pack_forget()
        self.progress_box.pack(side="right")

    def _progress_count(self, done, total):
        if total <= 0:
            return
        if str(self.progress.cget("mode")) != "determinate":
            self.progress.stop()
            self.progress.configure(mode="determinate")
        self.progress.configure(maximum=total, value=done)
        eta = ""
        elapsed = time.monotonic() - self._progress_t0
        if done >= 3 and elapsed > 3 and done < total:
            eta = f" · about {_eta(elapsed / done * (total - done))} left"
        cancelling = self._job is not None and self._job.cancel.is_set()
        paused = self._job is not None and self._job.pause.is_set()
        prefix = "Cancelling... " if cancelling else ("Paused · " if paused else "")
        self.progress_text.set(f"{prefix}{self._progress_label}: {done}/{total}{eta}")

    def _progress_end(self):
        self.progress.stop()
        self.progress_box.pack_forget()
        self.progress_text.set("")

    def _toggle_pause_job(self):
        if self._job is None or self._job.cancel.is_set():
            return
        if self._job.pause.is_set():
            if getattr(self, "_progress_paused_at", None) is not None:
                self._progress_t0 += time.monotonic() - self._progress_paused_at
                self._progress_paused_at = None
            self._job.pause.clear()
            if hasattr(self, "pause_btn"):
                self.pause_btn.configure(text="Pause")
            self.status.set(f"Resumed: {self._progress_label}")
        else:
            self._job.pause.set()
            self._progress_paused_at = time.monotonic()
            if hasattr(self, "pause_btn"):
                self.pause_btn.configure(text="Resume")
            cur = self.progress_text.get()
            if not cur.startswith("Paused"):
                self.progress_text.set(f"Paused · {cur}")
            self.status.set(f"Paused: {self._progress_label}")

    def _cancel_job(self):
        if self._job is not None and not self._job.cancel.is_set():
            self._job.cancel.set()
            self._job.pause.clear()
            if hasattr(self, "pause_btn"):
                self.pause_btn.configure(state="disabled")
            self.cancel_btn.configure(state="disabled")
            self.progress_text.set("Cancelling... (tracks already in progress finish first)")

    def _pump(self):
        try:
            while True:
                kind, *rest = self.q.get_nowait()
                if kind == "log":
                    self.status.set(rest[0][:200])
                elif kind == "count":
                    self._progress_count(*rest)
                elif kind == "hotkey":
                    self._hotkey(rest[0])
                elif kind == "tray":
                    self._tray_action(rest[0])
                elif kind == "gone":
                    self._files_gone(rest[0])
                else:
                    cancelled = self._job is not None and self._job.cancel.is_set()
                    self.busy = False
                    self._progress_end()
                    self.refresh_playlists()
                    self.refresh()
                    if kind == "done" and rest[2]:
                        rest[2](rest[1])
                    else:
                        text = str(rest[1]) + ("\n\n(Cancelled before it finished.)" if cancelled and kind == "done" else "")
                        (messagebox.showerror if kind == "error" else messagebox.showinfo)(rest[0], text)
        except queue.Empty:
            pass
        self.after(100, self._pump)
