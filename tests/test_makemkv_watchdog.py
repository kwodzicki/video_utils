"""
Tests that the MakeMKV watchdog only converts files that it can identify

The real watchdog methods are run, but it does not watch any directories. The
converter, which would run ffmpeg, and Plex are replaced with stand-ins.

"""

import logging
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace

import pytest

from video_utils.videotagger.api import BaseAPI
from video_utils.watchdogs import base, makemkv

EPISODE = 'tvdb73244.S04E09.mkv'
NO_MATCH = 'tvdb73244.S04E99.mkv'
NO_ID = 'Birthday Party.mkv'


@pytest.mark.parametrize(
    'is_episode, library',
    [(True, 'TV Shows'), (False, 'Movies')],
)
def test_file_is_converted(
        watchdog: 'FakeWatchdog',
        new_file: Callable[[str], Path],
        monkeypatch: pytest.MonkeyPatch,
        is_episode: bool,
        library: str,
) -> None:
    """A file with metadata is converted and added to the correct library"""

    metadata = SimpleNamespace(isEpisode=is_episode)
    _set_metadata(monkeypatch, metadata)

    watchdog.run(new_file(EPISODE))

    assert watchdog.converter.converted == [EPISODE]
    assert watchdog.converter.metadata is metadata
    assert watchdog.scanned == [library]


@pytest.mark.parametrize('name', [NO_MATCH, NO_ID])
def test_no_metadata(
        watchdog: 'FakeWatchdog',
        new_file: Callable[[str], Path],
        nothing_found: None,
        caplog: pytest.LogCaptureFixture,
        name: str,
) -> None:
    """The file is not changed, and the error says which file it was"""

    path = new_file(name)
    watchdog.run(path)

    assert watchdog.converter.converted == []
    assert watchdog.scanned == []
    assert path.read_bytes() == b'video'
    assert any(
        record.levelno == logging.ERROR and name in record.getMessage()
        for record in caplog.records
    )


def test_continues_after_no_metadata(
        watchdog: 'FakeWatchdog',
        new_file: Callable[[str], Path],
        monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Files after the one with no metadata are still converted"""

    metadata = SimpleNamespace(isEpisode=True)
    _set_metadata(monkeypatch, None, metadata)

    watchdog.run(new_file(NO_MATCH), new_file(EPISODE))

    assert watchdog.converter.converted == [EPISODE]


def test_continues_after_lookup_error(
        watchdog: 'FakeWatchdog',
        new_file: Callable[[str], Path],
        monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An unexpected error in the lookup does not stop the watchdog"""

    metadata = SimpleNamespace(isEpisode=True)
    _set_metadata(monkeypatch, RuntimeError('fake failure'), metadata)

    path = new_file(NO_MATCH)
    watchdog.run(path, new_file(EPISODE))

    assert path.exists()
    assert watchdog.converter.converted == [EPISODE]


###############################################################################
# Fixtures and stand-ins

class FakeConverter:
    """Stands in for VideoConverter; removes the source like the real one"""

    def __init__(self) -> None:
        self.converted: list[str] = []
        self.metadata = None

    def transcode(self, infile: str, metadata=None) -> str:
        """Pretend to convert a file"""

        path = Path(infile)
        self.metadata = metadata
        self.converted.append(path.name)
        path.unlink()
        return str(path.with_suffix('.mp4'))


class FakeWatchdog(makemkv.MakeMKV_Watchdog):
    """The real watchdog, but it does not start any threads"""

    def __init__(self) -> None:
        base.BaseWatchdog.__init__(self)
        self.converter = FakeConverter()
        self.scanned: list[str] = []

    def run(self, *paths: Path) -> None:
        """Process the files using the loop that the worker thread runs"""

        for path in paths:
            self.queue.put(str(path))
        self._run()

    def _check_size(self, fpath: str) -> bool:
        """The real method waits 30 seconds for the file to stop growing"""

        return True


@pytest.fixture
def watchdog(monkeypatch: pytest.MonkeyPatch) -> FakeWatchdog:
    """Watchdog that stops when there are no more files to process"""

    dog = FakeWatchdog()
    monkeypatch.setattr(base, 'isRunning', lambda: not dog.queue.empty())
    monkeypatch.setattr(
        makemkv,
        'plex_media_scanner',
        lambda library, path: dog.scanned.append(library),
    )
    return dog


@pytest.fixture
def new_file(tmp_path: Path) -> Callable[[str], Path]:
    """Function that creates a dummy video and returns its path"""

    def create(name: str) -> Path:
        path = tmp_path / name
        path.write_bytes(b'video')
        return path

    return create


@pytest.fixture
def nothing_found(monkeypatch: pytest.MonkeyPatch) -> None:
    """The real lookup is run, but TVDb and TMDb never find anything"""

    monkeypatch.setattr(BaseAPI, '_get_json', lambda *a, **k: None)


###############################################################################
# Helpers

def _set_metadata(monkeypatch: pytest.MonkeyPatch, *results) -> None:
    """Set the result of each metadata lookup; exceptions are raised"""

    remaining = iter(results)

    def lookup(fpath: str):
        result = next(remaining)
        if isinstance(result, Exception):
            raise result
        return result

    monkeypatch.setattr(makemkv, 'getMetaData', lookup)
