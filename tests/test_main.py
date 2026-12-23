import re
import sys
import tempfile
import threading
import types
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from main import (
    DEFAULT_FORMAT,
    DEFAULT_OUTPUT_TEMPLATE,
    DlytApp,
    DownloadSettings,
    _YTDLPLogger,
    _format_bytes,
    _progress_text,
    build_ydl_options,
    download_url,
    find_ffmpeg_location,
    main,
)


class _FakeTclError(Exception):
    pass


class _FakeVar:
    def __init__(self, value=None):
        self._value = value

    def get(self):
        return self._value

    def set(self, value):
        self._value = value


class _FakeStyle:
    def __init__(self, _root=None):
        self.configured = {}
        self.mapped = {}
        self.theme = None

    def theme_use(self, name):
        self.theme = name

    def configure(self, style_name, **kwargs):
        self.configured[style_name] = kwargs

    def map(self, style_name, **kwargs):
        self.mapped[style_name] = kwargs


class _FakeWidget:
    def __init__(self, master=None, widget_class="Frame", **kwargs):
        self.master = master
        self._widget_class = widget_class
        self.config = dict(kwargs)
        self.children = []
        self.bindings = {}
        self.mapped = True
        self.reqheight = 100
        self.reqwidth = 400
        self.height = 100
        self.log_entries = []
        self._name = f"w{id(self)}"
        if master is not None and hasattr(master, "children"):
            master.children.append(self)
            root = master
            while getattr(root, "master", None) is not None:
                root = root.master
            if hasattr(root, "widgets_by_name"):
                root.widgets_by_name[self._name] = self

    def pack(self, **_kwargs):
        self.mapped = True

    def grid(self, **_kwargs):
        self.mapped = True

    def grid_remove(self):
        self.mapped = False

    def columnconfigure(self, *_args, **_kwargs):
        pass

    def rowconfigure(self, *_args, **_kwargs):
        pass

    def configure(self, **kwargs):
        self.config.update(kwargs)

    def bind(self, sequence, callback, add=None):
        self.bindings[sequence] = callback

    def focus_set(self):
        pass

    def winfo_class(self):
        return self._widget_class

    def winfo_parent(self):
        if self.master is None:
            return ""
        return self.master._name

    def winfo_children(self):
        return list(self.children)

    def winfo_reqheight(self):
        return self.reqheight

    def winfo_reqwidth(self):
        return self.reqwidth

    def winfo_height(self):
        return self.height

    def winfo_ismapped(self):
        return self.mapped

    def insert(self, _index, text):
        self.log_entries.append(text)

    def see(self, _index):
        pass

    def set(self, *_args):
        pass


class _FakeCanvas(_FakeWidget):
    def __init__(self, master=None, **kwargs):
        super().__init__(master=master, widget_class="Canvas", **kwargs)
        self.item_configs = {}
        self.scroll_calls = []
        self.moveto_calls = []
        self.yview_position = (0.0, 1.0)
        self.bbox_value = (0, 0, 400, 1000)

    def create_window(self, _pos, window=None, **_kwargs):
        self.window_widget = window
        return 1

    def itemconfigure(self, item_id, **kwargs):
        self.item_configs[item_id] = kwargs

    def bbox(self, _tag):
        return self.bbox_value

    def yview(self):
        return self.yview_position

    def yview_moveto(self, fraction):
        self.moveto_calls.append(fraction)
        self.yview_position = (fraction, min(1.0, fraction + 0.5))

    def yview_scroll(self, units, what):
        self.scroll_calls.append((units, what))


class _FakeRoot(_FakeWidget):
    def __init__(self):
        self.widgets_by_name = {}
        super().__init__(master=None, widget_class="Tk")
        self.widgets_by_name[self._name] = self
        self.after_callbacks = []
        self.after_idle_callbacks = []
        self.cancelled_after_ids = []
        self.pointer_widget = None
        self.clipboard_text = ""
        self.clipboard_error = None
        self.precise_delta = (0, 0)
        self._after_counter = 0
        self.tk = SimpleNamespace(call=self._tk_call)

    def _tk_call(self, command, *_args):
        if command == "tk::PreciseScrollDeltas":
            return self.precise_delta
        return None

    def title(self, _value):
        pass

    def geometry(self, _value):
        pass

    def minsize(self, _w, _h):
        pass

    def bind_all(self, sequence, callback, add=None):
        self.bindings[sequence] = callback

    def after(self, delay, callback, *args):
        self._after_counter += 1
        after_id = f"after#{self._after_counter}"
        self.after_callbacks.append((after_id, delay, callback, args))
        return after_id

    def after_cancel(self, after_id):
        self.cancelled_after_ids.append(after_id)

    def after_idle(self, callback):
        self.after_idle_callbacks.append(callback)

    def update_idletasks(self):
        pass

    def clipboard_get(self):
        if self.clipboard_error is not None:
            raise self.clipboard_error
        return self.clipboard_text

    def winfo_pointerx(self):
        return 10

    def winfo_pointery(self):
        return 10

    def winfo_containing(self, _x, _y):
        return self.pointer_widget

    def nametowidget(self, name):
        return self.widgets_by_name[name]

    def mainloop(self):
        pass


def _make_fake_app():
    root = _FakeRoot()

    def make_widget(widget_class):
        return lambda master=None, **kwargs: _FakeWidget(
            master=master, widget_class=widget_class, **kwargs
        )

    tk = SimpleNamespace(
        TclError=_FakeTclError,
        Tk=lambda: root,
        StringVar=lambda value="": _FakeVar(value),
        BooleanVar=lambda value=False: _FakeVar(value),
        IntVar=lambda value=0: _FakeVar(value),
        DoubleVar=lambda value=0.0: _FakeVar(value),
        Canvas=lambda master=None, **kwargs: _FakeCanvas(master=master, **kwargs),
        Text=make_widget("Text"),
    )
    ttk = SimpleNamespace(
        Style=_FakeStyle,
        Frame=make_widget("TFrame"),
        Label=make_widget("TLabel"),
        Entry=make_widget("TEntry"),
        Button=make_widget("TButton"),
        Combobox=make_widget("TCombobox"),
        Checkbutton=make_widget("TCheckbutton"),
        Spinbox=make_widget("TSpinbox"),
        Scrollbar=make_widget("TScrollbar"),
        Progressbar=make_widget("TProgressbar"),
    )
    filedialog = SimpleNamespace(askdirectory=MagicMock(return_value=""))
    messagebox = SimpleNamespace(showinfo=MagicMock(), showerror=MagicMock())
    app = DlytApp(tk, ttk, filedialog, messagebox)
    return app, root, filedialog, messagebox


class BuildYDLOptionsTests(unittest.TestCase):
    def test_defaults_keep_audio_multistreams_enabled(self):
        options = build_ydl_options(DownloadSettings(url="https://example.com/video"))

        self.assertTrue(options["audio_multistreams"])
        self.assertEqual(options["format"], DEFAULT_FORMAT)
        self.assertFalse(options["noplaylist"])
        self.assertEqual(options["concurrent_fragment_downloads"], 1)

    def test_audio_download_adds_extract_postprocessor(self):
        settings = DownloadSettings(
            url="https://example.com/audio",
            output_dir=Path("~/Music"),
            extract_audio=True,
            audio_format="opus",
            audio_quality="2",
            embed_metadata=True,
            embed_thumbnail=True,
        )

        options = build_ydl_options(settings)

        self.assertEqual(options["format"], "bestaudio/best")
        self.assertEqual(
            options["outtmpl"],
            str(Path("~/Music").expanduser().resolve() / DEFAULT_OUTPUT_TEMPLATE),
        )
        self.assertTrue(options["writethumbnail"])
        self.assertEqual(
            options["postprocessors"],
            [
                {
                    "key": "FFmpegExtractAudio",
                    "preferredcodec": "opus",
                    "preferredquality": "2",
                },
                {"key": "FFmpegMetadata"},
                {"key": "EmbedThumbnail"},
            ],
        )

    def test_subtitle_and_browser_options_are_translated(self):
        settings = DownloadSettings(
            url="https://example.com/playlist",
            playlist=False,
            write_subtitles=True,
            embed_subtitles=True,
            subtitle_languages="en, es;fr",
            cookies_browser="safari",
            restrict_filenames=True,
            no_overwrites=True,
            concurrent_fragments=99,
        )

        options = build_ydl_options(settings)

        self.assertTrue(options["noplaylist"])
        self.assertTrue(options["writesubtitles"])
        self.assertTrue(options["embedsubtitles"])
        self.assertEqual(options["subtitleslangs"], ["en", "es", "fr"])
        self.assertEqual(options["cookiesfrombrowser"], ("safari",))
        self.assertTrue(options["restrictfilenames"])
        self.assertTrue(options["nooverwrites"])
        self.assertEqual(options["concurrent_fragment_downloads"], 16)

    def test_subtitle_flags_and_blank_language_fallback(self):
        write_only = build_ydl_options(
            DownloadSettings(
                url="https://example.com/v",
                write_subtitles=True,
                embed_subtitles=False,
                subtitle_languages=" , ; ",
            )
        )
        self.assertTrue(write_only["writesubtitles"])
        self.assertNotIn("embedsubtitles", write_only)
        self.assertEqual(write_only["subtitleslangs"], ["en"])

        embed_only = build_ydl_options(
            DownloadSettings(
                url="https://example.com/v",
                write_subtitles=False,
                embed_subtitles=True,
                subtitle_languages="ja",
            )
        )
        self.assertTrue(embed_only["writesubtitles"])
        self.assertTrue(embed_only["embedsubtitles"])
        self.assertEqual(embed_only["subtitleslangs"], ["ja"])

    def test_empty_format_and_low_fragment_count_use_safe_bounds(self):
        options = build_ydl_options(
            DownloadSettings(
                url="https://example.com/v",
                format="",
                concurrent_fragments=0,
            )
        )
        self.assertEqual(options["format"], DEFAULT_FORMAT)
        self.assertEqual(options["concurrent_fragment_downloads"], 1)

        negative = build_ydl_options(
            DownloadSettings(url="https://example.com/v", concurrent_fragments=-5)
        )
        self.assertEqual(negative["concurrent_fragment_downloads"], 1)

    def test_wires_ffmpeg_location_progress_hook_and_logger(self):
        hook = MagicMock()
        logger = MagicMock()
        settings = DownloadSettings(url="https://example.com/v")

        with patch("main.find_ffmpeg_location", return_value=Path("/opt/homebrew/bin")):
            options = build_ydl_options(settings, progress_hook=hook, logger=logger)
        self.assertEqual(options["ffmpeg_location"], "/opt/homebrew/bin")
        self.assertEqual(options["progress_hooks"], [hook])
        self.assertIs(options["logger"], logger)

        with patch("main.find_ffmpeg_location", return_value=None):
            options_without_ffmpeg = build_ydl_options(settings)
        self.assertNotIn("ffmpeg_location", options_without_ffmpeg)

    @patch("main.shutil.which", return_value="/custom/tools/ffmpeg")
    def test_ffmpeg_location_uses_discovered_executable(self, _which):
        self.assertEqual(find_ffmpeg_location(), Path("/custom/tools"))

    @patch("main.shutil.which", return_value=None)
    def test_ffmpeg_location_checks_common_macos_directories(self, _which):
        with patch(
            "main.COMMON_FFMPEG_DIRECTORIES",
            (Path("/missing/bin"), Path("/custom/tools")),
        ):
            with patch(
                "main.Path.is_file",
                autospec=True,
                side_effect=lambda path: path == Path("/custom/tools/ffmpeg"),
            ):
                self.assertEqual(find_ffmpeg_location(), Path("/custom/tools"))

    @patch("main.shutil.which", return_value=None)
    def test_ffmpeg_location_checks_frozen_meipass(self, _which):
        with patch("main.sys.frozen", True, create=True):
            with patch("main.sys._MEIPASS", "/bundled/app", create=True):
                with patch(
                    "main.Path.is_file",
                    autospec=True,
                    side_effect=lambda path: path == Path("/bundled/app/ffmpeg"),
                ):
                    self.assertEqual(find_ffmpeg_location(), Path("/bundled/app"))

    @patch("main.shutil.which", return_value=None)
    def test_ffmpeg_location_returns_none_when_unavailable(self, _which):
        with patch(
            "main.COMMON_FFMPEG_DIRECTORIES",
            (Path("/missing/one"), Path("/missing/two")),
        ):
            with patch("main.Path.is_file", return_value=False):
                self.assertIsNone(find_ffmpeg_location())


class DownloadExecutionTests(unittest.TestCase):
    def _fake_yt_dlp(self, return_value=0, hook_info=None):
        captured = {}

        class FakeYoutubeDL:
            def __init__(self, options):
                captured["options"] = options

            def __enter__(self):
                return self

            def __exit__(self, _exc_type, _exc, _tb):
                return False

            def download(self, urls):
                captured["urls"] = urls
                if hook_info is not None:
                    for hook in captured["options"].get("progress_hooks", []):
                        hook(hook_info)
                return return_value

        module = types.ModuleType("yt_dlp")
        module.YoutubeDL = FakeYoutubeDL
        return module, captured

    def test_download_url_creates_output_dir_and_passes_options(self):
        module, captured = self._fake_yt_dlp(
            return_value=0, hook_info={"status": "downloading", "downloaded_bytes": 10}
        )
        progress_events = []
        with tempfile.TemporaryDirectory() as tmp:
            output_dir = Path(tmp) / "nested" / "downloads"
            settings = DownloadSettings(
                url="https://example.com/video", output_dir=output_dir
            )
            with patch.dict(sys.modules, {"yt_dlp": module}):
                download_url(settings, progress_sink=progress_events.append)

            self.assertTrue(output_dir.is_dir())
            self.assertEqual(captured["urls"], ["https://example.com/video"])
            self.assertIn("progress_hooks", captured["options"])
            self.assertIsInstance(captured["options"]["logger"], _YTDLPLogger)
            self.assertEqual(
                progress_events, [{"status": "downloading", "downloaded_bytes": 10}]
            )

    def test_download_url_raises_on_nonzero_exit_status(self):
        with tempfile.TemporaryDirectory() as tmp:
            settings = DownloadSettings(
                url="https://example.com/video", output_dir=Path(tmp)
            )
            module_fail, _ = self._fake_yt_dlp(return_value=1)
            with patch.dict(sys.modules, {"yt_dlp": module_fail}):
                with self.assertRaisesRegex(RuntimeError, "yt-dlp exited with status 1"):
                    download_url(settings)

            module_none, _ = self._fake_yt_dlp(return_value=None)
            with patch.dict(sys.modules, {"yt_dlp": module_none}):
                download_url(settings)

    def test_download_url_cancellation_stops_and_logs_warning(self):
        module, _ = self._fake_yt_dlp(
            return_value=0, hook_info={"status": "downloading"}
        )
        cancel_event = threading.Event()
        cancel_event.set()
        progress_events = []
        logs = []
        with tempfile.TemporaryDirectory() as tmp:
            settings = DownloadSettings(
                url="https://example.com/video", output_dir=Path(tmp)
            )
            with patch.dict(sys.modules, {"yt_dlp": module}):
                download_url(
                    settings,
                    progress_sink=progress_events.append,
                    log_sink=lambda message, level: logs.append((message, level)),
                    cancel_event=cancel_event,
                )

        self.assertEqual(progress_events, [])
        self.assertEqual(logs, [("Download stopped", "warning")])

    def test_download_url_raises_helpful_error_when_yt_dlp_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            settings = DownloadSettings(
                url="https://example.com/video", output_dir=Path(tmp)
            )
            with patch.dict(sys.modules, {"yt_dlp": None}):
                with self.assertRaisesRegex(RuntimeError, "yt-dlp is not installed"):
                    download_url(settings)

    def test_ytdlp_logger_filters_debug_prefix_and_empty_messages(self):
        logs = []
        logger = _YTDLPLogger(lambda message, level: logs.append((message, level)))

        logger.debug("")
        logger.debug("[debug] internal trace")
        logger.debug("[download] 50%")
        logger.info("")
        logger.info("info message")
        logger.warning("")
        logger.warning("warn message")
        logger.error("")
        logger.error("err message")

        self.assertEqual(
            logs,
            [
                ("[download] 50%", "info"),
                ("info message", "info"),
                ("warn message", "warning"),
                ("err message", "error"),
            ],
        )


class ProgressFormattingTests(unittest.TestCase):
    def test_format_bytes_scales_units_and_rejects_invalid_inputs(self):
        self.assertEqual(_format_bytes(None), "")
        self.assertEqual(_format_bytes("bad"), "")
        self.assertEqual(_format_bytes(0), "0.0 B")
        self.assertEqual(_format_bytes(512), "512.0 B")
        self.assertEqual(_format_bytes(1024), "1.0 KB")
        self.assertEqual(_format_bytes(1024**2), "1.0 MB")
        self.assertEqual(_format_bytes(1024**3), "1.0 GB")
        self.assertEqual(_format_bytes(2 * 1024**4), "2048.0 GB")

    def test_progress_text_handles_estimates_clamping_missing_speed_and_eta(self):
        percent, detail = _progress_text(
            {
                "downloaded_bytes": 500,
                "total_bytes_estimate": 1000,
                "speed": 2048,
                "eta": 65,
            }
        )
        self.assertEqual(percent, 50.0)
        self.assertEqual(detail, "2.0 KB/s  |  01:05 left")

        percent_zero, detail_zero = _progress_text(
            {"downloaded_bytes": 100, "total_bytes": 0, "speed": None, "eta": 0}
        )
        self.assertEqual(percent_zero, 0.0)
        self.assertEqual(detail_zero, "Preparing  |  00:00 left")

        percent_clamped, detail_no_eta = _progress_text(
            {"downloaded_bytes": 200, "total_bytes": 100, "speed": 1024}
        )
        self.assertEqual(percent_clamped, 100.0)
        self.assertEqual(detail_no_eta, "1.0 KB/s")


class DlytAppControllerTests(unittest.TestCase):
    def setUp(self):
        self.app, self.root, self.filedialog, self.messagebox = _make_fake_app()

    def test_settings_from_form_maps_output_types_and_browser_cookies(self):
        self.app.url_var.set("  https://example.com/watch  ")
        self.app.output_var.set("~/Videos")
        self.app.output_type_var.set("Video + audio")
        self.app.browser_var.set("None")
        settings = self.app._settings_from_form()
        self.assertEqual(settings.url, "https://example.com/watch")
        self.assertEqual(settings.output_dir, Path("~/Videos").expanduser())
        self.assertEqual(settings.format, DEFAULT_FORMAT)
        self.assertFalse(settings.extract_audio)
        self.assertEqual(settings.cookies_browser, "")

        self.app.output_type_var.set("Video only")
        self.app.browser_var.set("Safari")
        settings = self.app._settings_from_form()
        self.assertEqual(settings.format, "bv*")
        self.assertFalse(settings.extract_audio)
        self.assertEqual(settings.cookies_browser, "safari")

        self.app.output_type_var.set("Audio only")
        settings = self.app._settings_from_form()
        self.assertEqual(settings.format, "bestaudio/best")
        self.assertTrue(settings.extract_audio)

    def test_start_download_guards_empty_url_active_thread_and_invalid_dir(self):
        self.app.url_var.set("   ")
        self.app._start_download()
        self.messagebox.showinfo.assert_called_once()
        self.assertIsNone(self.app.active_thread)

        alive_thread = MagicMock()
        alive_thread.is_alive.return_value = True
        self.app.active_thread = alive_thread
        self.app.url_var.set("https://example.com/video")
        self.app._start_download()
        self.messagebox.showinfo.assert_called_once()

        self.app.active_thread = None
        with patch("main.Path.mkdir", side_effect=OSError("permission denied")):
            self.app._start_download()
        self.messagebox.showerror.assert_called_once_with(
            "Invalid settings", "permission denied", parent=self.root
        )
        self.assertEqual(self.app.download_button.config.get("state"), None)

    def test_download_lifecycle_transitions_for_success_cancel_and_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.app.url_var.set("https://example.com/video")
            self.app.output_var.set(tmp)
            fake_thread = MagicMock()
            with patch("main.threading.Thread", return_value=fake_thread) as thread_cls:
                self.app._start_download()

            thread_cls.assert_called_once()
            fake_thread.start.assert_called_once()
            self.assertEqual(self.app.status_var.get(), "Downloading")
            self.assertEqual(self.app.download_button.config["state"], "disabled")
            self.assertEqual(self.app.stop_button.config["state"], "normal")

        # Success completion
        self.app._download_finished(None)
        self.assertEqual(self.app.status_var.get(), "Ready")
        self.assertEqual(self.app.progress_var.get(), 100)
        self.assertEqual(self.app.progress_detail_var.get(), "Finished")
        self.assertEqual(self.app.item_var.get(), "Download complete")
        self.assertEqual(self.app.download_button.config["state"], "normal")
        self.assertEqual(self.app.stop_button.config["state"], "disabled")

        # Cancellation
        self.app._stop_download()
        self.assertTrue(self.app.cancel_event.is_set())
        self.assertEqual(self.app.status_var.get(), "Stopping")
        self.assertEqual(self.app.stop_button.config["state"], "disabled")

        self.app._download_finished(None)
        self.assertEqual(self.app.status_var.get(), "Stopped")
        self.assertEqual(self.app.progress_detail_var.get(), "Download stopped")

        # Error completion
        self.app._download_finished(RuntimeError("boom"))
        self.assertEqual(self.app.status_var.get(), "Needs attention")
        self.assertEqual(self.app.progress_detail_var.get(), "Download failed")
        self.messagebox.showerror.assert_called_once_with(
            "Download failed", "boom", parent=self.root
        )

    def test_download_worker_dispatches_success_and_error_to_ui_thread(self):
        settings = DownloadSettings(url="https://example.com/video")
        with patch("main.download_url") as mock_download:
            self.app._download_worker(settings)
        mock_download.assert_called_once()
        _id, _delay, callback, args = self.root.after_callbacks[-1]
        self.assertEqual(callback, self.app._download_finished)
        self.assertEqual(args, (None,))

        boom = RuntimeError("network error")
        with patch("main.download_url", side_effect=boom):
            self.app._download_worker(settings)
        _id, _delay, callback, args = self.root.after_callbacks[-1]
        self.assertEqual(callback, self.app._download_finished)
        self.assertEqual(args, (boom,))

    def test_receive_progress_updates_downloading_and_finished_states(self):
        self.app._receive_progress(
            {
                "status": "downloading",
                "downloaded_bytes": 25,
                "total_bytes": 100,
                "speed": 1024,
                "eta": 12,
                "filename": "/tmp/videos/clip.mp4",
            }
        )
        self.assertEqual(self.app.progress_var.get(), 25.0)
        self.assertEqual(
            self.app.progress_detail_var.get(), "25%  |  1.0 KB/s  |  00:12 left"
        )
        self.assertEqual(self.app.item_var.get(), "clip.mp4")

        self.app._receive_progress({"status": "downloading"})
        self.assertEqual(self.app.item_var.get(), "Downloading...")

        self.app._receive_progress({"status": "finished"})
        self.assertEqual(self.app.progress_var.get(), 100)
        self.assertEqual(self.app.progress_detail_var.get(), "Processing with ffmpeg...")
        self.assertEqual(self.app.item_var.get(), "Finalizing file")

        self.app._receive_progress({"status": "unknown"})
        self.assertEqual(self.app.item_var.get(), "Finalizing file")

    def test_paste_url_trims_clipboard_without_starting_download_and_handles_non_text(
        self,
    ):
        self.root.clipboard_text = "  https://example.com/clip  \n"
        with patch.object(self.app, "_start_download") as start_mock:
            self.app._paste_url()
        self.assertEqual(self.app.url_var.get(), "https://example.com/clip")
        start_mock.assert_not_called()

        self.root.clipboard_error = _FakeTclError("no text")
        self.app._paste_url()
        self.assertTrue(
            any("Clipboard does not contain text." in e for e in self.app.log_text.log_entries)
        )

    def test_choose_directory_updates_output_only_when_selected(self):
        original = self.app.output_var.get()
        self.filedialog.askdirectory.return_value = ""
        self.app._choose_directory()
        self.assertEqual(self.app.output_var.get(), original)

        self.filedialog.askdirectory.return_value = "/tmp/custom-downloads"
        self.app._choose_directory()
        self.assertEqual(self.app.output_var.get(), "/tmp/custom-downloads")

    def test_open_downloads_invokes_open_and_logs_os_error(self):
        self.app.output_var.set("~/Downloads")
        expected = str(Path("~/Downloads").expanduser())
        with patch("main.os.name", "posix"):
            with patch("main.subprocess.Popen") as popen:
                self.app._open_downloads()
                popen.assert_called_once_with(["open", expected])

            with patch("main.subprocess.Popen", side_effect=OSError("missing")):
                self.app._open_downloads()
        self.assertTrue(
            any("Could not open folder: missing" in e for e in self.app.log_text.log_entries)
        )

    def test_on_output_type_changed_and_toggle_advanced(self):
        self.app.output_type_var.set("Audio only")
        self.app._on_output_type_changed()
        self.assertEqual(
            self.app.progress_detail_var.get(), "Audio extraction will use ffmpeg"
        )
        self.app.output_type_var.set("Video + audio")
        self.app._on_output_type_changed()
        self.assertEqual(self.app.progress_detail_var.get(), "Paste a link to begin")

        self.assertFalse(self.app.advanced_open)
        self.app._toggle_advanced()
        self.assertTrue(self.app.advanced_open)
        self.assertTrue(self.app.advanced_frame.mapped)
        self.assertEqual(self.app.advanced_button.config["text"], "Hide  -")

        self.app._toggle_advanced()
        self.assertFalse(self.app.advanced_open)
        self.assertFalse(self.app.advanced_frame.mapped)
        self.assertEqual(self.app.advanced_button.config["text"], "Show  +")


class DlytAppScrollingAndLayoutTests(unittest.TestCase):
    def setUp(self):
        self.app, self.root, _fd, _mb = _make_fake_app()
        self.app.settings_scrollbar.mapped = True

    def test_route_settings_wheel_ignores_outside_canvas_and_blocks_interactive_controls(
        self,
    ):
        event = SimpleNamespace(delta=-120, num=None)
        outside = _FakeWidget(master=self.root, widget_class="TFrame")
        self.root.pointer_widget = outside
        self.assertIsNone(self.app._route_settings_wheel(event))
        self.assertEqual(self.app.settings_canvas.scroll_calls, [])

        control = _FakeWidget(
            master=self.app.settings_content, widget_class="TCombobox"
        )
        self.root.pointer_widget = control
        self.assertEqual(self.app._route_settings_wheel(event), "break")
        self.assertEqual(self.app.settings_canvas.scroll_calls, [])

        label = _FakeWidget(master=self.app.settings_content, widget_class="TLabel")
        self.root.pointer_widget = label
        self.assertEqual(self.app._route_settings_wheel(event), "break")
        self.assertEqual(self.app.settings_canvas.scroll_calls, [(1, "units")])

    def test_touchpad_gesture_blocks_start_on_control_but_continues_active_gesture(
        self,
    ):
        self.root.precise_delta = (0, -40)
        self.app.settings_canvas.height = 500
        self.app.settings_canvas.bbox_value = (0, 0, 400, 1000)
        event = SimpleNamespace(delta=1)

        control = _FakeWidget(
            master=self.app.settings_content, widget_class="TSpinbox"
        )
        self.root.pointer_widget = control
        self.assertEqual(self.app._route_settings_touchpad(event), "break")
        self.assertEqual(self.app.settings_canvas.moveto_calls, [])
        self.assertFalse(self.app._touchpad_gesture_allowed)

        # Starting on non-interactive area enables the gesture
        label = _FakeWidget(master=self.app.settings_content, widget_class="TLabel")
        self.root.pointer_widget = label
        self.assertEqual(self.app._route_settings_touchpad(event), "break")
        self.assertTrue(self.app._touchpad_gesture_allowed)
        self.assertEqual(len(self.app.settings_canvas.moveto_calls), 1)

        # Continuing over an interactive control keeps scrolling without dropping gesture
        self.root.pointer_widget = control
        self.assertEqual(self.app._route_settings_touchpad_from_control(event), "break")
        self.assertEqual(len(self.app.settings_canvas.moveto_calls), 2)

        # Leaving the canvas resets the gesture
        outside = _FakeWidget(master=self.root, widget_class="TFrame")
        self.root.pointer_widget = outside
        self.assertIsNone(self.app._route_settings_touchpad(event))
        self.assertFalse(self.app._touchpad_gesture_allowed)

    def test_scroll_settings_clamps_touchpad_position_and_handles_wheel_directions(
        self,
    ):
        self.app.settings_scrollbar.mapped = False
        self.assertEqual(
            self.app._scroll_settings(SimpleNamespace(delta=120, num=None)), "break"
        )
        self.assertEqual(self.app.settings_canvas.scroll_calls, [])

        self.app.settings_scrollbar.mapped = True
        self.app.settings_canvas.height = 500
        self.app.settings_canvas.bbox_value = (0, 0, 400, 1000)

        self.root.precise_delta = (0, 9999)
        self.app._scroll_settings(SimpleNamespace(delta=1), touchpad=True)
        self.assertEqual(self.app.settings_canvas.moveto_calls[-1], 0.0)

        self.root.precise_delta = (0, -9999)
        self.app._scroll_settings(SimpleNamespace(delta=-1), touchpad=True)
        self.assertEqual(self.app.settings_canvas.moveto_calls[-1], 1.0)

        self.app._scroll_settings(SimpleNamespace(delta=0, num=4))
        self.app._scroll_settings(SimpleNamespace(delta=0, num=5))
        self.app._scroll_settings(SimpleNamespace(delta=120, num=None))
        self.app._scroll_settings(SimpleNamespace(delta=-120, num=None))
        self.assertEqual(
            self.app.settings_canvas.scroll_calls,
            [(-1, "units"), (1, "units"), (-1, "units"), (1, "units")],
        )

    def test_update_settings_layout_toggles_scrollbar_and_resets_scroll_on_collapse(
        self,
    ):
        self.app.settings_scrollbar.mapped = False
        self.app.settings_content.reqheight = 800
        self.app.settings_view.height = 500
        self.app._update_settings_layout()
        self.assertTrue(self.app.settings_scrollbar.mapped)
        self.assertEqual(self.app.settings_canvas.config["height"], 500)

        self.app.settings_content.reqheight = 400
        self.app._update_settings_layout()
        self.assertFalse(self.app.settings_scrollbar.mapped)
        self.assertEqual(self.app.settings_canvas.moveto_calls[-1], 0)

    def test_schedule_settings_layout_coalesces_duplicate_calls(self):
        self.app._settings_layout_pending = False
        initial_count = len(self.root.after_idle_callbacks)
        self.app._schedule_settings_layout()
        self.app._schedule_settings_layout()
        self.assertEqual(len(self.root.after_idle_callbacks), initial_count + 1)


class StartupAndPackagingTests(unittest.TestCase):
    def test_main_raises_helpful_error_when_tkinter_unavailable(self):
        with patch.dict(sys.modules, {"tkinter": None}):
            with self.assertRaisesRegex(SystemExit, "Tk is unavailable"):
                main()

    def test_spec_version_and_icon_match_project_metadata(self):
        root = Path(__file__).resolve().parent.parent
        pyproject_text = (root / "pyproject.toml").read_text(encoding="utf-8")
        match = re.search(r'^version\s*=\s*"([^"]+)"', pyproject_text, re.MULTILINE)
        self.assertIsNotNone(match, "version not found in pyproject.toml")
        version = match.group(1)
        spec_text = (root / "dlyt.spec").read_text(encoding="utf-8")

        self.assertIn(f'"CFBundleShortVersionString": "{version}"', spec_text)
        self.assertIn(f'"CFBundleVersion": "{version}"', spec_text)
        self.assertTrue((root / "assets" / "dlyt.icns").is_file())


if __name__ == "__main__":
    unittest.main()
