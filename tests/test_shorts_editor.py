import os
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from modules.shorts_editor import (
    render_short,
    validate_edit,
    validate_video_file,
    validate_youtube_url,
)


class ShortsEditorValidationTests(unittest.TestCase):
    def test_edit_settings_are_normalized(self):
        edit = validate_edit(
            "stacked",
            "2.5",
            "45",
            "  Make it a Short!  ",
            settings={"fps": "60", "speed": "1.5", "webcam_size": "48"},
        )

        self.assertEqual(edit["start"], 2.5)
        self.assertEqual(edit["duration"], 45)
        self.assertEqual(edit["caption"], "Make it a Short!")
        self.assertEqual(edit["fps"], 60)
        self.assertEqual(edit["speed"], 1.5)
        self.assertEqual(edit["webcam_size"], 48)

    def test_rejects_unsupported_layout_and_duration(self):
        with self.assertRaisesRegex(ValueError, "layout"):
            validate_edit("freeform", "0", "30", "")
        with self.assertRaisesRegex(ValueError, "between 1 and 180"):
            validate_edit("stacked", "0", "181", "")

    def test_rejects_out_of_range_render_controls(self):
        with self.assertRaisesRegex(ValueError, "Gameplay zoom"):
            validate_edit("stacked", "0", "30", "", settings={"gameplay_zoom": "3"})
        with self.assertRaisesRegex(ValueError, "Frame rate"):
            validate_edit("stacked", "0", "30", "", settings={"fps": "45"})

    def test_accepts_youtube_watch_and_short_links(self):
        self.assertEqual(
            validate_youtube_url("https://www.youtube.com/watch?v=abcdefghijk"),
            "abcdefghijk",
        )
        self.assertEqual(validate_youtube_url("https://youtu.be/abcdefghijk"), "abcdefghijk")

    def test_rejects_non_youtube_and_malformed_urls(self):
        for value in ("https://example.com/watch?v=abcdefghijk", "ftp://youtube.com/watch?v=abcdefghijk"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                validate_youtube_url(value)

    def test_video_upload_checks_supported_extension(self):
        validate_video_file(SimpleNamespace(filename="recording.webm"), "webcam")
        with self.assertRaisesRegex(ValueError, "supported video"):
            validate_video_file(SimpleNamespace(filename="notes.txt"), "gameplay")


class ShortsEditorRenderTests(unittest.TestCase):
    @patch("modules.shorts_editor.ffmpeg.output")
    def test_render_applies_export_profile_and_audio_mix(self, ffmpeg_output):
        runner = SimpleNamespace(run=Mock())
        ffmpeg_output.return_value = runner
        edit = validate_edit(
            "gameplay_background",
            "0",
            "20",
            "Quick caption",
            settings={"fps": "60", "webcam_shape": "circle", "gameplay_zoom": "1.2"},
        )
        edit["music_path"] = "music.mp3"
        with patch("modules.shorts_editor._caption_textfile", return_value=os.path.join(tempfile.gettempdir(), "caption.txt")):
            render_short("gameplay.mp4", "webcam.webm", "out.mp4", edit, audio_source="webcam")

        runner.run.assert_called_once_with(overwrite_output=True, quiet=True)
        kwargs = ffmpeg_output.call_args.kwargs
        self.assertEqual(kwargs["r"], 60)
        self.assertEqual(kwargs["t"], 20)
        self.assertEqual(kwargs["vcodec"], "libx264")
        self.assertEqual(kwargs["acodec"], "aac")


if __name__ == "__main__":
    unittest.main()
