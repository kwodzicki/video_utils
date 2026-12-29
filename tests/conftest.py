"""
Shared setup for the test suite

Nothing in this suite uses the network, Plex, or real video files. External
programs are replaced with stand-ins, and "recordings" are small dummy files.

"""

import atexit
import os
import shutil
import signal
import socket
import tempfile

import pytest

# Importing video_utils can create ~/.video_utils.yml, so HOME must point to a
# temporary directory BEFORE the package is imported below.
_HOME = tempfile.mkdtemp(prefix='video_utils_tests_')
atexit.register(shutil.rmtree, _HOME, ignore_errors=True)
os.environ['HOME'] = _HOME

_HANDLERS = {
    sig: signal.getsignal(sig) for sig in (signal.SIGINT, signal.SIGTERM)
}

import video_utils  # noqa: E402, F401

# The package replaces the signal handlers on import; put the originals back so
# that Ctrl-C still stops the tests.
for _sig, _handler in _HANDLERS.items():
    signal.signal(_sig, _handler)


@pytest.fixture(autouse=True)
def no_network(monkeypatch: pytest.MonkeyPatch) -> None:
    """Fail loudly if any test tries to open a network connection"""

    def refuse(*args, **kwargs) -> None:
        raise RuntimeError('Tests must not use the network!')

    monkeypatch.setattr(socket.socket, 'connect', refuse)
