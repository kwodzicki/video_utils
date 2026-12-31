import json
import shutil
import subprocess
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

from video_utils.utils.ffmpeg_utils import Chapter, FFMetaData


class ChapterTimesTest(unittest.TestCase):
    def metadata(self, *args, **kwargs):
        with tempfile.TemporaryDirectory() as tmp:
            metadata = FFMetaData()
            metadata.add_chapter(*args, **kwargs)
            return Path(metadata.save(str(Path(tmp) / 'chap.txt'))).read_text()

    def test_numeric_seconds(self):
        result = self.metadata(0, 1.25, 'Intro', time_base='1/1000')
        self.assertIn('START=0\nEND=1250\ntitle=Intro', result)

    def test_mixed_seconds_and_timedelta(self):
        result = self.metadata(timedelta(seconds=0.5), 1.25, 'Intro')
        self.assertIn('START=500000000\nEND=1250000000', result)

    def test_timedelta_inputs(self):
        result = self.metadata(
            timedelta(seconds=1), timedelta(seconds=2), 'Intro',
            time_base='1/1000',
        )
        self.assertIn('START=1000\nEND=2000', result)

    def test_chapter_object_unchanged(self):
        chapter = Chapter()
        chapter.start_time = 1
        chapter.end_time = 2
        chapter.title = 'Intro'
        self.assertIn('START=1000000000\nEND=2000000000', self.metadata(chapter))

    @unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'),
                         'FFmpeg and ffprobe required')
    def test_ffmpeg_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = FFMetaData()
            source.add_chapter(0, 1.25, 'Intro', time_base='1/1000')
            source.add_chapter(1.25, 2.5, 'End', time_base='1/1000')
            metadata = source.save(str(root / 'chap.txt'))
            video = str(root / 'synthetic.mkv')
            subprocess.run([
                'ffmpeg', '-v', 'error', '-f', 'lavfi', '-i',
                'color=c=blue:size=64x64:rate=20:d=2.5',
                '-f', 'ffmetadata', '-i', metadata, '-map', '0:v',
                '-map_chapters', '1', '-c:v', 'ffv1', video,
            ], check=True, timeout=30)
            probe = subprocess.check_output([
                'ffprobe', '-v', 'error', '-show_chapters',
                '-of', 'json', video,
            ], timeout=30)
            chapters = json.loads(probe)['chapters']
            self.assertEqual(
                [(float(c['start_time']), float(c['end_time']),
                  c['tags']['title']) for c in chapters],
                [(0.0, 1.25, 'Intro'), (1.25, 2.5, 'End')],
            )
