# AGENTS.md

Native macOS GUI front-end for `yt-dlp`, packaged as a single-module Python app (`main.py`) with `uv` and an unsigned PyInstaller `.app` bundle.

## Commands

- Sync environment: `uv sync`
- Run app: `uv run dlyt` (or `uv run python -m main`)
- Run all tests: `uv run python -m unittest discover -s tests -v`
- Run a single test: `uv run python -m unittest tests.test_main.BuildYDLOptionsTests.<test_name>`
- Build macOS app: `uv run pyinstaller --clean --noconfirm dlyt.spec`
  - **Must be run from the repo root**: `dlyt.spec` resolves `PROJECT_ROOT = Path.cwd().resolve()` because PyInstaller executes spec files without `__file__`.
  - Outputs unsigned, unnotarized `dist/dlyt.app` using `assets/dlyt.icns`.

No linter, formatter, or typechecker is configured in `pyproject.toml` (the `dev` dependency group only includes `pyinstaller`).

## Architecture & Conventions

- **Single module**: `pyproject.toml` sets `py-modules = ["main"]` and script entrypoint `dlyt = "main:main"`. All app code lives in `main.py`; tests live in `tests/test_main.py`.
- **Keep core logic free of `tkinter`**: `tkinter` is imported lazily inside `main()` and injected into `DlytApp(tk, ttk, filedialog, messagebox)`. Keep `DownloadSettings`, `find_ffmpeg_location`, `build_ydl_options`, and `download_url` importable without `_tkinter` so unit tests work on Python builds lacking Tk.
- **Embedded `yt-dlp` API**: `download_url()` lazily imports `yt_dlp` and passes the dict from `build_ydl_options()` directly to `yt_dlp.YoutubeDL`; do not shell out to `yt-dlp`.
- **Explicit `audio_multistreams`**: `DownloadSettings.audio_multistreams` defaults to `True` and is always written explicitly into the `yt-dlp` options dict so behavior does not drift across `yt-dlp` releases.
- **External `ffmpeg` lookup**: `ffmpeg`/`ffprobe` are not bundled in `dlyt.app`. `find_ffmpeg_location()` checks `PATH`, then `sys._MEIPASS` (when frozen), then `COMMON_FFMPEG_DIRECTORIES` (`/opt/homebrew/...`, `/usr/local/...`, `/opt/local/bin`) because Finder-launched apps do not inherit shell `PATH`.
- **macOS trackpad scrolling**: `DlytApp` routes `<MouseWheel>` and `<TouchpadScroll>` (`tk::PreciseScrollDeltas`) on the settings canvas so hovering over interactive widgets does not swallow scroll gestures or accidentally change control values. Preserve `_interactive_widget_classes()` and gesture-routing helpers when adding new controls to the settings panel.
- **Version duplication**: Version `0.1.0` appears in both `pyproject.toml` and `dlyt.spec` (`CFBundleShortVersionString` and `CFBundleVersion`). Update both when bumping.
- **Python versions**: `.python-version` pins `3.14` for `uv`, while `pyproject.toml` supports `requires-python = ">=3.10"`. Keep syntax compatible with Python 3.10+.
