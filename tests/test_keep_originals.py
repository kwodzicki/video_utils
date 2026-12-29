"""
Tests that recordings, and their content, are never lost

The rule being tested: the original recording is deleted only when removal is
enabled AND a converted file exists on disk.

The real convert() and transcode() methods are run. Only the things they call
outside of the package (mediainfo, ffmpeg, mkvmerge, comskip, TVDb, Plex) are
replaced with stand-ins.

Case numbers match the table in the "stop losing recordings and content" plan.

"""

import copy
from collections.abc import Callable
from pathlib import Path

import pytest

from video_utils import comremove, mediainfo, videoconverter
from video_utils.plex import dvr_converter
from video_utils.plex import utils as plex_utils

EPISODE = 'Show (2020) - S01E01 - Pilot.ts'
DATE_NAMED = 'News (2020) - 2024-01-02 03 04 05 - Evening.ts'

RECORDING = b'recording'

MEDIAINFO = {
    'General': [{'Format': 'MPEG-TS', 'FileSize': 1000}],
    'Video': [
        {'StreamOrder': 0, 'Width': 640, 'Height': 480, 'StreamSize': 900},
    ],
    'Audio': [
        {
            'StreamOrder': 1,
            'Format': 'AC-3',
            'Channels': 2,
            'Language_String3': 'eng',
        },
    ],
}


###############################################################################
# Controls: these describe behavior that is already correct

def test_control_original_removed_after_success(
        dvr: 'FakeDVR',
        recording: Callable[[str], Path],
) -> None:
    """Success with removal enabled SHOULD delete the original"""

    original = recording(EPISODE)
    success, out_file = dvr.converter(no_remove=False).convert(str(original))

    assert success
    assert Path(out_file).is_file()
    assert not original.exists()


def test_control_original_kept_with_no_remove(
        dvr: 'FakeDVR',
        recording: Callable[[str], Path],
) -> None:
    """Success with --no-remove keeps the original; only output is added"""

    original = recording(EPISODE)
    success, out_file = dvr.converter(no_remove=True).convert(str(original))

    assert success
    assert set(original.parent.iterdir()) == {original, Path(out_file)}


###############################################################################
# The original must survive each of these

@pytest.mark.parametrize('no_remove', [True, False])
def test_case1_ffmpeg_failure(
        dvr: 'FakeDVR',
        recording: Callable[[str], Path],
        no_remove: bool,
) -> None:
    """Case 1: ffmpeg fails"""

    dvr.pool.returncodes['ffmpeg'] = 1
    original = recording(EPISODE)
    success, _ = dvr.converter(no_remove=no_remove).convert(str(original))

    assert not success
    assert original.exists(), 'Original deleted after ffmpeg failed'


@pytest.mark.parametrize('no_remove', [True, False])
def test_case1_comskip_not_installed(
        dvr: 'FakeDVR',
        recording: Callable[[str], Path],
        monkeypatch: pytest.MonkeyPatch,
        no_remove: bool,
) -> None:
    """Case 1: commercial detection requested, but comskip is missing"""

    monkeypatch.setattr(comremove, 'COMSKIP', None)
    original = recording(EPISODE)
    converter = dvr.converter(no_remove=no_remove, comdetect=True)
    success, _ = converter.convert(str(original))

    assert not success
    assert original.exists(), 'Original deleted because comskip is missing'


def test_case2_status_from_previous_file(
        dvr: 'FakeDVR',
        recording: Callable[[str], Path],
) -> None:
    """Case 2: a skipped file must not inherit the last file's success"""

    converter = dvr.converter(no_remove=False)
    success, _ = converter.convert(str(recording(EPISODE)))
    assert success, 'Setup problem: first file should convert'

    # Without audio, transcode() exits before it does any work
    del dvr.mediainfo['Audio']
    original = recording('Show (2020) - S01E02 - Second.ts')
    success, _ = converter.convert(str(original))

    assert original.exists(), 'Original deleted without being converted'
    assert not success


def test_case3_date_named_recording(
        dvr: 'FakeDVR',
        recording: Callable[[str], Path],
) -> None:
    """Case 3: date-named files are not renamed, so there is no link"""

    original = recording(DATE_NAMED)
    success, out_file = dvr.converter(no_remove=True).convert(str(original))

    assert success
    assert Path(out_file).is_file()
    assert original.exists(), 'Original deleted despite --no-remove'


def test_case5_hard_link_not_supported(
        dvr: 'FakeDVR',
        recording: Callable[[str], Path],
        monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Case 5: the drive does not support hard links"""

    monkeypatch.setattr(plex_utils.os, 'link', _no_links)
    original = recording(EPISODE)
    dvr.converter(no_remove=True).convert(str(original))

    assert original.exists(), 'Original deleted because linking failed'


@pytest.mark.parametrize('no_remove', [True, False])
def test_case6_no_stream_size(
        dvr: 'FakeDVR',
        recording: Callable[[str], Path],
        no_remove: bool,
) -> None:
    """Case 6: mediainfo reports no StreamSize, so file looks invalid"""

    del dvr.mediainfo['Video'][0]['StreamSize']
    original = recording(EPISODE)
    dvr.converter(no_remove=no_remove).convert(str(original))

    assert original.exists(), 'Original deleted because it looked invalid'


def test_case7_mkvmerge_failure(
        dvr: 'FakeDVR',
        recording: Callable[[str], Path],
) -> None:
    """Case 7: HDR file where ffmpeg succeeds but mkvmerge fails"""

    dvr.mediainfo['Video'][0].update(
        {'Width': 3840, 'Height': 2160, 'HDR_Format_String': 'HDR10'}
    )
    dvr.pool.returncodes['mkvmerge'] = 2
    original = recording(EPISODE)
    success, _ = dvr.converter(no_remove=False).convert(str(original))

    assert 'mkvmerge' in dvr.pool.programs, 'Setup problem: mkvmerge not run'
    assert original.exists(), 'Original deleted after mkvmerge failed'
    assert not success


def test_case8_output_already_exists(
        dvr: 'FakeDVR',
        recording: Callable[[str], Path],
) -> None:
    """Case 8: an episode is recorded again after it was converted"""

    converter = dvr.converter(no_remove=True)
    original = recording(EPISODE)
    success, out_file = converter.convert(str(original))
    assert success and original.exists(), 'Setup problem: should convert'

    converter.convert(str(original))

    assert Path(out_file).is_file()
    assert original.exists(), 'Original deleted because output existed'


###############################################################################
# Content must survive commercial removal

def test_case4_show_after_last_commercial(
        dvr: 'FakeDVR',
        recording: Callable[[str], Path],
        one_commercial: None,
) -> None:
    """Case 4: 300 s file with one commercial, from 100 s to 200 s"""

    in_file = recording(EPISODE)
    converter = dvr.converter(destructive=True)

    assert converter.remove_commercials(str(in_file), chapters=False)

    assert dvr.pool.segments[-1] == ('0:03:20', None), (
        'Show from 200 s to the end of the file was not kept'
    )


@pytest.mark.parametrize(
    'commercials, length, expected',
    [
        pytest.param(
            [(100, 200)], 300.0,
            [('0:00:00', '0:01:40'), ('0:03:20', None)],
            id='middle',
        ),
        pytest.param(
            [(0, 100)], 300.0,
            [('0:01:40', None)],
            id='start',
        ),
        pytest.param(
            [(200, 300)], 300.0,
            [('0:00:00', '0:03:20')],
            id='end',
        ),
        pytest.param(
            [(200, 299.5)], 300.0,
            [('0:00:00', '0:03:20')],
            id='less than a second left',
        ),
        pytest.param(
            [(0, 50), (100, 150), (200, 250)], 300.0,
            [
                ('0:00:50', '0:00:50'),
                ('0:02:30', '0:00:50'),
                ('0:04:10', None),
            ],
            id='several',
        ),
    ],
)
def test_segments_kept(
        dvr: 'FakeDVR',
        recording: Callable[[str], Path],
        monkeypatch: pytest.MonkeyPatch,
        commercials: list[tuple[float, float]],
        length: float,
        expected: list[tuple[str, str | None]],
) -> None:
    """All of the show is kept; no duration means 'to the end of the file'"""

    in_file = recording(EPISODE)
    edl_file = in_file.with_suffix('.edl')
    edl_file.write_text(
        ''.join(f'{start:0.2f} {end:0.2f} 0\n' for start, end in commercials)
    )
    converter = dvr.converter(destructive=True)
    monkeypatch.setattr(converter, 'comskip', lambda *a, **k: str(edl_file))
    monkeypatch.setattr(comremove, 'get_video_length', lambda _: length)

    assert converter.remove_commercials(str(in_file), chapters=False)
    assert dvr.pool.segments == expected


@pytest.mark.parametrize(
    'threads, expected',
    [(None, []), (4, ['--threads=4'])],
)
def test_comskip_threads(
        dvr: 'FakeDVR',
        recording: Callable[[str], Path],
        monkeypatch: pytest.MonkeyPatch,
        threads: int | None,
        expected: list[str],
) -> None:
    """Only set threads if requested; comskip fails if given 'None'"""

    monkeypatch.setattr(comremove, 'COMSKIP', 'comskip')
    dvr.pool.returncodes['comskip'] = 1  # No commercials found

    converter = dvr.converter(threads=threads)
    converter.comskip(str(recording(EPISODE)))

    cmd, = dvr.pool.commands
    assert [arg for arg in cmd if arg.startswith('--threads')] == expected


def test_commercials_marked_with_chapters(
        dvr: 'FakeDVR',
        recording: Callable[[str], Path],
        one_commercial: None,
) -> None:
    """Default is to mark commercials with chapters, not cut them"""

    converter = dvr.converter(comdetect=True)
    success, _ = converter.convert(str(recording(EPISODE)))

    assert success
    assert dvr.pool.used_chapters
    assert not dvr.pool.cut_video


def test_destructive_cuts_link_not_original(
        dvr: 'FakeDVR',
        recording: Callable[[str], Path],
        one_commercial: None,
) -> None:
    """Commercials are cut from the hard link; original is not modified"""

    original = recording(EPISODE)
    converter = dvr.converter(
        comdetect=True,
        destructive=True,
        no_remove=True,
    )
    success, _ = converter.convert(str(original))

    assert success
    assert dvr.pool.cut_video
    assert original.read_bytes() == RECORDING


@pytest.mark.parametrize('can_link', [True, False])
def test_destructive_without_separate_link(
        dvr: 'FakeDVR',
        recording: Callable[[str], Path],
        one_commercial: None,
        monkeypatch: pytest.MonkeyPatch,
        can_link: bool,
) -> None:
    """With no separate link, cutting would overwrite the original"""

    if not can_link:
        monkeypatch.setattr(plex_utils.os, 'link', _no_links)

    # Date-named files are never linked, even if the drive supports it
    original = recording(DATE_NAMED if can_link else EPISODE)
    converter = dvr.converter(
        comdetect=True,
        destructive=True,
        no_remove=True,
    )
    success, _ = converter.convert(str(original))

    assert original.read_bytes() == RECORDING, 'Original was overwritten'
    assert success
    assert dvr.pool.used_chapters


###############################################################################
# Fixtures

@pytest.fixture
def recording(tmp_path: Path) -> Callable[[str], Path]:
    """Function that creates a dummy recording and returns its path"""

    def create(name: str) -> Path:
        # Resolve because convert() uses the real path
        path = tmp_path.resolve() / 'recordings' / name
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(RECORDING)
        return path

    return create


@pytest.fixture
def dvr(
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
) -> 'FakeDVR':
    """DVR environment with everything outside of the package replaced"""

    env = FakeDVR(tmp_path)

    # A new copy each time, like running mediainfo on each file
    monkeypatch.setattr(
        mediainfo, 'mediainfo', lambda _: copy.deepcopy(env.mediainfo),
    )
    monkeypatch.setattr(mediainfo, 'get_hdr_opts', lambda _: None)
    monkeypatch.setattr(videoconverter, 'POPENPOOL', env.pool)
    monkeypatch.setattr(comremove, 'POPENPOOL', env.pool)
    monkeypatch.setattr(
        videoconverter.hdr_utils, 'extract_hdr', lambda *a, **k: (None, None),
    )
    monkeypatch.setattr(
        videoconverter.hdr_utils, 'inject_hdr', lambda hevc, *a: hevc,
    )
    monkeypatch.setattr(
        plex_utils._tvdb, 'search', lambda **k: [FakeEpisode(k['seasonEp'])],
    )
    monkeypatch.setattr(
        dvr_converter, 'plex_media_scanner', lambda *a, **k: True,
    )

    return env


@pytest.fixture
def one_commercial(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every file is 300 s long with one commercial, from 100 s to 200 s"""

    def comskip(self, in_file: str, name: str = '') -> str:
        edl_file = Path(in_file).with_suffix('.edl')
        edl_file.write_text('100.00 200.00 0\n')
        return str(edl_file)

    monkeypatch.setattr(comremove.ComRemove, 'comskip', comskip)
    monkeypatch.setattr(comremove, 'get_video_length', lambda _: 300.0)


###############################################################################
# Stand-ins

class FakeDVR:
    """Holds the stand-ins so that tests can adjust them"""

    def __init__(self, tmp_path: Path):
        self.mediainfo = copy.deepcopy(MEDIAINFO)
        self.pool = FakePool()
        self._log_dir = tmp_path

    def converter(self, **kwargs) -> dvr_converter.DVRconverter:
        """Create a real DVRconverter that logs to the test directory"""

        return dvr_converter.DVRconverter(
            no_srt=True,
            transcode_log=str(self._log_dir / 'transcode.log'),
            comskip_log=str(self._log_dir / 'comskip.log'),
            **kwargs,
        )


class FakePool:
    """Stands in for POPENPOOL; no programs are run"""

    threads = 1

    def __init__(self):
        self.commands = []
        self.returncodes = {}

    @property
    def programs(self) -> list[str]:
        """Names of the programs that were 'run'"""

        return [cmd[0] for cmd in self.commands]

    @property
    def segments(self) -> list[tuple[str, str | None]]:
        """Start and duration of each segment that was cut from the video"""

        return [
            (
                cmd[cmd.index('-ss') + 1],
                cmd[cmd.index('-t') + 1] if '-t' in cmd else None,
            )
            for cmd in self.commands if '-ss' in cmd
        ]

    @property
    def cut_video(self) -> bool:
        """Was the video cut into segments?"""

        return any('-ss' in cmd for cmd in self.commands)

    @property
    def used_chapters(self) -> bool:
        """Was a chapter file used as an input?"""

        return any(
            arg.endswith('.chap') for cmd in self.commands for arg in cmd
        )

    def popen_async(self, cmd: list[str], **kwargs) -> 'FakeProcess':
        """Record the command, and create its output file(s) on success"""

        self.commands.append(cmd)
        returncode = self.returncodes.get(cmd[0], 0)
        if returncode == 0:
            for path in _output_files(cmd):
                Path(path).write_bytes(b'converted')
        return FakeProcess(returncode)

    def wait(self, *args, **kwargs) -> bool:
        """All 'processes' finish immediately"""

        return True


class FakeProcess:
    """Stands in for a finished process"""

    def __init__(self, returncode: int):
        self.returncode = returncode

    def wait(self, *args, **kwargs) -> bool:
        """Process is already finished"""

        return True


class FakeEpisode:
    """Stands in for episode metadata from TVDb"""

    isEpisode = True
    Series = 'Show (2020)'

    def __init__(self, season_ep: list[int]):
        self._season_ep = season_ep

    def get_basename(self) -> str:
        """Name in the same style as the real class"""

        season, episode = self._season_ep
        return f'S{season:02d}E{episode:02d} - Pilot.{{tvdb-1}}'

    def addComment(self, text: str) -> None:
        """Comments are not needed"""

    def write_tags(self, fpath: str) -> None:
        """Tags are not needed"""


def _no_links(*args, **kwargs) -> None:
    """Stands in for os.link() on a drive without hard links"""

    raise OSError('Operation not supported')


def _output_files(cmd: list[str]) -> list[str]:
    """
    Get the file(s) that a command would create

    Arguments:
        cmd (list): Command for ffmpeg or mkvmerge

    Returns:
        list: Paths of output files

    """

    if cmd[0] == 'mkvmerge':
        return [cmd[cmd.index('-o') + 1]]
    # HDR commands write video to a .hevc file and the rest to the last path
    return [arg for arg in cmd if arg.endswith('.hevc')] + [cmd[-1]]
