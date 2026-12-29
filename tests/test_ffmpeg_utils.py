"""
Tests for the FFmpeg utilities

"""

from datetime import timedelta
from pathlib import Path

import pytest

from video_utils.utils.ffmpeg_utils import FFMetaData


@pytest.mark.parametrize(
    'start, end',
    [
        (1.5, 10.25),
        (timedelta(seconds=1.5), timedelta(seconds=10.25)),
        (1.5, timedelta(seconds=10.25)),
    ],
)
def test_add_chapter_time_types(
        tmp_path: Path,
        start: float | timedelta,
        end: float | timedelta,
) -> None:
    """Times can be float seconds or timedelta, as documented"""

    ffmeta = FFMetaData()
    ffmeta.add_chapter(start, end, 'Show Segment')
    lines = Path(
        ffmeta.save(str(tmp_path / 'test.chap'))
    ).read_text().splitlines()

    assert 'START=1500000000' in lines
    assert 'END=10250000000' in lines
    assert 'title=Show Segment' in lines
