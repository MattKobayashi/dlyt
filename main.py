"""dlyt: a small native GUI for yt-dlp on macOS.

The option-building and download code intentionally live outside the Tk UI so
they can be exercised on systems where Python was installed without Tk.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable


APP_NAME = "dlyt"
DEFAULT_OUTPUT_TEMPLATE = "%(title)s [%(id)s].%(ext)s"
DEFAULT_OUTPUT_DIR = Path.home() / "Downloads"
DEFAULT_FORMAT = "bv*+ba/b"
COMMON_FFMPEG_DIRECTORIES = (
    Path("/opt/homebrew/bin"),
    Path("/opt/homebrew/opt/ffmpeg/bin"),
    Path("/opt/homebrew/opt/ffmpeg-full/bin"),
    Path("/usr/local/bin"),
    Path("/usr/local/opt/ffmpeg/bin"),
    Path("/usr/local/opt/ffmpeg-full/bin"),
    Path("/opt/local/bin"),
)


@dataclass(slots=True)
class DownloadSettings:
    """User-configurable settings translated to yt-dlp options."""

    url: str
    output_dir: Path = DEFAULT_OUTPUT_DIR
    format: str = DEFAULT_FORMAT
    extract_audio: bool = False
    audio_format: str = "mp3"
    audio_quality: str = "0"
    playlist: bool = True
    write_subtitles: bool = False
    embed_subtitles: bool = False
    subtitle_languages: str = "en"
    embed_metadata: bool = False
    embed_thumbnail: bool = False
    restrict_filenames: bool = False
    no_overwrites: bool = False
    concurrent_fragments: int = 1
    cookies_browser: str = ""
    # This is intentionally on by default for every download.
    audio_multistreams: bool = True


ProgressSink = Callable[[dict[str, Any]], None]
LogSink = Callable[[str, str], None]


def _subtitle_languages(value: str) -> list[str]:
    return [
        language.strip()
        for language in value.replace(";", ",").split(",")
        if language.strip()
    ]


def find_ffmpeg_location() -> Path | None:
    """Find ffmpeg for GUI-launched apps that do not inherit shell PATH."""

    executable = shutil.which("ffmpeg")
    if executable:
        return Path(executable).resolve().parent

    if getattr(sys, "frozen", False):
        bundled_directory = Path(sys._MEIPASS)  # type: ignore[attr-defined]
        if (bundled_directory / "ffmpeg").is_file():
            return bundled_directory

    for directory in COMMON_FFMPEG_DIRECTORIES:
        if (directory / "ffmpeg").is_file():
            return directory
    return None


def build_ydl_options(
    settings: DownloadSettings,
    *,
    progress_hook: Callable[[dict[str, Any]], None] | None = None,
    logger: Any | None = None,
) -> dict[str, Any]:
    """Build the Python API options equivalent to the GUI settings.

    ``audio_multistreams`` is included explicitly instead of relying on a
    yt-dlp default so the app's behavior remains stable across releases.
    """

    output_dir = settings.output_dir.expanduser().resolve()
    options: dict[str, Any] = {
        "format": "bestaudio/best"
        if settings.extract_audio
        else (settings.format or DEFAULT_FORMAT),
        "outtmpl": str(output_dir / DEFAULT_OUTPUT_TEMPLATE),
        "audio_multistreams": settings.audio_multistreams,
        "noplaylist": not settings.playlist,
        "quiet": True,
        "no_warnings": False,
        "retries": 10,
        "fragment_retries": 10,
        "concurrent_fragment_downloads": max(1, min(settings.concurrent_fragments, 16)),
    }
    ffmpeg_location = find_ffmpeg_location()
    if ffmpeg_location:
        options["ffmpeg_location"] = str(ffmpeg_location)

    if settings.restrict_filenames:
        options["restrictfilenames"] = True
    if settings.no_overwrites:
        options["nooverwrites"] = True
    if settings.cookies_browser:
        options["cookiesfrombrowser"] = (settings.cookies_browser,)

    languages = _subtitle_languages(settings.subtitle_languages)
    if settings.write_subtitles or settings.embed_subtitles:
        options["writesubtitles"] = True
        options["subtitleslangs"] = languages or ["en"]
    if settings.embed_subtitles:
        options["embedsubtitles"] = True

    postprocessors: list[dict[str, Any]] = []
    if settings.extract_audio:
        postprocessors.append(
            {
                "key": "FFmpegExtractAudio",
                "preferredcodec": settings.audio_format,
                "preferredquality": settings.audio_quality,
            }
        )
    if settings.embed_metadata:
        postprocessors.append({"key": "FFmpegMetadata"})
    if settings.embed_thumbnail:
        options["writethumbnail"] = True
        postprocessors.append({"key": "EmbedThumbnail"})
    if postprocessors:
        options["postprocessors"] = postprocessors

    if progress_hook:
        options["progress_hooks"] = [progress_hook]
    if logger:
        options["logger"] = logger
    return options


class _YTDLPLogger:
    def __init__(self, sink: LogSink):
        self.sink = sink

    def debug(self, message: str) -> None:
        if message and not message.startswith("[debug]"):
            self.sink(message, "info")

    def info(self, message: str) -> None:
        if message:
            self.sink(message, "info")

    def warning(self, message: str) -> None:
        if message:
            self.sink(message, "warning")

    def error(self, message: str) -> None:
        if message:
            self.sink(message, "error")


class DownloadCancelled(Exception):
    """Raised internally when the user stops the active download."""


def download_url(
    settings: DownloadSettings,
    *,
    progress_sink: ProgressSink | None = None,
    log_sink: LogSink | None = None,
    cancel_event: threading.Event | None = None,
) -> None:
    """Download one URL using yt-dlp's embedded Python API."""

    try:
        import yt_dlp
    except ModuleNotFoundError as error:
        raise RuntimeError(
            "yt-dlp is not installed. Run: python -m pip install -e ."
        ) from error

    progress_sink = progress_sink or (lambda _info: None)
    log_sink = log_sink or (lambda _message, _level: None)

    def progress_hook(info: dict[str, Any]) -> None:
        if cancel_event and cancel_event.is_set():
            raise DownloadCancelled
        progress_sink(info)

    options = build_ydl_options(
        settings,
        progress_hook=progress_hook,
        logger=_YTDLPLogger(log_sink),
    )
    settings.output_dir.expanduser().mkdir(parents=True, exist_ok=True)
    try:
        with yt_dlp.YoutubeDL(options) as downloader:
            result = downloader.download([settings.url])
        if result not in (None, 0):
            raise RuntimeError(f"yt-dlp exited with status {result}")
    except DownloadCancelled:
        log_sink("Download stopped", "warning")


def _format_bytes(value: Any) -> str:
    try:
        amount = float(value)
    except (TypeError, ValueError):
        return ""
    for unit in ("B", "KB", "MB", "GB"):
        if amount < 1024 or unit == "GB":
            return f"{amount:.1f} {unit}"
        amount /= 1024
    return ""


def _progress_text(info: dict[str, Any]) -> tuple[float, str]:
    downloaded = info.get("downloaded_bytes") or 0
    total = info.get("total_bytes") or info.get("total_bytes_estimate")
    percent = (downloaded / total * 100) if total else 0.0
    speed = _format_bytes(info.get("speed"))
    eta = info.get("eta")
    details = f"{speed}/s" if speed else "Preparing"
    if eta is not None:
        details += f"  |  {int(eta) // 60:02d}:{int(eta) % 60:02d} left"
    return min(100.0, max(0.0, percent)), details


class DlytApp:
    """Tk view/controller. Tk modules are injected to keep imports testable."""

    def __init__(self, tk: Any, ttk: Any, filedialog: Any, messagebox: Any):
        self.tk = tk
        self.ttk = ttk
        self.filedialog = filedialog
        self.messagebox = messagebox
        self.root = tk.Tk()
        self.root.title(APP_NAME)
        self.root.geometry("1040x700")
        self.root.minsize(820, 600)
        self.root.configure(bg="#f7f7f5")
        self.cancel_event = threading.Event()
        self.active_thread: threading.Thread | None = None
        self._touchpad_gesture_allowed = False
        self._touchpad_reset_after_id: str | None = None
        self._make_variables()
        self._configure_style()
        self._build_ui()

    def _make_variables(self) -> None:
        tk = self.tk
        self.url_var = tk.StringVar()
        self.output_var = tk.StringVar(value=str(DEFAULT_OUTPUT_DIR))
        self.output_type_var = tk.StringVar(value="Video + audio")
        self.audio_format_var = tk.StringVar(value="mp3")
        self.audio_quality_var = tk.StringVar(value="0")
        self.playlist_var = tk.BooleanVar(value=True)
        self.write_subtitles_var = tk.BooleanVar(value=False)
        self.embed_subtitles_var = tk.BooleanVar(value=False)
        self.subtitle_languages_var = tk.StringVar(value="en")
        self.metadata_var = tk.BooleanVar(value=False)
        self.thumbnail_var = tk.BooleanVar(value=False)
        self.restrict_var = tk.BooleanVar(value=False)
        self.no_overwrites_var = tk.BooleanVar(value=False)
        self.fragments_var = tk.IntVar(value=1)
        self.browser_var = tk.StringVar(value="None")
        self.status_var = tk.StringVar(value="Ready")
        self.progress_var = tk.DoubleVar(value=0)
        self.progress_detail_var = tk.StringVar(value="Paste a link to begin")
        self.item_var = tk.StringVar(value="No active download")
        self.advanced_open = False

    def _configure_style(self) -> None:
        style = self.ttk.Style(self.root)
        try:
            style.theme_use("aqua")
        except self.tk.TclError:
            style.theme_use("clam")
        style.configure("App.TFrame", background="#f7f7f5")
        style.configure("Card.TFrame", background="#ffffff")
        style.configure(
            "Section.TLabel",
            background="#ffffff",
            foreground="#a05b48",
            font=("Helvetica", 10, "bold"),
        )
        style.configure(
            "Title.TLabel",
            background="#f7f7f5",
            foreground="#20242d",
            font=("Helvetica", 28, "bold"),
        )
        style.configure(
            "Subtitle.TLabel",
            background="#f7f7f5",
            foreground="#737984",
            font=("Helvetica", 11),
        )
        style.configure(
            "CardTitle.TLabel",
            background="#ffffff",
            foreground="#20242d",
            font=("Helvetica", 14, "bold"),
        )
        style.configure(
            "Body.TLabel",
            background="#ffffff",
            foreground="#4f5663",
            font=("Helvetica", 10),
        )
        style.configure(
            "Muted.TLabel",
            background="#ffffff",
            foreground="#858b95",
            font=("Helvetica", 9),
        )
        style.configure(
            "Status.TLabel",
            background="#f7f7f5",
            foreground="#3e8e73",
            font=("Helvetica", 10, "bold"),
        )
        style.configure(
            "Accent.TButton",
            font=("Helvetica", 12, "bold"),
            foreground="#000000",
            padding=(18, 20),
        )
        style.map(
            "Accent.TButton",
            background=[("!disabled", "#df7658"), ("disabled", "#c7c7c4")],
        )
        style.configure("Ghost.TButton", padding=(10, 6))
        style.configure("TCheckbutton", background="#ffffff", foreground="#3d444f")
        style.configure("TEntry", padding=7)
        style.configure("TCombobox", padding=5)
        style.configure(
            "Horizontal.TProgressbar",
            troughcolor="#ecebe7",
            background="#df7658",
            bordercolor="#ecebe7",
            lightcolor="#df7658",
            darkcolor="#df7658",
        )

    def _build_ui(self) -> None:
        ttk = self.ttk
        outer = ttk.Frame(self.root, style="App.TFrame", padding=(34, 26, 34, 28))
        outer.pack(fill="both", expand=True)
        header = ttk.Frame(outer, style="App.TFrame")
        header.pack(fill="x", pady=(0, 22))
        title_row = ttk.Frame(header, style="App.TFrame")
        title_row.pack(fill="x")
        ttk.Label(title_row, text="dlyt", style="Title.TLabel").pack(side="left")
        ttk.Label(
            title_row, text="  /  A quieter yt-dlp", style="Subtitle.TLabel"
        ).pack(side="left", pady=(10, 0))
        ttk.Label(title_row, textvariable=self.status_var, style="Status.TLabel").pack(
            side="right", pady=(10, 0)
        )
        ttk.Label(
            header,
            text="Download video, audio, and playlists without leaving your desktop.",
            style="Subtitle.TLabel",
        ).pack(anchor="w", pady=(2, 0))

        body = ttk.Frame(outer, style="App.TFrame")
        body.pack(fill="both", expand=True)
        body.columnconfigure(0, weight=3)
        body.columnconfigure(1, weight=2)
        body.rowconfigure(0, weight=1)
        settings_view = ttk.Frame(body, style="App.TFrame")
        settings_view.grid(row=0, column=0, sticky="nsew", padx=(0, 14))
        settings_view.columnconfigure(0, weight=1)
        settings_view.rowconfigure(0, weight=0)
        self.settings_view = settings_view

        self.settings_canvas = self.tk.Canvas(
            settings_view,
            background="#f7f7f5",
            borderwidth=0,
            highlightthickness=0,
        )
        self.settings_canvas.grid(row=0, column=0, sticky="new")
        self.settings_scrollbar = ttk.Scrollbar(
            settings_view,
            orient="vertical",
            command=self.settings_canvas.yview,
        )
        self.settings_scrollbar.grid_remove()
        self.settings_canvas.configure(yscrollcommand=self.settings_scrollbar.set)

        settings = self._build_settings(self.settings_canvas)
        settings_window = self.settings_canvas.create_window(
            (0, 0), window=settings, anchor="nw"
        )
        self.settings_content = settings
        self.settings_window = settings_window
        settings.bind("<Configure>", self._schedule_settings_layout)
        self.settings_canvas.bind("<Configure>", self._resize_settings_content)
        self._install_settings_wheel_bindings(self.settings_canvas)
        self._install_settings_wheel_bindings(settings)
        for sequence in (
            "<MouseWheel>",
            "<Shift-MouseWheel>",
            "<Button-4>",
            "<Button-5>",
        ):
            self.root.bind_all(sequence, self._route_settings_wheel, add="+")
        self.root.bind_all("<TouchpadScroll>", self._route_settings_touchpad, add="+")
        self._schedule_settings_layout()
        self._build_activity(body).grid(row=0, column=1, sticky="nsew")

    def _install_settings_wheel_bindings(self, widget: Any) -> None:
        if widget.winfo_class() in self._interactive_widget_classes():
            for sequence in (
                "<MouseWheel>",
                "<Shift-MouseWheel>",
                "<Button-4>",
                "<Button-5>",
            ):
                widget.bind(sequence, self._block_settings_wheel)
            widget.bind("<TouchpadScroll>", self._route_settings_touchpad_from_control)
        for child in widget.winfo_children():
            self._install_settings_wheel_bindings(child)

    @staticmethod
    def _interactive_widget_classes() -> set[str]:
        return {
            "Button",
            "Checkbutton",
            "Entry",
            "Listbox",
            "Scale",
            "Scrollbar",
            "Spinbox",
            "TButton",
            "TCheckbutton",
            "TCombobox",
            "TEntry",
            "TScale",
            "TScrollbar",
            "TSpinbox",
            "Text",
        }

    def _block_settings_wheel(self, _event: Any) -> str:
        """Prevent form controls from consuming wheel input."""

        return "break"

    def _route_settings_wheel(self, event: Any) -> str | None:
        """Route native macOS wheel events based on the pointer, not event target."""

        pointer = self.root.winfo_containing(
            self.root.winfo_pointerx(), self.root.winfo_pointery()
        )
        if not pointer or not self._is_in_settings_canvas(pointer):
            return None
        if self._has_interactive_ancestor(pointer):
            return "break"
        return self._scroll_settings(event)

    def _route_settings_touchpad(self, event: Any) -> str | None:
        """Route high-resolution macOS trackpad events to the settings canvas."""

        pointer = self.root.winfo_containing(
            self.root.winfo_pointerx(), self.root.winfo_pointery()
        )
        if not pointer or not self._is_in_settings_canvas(pointer):
            self._end_touchpad_gesture()
            return None
        if not self._touchpad_gesture_allowed and self._has_interactive_ancestor(
            pointer
        ):
            return "break"
        self._touchpad_gesture_allowed = True
        self._arm_touchpad_gesture_reset()
        return self._scroll_settings(event, touchpad=True)

    def _route_settings_touchpad_from_control(self, event: Any) -> str:
        """Continue an already-started gesture without changing a control."""

        if not self._touchpad_gesture_allowed:
            return "break"
        pointer = self.root.winfo_containing(
            self.root.winfo_pointerx(), self.root.winfo_pointery()
        )
        if not pointer or not self._is_in_settings_canvas(pointer):
            self._end_touchpad_gesture()
            return "break"
        self._arm_touchpad_gesture_reset()
        self._scroll_settings(event, touchpad=True)
        return "break"

    def _arm_touchpad_gesture_reset(self) -> None:
        if self._touchpad_reset_after_id:
            self.root.after_cancel(self._touchpad_reset_after_id)
        self._touchpad_reset_after_id = self.root.after(180, self._end_touchpad_gesture)

    def _end_touchpad_gesture(self) -> None:
        self._touchpad_gesture_allowed = False
        self._touchpad_reset_after_id = None

    def _is_in_settings_canvas(self, widget: Any) -> bool:
        while widget:
            if widget == self.settings_canvas:
                return True
            if widget == self.settings_view:
                return False
            parent_name = widget.winfo_parent()
            if not parent_name:
                return False
            widget = self.root.nametowidget(parent_name)
        return False

    def _has_interactive_ancestor(self, widget: Any) -> bool:
        while widget:
            if widget.winfo_class() in self._interactive_widget_classes():
                return True
            if widget == self.settings_canvas:
                return False
            parent_name = widget.winfo_parent()
            if not parent_name:
                return False
            widget = self.root.nametowidget(parent_name)
        return False

    def _schedule_settings_layout(self, _event: Any = None) -> None:
        if getattr(self, "_settings_layout_pending", False):
            return
        self._settings_layout_pending = True
        self.root.after_idle(self._update_settings_layout)

    def _resize_settings_content(self, event: Any) -> None:
        self.settings_canvas.itemconfigure(self.settings_window, width=event.width)
        self._schedule_settings_layout()

    def _update_settings_layout(self) -> None:
        self._settings_layout_pending = False
        self.root.update_idletasks()
        content_height = self.settings_content.winfo_reqheight()
        available_height = max(1, self.settings_view.winfo_height())
        viewport_height = min(content_height, available_height)
        self.settings_canvas.configure(height=viewport_height)
        self.settings_canvas.configure(
            scrollregion=(0, 0, self.settings_content.winfo_reqwidth(), content_height)
        )
        should_scroll = content_height > available_height + 1
        is_visible = bool(self.settings_scrollbar.winfo_ismapped())
        if should_scroll and not is_visible:
            self.settings_scrollbar.grid(row=0, column=1, sticky="ns")
            self._schedule_settings_layout()
        elif not should_scroll and is_visible:
            self.settings_scrollbar.grid_remove()
            self.settings_canvas.yview_moveto(0)
            self._schedule_settings_layout()

    def _scroll_settings(self, event: Any, *, touchpad: bool = False) -> str:
        if not self.settings_scrollbar.winfo_ismapped():
            return "break"
        if touchpad:
            _, delta_y = self.root.tk.call("tk::PreciseScrollDeltas", event.delta)
            delta_y = int(delta_y)
            if not delta_y:
                return "break"
            scrollregion = self.settings_canvas.bbox("all")
            if not scrollregion:
                return "break"
            _left, top, _right, bottom = scrollregion
            content_height = bottom - top
            viewport_height = self.settings_canvas.winfo_height()
            scrollable_height = max(1, content_height - viewport_height)
            current_position = self.settings_canvas.yview()[0]
            next_position = current_position - (delta_y / scrollable_height)
            self.settings_canvas.yview_moveto(max(0.0, min(1.0, next_position)))
            return "break"
        event_number = getattr(event, "num", None)
        if event_number == 4:
            units = -1
        elif event_number == 5:
            units = 1
        else:
            units = -1 if event.delta > 0 else 1
        self.settings_canvas.yview_scroll(units, "units")
        return "break"

    def _card(self, parent: Any) -> Any:
        card = self.ttk.Frame(parent, style="Card.TFrame", padding=(22, 20))
        card.columnconfigure(0, weight=1)
        return card

    def _build_settings(self, parent: Any) -> Any:
        ttk = self.ttk
        settings = ttk.Frame(parent, style="App.TFrame")
        settings.columnconfigure(0, weight=1)

        source = self._card(settings)
        source.grid(row=0, column=0, sticky="ew", pady=(0, 12))
        ttk.Label(source, text="SOURCE", style="Section.TLabel").grid(
            row=0, column=0, sticky="w"
        )
        ttk.Label(source, text="Where should we start?", style="CardTitle.TLabel").grid(
            row=1, column=0, sticky="w", pady=(3, 13)
        )
        url_row = ttk.Frame(source, style="Card.TFrame")
        url_row.grid(row=2, column=0, sticky="ew")
        url_row.columnconfigure(0, weight=1)
        url_entry = ttk.Entry(
            url_row, textvariable=self.url_var, font=("Helvetica", 12)
        )
        url_entry.grid(row=0, column=0, sticky="ew", padx=(0, 8))
        ttk.Button(
            url_row, text="Paste", style="Ghost.TButton", command=self._paste_url
        ).grid(row=0, column=1)
        url_entry.focus_set()

        output = self._card(settings)
        output.grid(row=1, column=0, sticky="ew", pady=(0, 12))
        ttk.Label(output, text="OUTPUT", style="Section.TLabel").grid(
            row=0, column=0, sticky="w"
        )
        output_heading = ttk.Frame(output, style="Card.TFrame")
        output_heading.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(3, 14))
        ttk.Label(
            output_heading, text="Choose your format", style="CardTitle.TLabel"
        ).pack(anchor="w")
        output.columnconfigure(0, weight=1)
        ttk.Label(output, text="Download as", style="Body.TLabel").grid(
            row=2, column=0, sticky="w", pady=4
        )
        format_box = ttk.Combobox(
            output,
            textvariable=self.output_type_var,
            state="readonly",
            values=("Video + audio", "Audio only", "Video only"),
        )
        format_box.grid(row=3, column=0, sticky="ew", pady=(0, 9))
        format_box.bind("<<ComboboxSelected>>", self._on_output_type_changed)
        ttk.Label(output, text="Save to", style="Body.TLabel").grid(
            row=4, column=0, sticky="w", pady=4
        )
        destination = ttk.Frame(output, style="Card.TFrame")
        destination.grid(row=5, column=0, sticky="ew", pady=(0, 4))
        destination.columnconfigure(0, weight=1)
        ttk.Entry(destination, textvariable=self.output_var).grid(
            row=0, column=0, sticky="ew", padx=(0, 8)
        )
        ttk.Button(
            destination,
            text="Choose",
            style="Ghost.TButton",
            command=self._choose_directory,
        ).grid(row=0, column=1)
        ttk.Label(
            output,
            text="Audio multistreams are always enabled by default.",
            style="Muted.TLabel",
        ).grid(row=6, column=0, sticky="w", pady=(8, 0))

        advanced_header = ttk.Frame(settings, style="App.TFrame")
        advanced_header.grid(row=2, column=0, sticky="ew", pady=(2, 8))
        advanced_header.columnconfigure(0, weight=1)
        ttk.Label(
            advanced_header, text="ADVANCED OPTIONS", style="Section.TLabel"
        ).grid(row=0, column=0, sticky="w")
        self.advanced_button = ttk.Button(
            advanced_header,
            text="Show  +",
            style="Ghost.TButton",
            command=self._toggle_advanced,
        )
        self.advanced_button.grid(row=0, column=1, sticky="e")
        self.advanced_frame = ttk.Frame(settings, style="App.TFrame")
        self.advanced_frame.grid(row=3, column=0, sticky="ew")
        self.advanced_frame.columnconfigure(0, weight=1)
        self._build_advanced(self.advanced_frame)
        self.advanced_frame.grid_remove()

        self.download_button = ttk.Button(
            settings,
            text="Download",
            style="Ghost.TButton",
            command=self._start_download,
        )
        self.download_button.grid(row=4, column=0, sticky="ew", pady=(16, 0))
        self.root.bind("<Command-Return>", lambda _event: self._start_download())
        self.root.bind("<Control-Return>", lambda _event: self._start_download())
        return settings

    def _build_advanced(self, parent: Any) -> None:
        ttk = self.ttk
        card = self._card(parent)
        card.pack(fill="x")
        card.columnconfigure(1, weight=1)
        ttk.Label(card, text="Audio", style="Body.TLabel").grid(
            row=0, column=0, sticky="w", pady=5
        )
        audio_box = ttk.Combobox(
            card,
            textvariable=self.audio_format_var,
            state="readonly",
            values=("mp3", "m4a", "opus", "flac", "wav"),
        )
        audio_box.grid(row=0, column=1, sticky="ew", pady=5)
        ttk.Label(card, text="Audio quality", style="Body.TLabel").grid(
            row=1, column=0, sticky="w", pady=5
        )
        ttk.Combobox(
            card,
            textvariable=self.audio_quality_var,
            state="readonly",
            values=("0", "2", "5", "9"),
        ).grid(row=1, column=1, sticky="ew", pady=5)
        ttk.Label(card, text="Subtitles", style="Body.TLabel").grid(
            row=2, column=0, sticky="w", pady=5
        )
        subtitle_row = ttk.Frame(card, style="Card.TFrame")
        subtitle_row.grid(row=2, column=1, sticky="ew", pady=5)
        subtitle_row.columnconfigure(1, weight=1)
        ttk.Checkbutton(
            subtitle_row, text="Write", variable=self.write_subtitles_var
        ).grid(row=0, column=0, sticky="w")
        ttk.Checkbutton(
            subtitle_row, text="Embed", variable=self.embed_subtitles_var
        ).grid(row=0, column=1, sticky="w", padx=(10, 0))
        ttk.Entry(
            subtitle_row, textvariable=self.subtitle_languages_var, width=10
        ).grid(row=0, column=2, sticky="e", padx=(10, 0))
        ttk.Label(card, text="Languages (e.g. en,es)", style="Muted.TLabel").grid(
            row=3, column=1, sticky="w", pady=(0, 5)
        )

        flags = ttk.Frame(card, style="Card.TFrame")
        flags.grid(row=4, column=0, columnspan=2, sticky="ew", pady=(8, 3))
        flags.columnconfigure(0, weight=1)
        flags.columnconfigure(1, weight=1)
        ttk.Checkbutton(flags, text="Embed metadata", variable=self.metadata_var).grid(
            row=0, column=0, sticky="w", pady=4
        )
        ttk.Checkbutton(
            flags, text="Embed thumbnail", variable=self.thumbnail_var
        ).grid(row=0, column=1, sticky="w", pady=4)
        ttk.Checkbutton(
            flags, text="Restrict filenames", variable=self.restrict_var
        ).grid(row=1, column=0, sticky="w", pady=4)
        ttk.Checkbutton(
            flags, text="Skip existing files", variable=self.no_overwrites_var
        ).grid(row=1, column=1, sticky="w", pady=4)
        ttk.Checkbutton(
            flags, text="Download playlists", variable=self.playlist_var
        ).grid(row=2, column=0, sticky="w", pady=4)

        ttk.Label(card, text="Browser cookies", style="Body.TLabel").grid(
            row=5, column=0, sticky="w", pady=(12, 5)
        )
        ttk.Combobox(
            card,
            textvariable=self.browser_var,
            state="readonly",
            values=("None", "Safari", "Chrome", "Firefox", "Edge"),
        ).grid(row=5, column=1, sticky="ew", pady=(12, 5))
        ttk.Label(card, text="Parallel fragments", style="Body.TLabel").grid(
            row=6, column=0, sticky="w", pady=5
        )
        ttk.Spinbox(
            card, from_=1, to=16, textvariable=self.fragments_var, width=8
        ).grid(row=6, column=1, sticky="w", pady=5)

    def _build_activity(self, parent: Any) -> Any:
        ttk = self.ttk
        activity = self._card(parent)
        activity.rowconfigure(5, weight=1)
        ttk.Label(activity, text="ACTIVITY", style="Section.TLabel").grid(
            row=0, column=0, sticky="w"
        )
        ttk.Label(activity, text="Download status", style="CardTitle.TLabel").grid(
            row=1, column=0, sticky="w", pady=(3, 16)
        )
        ttk.Label(
            activity, textvariable=self.item_var, style="Body.TLabel", wraplength=300
        ).grid(row=2, column=0, sticky="w", pady=(0, 8))
        ttk.Progressbar(
            activity,
            variable=self.progress_var,
            maximum=100,
            style="Horizontal.TProgressbar",
        ).grid(row=3, column=0, sticky="ew", pady=(0, 5))
        ttk.Label(
            activity, textvariable=self.progress_detail_var, style="Muted.TLabel"
        ).grid(row=4, column=0, sticky="nw")
        log_frame = ttk.Frame(activity, style="Card.TFrame")
        log_frame.grid(row=5, column=0, sticky="nsew", pady=(18, 0))
        log_frame.rowconfigure(0, weight=1)
        log_frame.columnconfigure(0, weight=1)
        self.log_text = self.tk.Text(
            log_frame,
            width=1,
            height=10,
            wrap="word",
            relief="flat",
            borderwidth=0,
            background="#f7f7f5",
            foreground="#626975",
            font=("Menlo", 9),
            padx=10,
            pady=8,
        )
        self.log_text.grid(row=0, column=0, sticky="nsew")
        self.log_text.configure(state="disabled")
        bottom = ttk.Frame(activity, style="Card.TFrame")
        bottom.grid(row=6, column=0, sticky="ew", pady=(16, 0))
        bottom.columnconfigure(0, weight=1)
        self.stop_button = ttk.Button(
            bottom,
            text="Stop",
            style="Ghost.TButton",
            command=self._stop_download,
            state="disabled",
        )
        self.stop_button.grid(row=0, column=0, sticky="w")
        ttk.Button(
            bottom,
            text="Open Downloads",
            style="Ghost.TButton",
            command=self._open_downloads,
        ).grid(row=0, column=1, sticky="e")
        return activity

    def _paste_url(self) -> None:
        try:
            self.url_var.set(self.root.clipboard_get().strip())
        except self.tk.TclError:
            self._log("Clipboard does not contain text.", "warning")

    def _choose_directory(self) -> None:
        selected = self.filedialog.askdirectory(
            initialdir=self.output_var.get(), title="Choose download folder"
        )
        if selected:
            self.output_var.set(selected)

    def _on_output_type_changed(self, _event: Any = None) -> None:
        if self.output_type_var.get() == "Audio only":
            self.progress_detail_var.set("Audio extraction will use ffmpeg")
        else:
            self.progress_detail_var.set("Paste a link to begin")

    def _toggle_advanced(self) -> None:
        self.advanced_open = not self.advanced_open
        if self.advanced_open:
            self.advanced_frame.grid()
            self.advanced_button.configure(text="Hide  -")
        else:
            self.advanced_frame.grid_remove()
            self.advanced_button.configure(text="Show  +")
        self._schedule_settings_layout()

    def _settings_from_form(self) -> DownloadSettings:
        output_type = self.output_type_var.get()
        extract_audio = output_type == "Audio only"
        if output_type == "Video only":
            output_format = "bv*"
        elif extract_audio:
            output_format = "bestaudio/best"
        else:
            output_format = DEFAULT_FORMAT
        browser = self.browser_var.get()
        return DownloadSettings(
            url=self.url_var.get().strip(),
            output_dir=Path(self.output_var.get()).expanduser(),
            format=output_format,
            extract_audio=extract_audio,
            audio_format=self.audio_format_var.get(),
            audio_quality=self.audio_quality_var.get(),
            playlist=self.playlist_var.get(),
            write_subtitles=self.write_subtitles_var.get(),
            embed_subtitles=self.embed_subtitles_var.get(),
            subtitle_languages=self.subtitle_languages_var.get(),
            embed_metadata=self.metadata_var.get(),
            embed_thumbnail=self.thumbnail_var.get(),
            restrict_filenames=self.restrict_var.get(),
            no_overwrites=self.no_overwrites_var.get(),
            concurrent_fragments=self.fragments_var.get(),
            cookies_browser="" if browser == "None" else browser.lower(),
        )

    def _start_download(self) -> None:
        if self.active_thread and self.active_thread.is_alive():
            return
        if not self.url_var.get().strip():
            self.messagebox.showinfo(
                "Add a link", "Paste a video or playlist URL first.", parent=self.root
            )
            return
        try:
            settings = self._settings_from_form()
            settings.output_dir.mkdir(parents=True, exist_ok=True)
        except (OSError, ValueError) as error:
            self.messagebox.showerror("Invalid settings", str(error), parent=self.root)
            return
        self.cancel_event.clear()
        self.progress_var.set(0)
        self.item_var.set("Starting download...")
        self.progress_detail_var.set("Connecting")
        self.status_var.set("Downloading")
        self.download_button.configure(state="disabled")
        self.stop_button.configure(state="normal")
        self._log(f"Starting  {settings.url}", "info")
        self.active_thread = threading.Thread(
            target=self._download_worker, args=(settings,), daemon=True
        )
        self.active_thread.start()

    def _download_worker(self, settings: DownloadSettings) -> None:
        try:
            download_url(
                settings,
                progress_sink=lambda info: self.root.after(
                    0, self._receive_progress, info
                ),
                log_sink=lambda message, level: self.root.after(
                    0, self._log, message, level
                ),
                cancel_event=self.cancel_event,
            )
        except Exception as error:  # surface downloader errors in the UI thread
            self.root.after(0, self._download_finished, error)
        else:
            self.root.after(0, self._download_finished, None)

    def _receive_progress(self, info: dict[str, Any]) -> None:
        status = info.get("status")
        if status == "downloading":
            percent, detail = _progress_text(info)
            self.progress_var.set(percent)
            self.progress_detail_var.set(f"{percent:.0f}%  |  {detail}")
            filename = info.get("filename") or "Downloading..."
            self.item_var.set(filename.split(os.sep)[-1])
        elif status == "finished":
            self.progress_var.set(100)
            self.progress_detail_var.set("Processing with ffmpeg...")
            self.item_var.set("Finalizing file")

    def _download_finished(self, error: Exception | None) -> None:
        self.download_button.configure(state="normal")
        self.stop_button.configure(state="disabled")
        if error:
            self.status_var.set("Needs attention")
            self.progress_detail_var.set("Download failed")
            self._log(str(error), "error")
            self.messagebox.showerror("Download failed", str(error), parent=self.root)
        elif self.cancel_event.is_set():
            self.status_var.set("Stopped")
            self.progress_detail_var.set("Download stopped")
        else:
            self.status_var.set("Ready")
            self.progress_var.set(100)
            self.progress_detail_var.set("Finished")
            self.item_var.set("Download complete")
            self._log("Download complete", "info")

    def _stop_download(self) -> None:
        self.cancel_event.set()
        self.status_var.set("Stopping")
        self.stop_button.configure(state="disabled")
        self._log("Stopping after the current fragment...", "warning")

    def _open_downloads(self) -> None:
        path = str(Path(self.output_var.get()).expanduser())
        try:
            if os.name == "posix":
                subprocess.Popen(["open", path])
            else:
                os.startfile(path)  # type: ignore[attr-defined]
        except OSError as error:
            self._log(f"Could not open folder: {error}", "error")

    def _log(self, message: str, level: str = "info") -> None:
        self.log_text.configure(state="normal")
        prefix = {"error": "ERROR  ", "warning": "NOTE   "}.get(level, "")
        self.log_text.insert("end", f"{prefix}{message.strip()}\n")
        self.log_text.see("end")
        self.log_text.configure(state="disabled")

    def run(self) -> None:
        self.root.mainloop()


def main() -> None:
    try:
        import tkinter as tk
        from tkinter import filedialog, messagebox, ttk
    except ModuleNotFoundError as error:
        raise SystemExit(
            "Tk is unavailable. Install a Python build with Tk support, then run dlyt again."
        ) from error
    DlytApp(tk, ttk, filedialog, messagebox).run()


if __name__ == "__main__":
    main()
