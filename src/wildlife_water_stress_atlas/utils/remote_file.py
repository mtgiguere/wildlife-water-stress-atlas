"""
remote_file.py

Reads single files out of a big zip on a web server, without downloading the zip.
"""

import io
import struct
import zipfile
import zlib

import requests

MAX_EXTRA_BYTES = 1024
_SESSION = requests.Session()  # one connection per server and thread, not one per request


def _get_range(url: str, first: int, last: int) -> requests.Response:
    # stream: a server that ignores the range must not send the whole file before we notice.
    response = _SESSION.get(url, headers={"Range": f"bytes={first}-{last}"}, timeout=60, stream=True)
    response.raise_for_status()
    if response.status_code != 206:
        response.close()
        raise OSError(f"{url} does not support range requests")
    return response


class RemoteFile(io.RawIOBase):
    """A file on a web server, read in pieces, so zipfile can open one member of a big zip."""

    def __init__(self, url: str):
        self.url = url
        self.position = 0
        self.size = int(_get_range(url, 0, 0).headers["Content-Range"].split("/")[1])

    def seekable(self) -> bool:
        return True

    def readable(self) -> bool:
        return True

    def tell(self) -> int:
        return self.position

    def seek(self, offset: int, whence: int = io.SEEK_SET) -> int:
        self.position = {io.SEEK_SET: 0, io.SEEK_CUR: self.position, io.SEEK_END: self.size}[whence] + offset
        return self.position

    def readinto(self, buffer) -> int:
        last = min(self.position + len(buffer), self.size) - 1
        if last < self.position:
            return 0
        data = _get_range(self.url, self.position, last).content
        buffer[: len(data)] = data
        self.position += len(data)
        return len(data)


def read_member(url: str, info: zipfile.ZipInfo) -> bytes:
    """
    One file from a remote zip, in one request. ZipFile reads one file at a time; this can
    run in several threads, which matters for hundreds of small files.

    Raises:
        zipfile.BadZipFile: if the contents do not match the zip's checksum.
    """
    # The file's own header (30 bytes, its name, then extras of unknown length) comes first.
    last = info.header_offset + 30 + len(info.orig_filename.encode()) + info.compress_size + MAX_EXTRA_BYTES
    part = _get_range(url, info.header_offset, last).content
    name_length, extra_length = struct.unpack("<HH", part[26:30])
    start = 30 + name_length + extra_length
    data = part[start : start + info.compress_size]
    if info.compress_type == zipfile.ZIP_DEFLATED:
        data = zlib.decompress(data, -zlib.MAX_WBITS)
    if zlib.crc32(data) != info.CRC:
        raise zipfile.BadZipFile(f"bad checksum for {info.filename}")
    return data
