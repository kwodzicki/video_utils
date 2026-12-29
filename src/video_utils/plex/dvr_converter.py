"""
Converter for Plex DVR recordings

Defines a class for re-encoding Plex DVR recordings so that
they are not as large as MPEG-TS files are not very efficient.

"""

import logging
import os

from ..utils import isRunning  # _sigintEvent, _sigtermEvent
from ..videoconverter import VideoConverter

from .plex_media_scanner import plex_media_scanner
from .utils import plex_dvr_rename


class DVRconverter(VideoConverter):
    """
    Combines VideoConverter and ComRemove

    Used for post-processing Plex DVR recordings

    """

    def __init__(
        self,
        logdir: str | None = None,
        lang: str | list[str] | None = None,
        destructive: bool = False,
        no_remove: bool = False,
        no_srt: bool = False,
        **kwargs,
    ):
        """
        Method to initialize class and superclasses along with a few attributes

        Arguments:
            None

        Keyword arguments:
            logdir (str) : Directory for any extra log files
            threads (int) : Number of threads to use for comskip and transcode
            cpulimit (int) : Percentage to limit cpu usage to
            lang (list): Language for audio/subtitles
            destructive (bool): If set, will cut commercials out of file.
                Note that commercial identification is NOT perfect, so this
                could lead to missing pieces of content.
                By default, will add chapters to output file marking
                commercial breaks. This enables easy skipping, and does
                not delete content if commercials misidentified.
                Chapters are also used if a hard link to the input file could
                not be created, as cutting would overwrite the original.
            no_remove (bool): If set, input file will NOT be deleted.
                By default, the input file is deleted, but only after a
                successful conversion.
            no_srt    (bool): If set, no SRT subtitle files created
            Any other keyword argument is ignored

        Returns:
            None

        """

        # Never let transcode() remove its input; the only place an original
        # recording may be deleted is at the end of the convert() method
        super().__init__(
            log_dir=logdir,
            in_place=True,
            lang=lang,
            remove=False,
            subfolder=False,
            srt=not no_srt,
            **kwargs,
        )

        self.destructive = destructive
        self.remove_original = not no_remove
        self.log = logging.getLogger(__name__)

    def convert(self, infile: str, section: str = 'TV Shows') -> tuple:
        """
        Method to actually post process Plex DVR files.

        This method does a few things:
            - Renames file to match convenction set by video_utils package
            - Attempts to remove commercials using comskip
            - Transcodes to h264

        The input file is deleted only if removal is enabled AND the converted
        file exists. If anything goes wrong, then the input file is kept.

        Arguments:
            infile (str) : Path to file to process

        Keyword Arguments:
            section (str): Name of Plex Media Server Library file is part of

        Returns:
            tuple: Success of the conversion (bool), and the path to the
                converted file (or None/False if there is no such file)

        """

        infile = os.path.realpath(infile)
        # Set infile class attribute; this will trigger mediainfo parsing
        self.infile = infile

        self.log.info('Input file: %s', infile)

        self.log.debug('Checking file integrity')
        # If is NOT a valid file; i.e., video stream size is larger than
        # file size OR the sizes could not be determined
        if not self.is_valid_file():
            self.log.error(
                'File determined to be invalid, keeping original: %s',
                infile,
            )
            return False, None

        # Try to rename the input file using standard convention and get
        # parsed file info; creates hard link to source file
        fname, metadata = plex_dvr_rename(infile)
        # if the rename fails
        if not fname:
            self.log.critical('Error renaming file: %s', infile)
            return False, None

        if not isRunning():
            return False, None

        # Cutting out commercials overwrites the file being processed. That is
        # fine for a hard link, but must never be done to the original
        chapters = not self.destructive
        if self.destructive and fname == infile:
            chapters = True
            if self.comdetect:
                self.log.warning(
                    'No hard link to work on; will mark commercials with '
                    'chapters instead of cutting them: %s',
                    infile,
                )

        out_file = self.transcode(
            fname,
            metadata=metadata,
            chapters=chapters,
        )

        # Remove the hard link, but NOT if the file was never renamed. Must
        # compare paths; os.path.samefile() is True for hard links
        if fname != infile:
            self._clean_up(fname)

        success = (
            self.transcode_status == 0
            and isinstance(out_file, str)
            and os.path.isfile(out_file)
        )

        if not isRunning():
            return success, out_file

        # Set arguments for PlexMediaScanner
        args = (section,)
        kwargs = {'path': os.path.dirname(infile)}
        plex_media_scanner(*args, **kwargs)

        if not success:
            self.log.error(
                'Failed to convert file (status: %s), keeping original: %s',
                self.transcode_status,
                infile,
            )
            return success, out_file

        if not self.remove_original:
            return success, out_file

        # Delete infile and rescan the directory so original file is removed
        # from Plex
        self._clean_up(infile)
        # If file still exists, don't want to run Plex Media Scanner for no
        # reason
        if not os.path.isfile(infile):
            self.log.debug('Original file removed, rescanning: %s', infile)
            plex_media_scanner(*args, **kwargs)

        return success, out_file
