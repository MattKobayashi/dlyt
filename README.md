# dlyt

`dlyt` is a small native macOS graphical front-end for [`yt-dlp`](https://github.com/yt-dlp/yt-dlp). It keeps the everyday flow simple while putting common yt-dlp controls behind an Advanced Options panel.

Audio multistreams are enabled explicitly for every download by default. Video + audio downloads use yt-dlp's `bv*+ba/b` format selection, and audio-only downloads use the ffmpeg postprocessor.

## Requirements

- macOS 10.15 or newer
- Python 3.10 or newer with Tk support
- `ffmpeg` and `ffprobe` installed for audio extraction, merging, subtitles, and embedded thumbnails
- A current yt-dlp install, provided by the project dependency

The Python.org macOS installer includes Tk. Some Homebrew Python installations do not include `_tkinter`; install a Tk-enabled Python build if the app reports that Tk is unavailable.

## Run

```bash
uv sync
uv run python -m main
```

Or, after syncing the project:

```bash
uv run dlyt
```

Paste a video or playlist URL, choose a destination, and press the explicit **Download** button. Pasting a URL never starts a download by itself. Press `Command-Return` to start from the keyboard.

## Advanced options

The GUI exposes audio format and quality, subtitle writing/embedding, metadata, thumbnails, filename restrictions, existing-file behavior, playlist handling, browser cookies, and concurrent fragment downloads. The generated settings use yt-dlp's embedded Python API rather than shelling out to an untrusted command string.

## Tests

```bash
uv run python -m unittest discover -s tests -v
```

## Build A Mac App

The repository includes an unsigned PyInstaller build for local use. The icon is read from `assets/dlyt.icns`, and the build creates a normal macOS application bundle.

```bash
uv sync
uv run pyinstaller --clean --noconfirm dlyt.spec
```

The result is `dist/dlyt.app`. Open it directly or install it in `/Applications`:

```bash
open dist/dlyt.app
cp -R dist/dlyt.app /Applications/
```

This build is intentionally unsigned and not notarized. macOS may require **Control-click > Open** the first time it is launched. Build on the oldest macOS version you intend to support, and build separately on Apple Silicon and Intel unless you are using a universal Python environment.

The app bundles Python, Tk, yt-dlp, and the project code. `ffmpeg` and `ffprobe` remain external dependencies and must be installed separately. dlyt checks the process PATH and common macOS locations including `/opt/homebrew/bin` and `/usr/local/bin`, so Finder-launched apps can find a standard Homebrew installation. If ffmpeg is installed elsewhere, add its `bin` directory to the app's runtime PATH or install it in one of those locations.
