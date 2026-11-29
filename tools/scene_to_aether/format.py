"""Shared TOML and filename primitives for scene and material converters."""

from __future__ import annotations

import json
import math
import re
import struct
from collections.abc import Iterable
from pathlib import Path


class ConversionError(RuntimeError):
    """A source cannot be represented without changing its meaning."""


class TomlFloat:
    """A float already reduced to its shortest round-tripping TOML spelling."""

    def __init__(self, text: str) -> None:
        self.text = text


def quote(value: str) -> str:
    return json.dumps(value)


def single_precision_text(value: float) -> TomlFloat:
    packed = struct.pack("<f", value)
    candidates = [f"{value:.1f}"] if float(value).is_integer() and abs(value) < 1.0e15 else []
    candidates += [f"{value:.{digits}g}" for digits in range(1, 10)]
    for text in candidates:
        if struct.pack("<f", float(text)) == packed:
            if "e" not in text and "." not in text:
                text += ".0"
            return TomlFloat(text)
    return TomlFloat(repr(value))


def format_value(value: object) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, TomlFloat):
        return value.text
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ConversionError("TOML cannot carry a non-finite scene value")
        return repr(value)
    if isinstance(value, (str, Path)):
        return quote(str(value))
    if isinstance(value, dict):
        return "{ " + ", ".join(f"{key} = {format_value(v)}" for key, v in value.items()) + " }"
    if isinstance(value, Iterable):
        return "[" + ", ".join(format_value(item) for item in value) + "]"
    raise TypeError(f"Unsupported TOML value: {type(value)!r}")


def sanitize_filename(name: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_.-]+", "_", name).strip("._")
    return cleaned or "object"


def unique_name(name: str, used: set[str]) -> str:
    base = sanitize_filename(name)
    candidate = base
    suffix = 1
    while candidate in used:
        suffix += 1
        candidate = f"{base}_{suffix}"
    used.add(candidate)
    return candidate


def scene_stem(path: Path) -> str:
    return path.name[: -len(".scene.toml")] if path.name.endswith(".scene.toml") else path.stem


def camera_path(scene_path: Path) -> Path:
    return scene_path.with_name(f"{scene_stem(scene_path)}.camera.toml")


def write_toml(path: Path, lines: list[str]) -> None:
    path.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8", newline="\n")
