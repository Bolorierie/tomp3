"""Fetch the resolved track with yt-dlp, driven as a library.

Imported rather than shelled out, for one reason: progress hooks. A
subprocess only gives parseable stdout, whereas a hook hands back real byte
counts on every chunk - which is what lets the cat's animation track an
actual download instead of miming one.

Runs on its own worker thread and reports through a queue, so neither the Tk
main loop nor the SMTC watcher ever waits on the network.

Two settings here are load-bearing rather than preferences:

  noplaylist   YouTube autoplay hands out URLs carrying &list=RD..., which
               yt-dlp's *playlist* extractor will happily expand into the
               whole radio mix. One press producing forty files is not what
               anyone meant. resolve.canonicalize() strips those params
               already; this is the second lock on the same door.

  DRM          Never circumvented. yt-dlp's own KnownDRM extractor refuses
               protected sites, and the resolver never reports one as
               downloadable in the first place, so nothing reaches here.
"""
from __future__ import annotations

import os
import queue
import shutil
import sys
import threading
from dataclasses import dataclass

DEFAULT_OUT = os.path.join(os.path.expanduser("~"), "Music", "tomp3")


def find_ffmpeg() -> str | None:
    """ffmpeg on PATH, or sitting next to the executable.

    The second case is what makes bundling optional: drop ffmpeg.exe beside
    tomp3.exe and MP3 conversion starts working, with nothing to install.
    """
    beside = os.path.join(os.path.dirname(os.path.abspath(sys.executable)),
                          "ffmpeg.exe")
    if os.path.isfile(beside):
        return beside
    return shutil.which("ffmpeg")


@dataclass
class GrabOptions:
    out_dir: str = DEFAULT_OUT
    audio_format: str = "mp3"     # "mp3", "m4a", "opus", or "original"
    quality: str = "192"          # kbps, ignored when keeping the original
    whole_track: bool = True      # False would clip; not wired to UI yet

    def effective_format(self) -> str:
        """What will actually be produced.

        Converting needs ffmpeg. Without it yt-dlp fails at the
        postprocessing step *after* a full download, which looks like the
        grab silently breaking - so fall back to the original audio, which
        needs no conversion and is a better file anyway.
        """
        if self.audio_format == "original" or find_ffmpeg():
            return self.audio_format
        return "original"

    def as_ydl(self, hooks, pp_hooks) -> dict:
        opts = {
            "format": "bestaudio/best",
            "noplaylist": True,             # see module docstring
            "outtmpl": os.path.join(self.out_dir, "%(title)s.%(ext)s"),
            "windowsfilenames": True,       # titles are full of : ? " * on YouTube
            "progress_hooks": hooks,
            "postprocessor_hooks": pp_hooks,
            "quiet": True,
            "no_warnings": True,
            "noprogress": True,
            "consoletitle": False,
        }
        ffmpeg = find_ffmpeg()
        if ffmpeg:
            opts["ffmpeg_location"] = ffmpeg
        fmt = self.effective_format()
        if fmt != "original":
            opts["postprocessors"] = [{
                "key": "FFmpegExtractAudio",
                "preferredcodec": fmt,
                "preferredquality": self.quality,
            }]
        return opts


class Cancelled(Exception):
    """Raised out of a progress hook to abort a download.

    yt-dlp has no stop method; an exception from a hook is the documented
    way out, and it unwinds the downloader cleanly.
    """


@dataclass
class Progress:
    """One update from the download thread. Never touches Tk."""
    status: str                  # queued|downloading|converting|done|error|cancelled
    fraction: float = 0.0        # 0..1, best effort
    detail: str = ""
    filename: str = ""
    url: str = ""
    title: str = ""

    @property
    def finished(self) -> bool:
        return self.status in ("done", "error", "cancelled")


@dataclass
class _Job:
    url: str
    title: str


class Grabber:
    """Serialised downloads on one worker thread, reporting to a queue."""

    def __init__(self, out: queue.Queue, options: GrabOptions | None = None) -> None:
        self.out = out
        self.options = options or GrabOptions()
        self._jobs: queue.Queue[_Job | None] = queue.Queue()
        self._thread: threading.Thread | None = None
        self._active: str | None = None
        self._cancel_url: str | None = None
        self._lock = threading.Lock()
        self.history: list[Progress] = []

    # -- public -----------------------------------------------------------
    @property
    def busy(self) -> bool:
        with self._lock:
            return self._active is not None

    @property
    def active_title(self) -> str | None:
        with self._lock:
            return self._active

    def cancel(self) -> bool:
        """Ask the running download to stop. False if nothing is running."""
        with self._lock:
            if self._active is None:
                return False
            self._cancel_url = self._active
            return True

    def _cancel_wanted(self, url: str) -> bool:
        with self._lock:
            return self._cancel_url == url

    def submit(self, url: str, title: str = "") -> bool:
        """Queue a download. False if this exact URL is already in flight."""
        if not url:
            return False
        with self._lock:
            if self._active == url:
                return False
            self._cancel_url = None
        self._ensure_thread()
        self._jobs.put(_Job(url, title))
        self._emit(Progress("queued", 0.0, "waiting", url=url, title=title))
        return True

    def stop(self) -> None:
        self._jobs.put(None)

    # -- internals --------------------------------------------------------
    def _emit(self, p: Progress) -> None:
        try:
            self.out.put(("grab", None, p))
        except Exception:
            pass

    def _ensure_thread(self) -> None:
        if self._thread is None or not self._thread.is_alive():
            self._thread = threading.Thread(target=self._run, daemon=True,
                                            name="tomp3-grabber")
            self._thread.start()

    def _run(self) -> None:
        while True:
            job = self._jobs.get()
            if job is None:
                return
            with self._lock:
                self._active = job.url
            try:
                self._download(job)
            except Exception as exc:                  # never kill the thread
                self._emit(Progress("error", 0.0, str(exc)[:200],
                                    url=job.url, title=job.title))
            finally:
                with self._lock:
                    self._active = None

    def _sweep_partials(self) -> None:
        """Delete leftover .part files after a cancellation.

        Safe to sweep the whole folder because downloads are serialised on
        one thread, so there is never a second one in flight to clobber.
        """
        try:
            for name in os.listdir(self.options.out_dir):
                if name.endswith((".part", ".ytdl")):
                    try:
                        os.remove(os.path.join(self.options.out_dir, name))
                    except OSError:
                        pass
        except OSError:
            pass

    def _download(self, job: _Job) -> None:
        import yt_dlp

        os.makedirs(self.options.out_dir, exist_ok=True)
        done_path = {"path": ""}

        def hook(d):
            if self._cancel_wanted(job.url):
                raise Cancelled()
            status = d.get("status")
            if status == "downloading":
                got = d.get("downloaded_bytes") or 0
                total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
                frac = (got / total) if total else 0.0
                speed = d.get("speed") or 0
                detail = f"{got // 1024}KB"
                if total:
                    detail = f"{int(frac * 100)}%"
                if speed:
                    detail += f"  {speed / 1024 / 1024:.1f}MB/s"
                self._emit(Progress("downloading", min(frac, 1.0), detail,
                                    url=job.url, title=job.title))
            elif status == "finished":
                done_path["path"] = d.get("filename", "")
                self._emit(Progress("converting", 1.0, "converting audio",
                                    url=job.url, title=job.title))
            elif status == "error":
                self._emit(Progress("error", 0.0, "download failed",
                                    url=job.url, title=job.title))

        def pp_hook(d):
            # Also the only chance to abort during conversion: the download
            # hook stops firing once the bytes are in, so without this a
            # cancel pressed while ffmpeg runs is simply ignored.
            if self._cancel_wanted(job.url):
                raise Cancelled()
            # FFmpegExtractAudio reports no progress, only start/finish, so
            # this exists to learn the final filename after the remux.
            if d.get("status") == "finished":
                info = d.get("info_dict") or {}
                path = info.get("filepath") or info.get("_filename")
                if path:
                    done_path["path"] = path

        opts = self.options.as_ydl([hook], [pp_hook])
        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(job.url, download=True)
        except Exception:
            # yt-dlp wraps hook exceptions in DownloadError, so identify a
            # cancellation by the flag rather than the exception type.
            if not self._cancel_wanted(job.url):
                raise
            self._sweep_partials()
            self._emit(Progress("cancelled", 0.0, "cancelled",
                                url=job.url, title=job.title))
            return

        # Cancel pressed while ffmpeg was mid-convert: no hook could fire to
        # interrupt it, so the conversion ran to completion. Honour the
        # cancel by throwing the result away - "cancelled" has to mean
        # nothing was saved, or the button is a lie.
        if self._cancel_wanted(job.url):
            for candidate in (done_path["path"],
                              f"{os.path.splitext(done_path['path'])[0]}."
                              f"{self.options.audio_format}"):
                if candidate and os.path.exists(candidate):
                    try:
                        os.remove(candidate)
                    except OSError:
                        pass
            self._sweep_partials()
            self._emit(Progress("cancelled", 0.0, "cancelled",
                                url=job.url, title=job.title))
            return

        title = (info or {}).get("title") or job.title
        path = done_path["path"]
        fmt = self.options.effective_format()
        if path and fmt != "original":
            stem, _ = os.path.splitext(path)
            guess = f"{stem}.{fmt}"
            if os.path.exists(guess):
                path = guess
        p = Progress("done", 1.0, os.path.basename(path) if path else "saved",
                     filename=path, url=job.url, title=title)
        self.history.append(p)
        self._emit(p)
