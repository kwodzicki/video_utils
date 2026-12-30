"""
Tests that the correct TVDb episode is found for any episode order

The real search and tagging code is run. Only the TVDb client is replaced, with
a fake that knows a few episodes of The Office (US). Their IDs, titles, and
numbers are from real TVDb replies, saved on 2026-12-29. There was no saved
reply for the series search, so that one has only the values that the package
uses.

Problem numbers and decision letters match the ep_order plan.

"""

import logging
from argparse import Namespace
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event
from urllib.parse import parse_qs, urlparse

import pytest

from video_utils import videotagger
from video_utils.plex import utils as plex_utils
from video_utils.videotagger import api, base_item, cli
from video_utils.videotagger.episode import TVDbEpisode, title_similarity
from video_utils.videotagger.series import TVDbSeries

SERIES = 'The Office (US)'
SERIES_ID = 73244
DBID = f'tvdb{SERIES_ID}'

# Order: (name, alternate name)
ORDER_NAMES = {
    'official': ('Aired Order', None),
    'dvd': ('DVD Order', None),
    'absolute': ('Absolute Order', None),
    'alternate': ('Alternate Order', 'Amazon Order'),
    'regional': ('Regional Order', 'Netflix Order'),
    'altdvd': ('Alternate DVD Order', 'BluRay Order'),
    'alttwo': ('Alternate Order 2', 'Superfan Order'),
}

# Season numbers in each order
SEASONS = {
    'official': range(0, 10),
    'dvd': range(0, 10),
    'absolute': range(1, 2),
    'alternate': range(0, 10),
    'regional': range(0, 10),
    'altdvd': range(0, 10),
    'alttwo': range(1, 10),
}

PILOT = 110413
PILOT_EXTENDED = 10718410
CHRISTMAS = 323326
CHRISTMAS_1 = 7937328
CHRISTMAS_EXTENDED = 10718463
FUN_RUN = 7934957
FUN_RUN_1 = 335408
FUN_RUN_EXTENDED = 10718498
LAUNCH_PARTY_1 = 7934962
LAUNCH_PARTY_EXTENDED = 10718502
LOCAL_AD = 337901
NIGHT_OUT = 361117
NIGHT_OUT_EXTENDED = 10718513

# Episode ID: (title, {order: (season, episode)})
EPISODES = {
    PILOT: (
        'Pilot',
        {
            'official': (1, 1),
            'dvd': (1, 1),
            'absolute': (1, 1),
            'alternate': (1, 1),
            'regional': (1, 1),
            'altdvd': (1, 1),
        },
    ),
    PILOT_EXTENDED: ('Pilot (Extended Cut)', {'alttwo': (1, 1)}),
    CHRISTMAS: (
        'A Benihana Christmas',
        {
            'official': (3, 10),
            'dvd': (3, 10),
            'regional': (3, 10),
            'altdvd': (3, 10),
        },
    ),
    CHRISTMAS_1: (
        'A Benihana Christmas (1)',
        {'absolute': (1, 38), 'alternate': (3, 10)},
    ),
    CHRISTMAS_EXTENDED: (
        'A Benihana Christmas (Extended Cut)',
        {'alttwo': (3, 10)},
    ),
    FUN_RUN: (
        'Fun Run',
        {'dvd': (4, 1), 'regional': (4, 1), 'altdvd': (4, 1)},
    ),
    FUN_RUN_1: (
        'Fun Run (1)',
        {'official': (4, 1), 'absolute': (1, 54), 'alternate': (4, 1)},
    ),
    FUN_RUN_EXTENDED: ('Fun Run Part 1 (Extended Cut)', {'alttwo': (4, 1)}),
    LAUNCH_PARTY_1: (
        'Launch Party (1)',
        {'official': (4, 5), 'absolute': (1, 58), 'alternate': (4, 5)},
    ),
    LAUNCH_PARTY_EXTENDED: (
        'Launch Party Part 1 (Extended Cut)',
        {'alttwo': (4, 5)},
    ),
    LOCAL_AD: (
        'Local Ad',
        {
            'official': (4, 9),
            'dvd': (4, 5),
            'absolute': (1, 62),
            'alternate': (4, 9),
            'regional': (4, 5),
            'altdvd': (4, 5),
        },
    ),
    NIGHT_OUT: (
        'Night Out',
        {
            'official': (4, 15),
            'dvd': (4, 11),
            'absolute': (1, 68),
            'alternate': (4, 15),
            'regional': (4, 11),
            'altdvd': (4, 11),
        },
    ),
    NIGHT_OUT_EXTENDED: ('Night Out (Extended Cut)', {'alttwo': (4, 15)}),
}

# A lookup by ID has no season number for an episode that is not in aired
# order, and this is the episode number. Only these three were looked up.
NOT_AIRED_NUMBER = {PILOT_EXTENDED: 1, FUN_RUN: 1, CHRISTMAS_1: 10}


###############################################################################
# Controls: these describe behavior that is already correct

def test_control_aired_episode(tvdb: 'FakeTVDb') -> None:
    """Asking for aired order finds a normal episode"""

    episode = _only(_search('Pilot', (1, 1), order='official'))

    assert episode.id == PILOT
    assert episode.get_basename() == 'S01E01 - Pilot.{tvdb-73244}'


def test_control_tag_file(
        tvdb: 'FakeTVDb',
        tagged: list[dict],
        tmp_path: Path,
) -> None:
    """A normal episode is tagged"""

    assert cli.tag_file(_tag_args(tmp_path / 'S01E01 - Pilot.mkv'))
    assert [data['title'] for data in tagged] == ['Pilot']


###############################################################################
# An order was requested (problems 2 and 6; decisions A, B, C, F and G)

@pytest.mark.parametrize(
    'order, number, title, expected',
    [
        ('dvd', (4, 5), 'Local Ad', LOCAL_AD),
        ('dvd', (4, 1), 'Fun Run', FUN_RUN),
        ('absolute', (1, 38), 'A Benihana Christmas (1)', CHRISTMAS_1),
        ('alternate', (3, 10), 'A Benihana Christmas (1)', CHRISTMAS_1),
        ('regional', (4, 5), 'Local Ad', LOCAL_AD),
        ('altdvd', (4, 5), 'Local Ad', LOCAL_AD),
        ('alttwo', (1, 1), 'Pilot (Extended Cut)', PILOT_EXTENDED),
    ],
)
def test_requested_order(
        tvdb: 'FakeTVDb',
        order: str,
        number: tuple[int, int],
        title: str,
        expected: int,
) -> None:
    """The episode is from the requested order, and keeps its number"""

    episode = _only(_search(title, number, order=order))

    assert episode.id == expected
    assert _number(episode) == number
    assert episode.get_basename().startswith(_label(*number))
    assert episode.get_dirname().endswith(f'Season {number[0]:02d}')


@pytest.mark.parametrize(
    'name',
    [
        'alttwo',
        'ALTTWO',
        'Alternate Order 2',
        'Superfan Order',
        'superfan order',
        'superfan',
    ],
)
def test_order_names(tvdb: 'FakeTVDb', name: str) -> None:
    """Any full name of an order works, ignoring case and the word 'Order'"""

    episode = _only(_search('Pilot (Extended Cut)', (1, 1), order=name))
    assert episode.id == PILOT_EXTENDED


@pytest.mark.parametrize('name', ['directors cut', 'super', ''])
def test_unknown_order(
        tvdb: 'FakeTVDb',
        caplog: pytest.LogCaptureFixture,
        name: str,
) -> None:
    """An unknown order finds nothing, and the error lists the real orders"""

    assert _search('Pilot', (1, 1), order=name) == []

    errors = _messages(caplog, logging.ERROR)
    for order in ORDER_NAMES:
        assert order in errors
    assert 'Superfan Order' in errors


def test_ambiguous_order(tvdb: 'FakeTVDb') -> None:
    """A name that is used for two orders is refused, not guessed"""

    series = TVDbSeries(DBID)
    for order in ('altdvd', 'alttwo'):
        for season in series.seasons[order]:
            season['type']['alternateName'] = 'Special Order'

    assert series.resolve_order('alttwo') == 'alttwo'
    with pytest.raises(ValueError):
        series.resolve_order('special')


def test_no_fallback_to_aired(tvdb: 'FakeTVDb') -> None:
    """There is no DVD S04E15, so the aired S04E15 must not be used"""

    assert _search('Night Out', (4, 15), order='dvd') == []


def test_requested_order_wrong_title(
        tvdb: 'FakeTVDb',
        caplog: pytest.LogCaptureFixture,
) -> None:
    """The wrong title is an error that shows both titles"""

    assert _search('Launch Party', (4, 5), order='dvd') == []

    errors = _messages(caplog, logging.ERROR)
    assert 'Launch Party' in errors
    assert 'Local Ad' in errors


def test_requested_order_short_title(tvdb: 'FakeTVDb') -> None:
    """The start of the title is enough when an order is requested"""

    episode = _only(_search('Pilot', (1, 1), order='alttwo'))
    assert episode.id == PILOT_EXTENDED


@pytest.mark.parametrize(
    'file_title, title',
    [
        ('did i stutter', 'Did I Stutter?'),
        ('Dwight K_ Schrute, (Acting) Manager', None),
        ('Turf War and Peace', 'Turf War & Peace'),
        ('Who  What', 'Who: What'),
    ],
)
def test_same_title_in_file_name(file_title: str, title: str | None) -> None:
    """Characters that change in file names do not make titles differ"""

    title = title or file_title.replace('_', '.')
    assert title_similarity(file_title, title) == 1


def test_requested_order_no_title(
        tvdb: 'FakeTVDb',
        caplog: pytest.LogCaptureFixture,
) -> None:
    """Without a title to check, trust the number but log a warning"""

    episode = _only(_search(None, (4, 5), order='dvd'))

    assert episode.id == LOCAL_AD
    assert _messages(caplog, logging.WARNING)


###############################################################################
# No order was requested (problems 1, 3, 4 and 5; decisions B and D)

@pytest.mark.parametrize(
    'title, number, expected, expected_number',
    [
        pytest.param('Pilot', (1, 1), PILOT, (1, 1), id='aired'),
        pytest.param('Fun Run (1)', (4, 1), FUN_RUN_1, (4, 1), id='part 1'),
        pytest.param(
            'Local Ad', (4, 5), LOCAL_AD, (4, 9),
            id='dvd number becomes aired number',
        ),
        pytest.param(
            'Fun Run', (4, 1), FUN_RUN, (4, 1),
            id='not in aired order, so keeps dvd number',
        ),
        pytest.param(
            'Pilot (Extended Cut)', (1, 1), PILOT_EXTENDED, (1, 1),
            id='only in superfan order',
        ),
        pytest.param(
            'Zzz', (4, 5), LAUNCH_PARTY_1, (4, 5),
            id='nothing is similar, so tie goes to aired',
        ),
        pytest.param(
            None, (4, 5), LAUNCH_PARTY_1, (4, 5),
            id='no title, so aired',
        ),
    ],
)
def test_best_order(
        tvdb: 'FakeTVDb',
        title: str | None,
        number: tuple[int, int],
        expected: int,
        expected_number: tuple[int, int],
) -> None:
    """The closest title is used, with the aired number if it has one"""

    episode = _only(_search(title, number))

    assert episode.id == expected
    assert _number(episode) == expected_number


@pytest.mark.parametrize('title', ['Pilot', 'pilot'])
def test_aired_match_stops_search(tvdb: 'FakeTVDb', title: str) -> None:
    """If the aired title matches, no other orders are requested"""

    assert _only(_search(title, (1, 1))).id == PILOT
    assert tvdb.requests == [
        'search',
        f'series/{SERIES_ID}/extended',
        f'series/{SERIES_ID}/episodes/official',
        f'episodes/{PILOT}/extended',
    ]


def test_only_available_orders(tvdb: 'FakeTVDb') -> None:
    """Only orders that the series has, with the season, are requested"""

    tvdb.seasons = {
        order: SEASONS[order] for order in ('official', 'dvd', 'absolute')
    }

    # Absolute order only has season 1
    assert _only(_search('Local Ad', (4, 5))).id == LOCAL_AD
    assert tvdb.requested_orders() == {'official', 'dvd'}


def test_failed_order_is_skipped(tvdb: 'FakeTVDb') -> None:
    """If one order cannot be requested, the others are still compared"""

    tvdb.failing = 'episodes/dvd'

    # Regional order has the same episode
    assert _only(_search('Local Ad', (4, 5))).id == LOCAL_AD


def test_best_order_poor_match(
        tvdb: 'FakeTVDb',
        caplog: pytest.LogCaptureFixture,
) -> None:
    """The closest title is used, but a warning shows that it is not close"""

    episode = _only(_search('Zzz', (4, 5)))

    warnings = _messages(caplog, logging.WARNING)
    assert 'Zzz' in warnings
    assert episode.title in warnings


@pytest.mark.parametrize('order', [None, 'dvd'])
def test_episode_without_title(
        tvdb: 'FakeTVDb',
        monkeypatch: pytest.MonkeyPatch,
        order: str | None,
) -> None:
    """An episode that has no title on TVDb yet is not used"""

    monkeypatch.setitem(EPISODES, 1, (None, {'official': (9, 1)}))
    monkeypatch.setitem(EPISODES, 2, (None, {'dvd': (9, 1)}))

    assert _search('New Guys', (9, 1), order=order) == []


###############################################################################
# Nothing found, and errors (problems 6, 7, 8, 9 and 10)

@pytest.mark.parametrize('order', [None, 'official', 'dvd'])
def test_not_found(tvdb: 'FakeTVDb', order: str | None) -> None:
    """An episode that does not exist gives an empty list"""

    assert _search('Missing', (4, 99), order=order) == []


@pytest.mark.parametrize(
    'failing',
    [
        'login',
        'search',
        f'series/{SERIES_ID}/extended',
        'episodes/official',
        f'episodes/{PILOT}/extended',
    ],
)
def test_error_does_not_raise(tvdb: 'FakeTVDb', failing: str) -> None:
    """A failed login or request gives an empty list"""

    tvdb.failing = failing
    assert _search('Pilot', (1, 1), order='official') == []


def test_one_login(tvdb: 'FakeTVDb') -> None:
    """All objects share one login"""

    _search('Pilot', (1, 1), order='official')
    assert tvdb.logins == 1


def test_one_login_with_threads(
        tvdb: 'FakeTVDb',
        monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Threads that need a login at the same time still share one"""

    def slow_login(*args, **kwargs) -> 'FakeTVDb':
        Event().wait(0.05)
        return tvdb.login()

    monkeypatch.setattr(api.tvdb_api, 'TVDB', slow_login)
    with ThreadPoolExecutor(max_workers=4) as pool:
        clients = list(pool.map(lambda _: videotagger.TVDb().tvdb, range(4)))

    assert clients == [tvdb] * 4
    assert tvdb.logins == 1


def test_login_recovers(tvdb: 'FakeTVDb') -> None:
    """A failed login is not remembered"""

    tvdb.failing = 'login'
    assert _search('Pilot', (1, 1), order='official') == []

    tvdb.failing = None
    assert _only(_search('Pilot', (1, 1), order='official')).id == PILOT


@pytest.mark.parametrize('failing, logins', [(None, 2), ('login', 1)])
def test_old_login(
        tvdb: 'FakeTVDb',
        monkeypatch: pytest.MonkeyPatch,
        failing: str | None,
        logins: int,
) -> None:
    """An old login is replaced, but is still used if that fails"""

    assert videotagger.TVDb().tvdb is tvdb

    later = api.time.monotonic() + api.TVDB_LOGIN_LIFETIME + 1
    monkeypatch.setattr(api.time, 'monotonic', lambda: later)
    tvdb.failing = failing

    assert videotagger.TVDb().tvdb is tvdb
    assert tvdb.logins == logins


def test_movie_not_found(tvdb: 'FakeTVDb') -> None:
    """There is no metadata for a movie that does not exist"""

    assert videotagger.getMetaData(dbID='tvdb999') is None


def test_no_metadata_if_not_found(
        tvdb: 'FakeTVDb',
        tagged: list[dict],
) -> None:
    """Tags without a title are never written, even without a check first"""

    episode = TVDbEpisode(DBID, 4, 99)

    assert episode.metadata() is None
    assert not episode.write_tags('file.mkv')
    assert tagged == []


def test_episode_not_found_is_false(tvdb: 'FakeTVDb') -> None:
    """Code such as 'if metadata:' can tell if an episode was found"""

    assert TVDbEpisode(DBID, 1, 1)
    assert not TVDbEpisode(DBID, 4, 99)


def test_dvr_rename_not_found(tvdb: 'FakeTVDb', tmp_path: Path) -> None:
    """A recording is still renamed, using its own file name"""

    recording = tmp_path / f'{SERIES} (2005) - S04E99 - Missing.ts'
    recording.write_bytes(b'recording')

    new_file, metadata = plex_utils.plex_dvr_rename(str(recording))

    assert metadata is None
    assert Path(new_file).name.startswith('S04E99 - Missing')
    assert Path(new_file).read_bytes() == b'recording'


def test_tag_file_not_found(
        tvdb: 'FakeTVDb',
        tagged: list[dict],
        tmp_path: Path,
) -> None:
    """A file is not tagged if its episode is not found"""

    assert not cli.tag_file(_tag_args(tmp_path / 'S04E99 - Missing.mkv'))
    assert tagged == []


###############################################################################
# Lookup using a file name and series ID (decisions B, C and G)

def test_file_with_requested_order(tvdb: 'FakeTVDb') -> None:
    """The requested order is used, and the number in the name is kept"""

    episode = _from_file('S04E05 - Local Ad.mkv', order='dvd')

    assert episode.id == LOCAL_AD
    assert episode.get_basename() == 'S04E05 - Local Ad.{tvdb-73244}'


def test_file_with_dvd_order(tvdb: 'FakeTVDb') -> None:
    """The older keyword is the same as requesting DVD order"""

    assert _from_file('S04E05 - Local Ad.mkv', dvdOrder=True).id == LOCAL_AD


def test_file_without_title(tvdb: 'FakeTVDb') -> None:
    """MakeMKV files have only the ID and number, so the number is used"""

    name = f'{DBID}.S04E05.mkv'

    assert videotagger.getMetaData(name).id == LAUNCH_PARTY_1
    assert videotagger.getMetaData(name, order='dvd').id == LOCAL_AD


def test_file_series_not_found(tvdb: 'FakeTVDb') -> None:
    """There is no metadata if only the series cannot be found"""

    tvdb.failing = f'series/{SERIES_ID}/extended'
    assert _from_file('S01E01 - Pilot.mkv') is None


@pytest.mark.parametrize(
    'name',
    [
        pytest.param('S04E05 - Launch Party.mkv', id='wrong title'),
        pytest.param('S04E99 - Missing.mkv', id='not found'),
    ],
)
def test_file_no_match(tvdb: 'FakeTVDb', name: str) -> None:
    """There is no metadata if the requested order does not match the file"""

    assert _from_file(name, order='dvd') is None


def test_file_title_warning(
        tvdb: 'FakeTVDb',
        caplog: pytest.LogCaptureFixture,
) -> None:
    """With no order, use aired but warn if the title does not match"""

    episode = _from_file('S04E05 - Local Ad.mkv')

    assert episode.id == LAUNCH_PARTY_1
    warnings = _messages(caplog, logging.WARNING)
    assert 'Local Ad' in warnings
    assert 'Launch Party (1)' in warnings


###############################################################################
# Fixtures and stand-ins

class FakeTVDb:
    """
    Stand-in for the TVDb client

    Attributes:
        failing (str | None): Set to 'login' or part of a path to make it fail
        logins (int): Number of successful logins
        requests (list[str]): Path of every request, in the order made
        seasons (dict): Season numbers in each order that the series has

    """

    def __init__(self) -> None:
        self.failing: str | None = None
        self.logins = 0
        self.requests: list[str] = []
        self.seasons = dict(SEASONS)

    def login(self, *args, **kwargs) -> 'FakeTVDb':
        """Used in place of the TVDB class, which logs in when created"""

        if self.failing == 'login':
            raise Exception('Code:HTTP Error 401, fake failure')
        self.logins += 1
        return self

    @property
    def request(self) -> 'FakeTVDb':
        """The real client makes requests using this attribute"""

        return self

    def make_request(self, url: str) -> dict | list:
        """Reply to a request; the real client also raises ValueError"""

        parsed = urlparse(url)
        path = parsed.path.removeprefix('/v4/')
        query = {key: val[0] for key, val in parse_qs(parsed.query).items()}
        self.requests.append(path)

        if self.failing is not None and self.failing in path:
            raise ValueError(f'failed to get {url}\n  fake failure')

        match path.split('/'):
            case ['search']:
                return [{'name': SERIES, 'tvdb_id': str(SERIES_ID)}]
            case ['series', _, 'extended']:
                return self._series()
            case ['series', _, 'episodes', order]:
                number = (int(query['season']), int(query['episodeNumber']))
                return {'episodes': self._find(order, number)}
            case ['episodes', episode_id, 'extended']:
                return self._details(int(episode_id))
        raise ValueError(f'failed to get {url}\n  not in the fake TVDb')

    def requested_orders(self) -> set[str]:
        """Get every order that an episode was requested from"""

        prefix = f'series/{SERIES_ID}/episodes/'
        return {
            path.removeprefix(prefix)
            for path in self.requests
            if path.startswith(prefix)
        }

    def _series(self) -> dict:
        """Details of the series"""

        return {
            'id': SERIES_ID,
            'name': SERIES,
            'firstAired': '2005-03-24',
            'seasons': [
                {'number': number, 'type': _order_type(order)}
                for order, numbers in self.seasons.items()
                for number in numbers
            ],
            'seasonTypes': [_order_type(order) for order in self.seasons],
        }

    def _find(self, order: str, number: tuple[int, int]) -> list[dict]:
        """Basic details; an unknown order is an empty list, not an error"""

        return [
            {
                'id': episode_id,
                'name': title,
                'seasonNumber': number[0],
                'number': number[1],
                'seasons': None,
            }
            for episode_id, (title, numbers) in EPISODES.items()
            if order in self.seasons and numbers.get(order) == number
        ]

    def _details(self, episode_id: int) -> dict:
        """Full details; these have the aired number, whatever was requested"""

        title, numbers = EPISODES[episode_id]
        if 'official' in numbers:
            season, episode = numbers['official']
        else:
            season, episode = None, NOT_AIRED_NUMBER[episode_id]

        return {
            'id': episode_id,
            'name': title,
            'seasonNumber': season,
            'number': episode,
            'seasons': [
                {'number': number[0], 'type': _order_type(order)}
                for order, number in numbers.items()
            ],
            'characters': None,
        }


@pytest.fixture
def tvdb(monkeypatch: pytest.MonkeyPatch) -> FakeTVDb:
    """Replace the TVDb client, and skip the delay between search results"""

    fake = FakeTVDb()
    monkeypatch.setattr(api.tvdb_api, 'TVDB', fake.login)
    monkeypatch.setattr(videotagger.time, 'sleep', lambda _: None)

    # The login is shared, so would keep using the fake from another test
    monkeypatch.setattr(api.BaseAPI, '_tvdb_client', None)
    return fake


@pytest.fixture
def tagged(monkeypatch: pytest.MonkeyPatch) -> list[dict]:
    """Collect the tags that would be written, instead of writing them"""

    tags = []

    def write_tags(fpath: str, data: dict, **kwargs) -> bool:
        tags.append(data)
        return True

    monkeypatch.setattr(base_item, 'write_tags', write_tags)
    return tags


###############################################################################
# Helpers

def _search(
        title: str | None,
        number: tuple[int, int],
        **kwargs,
) -> list[TVDbEpisode]:
    """Search for an episode the way that the DVR converter does"""

    return videotagger.TVDb().search(
        title=SERIES,
        episode=title,
        seasonEp=number,
        **kwargs,
    )


def _from_file(name: str, **kwargs) -> TVDbEpisode | None:
    """Look up an episode the way that the tagging command does"""

    return videotagger.getMetaData(name, dbID=DBID, **kwargs)


def _tag_args(path: Path) -> Namespace:
    """Arguments for tagging a file, with no order requested"""

    return Namespace(
        path=str(path),
        dbID=DBID,
        season_episode=None,
        order=None,
        dvdOrder=False,
        rename=None,
    )


def _only(episodes: list[TVDbEpisode]) -> TVDbEpisode:
    """Get the only episode in the results"""

    assert isinstance(episodes, list)
    assert len(episodes) == 1
    return episodes[0]


def _number(episode: TVDbEpisode) -> tuple[int, int]:
    """Get the season and episode number"""

    return episode.season_number, episode.episode_number


def _label(season: int, episode: int) -> str:
    """Format a season and episode number, such as S01E05"""

    return f'S{season:02d}E{episode:02d}'


def _order_type(order: str) -> dict:
    """Describe an order the way that TVDb does"""

    name, alternate_name = ORDER_NAMES[order]
    return {
        'id': list(ORDER_NAMES).index(order) + 1,
        'type': order,
        'name': name,
        'alternateName': alternate_name,
    }


def _messages(caplog: pytest.LogCaptureFixture, level: int) -> str:
    """Get all of the messages logged at a level"""

    return '\n'.join(
        record.getMessage()
        for record in caplog.records
        if record.levelno == level
    )
