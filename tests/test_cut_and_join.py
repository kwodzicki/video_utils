"""
Tests that commercials are cut out of real video correctly

Unlike the other tests, these run the real ffmpeg on small, generated videos.
Problems with joining segments are in the timestamps of the video, so they
cannot be found using stand-ins. Skipped if ffmpeg is not installed.

"""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from video_utils import comremove
from video_utils.plex.dvr_converter import DVRconverter

pytestmark = pytest.mark.skipif(
    shutil.which('ffmpeg') is None or shutil.which('ffprobe') is None,
    reason='ffmpeg and ffprobe are required',
)

LENGTH = 40  # Length of the generated video, in seconds


@pytest.mark.parametrize('ext', ['ts', 'mkv'])
@pytest.mark.parametrize(
    'commercials, expected',
    [
        # Segments of about 10 s or less before a cut have caused problems
        pytest.param([(8, 20)], 28, id='short first segment'),
        pytest.param([(12, 16), (22, 30)], 28, id='three segments'),
    ],
)
def test_show_is_continuous(
        videos: dict[str, Path],
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        ext: str,
        commercials: list[tuple[float, float]],
        expected: float,
) -> None:
    """Result has the correct length, no freezes, and all audio tracks"""

    video = _cut(videos[ext], tmp_path, monkeypatch, commercials)

    times = _video_times(video)
    largest_gap = max(b - a for a, b in zip(times, times[1:]))

    # Can lose a little at each cut while waiting for the next keyframe
    assert times[-1] - times[0] == pytest.approx(expected, abs=1.5)
    assert largest_gap < 1.0
    assert _stream_types(video) == _stream_types(videos[ext])


@pytest.mark.parametrize('ext', ['ts', 'mkv'])
def test_unknown_length(
        videos: dict[str, Path],
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        ext: str,
) -> None:
    """
    Nothing after last commercial, but length of video is not known

    The get_video_length() function returns 24 hours if it cannot find the
    length, so there is an attempt to save an (empty) segment.

    """

    monkeypatch.setattr(comremove, 'get_video_length', lambda _: 86400.0)
    video = _cut(videos[ext], tmp_path, monkeypatch, [(25, LENGTH + 1)])

    times = _video_times(video)
    assert times[-1] - times[0] == pytest.approx(25, abs=1.5)


@pytest.fixture(scope='module')
def videos(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Path]:
    """Generate video with two audio tracks in different containers"""

    root = tmp_path_factory.mktemp('videos')
    out = {ext: root / f'video.{ext}' for ext in ('ts', 'mkv')}
    _ffmpeg(
        '-f', 'lavfi', '-i', f'testsrc=d={LENGTH}:s=160x120:r=25',
        '-f', 'lavfi', '-i', f'sine=d={LENGTH}',
        '-map', '0:v', '-map', '1:a', '-map', '1:a',
        '-c:v', 'mpeg2video', '-b:v', '500k', '-g', '12', '-c:a', 'ac3',
        str(out['ts']),
    )
    _ffmpeg('-i', str(out['ts']), '-map', '0', '-c', 'copy', str(out['mkv']))
    return out


def _cut(
        source: Path,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        commercials: list[tuple[float, float]],
) -> Path:
    """
    Cut commercials out of a copy of a video

    Arguments:
        source (Path): Video to copy
        tmp_path (Path): Directory to work in
        monkeypatch (MonkeyPatch): Used to replace comskip
        commercials (list): Start and end of each commercial, in seconds

    Returns:
        Path: Copy of the video with the commercials removed

    """

    # Quotes are special in the list of files that ffmpeg joins
    video = tmp_path / "Bob's Show" / source.name
    video.parent.mkdir()
    shutil.copy(source, video)

    edl_file = video.with_suffix('.edl')
    edl_file.write_text(
        ''.join(f'{start:0.2f} {end:0.2f} 0\n' for start, end in commercials)
    )

    converter = DVRconverter(
        destructive=True,
        transcode_log=str(tmp_path / 'transcode.log'),
        comskip_log=str(tmp_path / 'comskip.log'),
    )
    monkeypatch.setattr(converter, 'comskip', lambda *a, **k: str(edl_file))

    assert converter.remove_commercials(str(video), chapters=False)
    assert list(video.parent.iterdir()) == [video], 'Temporary files remain'
    return video


def _ffmpeg(*args: str) -> None:
    """Run ffmpeg, raising an error if it fails"""

    subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', *args], check=True)


def _probe(video: Path, *args: str) -> dict:
    """Get information about a video from ffprobe"""

    cmd = ['ffprobe', '-v', 'error', '-of', 'json', *args, str(video)]
    return json.loads(subprocess.check_output(cmd))


def _stream_types(video: Path) -> list[str]:
    """Get type of each stream, in order"""

    info = _probe(video, '-show_entries', 'stream=codec_type')
    return [stream['codec_type'] for stream in info['streams']]


def _video_times(video: Path) -> list[float]:
    """Get sorted time of every video packet, in seconds"""

    info = _probe(
        video, '-select_streams', 'v:0', '-show_entries', 'packet=pts_time',
    )
    return sorted(
        float(packet['pts_time'])
        for packet in info['packets'] if 'pts_time' in packet
    )
