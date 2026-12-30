"""
Base API class for TVDb and TMDb

"""

import logging
import json
import time
from threading import Lock
from urllib.parse import urlencode

import requests
import tvdb_v4_official as tvdb_api

from .keys import Keys
from .utils import convert_date

IMAGE_KEYS = [
    '_path',
    'poster',
    'poster_path',
    'banner',
    'fanart',
    'filename',
    'image',
]

# Timeout for requests; in seconds
KEYS = Keys()

# How long to use a TVDb login for before getting a new one; in seconds. They
# last for one month, but a watchdog can run for longer than that
TVDB_LOGIN_LIFETIME = 7 * 24 * 60 * 60


class BaseAPI:
    """BaseAPI class for interacting with TMDb and TVDb APIs"""

    TMDb_URLBase = 'https://api.themoviedb.org/3'
    TMDb_URLSearch = f'{TMDb_URLBase}/search/multi'
    TMDb_URLFind = f'{TMDb_URLBase}/find/{{}}'
    TMDb_URLMovie = f'{TMDb_URLBase}/movie/{{}}'
    TMDb_URLSeries = f'{TMDb_URLBase}/tv/{{}}'
    TMDb_URLSeason = f'{TMDb_URLSeries}/season/{{}}'
    TMDb_URLEpisode = f'{TMDb_URLSeason}/episode/{{}}'
    TMDb_URLPerson = f'{TMDb_URLBase}/person/{{}}'
    TMDb_URLImage = 'https://image.tmdb.org/t/p/original/{}'

    TVDb_URLBase = tvdb_api.Url().base_url.rstrip('/')
    TVDb_URLSearch = f'{TVDb_URLBase}/search'
    TVDb_URLMovie = f'{TVDb_URLBase}/movies/{{}}'
    TVDb_URLSeries = f'{TVDb_URLBase}/series/{{}}'
    TVDb_URLEpisode = '{}/episodes/{}'
    TVDb_URLImage = f'{TVDb_URLBase}/artwork/{{}}'

    TIMEOUT = 600.0

    # One TVDb login is shared by all objects; use the tvdb property to get it
    _tvdb_lock = Lock()
    _tvdb_client = None
    _tvdb_login_time = 0.0

    def __init__(self, *args, **kwargs):
        """
        Arguments:
          *args: Various, None used

        Keywords arguments:
          **kwargs: Various, None used

        """

        self.__log = logging.getLogger(__name__)

    @property
    def tvdb(self) -> tvdb_api.TVDB | None:
        """
        TVDb client that is shared by all objects

        Logs in if needed. A failed login is not remembered, so the next
        request will try again. If it was an attempt to replace an old login,
        then the old one is still used.

        Returns:
            TVDb client, or None if have never been able to log in

        """

        with BaseAPI._tvdb_lock:
            age = time.monotonic() - BaseAPI._tvdb_login_time
            if BaseAPI._tvdb_client is None or age > TVDB_LOGIN_LIFETIME:
                try:
                    BaseAPI._tvdb_client = tvdb_api.TVDB(
                        getattr(KEYS, 'TVDb_API_KEY', ''),
                        pin=getattr(KEYS, 'TVDb_API_PIN', ''),
                    )
                except Exception as err:
                    self.__log.error("Failed to log into TVDb: %s", err)
                else:
                    BaseAPI._tvdb_login_time = time.monotonic()

            return BaseAPI._tvdb_client

    def _get_request(self, url, **params):
        """
        Method to issue requests.get()

        Arguments:
            url (str): URL for request

        Keyword arguments:
            **kwargs: All keywords are sent to params keyword of requests.get()

        Returns:
            requests Response object

        """

        if self.TMDb_URLBase in url:
            return self._get_request_tmdb(url, params)

        if self.TVDb_URLBase in url:
            return self._get_request_tvdb(url, params)

        raise Exception('Invalid URL!')

    def _get_request_tmdb(self, url, params):

        kwargs = {'params': params}
        if 'api_key' not in kwargs['params']:
            if not KEYS.TMDb_API_KEY:
                raise Exception('TMDb API Key is not set!')
            kwargs['params']['api_key'] = KEYS.TMDb_API_KEY

        try:
            resp = requests.get(url, timeout=self.TIMEOUT, **kwargs)
        except Exception as error:
            self.__log.warning('Request failed: %s', error)
            return None

        if resp.ok:
            return resp

        kwargs.pop('headers', None)
        self.__log.warning(
            'Request is not okay: %s; %s; %s',
            url,
            kwargs,
            resp,
        )
        return self._close_request(resp)

    def _get_request_tvdb(self, url: str, params: dict) -> dict | list | None:
        """
        Request data from TVDb

        Args:
            url (str): URL for request
            params (dict): Parameters to add to the URL

        Returns:
            Data from TVDb, or None if the login or request failed

        """

        client = self.tvdb
        if client is None:
            return None

        url = url + "?" + urlencode(params)
        try:
            return client.request.make_request(url)
        except Exception as error:
            self.__log.warning('Request failed: %s', error)
            return None

    def _close_request(self, resp):
        """
        Method to close Response object

        Arguments:
            resp   : Response object

        Keyword arguments:
            None

        Returns:
            None

        """

        try:
            resp.close()
        except:
            pass

    def _get_json(self, url, **kwargs):
        """
        Method to try to get JSON data from request

        Arguments:
            url (str): URL for request

        Keyword arguments:
            **kwargs: All accepted by requests.get()

        Returns:
            JSON data if success, else, None

        """

        # Key to check
        key = 'append_to_response'
        if key in kwargs:
            # If value under key is tuple or list, join using comma
            if isinstance(kwargs[key], (list, tuple)):
                kwargs[key] = ','.join(kwargs[key])

        resp = self._get_request(url, **kwargs)
        if resp is None:
            return None

        if isinstance(resp, (list, dict)):
            json_data = resp
        else:
            try:
                json_data = resp.json()
            except Exception as error:
                self.__log.error('Failed to get JSON data : %s', error)
                return None
            finally:
                resp = self._close_request(resp)

        return convert_date(json_data)
