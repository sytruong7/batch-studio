# Copyright (c) 2026 Meta-Xceed, Inc.
# SPDX-License-Identifier: Apache-2.0
"""Batch Studio (Python edition) - JSON and text I/O.

R: R/json.R. The R edition wrote its own JSON serialiser to reproduce
json.dumps(ensure_ascii=False); here it is json.dumps. Dicts must be built in
the same key order the R code builds its lists.
"""

from __future__ import annotations

import json
import os
import random
import shutil
from typing import Any


def to_json(payload: Any, pretty: bool = False) -> str:
    if pretty:
        return json.dumps(payload, indent=2, ensure_ascii=False)
    return json.dumps(payload, ensure_ascii=False)


def from_json(text: Any) -> Any:
    if isinstance(text, (bytes, bytearray)):
        text = decode_utf8(bytes(text))
    return json.loads(text)


def decode_utf8(raw: bytes, universal_newlines: bool = False) -> str:
    """R: bs_decode_utf8 - NUL bytes become '?', invalid UTF-8 becomes U+FFFD."""
    if not raw:
        return ""
    if b"\x00" in raw:
        raw = raw.replace(b"\x00", b"?")
    text = raw.decode("utf-8", errors="replace")
    if universal_newlines and "\r" in text:
        text = text.replace("\r\n", "\n").replace("\r", "\n")
    return text


def read_text(path: str, universal_newlines: bool = False) -> str:
    with open(path, "rb") as handle:
        return decode_utf8(handle.read(), universal_newlines)


def write_text(path: str, text: str) -> str:
    with open(path, "wb") as handle:
        handle.write(text.encode("utf-8"))
    return path


def write_json_atomic(path: str, payload: Any, pretty: bool = True) -> str:
    """<name>.<pid>.<rand>.tmp, then rename; copy when rename fails (R: bs_write_json_atomic)."""
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = f"{path}.{os.getpid()}.{random.getrandbits(31):08x}.tmp"
    write_text(tmp, to_json(payload, pretty=pretty))
    try:
        os.replace(tmp, path)
    except OSError:
        try:
            shutil.copyfile(tmp, path)
        except OSError:
            raise OSError(f"could not write {path}") from None
        finally:
            try:
                os.remove(tmp)
            except OSError:
                pass
    return path
