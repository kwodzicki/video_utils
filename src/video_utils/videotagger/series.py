"""
Classes for Series objects

"""

import logging
import re

from .base_item import BaseItem
from .parsers import parse_info

# Episode orders on TVDb; official is the order that episodes aired in
TVDB_ORDERS = (
    'official',
    'dvd',
    'absolute',
    'alternate',
    'regional',
    'altdvd',
    'alttwo',
)


class BaseSeries(BaseItem):
    """
    Base class for TMDb and TVDb Series

    """

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._isSeries = True

    def __repr__(self):
        return f'<{self.__class__.__name__} ID: {self.id}; Title: {self}>'

    def __str__(self):
        try:
            out = f'{self.title} ({self.air_date.year})'
        except:
            out = self.title

        pid = self.getIDPlex()
        if pid is not None:
            return f'{out} {pid}'
        return out


class TMDbSeries(BaseSeries):
    """
    For TMDb Series objects

    """

    EXTRA = ['external_ids', 'content_ratings']

    def __init__(self, *args, **kwargs):
        """
        Arguments:
            seriesID: The series ID from themoviedb.com,
                not need if data keyword is used

        Keyword arguments:
            data: Series data returned by a search

        """

        super().__init__(*args, **kwargs)
        self._tmdb = True

        if self._data:
            self.URL = self.TMDb_URLSeries.format(self.id)
            json = self.getExtra(*self.EXTRA)
            if json:
                self._data.update(json)
            return

        if len(args) == 0:
            raise Exception("Must input series ID or use 'data' keyword")
        seriesID = args[0]
        if isinstance(seriesID, str):
            if not seriesID.startswith('tmdb'):
                raise Exception("TMDb series ID must start with 'tmdb'")
            seriesID = seriesID.replace('tmdb', '')
        self.URL = self.TMDb_URLSeries.format(seriesID)
        json = self._get_json(self.URL, append_to_response=self.EXTRA)
        if not json:
            return

        info = parse_info(json, imageURL=self.TMDb_URLImage)
        if info is not None:
            self._data.update(info)


class TVDbSeries(BaseSeries):
    """
    For TVDb Series objects

    """

    def __init__(self, *args, **kwargs):
        """
        Arguments:
            seriesID : The series ID from themoviedb.com,
                not need if data keyword is used

        Keyword arguments:
            data: Series data returned by a search

        """

        super().__init__(*args, **kwargs)
        self.__log = logging.getLogger(__name__)
        self._tmdb = False
        self.KWARGS = {'TVDb': True, 'imageURL': self.TVDb_URLImage}

        if len(self._data) != 0:
            return

        if len(args) == 0:
            raise Exception("Must input series ID or use 'data' keyword")

        seriesID = args[0]
        if isinstance(seriesID, str):
            if not seriesID.startswith('tvdb'):
                raise Exception("TVDb series ID must start with 'tvdb'")
            seriesID = seriesID.replace('tvdb', '')

        self.URL = self.TVDb_URLSeries.format(seriesID)
        json = self._get_json(f"{self.URL}/extended", short=False)
        if not isinstance(json, dict):
            return

        info = parse_info(json, **self.KWARGS)
        if info is None:
            return

        self._data.update(
            self.sort_series(info)
        )

    def orders(self, season: int) -> list[str]:
        """
        Get the episode orders that include a season

        Args:
            season (int): Season number

        Returns:
            list: Orders, sorted the same as TVDB_ORDERS

        """

        seasons = self.seasons or {}
        return [
            order for order in TVDB_ORDERS
            if any(ss['number'] == season for ss in seasons.get(order, []))
        ]

    def resolve_order(self, name: str) -> str:
        """
        Convert any name for an episode order to the name used in requests

        An order has up to three names on TVDb. For example, 'alttwo',
        'Alternate Order 2', and 'Superfan Order' are all the same order for
        The Office (US). Case and the word 'order' are ignored.

        Args:
            name (str): Any name for the order

        Returns:
            str: Name of the order to use in requests

        Raises:
            ValueError: If the name does not match exactly one of the orders
                that the series has

        """

        types = self._order_types()
        wanted = _short_order_name(name)
        if wanted in types:
            return wanted

        matches = [
            order for order, info in types.items()
            if wanted and wanted in (
                _short_order_name(info.get('name')),
                _short_order_name(info.get('alternateName')),
            )
        ]
        if len(matches) == 1:
            return matches[0]

        available = ', '.join(
            f"{order} ({info.get('alternateName') or info.get('name')})"
            for order, info in types.items()
        )
        raise ValueError(
            f"Order '{name}' does not match one order for {self}. "
            f"Available orders: {available}"
        )

    def find_episode(
            self,
            season: int,
            episode: int,
            order: str = 'official',
    ) -> dict | None:
        """
        Find an episode using its number in an episode order

        Args:
            season (int): Season number in the order
            episode (int): Episode number in the order
            order (str): Order to use; must be a name used in requests

        Returns:
            dict: Basic information for the episode, with the season and
                episode number in the order. None if not found

        """

        json = self._get_json(
            self.TVDb_URLEpisode.format(self.URL, order),
            season=season,
            episodeNumber=episode,
        )
        episodes = (json or {}).get('episodes') or []
        if len(episodes) == 1:
            return episodes[0]

        self.__log.debug(
            'Found %d episodes for S%02dE%02d in %s order',
            len(episodes),
            season,
            episode,
            order,
        )
        return None

    def _order_types(self) -> dict[str, dict]:
        """Get information, such as names, for each order of the series"""

        return {
            order: seasons[0]['type']
            for order, seasons in (self.seasons or {}).items()
            if order != 'max'
        }

    @staticmethod
    def sort_series(info: dict, key: str = 'seasons') -> dict:
        """
        Group the seasons of a series by episode order

        Args:
            info (dict): Series information
            key (str): Key in info for the list of seasons

        Returns:
            dict: Input, but with a dictionary for the seasons. This has the
                seasons in each order (e.g., 'dvd'), and 'max' for the most
                seasons in any order

        """

        if key not in info:
            return info

        nseasons = 0
        seasons = {}
        for ss in info[key]:
            ss_type = ss.get('type', {}).get('type', '')
            if ss_type not in seasons:
                seasons[ss_type] = [ss]
            else:
                seasons[ss_type].append(ss)

        for ss in seasons.values():
            if len(ss) > nseasons:
                nseasons = len(ss)

        seasons['max'] = nseasons
        info[key] = seasons

        return info


def _short_order_name(name: str | None) -> str:
    """Remove the word 'order' and extra spaces from a name; lower case"""

    return ' '.join(re.sub(r'\border\b', ' ', (name or '').lower()).split())
