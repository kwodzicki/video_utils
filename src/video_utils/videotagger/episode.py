"""
Classes for episode information

"""

import logging
import os
from difflib import SequenceMatcher

from .base_item import BaseItem
from .series import TMDbSeries, TVDbSeries
from .parsers import parse_info
from .utils import replace_chars

SEFMT = 'S{:02d}E{:02d} - {}'

# How similar titles must be to be the same; from zero (0) to one (1)
MIN_SIMILARITY = 0.8


def get_basename(
    seasonNum: int,
    episodeNum: int,
    title: str,
    ID: str = '',
    **kwargs,
) -> str:
    """
    Helper function for getting basename

    This function is used for generating basenames from both TMDbEpisode
    and TVDbEpisode so that names can be truncated to 50 characters
    and invalid characters can be replaced

    Arguments:
        seasonNum (int): Episode season number
        episodeNum (int): Episode number
        title (str): Episode title

    Keyword arguments:
        ID (str): Series ID
        **kwargs: Passed to the
            :meth:`video_utils.videotagger.utils.replace_chars` function

    Returns:
        str: Episode base name

    """

    basename = SEFMT.format(seasonNum, episodeNum, title)
    basename, ID = replace_chars(basename, ID, **kwargs)
    return f'{basename:.50}.{ID}'


def to_list(arg) -> list:
    """
    Convert variable to a list

    Arguments:
        arg (?) : convert argument to a list

    """

    if isinstance(arg, tuple):
        return list(arg)
    if not isinstance(arg, list):
        return [arg]
    return arg


class BaseEpisode(BaseItem):
    """
    Base object for episode information from TMDb or TVDb

    Provides methods that are used in both TMDbEpisode and TVDbEpisode
    objects for cleaner code.

    """

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._isEpisode = True

    def __str__(self):
        return SEFMT.format(
            self.season_number,
            self.episode_number,
            self.title,
        )

    def __repr__(self):
        return f'<{self.__class__.__name__} ID: {self.id}; Title: {self}>'

    def get_basename(self, **kwargs) -> str:
        """
        Get file name in semi-Plex convention

        This method returns file name in semi-Plex convention for
        the given episode based on season/episode number and name.
        The series ID from whichever database the metadata were
        obtained is included.
        Note that the series name is NOT included.

        Example:

            >>> ep = Episode.TVDbEpisode(269782, 1, 1)
            >>> print(ep.get_basename())
            'S01E01 - Pilot.tvdb269782'

        Arguments:
            None

        Keyword arguments:
            **kwargs: Any accepted, all ignored

        Returns:
            str: File name in semi-Plex convention

        """

        ID = self.Series.getIDPlex()
        title = self.title.replace('.', '_')
        return get_basename(
            self.season_number,
            self.episode_number,
            title,
            ID,
            **kwargs,
        )

    def get_dirname(self, root: str = '') -> str:
        """
        Get directory structure in Plex convention

        This method returns directory structure in the Plex convention for
        the given episode based on series name and season.

        Example:

            >>> ep = Episode.TVDbEpisode(269782, 1, 1)
            >>> print(ep.get_dirname())
            'TV Shows/Friends with Better Lives (2014)/Season 01'

        Arguments:
            None

        Keyword arguments:
            root (str): Root directory, is prepended to path

        Returns:
            str: Directory structure in Plex convention

        """

        series = replace_chars(str(self.Series))
        season = f'Season {self.season_number:02d}'
        return os.path.join(root, 'TV Shows', series, season)


class TMDbEpisode(BaseEpisode):
    """Object for episode information from TMDb"""

    EXTRA = ['external_ids', 'credits']

    def __init__(self, *args, **kwargs):
        """
        Arguments:
            seriesID (int, TMDbSeries): The series ID from themoviedb.com,
                OR a Series object.
            seasonNum (int): Season number of episode
            episodeNum (int): Episode number of episode

        Keyword arguments:
            **kwargs: Various, none used

        """

        super().__init__(*args, **kwargs)

        if not self._data:
            if len(args) < 3:
                raise Exception(
                    "Must input series ID or object and season and "
                    "episode number"
                )
            if isinstance(args[0], TMDbSeries):
                self.Series = args[0]
            else:
                self.Series = TMDbSeries(args[0])

            self.URL = self.TMDb_URLEpisode.format(self.Series.id, *args[1:3])
            json = self._get_json(self.URL, append_to_response=self.EXTRA)
            if json:
                info = parse_info(json, imageURL=self.TMDb_URLImage)
                if info is not None:
                    self._data.update(info)
        else:
            self.URL = self.TMDb_URLEpisode.format(
                self.Series.id,
                self.season_number,
                self.episode_number,
            )
            json = self.getExtra(*self.EXTRA)
            if json:
                info = parse_info(json, imageURL=self.TMDb_URLImage)
                if info is not None:
                    self._data.update(info)


class TVDbEpisode(BaseEpisode):
    """Object for episode information from TVDb"""

    def __init__(
            self,
            *args,
            order: str | None = None,
            file_title: str | None = None,
            dvdOrder: bool = False,
            basic: dict | None = None,
            **kwargs,
    ):
        """
        If an order is requested, then the episode must be in that order and
        must match the title from the file name (if there is one). Otherwise,
        no information is loaded and the object is False.

        Arguments:
            seriesID (int, TVDbSeries): The series ID from themoviedb.com,
                OR a Series object.
            seasonNum (int): Season number of episode
            episodeNum (int): Episode number of episode

        Keyword arguments:
            order (str): Any name for the TVDb episode order that the season
                and episode number are from. Default is aired order.
            file_title (str): Episode title from the file name; used to check
                that the correct episode was found.
            dvdOrder (bool): Same as using order='dvd'; ignored if order is
                set.
            basic (dict): Basic information from TVDbSeries.find_episode(), if
                the episode was already found. It is not checked again.
            **kwargs: Various, none used

        """

        super().__init__(*args, **kwargs)
        self.__log = logging.getLogger(__name__)
        self.KWARGS = {
            'TVDb': True,
            'imageURL': self.TVDb_URLImage,
        }

        if self._data:
            return

        if len(args) < 3:
            raise Exception(
                "Must input series ID or object and season and episode number",
            )

        self.Series = (
            args[0]
            if isinstance(args[0], TVDbSeries) else
            TVDbSeries(args[0])
        )
        if not self.Series:
            self.__log.error('Series not found: %s', self.Series.URL)
            return

        if order is None and dvdOrder:
            order = 'dvd'

        if basic is None:
            basic = self._find(int(args[1]), int(args[2]), order, file_title)
        if basic is None:
            return

        self.URL = self.TVDb_URLEpisode.format(self.TVDb_URLBase, basic['id'])
        details = self._get_json(f"{self.URL}/extended")
        if details is None:
            self.__log.error("Failed to get episode information")
            return

        if order is not None or not _in_aired_order(details):
            # A lookup by ID ignores the order. It gives the aired numbers, or
            # no season at all if the episode is not in aired order, so use
            # the numbers from the order where it was found.
            details['seasonNumber'] = basic['seasonNumber']
            details['number'] = basic['number']

        info = parse_info(details, **self.KWARGS)
        if info is None:
            return

        self._data.update(info)

    def _find(
            self,
            season: int,
            episode: int,
            order: str | None,
            file_title: str | None,
    ) -> dict | None:
        """
        Find the episode, and check its title against the file name

        Args:
            season (int): Season number in the order
            episode (int): Episode number in the order
            order (str): Any name for the order that was requested. None if
                not requested, which uses aired order and allows any title
            file_title (str): Episode title from the file name, if any

        Returns:
            dict: Basic information for the episode. None if not found, or if
                the title does not match in an order that was requested

        """

        requested = order is not None
        if requested:
            try:
                order = self.Series.resolve_order(order)
            except ValueError as err:
                self.__log.error('%s', err)
                return None
        else:
            order = 'official'

        number = f'S{season:02d}E{episode:02d}'
        basic = self.Series.find_episode(season, episode, order)
        if basic is None:
            self.__log.error('No %s found in %s order!', number, order)
            return None

        if not file_title:
            if requested:
                self.__log.warning(
                    'No title in file name to check, assuming %s in %s order '
                    'is correct: %s',
                    number,
                    order,
                    basic['name'],
                )
            return basic

        similarity = title_similarity(
            file_title,
            basic['name'],
            truncate=requested,
        )
        if similarity >= MIN_SIMILARITY:
            return basic

        self.__log.log(
            logging.ERROR if requested else logging.WARNING,
            "Title in file name does not match %s in %s order: '%s' vs. '%s'",
            number,
            order,
            file_title,
            basic['name'],
        )
        return None if requested else basic


def title_similarity(
        file_title: str,
        title: str | None,
        truncate: bool = False,
) -> float:
    """
    Compare the episode title in a file name to the one from a database

    Differences in case, spaces, and characters that are not allowed in file
    names are ignored.

    Args:
        file_title (str): Title from the file name
        title (str): Title from the database
        truncate (bool): Set to cut the database title to the length of the
            title in the file name, as titles in file names can be shortened

    Returns:
        float: Similarity, from zero (0) to one (1)

    """

    file_title = _clean_title(file_title)
    title = _clean_title(title)
    if truncate:
        title = title[:len(file_title)]
    return SequenceMatcher(None, file_title, title).ratio()


def _in_aired_order(details: dict) -> bool:
    """Check if the full details of an episode have aired order"""

    return any(
        season['type']['type'] == 'official'
        for season in details.get('seasons') or []
    )


def _clean_title(title: str | None) -> str:
    """Make the same changes to a title as when it is used in a file name"""

    # An episode on TVDb may not have a title yet
    title = replace_chars((title or '').replace('.', '_'))
    return ' '.join(title.lower().split())
