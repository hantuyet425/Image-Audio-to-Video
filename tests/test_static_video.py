import importlib.util
import math
import os
from pathlib import Path
import random
import shutil
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("story", ROOT / "scripts/story_video.py")
story = importlib.util.module_from_spec(spec)
spec.loader.exec_module(story)


class StaticVideoTests(unittest.TestCase):
    def test_long_narration_budget(self):
        for seconds in (1.23, 3600, 37800, 153600, 250000):
            for requested in (500, 1000, 2000, 4000):
                video, audio = story.static_rates(seconds, requested)
                self.assertLessEqual((video + audio) * seconds / 8, story.STATIC_TARGET_BYTES)
                self.assertLessEqual(video, requested * 1000)
                self.assertGreaterEqual(audio, 48000)
        self.assertEqual(story.static_rates(37800, 4000)[1], 192000)
        with self.assertRaisesRegex(ValueError, "too long"):
            story.static_rates(1_000_000, 1000)

    def test_oversized_output_is_rejected_before_upload(self):
        # Exercise the actual size guard without allocating a 2 GB fixture.
        with patch.object(Path, "stat", return_value=SimpleNamespace(st_size=story.STATIC_MAX_BYTES + 1)):
            with self.assertRaisesRegex(ValueError, "Nothing will be uploaded"):
                story.verify_static("oversized.mp4", 3600)

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg and ffprobe required")
    def test_real_ffmpeg_short_and_looped_video(self):
        for seconds, resolution in ((1.23, "1080p"), (65.37, "360p")):
            with self.subTest(seconds=seconds), tempfile.TemporaryDirectory() as td:
                before = Path.cwd()
                os.chdir(td)
                try:
                    image = Path("cover.ppm").resolve()
                    image.write_bytes(b"P6\n640 360\n255\n" + random.Random(42).randbytes(640 * 360 * 3))
                    audio = Path("source.wav").resolve()
                    story.ff("-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000", "-t", str(seconds), "-c:a", "pcm_s16le", audio)
                    with patch.object(story, "latest", side_effect=lambda exts: image if exts == story.IMAGE_EXT else audio), patch.dict(os.environ, AUDIO_URL="", RESOLUTION=resolution, VIDEO_BITRATE="4000"):
                        story.static_video("output.mp4")
                    info = story.probe("output.mp4")
                    v = next(s for s in info["streams"] if s["codec_type"] == "video")
                    self.assertEqual((v["width"], v["height"]), story.SIZES[resolution])
                    self.assertEqual(v["avg_frame_rate"], "24/1")
                    self.assertLessEqual(Path("output.mp4").stat().st_size, story.STATIC_MAX_BYTES)
                    self.assertAlmostEqual(story.duration(info, "audio"), seconds, delta=0.15)
                    self.assertAlmostEqual(story.duration(info, "video"), seconds, delta=0.15)
                    self.assertEqual(int(v["nb_frames"]), math.ceil(seconds * story.FPS))
                    story.ff("-xerror", "-i", "output.mp4", "-f", "null", "-")
                    self.assertTrue(Path("output-info.json").exists())
                    self.assertFalse(list(Path(".").glob("video-*.mp4")))
                finally:
                    os.chdir(before)


if __name__ == "__main__":
    unittest.main(verbosity=2)
