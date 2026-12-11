"""Logos of presets (PLAN.md section 6.2): ``logo.svg`` or ``logo.png`` beside ``preset.yml``.

A logo is an untrusted file. Its content decides what it is, never its name, and both its size
and a PNG's dimensions are capped. An SVG may still hold scripts: the UI shows logos only through
``<img>``, where none runs, and ``HEADERS`` stop them when the file is opened directly.
"""

from __future__ import annotations

import struct
import zlib
from pathlib import Path
from typing import Literal
from xml.parsers import expat

LogoKind = Literal["svg", "png"]

MAX_LOGO_BYTES = 512 * 1024
MAX_PNG_SIDE = 2048
MEDIA_TYPES: dict[LogoKind, str] = {"svg": "image/svg+xml", "png": "image/png"}
HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; sandbox",
}

_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


class BadLogo(ValueError):
    """The file is not a logo the dashboard takes."""


def logo_kind(data: bytes) -> LogoKind:
    """What the file is, by its content; raises ``BadLogo`` for anything but a PNG or SVG."""
    if len(data) > MAX_LOGO_BYTES:
        raise BadLogo(f"the logo is larger than {MAX_LOGO_BYTES // 1024} KiB")
    if data.startswith(_PNG_SIGNATURE):
        _check_png(data)
        return "png"
    _check_svg(data)
    return "svg"


def _check_png(data: bytes) -> None:
    """Walk the chunks: header first, checksums right, nothing after the end."""
    broken = BadLogo("the logo is a damaged PNG")
    position, first = len(_PNG_SIGNATURE), True
    while True:
        head = data[position : position + 8]
        if len(head) < 8:
            raise broken
        length, kind = struct.unpack(">I4s", head)
        end = position + 12 + length
        if end > len(data):
            raise broken
        body = data[position + 8 : end - 4]
        if zlib.crc32(kind + body) != int.from_bytes(data[end - 4 : end], "big"):
            raise broken
        if first != (kind == b"IHDR") or (first and length != 13):
            raise broken
        if first:
            width, height = struct.unpack(">II", body[:8])
            if not (0 < width <= MAX_PNG_SIDE and 0 < height <= MAX_PNG_SIDE):
                raise BadLogo(f"the logo is larger than {MAX_PNG_SIDE} x {MAX_PNG_SIDE} pixels")
        first, position = False, end
        if kind == b"IEND":
            if end != len(data):
                raise broken
            return


def _check_svg(data: bytes) -> None:
    """Well-formed XML with an ``<svg>`` root and no entities (they can blow up or read files)."""
    root: list[str] = []

    def element(name: str, _attributes: dict[str, str]) -> None:
        if not root:
            root.append(name)
            if name != "http://www.w3.org/2000/svg svg":
                raise BadLogo("the logo is neither a PNG nor an SVG")

    def entity(*_: object) -> None:
        raise BadLogo("the logo is an SVG with entity declarations, which are not allowed")

    parser = expat.ParserCreate(namespace_separator=" ")
    parser.StartElementHandler = element
    parser.EntityDeclHandler = entity
    try:
        parser.Parse(data, True)
    except BadLogo:
        raise
    except (expat.ExpatError, LookupError, ValueError):
        message = "a damaged SVG" if root else "neither a PNG nor an SVG"
        raise BadLogo(f"the logo is {message}") from None


def logo_file(directory: Path) -> Path | None:
    """The logo of a preset directory, unchecked."""
    for kind in MEDIA_TYPES:
        path = directory / f"logo.{kind}"
        if path.is_file():
            return path
    return None


def read_logo(path: Path) -> tuple[bytes, str]:
    """``(content, media type)``. Checked again: a user may put any file there by hand."""
    with path.open("rb") as handle:
        data = handle.read(MAX_LOGO_BYTES + 1)
    return data, MEDIA_TYPES[logo_kind(data)]
