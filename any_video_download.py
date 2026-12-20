"""
Any Video Download - a multi-connection download manager (original code).

Features:
  * Segmented (multi-connection) downloading, up to 16 parts per file
  * Pause / Resume / Cancel, auto-resume after restart
  * Download queue with max simultaneous downloads
  * Scheduler (start queue at a set time)
  * Clipboard watcher: copy a link and it offers to download it
  * Video page support (YouTube etc.) via yt-dlp, with quality choice
  * Speed limiter, categories (folders by file type), download history
  * Tray-less, simple Tkinter GUI so it installs anywhere Python runs

Use it only for content you have the right to download.
"""
import json
import os
import re
import sys
import threading
import time
import tkinter as tk
from datetime import datetime
from tkinter import filedialog, messagebox, simpledialog, ttk
from urllib.parse import unquote, urlparse

import requests

APP = "Any Video Download"
DATA_DIR = os.path.join(os.path.expanduser("~"), ".any_video_download")
STATE_FILE = os.path.join(DATA_DIR, "downloads.json")
os.makedirs(DATA_DIR, exist_ok=True)

DEFAULT_DIR = os.path.join(os.path.expanduser("~"), "Downloads", "AnyVideoDownload")
CATEGORIES = {
    "Video": (".mp4", ".mkv", ".avi", ".mov", ".webm", ".flv", ".wmv"),
    "Music": (".mp3", ".wav", ".flac", ".aac", ".m4a", ".ogg"),
    "Compressed": (".zip", ".rar", ".7z", ".tar", ".gz"),
    "Documents": (".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".txt"),
    "Programs": (".exe", ".msi", ".apk", ".iso", ".dmg"),
}
UA = {"User-Agent": "Mozilla/5.0 (AnyVideoDownload/1.0)"}
VIDEO_SITES = ("youtube.com", "youtu.be", "vimeo.com", "dailymotion.com",
               "facebook.com", "instagram.com", "tiktok.com", "twitter.com", "x.com")


def human(n):
    for u in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024:
            return f"{n:.1f} {u}"
        n /= 1024
    return f"{n:.1f} PB"


def category_for(name):
    ext = os.path.splitext(name)[1].lower()
    for cat, exts in CATEGORIES.items():
        if ext in exts:
            return cat
    return "General"


def guess_name(url, headers):
    cd = headers.get("content-disposition", "")
    m = re.search(r'filename\*?=(?:UTF-8\'\')?"?([^";]+)"?', cd)
    if m:
        return unquote(m.group(1))
    name = unquote(os.path.basename(urlparse(url).path))
    return name or "download.bin"


class RateLimiter:
    """Shared token bucket so the speed limit applies across all parts."""
    def __init__(self):
        self.limit = 0  # bytes/sec, 0 = unlimited
        self.lock = threading.Lock()
        self.allowance = 0.0
        self.last = time.time()

    def wait(self, n):
        if not self.limit:
            return
        with self.lock:
            now = time.time()
            self.allowance = min(self.limit, self.allowance + (now - self.last) * self.limit)
            self.last = now
            self.allowance -= n
            if self.allowance < 0:
                time.sleep(-self.allowance / self.limit)


LIMITER = RateLimiter()


class Download:
    def __init__(self, url, folder, parts=8, kind="http", fmt=None, name=None):
        self.id = str(int(time.time() * 1000))
        self.url, self.folder, self.parts = url, folder, parts
        self.kind, self.fmt = kind, fmt
        self.name = name or "(detecting...)"
        self.size = 0
        self.done = 0
        self.status = "Queued"
        self.speed = 0
        self.segments = []  # [start, end, downloaded]
        self.added = datetime.now().strftime("%Y-%m-%d %H:%M")
        self._stop = threading.Event()
        self._lock = threading.Lock()

    # ---- persistence
    def to_dict(self):
        return {k: getattr(self, k) for k in
                ("id", "url", "folder", "parts", "kind", "fmt", "name", "size",
                 "done", "status", "segments", "added")}

    @classmethod
    def from_dict(cls, d):
        o = cls(d["url"], d["folder"], d["parts"], d["kind"], d["fmt"], d["name"])
        for k, v in d.items():
            setattr(o, k, v)
        if o.status in ("Downloading", "Queued"):
            o.status = "Paused"
        return o

    @property
    def path(self):
        return os.path.join(self.folder, self.name)

    # ---- control
    def stop(self, status="Paused"):
        self._stop.set()
        if self.status not in ("Complete", "Error"):
            self.status = status

    def run(self):
        self._stop.clear()
        self.status = "Downloading"
        try:
            if self.kind == "video":
                self._run_video()
            else:
                self._run_http()
        except Exception as e:  # noqa
            self.status = f"Error: {e}"[:80]

    # ---- plain HTTP, segmented
    def _probe(self):
        r = requests.head(self.url, headers=UA, allow_redirects=True, timeout=20)
        if r.status_code >= 400 or "content-length" not in r.headers:
            r = requests.get(self.url, headers=UA, stream=True, timeout=20)
            r.close()
        self.url = r.url
        if self.name.startswith("("):
            self.name = guess_name(self.url, r.headers)
            self.folder = os.path.join(self.folder, category_for(self.name))
        os.makedirs(self.folder, exist_ok=True)
        self.size = int(r.headers.get("content-length", 0))
        return r.headers.get("accept-ranges", "").lower() == "bytes" and self.size > 0

    def _run_http(self):
        if not self.segments:
            ranged = self._probe()
            if ranged and self.size > 1_000_000:
                n = self.parts
                step = self.size // n
                self.segments = [[i * step, (i + 1) * step - 1 if i < n - 1 else self.size - 1, 0]
                                 for i in range(n)]
            else:
                self.segments = [[0, max(self.size - 1, 0), 0]]
            with open(self.path + ".part", "wb") as f:
                if self.size:
                    f.truncate(self.size)
        threads = [threading.Thread(target=self._worker, args=(s,), daemon=True)
                   for s in self.segments]
        t0, last = time.time(), self._total()
        for t in threads:
            t.start()
        while any(t.is_alive() for t in threads):
            time.sleep(0.5)
            cur = self._total()
            self.speed = (cur - last) / 0.5
            last = cur
            self.done = cur
        self.done = self._total()
        if self._stop.is_set():
            return
        if self.size and self.done < self.size:
            self.status = "Error: incomplete"
            return
        os.replace(self.path + ".part", self.path)
        self.status, self.speed = "Complete", 0

    def _total(self):
        return sum(s[2] for s in self.segments)

    def _worker(self, seg):
        start, end, got = seg
        single = end == 0 and self.size == 0
        for attempt in range(5):
            if self._stop.is_set():
                return
            try:
                h = dict(UA)
                if not single:
                    if start + seg[2] > end:
                        return
                    h["Range"] = f"bytes={start + seg[2]}-{end}"
                with requests.get(self.url, headers=h, stream=True, timeout=30) as r:
                    r.raise_for_status()
                    with open(self.path + ".part", "r+b" if os.path.exists(self.path + ".part") else "wb") as f:
                        f.seek(start + seg[2])
                        for chunk in r.iter_content(64 * 1024):
                            if self._stop.is_set():
                                return
                            LIMITER.wait(len(chunk))
                            f.write(chunk)
                            seg[2] += len(chunk)
                return
            except Exception:
                time.sleep(1 + attempt)
        self.status = "Error: connection failed"

    # ---- video pages through yt-dlp
    def _run_video(self):
        try:
            import yt_dlp
        except ImportError:
            raise RuntimeError("yt-dlp not installed")
        os.makedirs(self.folder, exist_ok=True)

        def hook(d):
            if self._stop.is_set():
                raise yt_dlp.utils.DownloadCancelled()
            if d["status"] == "downloading":
                self.size = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
                self.done = d.get("downloaded_bytes", 0)
                self.speed = d.get("speed") or 0
                self.name = os.path.basename(d.get("filename", self.name))
            elif d["status"] == "finished":
                self.name = os.path.basename(d.get("filename", self.name))

        opts = {"outtmpl": os.path.join(self.folder, "%(title)s.%(ext)s"),
                "format": self.fmt or "best", "progress_hooks": [hook],
                "quiet": True, "noprogress": True, "continuedl": True,
                "concurrent_fragment_downloads": self.parts}
        try:
            with yt_dlp.YoutubeDL(opts) as y:
                y.download([self.url])
            self.status, self.speed = "Complete", 0
        except yt_dlp.utils.DownloadCancelled:
            pass


class Manager:
    def __init__(self):
        self.items = []
        self.max_active = 3
        self.queue_on = True
        self.load()

    def load(self):
        try:
            with open(STATE_FILE, encoding="utf-8") as f:
                self.items = [Download.from_dict(d) for d in json.load(f)]
        except Exception:
            self.items = []

    def save(self):
        with open(STATE_FILE, "w", encoding="utf-8") as f:
            json.dump([i.to_dict() for i in self.items], f)

    def add(self, d):
        self.items.append(d)
        self.save()

    def start(self, d):
        if d.status in ("Downloading", "Complete"):
            return
        d.status = "Queued"

    def tick(self):
        """Called from the UI loop: start queued downloads up to the limit."""
        if not self.queue_on:
            return
        active = [i for i in self.items if i.status == "Downloading"]
        for d in self.items:
            if d.status == "Queued" and len(active) < self.max_active:
                d.status = "Downloading"
                threading.Thread(target=d.run, daemon=True).start()
                active.append(d)


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title(APP)
        self.geometry("980x560")
        self.mgr = Manager()
        self.folder = DEFAULT_DIR
        self.last_clip = ""
        self.schedule_at = None
        self._build()
        self.after(500, self.refresh)
        self.after(1500, self.watch_clipboard)
        self.protocol("WM_DELETE_WINDOW", self.on_close)

    def _build(self):
        bar = ttk.Frame(self)
        bar.pack(fill="x", padx=6, pady=6)
        for text, cmd in [("+ Add URL", self.add_url), ("Video Page", self.add_video),
                          ("Resume", self.resume), ("Pause", self.pause),
                          ("Pause All", self.pause_all), ("Delete", self.delete),
                          ("Open Folder", self.open_folder), ("Scheduler", self.set_schedule),
                          ("Speed Limit", self.set_limit), ("Settings", self.settings)]:
            ttk.Button(bar, text=text, command=cmd).pack(side="left", padx=2)

        cols = ("name", "size", "done", "pct", "speed", "status", "added")
        self.tree = ttk.Treeview(self, columns=cols, show="headings", selectmode="extended")
        for c, w in zip(cols, (330, 90, 90, 60, 90, 130, 130)):
            self.tree.heading(c, text=c.capitalize())
            self.tree.column(c, width=w, anchor="w")
        self.tree.pack(fill="both", expand=True, padx=6)
        self.tree.bind("<Double-1>", lambda e: self.resume())

        self.statusbar = ttk.Label(self, text="Ready", anchor="w")
        self.statusbar.pack(fill="x", padx=6, pady=4)

    # ---- actions
    def selected(self):
        return [i for i in self.mgr.items if i.id in self.tree.selection()]

    def add_url(self, url=None):
        url = url or simpledialog.askstring(APP, "Paste download link:", parent=self)
        if not url:
            return
        d = Download(url.strip(), self.folder)
        self.mgr.add(d)
        self.mgr.start(d)

    def add_video(self):
        url = simpledialog.askstring(APP, "Paste video page link:", parent=self)
        if not url:
            return
        fmts = {"Best quality": "best", "720p": "best[height<=720]",
                "480p": "best[height<=480]", "360p": "best[height<=360]",
                "Audio only (mp3/m4a)": "bestaudio"}
        choice = simpledialog.askstring(APP, "Quality: " + ", ".join(fmts) + "\nType one:",
                                        initialvalue="Best quality", parent=self)
        d = Download(url.strip(), os.path.join(self.folder, "Video"), kind="video",
                     fmt=fmts.get(choice, "best"), name=url[:40])
        self.mgr.add(d)
        self.mgr.start(d)

    def resume(self):
        for d in self.selected():
            self.mgr.start(d)

    def pause(self):
        for d in self.selected():
            d.stop()

    def pause_all(self):
        for d in self.mgr.items:
            if d.status in ("Downloading", "Queued"):
                d.stop()

    def delete(self):
        sel = self.selected()
        if not sel or not messagebox.askyesno(APP, f"Remove {len(sel)} item(s) from list?"):
            return
        for d in sel:
            d.stop("Cancelled")
            if d.status != "Complete":
                try:
                    os.remove(d.path + ".part")
                except OSError:
                    pass
            self.mgr.items.remove(d)
        self.mgr.save()

    def open_folder(self):
        sel = self.selected()
        path = sel[0].folder if sel else self.folder
        os.makedirs(path, exist_ok=True)
        if os.name == "nt":
            os.startfile(path)  # noqa
        else:
            os.system(f'xdg-open "{path}" &')

    def set_limit(self):
        v = simpledialog.askinteger(APP, "Speed limit in KB/s (0 = unlimited):",
                                    initialvalue=LIMITER.limit // 1024, parent=self)
        if v is not None:
            LIMITER.limit = v * 1024

    def set_schedule(self):
        v = simpledialog.askstring(APP, "Start queue at (HH:MM, 24h). Empty = start now:", parent=self)
        if v is None:
            return
        if not v.strip():
            self.mgr.queue_on, self.schedule_at = True, None
            return
        try:
            h, m = map(int, v.split(":"))
            self.schedule_at = (h, m)
            self.mgr.queue_on = False
            self.statusbar.config(text=f"Queue scheduled for {h:02d}:{m:02d}")
        except ValueError:
            messagebox.showerror(APP, "Use HH:MM format")

    def settings(self):
        f = filedialog.askdirectory(initialdir=self.folder, title="Default download folder")
        if f:
            self.folder = f
        n = simpledialog.askinteger(APP, "Connections per file (1-16):", initialvalue=8,
                                    minvalue=1, maxvalue=16, parent=self)
        if n:
            Download.__init__.__defaults__ = (n, "http", None, None)
        m = simpledialog.askinteger(APP, "Max simultaneous downloads:", initialvalue=self.mgr.max_active,
                                    minvalue=1, maxvalue=10, parent=self)
        if m:
            self.mgr.max_active = m

    # ---- loops
    def watch_clipboard(self):
        try:
            clip = self.clipboard_get().strip()
        except tk.TclError:
            clip = ""
        if clip != self.last_clip:
            self.last_clip = clip
            if re.match(r"^https?://\S+$", clip):
                host = urlparse(clip).netloc.lower()
                is_vid = any(host.endswith(s) for s in VIDEO_SITES)
                if messagebox.askyesno(APP, f"Download this {'video' if is_vid else 'link'}?\n\n{clip[:100]}"):
                    if is_vid:
                        self.mgr.add(Download(clip, os.path.join(self.folder, "Video"),
                                              kind="video", name=clip[:40]))
                        self.mgr.start(self.mgr.items[-1])
                    else:
                        self.add_url(clip)
        self.after(1500, self.watch_clipboard)

    def refresh(self):
        if self.schedule_at:
            now = datetime.now()
            if (now.hour, now.minute) == self.schedule_at:
                self.mgr.queue_on, self.schedule_at = True, None
        self.mgr.tick()
        sel = self.tree.selection()
        self.tree.delete(*self.tree.get_children())
        total_speed = 0
        for d in self.mgr.items:
            pct = f"{d.done * 100 // d.size}%" if d.size else "-"
            total_speed += d.speed if d.status == "Downloading" else 0
            self.tree.insert("", "end", iid=d.id, values=(
                d.name, human(d.size) if d.size else "?", human(d.done), pct,
                human(d.speed) + "/s" if d.status == "Downloading" else "", d.status, d.added))
        for s in sel:
            if self.tree.exists(s):
                self.tree.selection_add(s)
        if self.mgr.queue_on:
            self.statusbar.config(text=f"Total speed: {human(total_speed)}/s")
        self.mgr.save()
        self.after(500, self.refresh)

    def on_close(self):
        for d in self.mgr.items:
            if d.status == "Downloading":
                d.stop()
        self.mgr.save()
        self.destroy()


def register_protocol():
    """Register anyvideodownload:// so the browser extension button opens this app."""
    try:
        import winreg
        exe = sys.executable
        key = winreg.CreateKey(winreg.HKEY_CURRENT_USER, r"Software\Classes\anyvideodownload")
        winreg.SetValueEx(key, "", 0, winreg.REG_SZ, "URL:Any Video Download")
        winreg.SetValueEx(key, "URL Protocol", 0, winreg.REG_SZ, "")
        cmd = winreg.CreateKey(key, r"shell\open\command")
        winreg.SetValueEx(cmd, "", 0, winreg.REG_SZ, f'"{exe}" "%1"')
    except Exception:
        pass


if __name__ == "__main__":
    register_protocol()
    app = App()
    for arg in sys.argv[1:]:
        url = arg
        if url.startswith("anyvideodownload://"):
            from urllib.parse import unquote
            url = unquote(url[len("anyvideodownload://"):])
        if url.startswith("http"):
            app.after(800, lambda u=url: app.add_url(u))
    app.mainloop()
