import unittest
from pathlib import Path
from unittest.mock import patch

from main import (
    DEFAULT_FORMAT,
    DownloadSettings,
    build_ydl_options,
    find_ffmpeg_location,
)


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
        self.assertEqual(options["subtitleslangs"], ["en", "es", "fr"])
        self.assertEqual(options["cookiesfrombrowser"], ("safari",))
        self.assertTrue(options["restrictfilenames"])
        self.assertTrue(options["nooverwrites"])
        self.assertEqual(options["concurrent_fragment_downloads"], 16)

    @patch("main.shutil.which", return_value="/custom/tools/ffmpeg")
    def test_ffmpeg_location_uses_discovered_executable(self, _which):
        self.assertEqual(find_ffmpeg_location(), Path("/custom/tools"))

    @patch("main.shutil.which", return_value=None)
    def test_ffmpeg_location_checks_common_macos_directories(self, _which):
        with patch("main.COMMON_FFMPEG_DIRECTORIES", (Path("/custom/tools"),)):
            with patch("main.Path.is_file", return_value=True):
                self.assertEqual(find_ffmpeg_location(), Path("/custom/tools"))


if __name__ == "__main__":
    unittest.main()
