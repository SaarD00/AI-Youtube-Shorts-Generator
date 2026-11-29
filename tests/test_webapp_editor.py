import io
import os
import tempfile
import unittest
from unittest.mock import patch

import webapp


class ShortsEditorRouteTests(unittest.TestCase):
    def setUp(self):
        self.client = webapp.app.test_client()

    @patch.dict(os.environ, {"APP_PASSWORD": ""})
    def test_export_saves_result_and_removes_uploaded_sources(self):
        with tempfile.TemporaryDirectory() as root:
            final_dir = os.path.join(root, "final")
            upload_dir = os.path.join(root, "uploads")

            def fake_render(_gameplay, _webcam, output_path, _edit, audio_source):
                with open(output_path, "wb") as result:
                    result.write(b"rendered mp4")

            with (
                patch.object(webapp, "FINAL_DIR", final_dir),
                patch.object(webapp, "EDITOR_UPLOAD_DIR", upload_dir),
                patch.object(webapp, "render_short", side_effect=fake_render),
            ):
                response = self.client.post(
                    "/editor/export",
                    data={
                        "gameplay": (io.BytesIO(b"gameplay"), "gameplay.mp4"),
                        "webcam": (io.BytesIO(b"webcam"), "webcam.webm"),
                        "layout": "stacked",
                        "start": "0",
                        "duration": "30",
                        "audio_source": "mute",
                    },
                    content_type="multipart/form-data",
                )

                payload = response.get_json()
                self.assertEqual(response.status_code, 200)
                self.assertTrue(payload["ok"])
                self.assertTrue(os.path.isfile(os.path.join(final_dir, payload["name"])))
                self.assertEqual(os.listdir(upload_dir), [])

    @patch.dict(os.environ, {"APP_PASSWORD": ""})
    def test_export_rejects_non_youtube_source_without_rendering(self):
        with patch.object(webapp, "render_short") as render:
            response = self.client.post(
                "/editor/export",
                data={
                    "gameplay": (io.BytesIO(b"gameplay"), "gameplay.mp4"),
                    "webcam": (io.BytesIO(b"webcam"), "webcam.mp4"),
                    "youtube_url": "https://example.com/watch?v=abcdefghijk",
                },
                content_type="multipart/form-data",
            )
        self.assertEqual(response.status_code, 400)
        self.assertIn("YouTube", response.get_json()["error"])
        render.assert_not_called()


if __name__ == "__main__":
    unittest.main()
