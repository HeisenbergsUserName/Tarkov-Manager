"""Expose the CLI's public argument contract and construct argument vectors."""

from __future__ import annotations

import argparse
import math
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path

from tarkov_optimizer_cli.cli import build_parser

MODES = ("pve", "pvp", "pvps")
LOCALES = ("zh-CN", "en")
UPLOAD_FIELDS = frozenset(
    {
        ("data/refresh/catalog", "input_file"),
        ("data/refresh/economy", "input_file"),
        ("loadout/reprice", "manual_tree_file"),
        ("db/restore", "backup"),
    }
)


@dataclass(frozen=True, slots=True)
class Field:
    name: str
    flags: tuple[str, ...]
    help: str
    type: str
    positional: bool
    multiple: bool
    required: bool
    default: object
    choices: tuple[object, ...] | None
    upload: bool
    store_false: bool = False

    def public(self) -> dict[str, object]:
        return {
            "name": self.name,
            "flags": self.flags,
            "help": self.help,
            "type": self.type,
            "positional": self.positional,
            "multiple": self.multiple,
            "required": self.required,
            "default": self.default,
            "choices": self.choices,
            "upload": self.upload,
        }

    def option(self, value: object, resolve_upload: Callable[[str], str]) -> list[str]:
        if self.type == "boolean":
            if not isinstance(value, bool):
                raise ValueError(f"{self.name} requires a boolean")
            positive = next((flag for flag in self.flags if not flag.startswith("--no-")), self.flags[0])
            negative = next((flag for flag in self.flags if flag.startswith("--no-")), None)
            if negative is not None and negative != positive:
                return [positive if value else negative]
            return [self.flags[0]] if value != self.store_false else []
        if self.multiple:
            if not isinstance(value, list) or len(value) > 256:
                raise ValueError(f"{self.name} requires a list of up to 256 values")
            values = value
        else:
            values = [value]
        output = []
        for entry in values:
            text = self._scalar(entry, resolve_upload)
            output.append(text if self.positional else f"{self.flags[0]}={text}")
        return output

    def _scalar(self, value: object, resolve_upload: Callable[[str], str]) -> str:
        if self.upload and isinstance(value, dict) and set(value) == {"uploadId"}:
            upload_id = value["uploadId"]
            if not isinstance(upload_id, str):
                raise ValueError(f"{self.name} requires an upload ID")
            return resolve_upload(upload_id)
        if isinstance(value, str) and "\x00" not in value and len(value) <= 32768:
            return value
        if type(value) is int and self.type in {"integer", "number"}:
            return str(value)
        if isinstance(value, float) and self.type == "number" and math.isfinite(value):
            return str(value)
        raise ValueError(f"{self.name} has an invalid value")


@dataclass(frozen=True, slots=True)
class Command:
    path: tuple[str, ...]
    fields: dict[str, Field]
    mutex: tuple[dict[str, object], ...]

    def public(self) -> dict[str, object]:
        return {"fields": [field.public() for field in self.fields.values()], "mutex": self.mutex}

    def argv(
        self,
        db: Path,
        args: Mapping[str, object],
        locale: str,
        resolve_upload: Callable[[str], str],
    ) -> list[str]:
        if locale not in LOCALES:
            raise ValueError("Unsupported locale")
        if unknown := sorted(args.keys() - self.fields.keys()):
            raise ValueError(f"Unknown argument: {unknown[0]}")
        options: list[str] = []
        positionals: list[str] = []
        for name, field in self.fields.items():
            value = args.get(name)
            if value is None:
                continue
            (positionals if field.positional else options).extend(field.option(value, resolve_upload))
        return [
            "--format",
            "json",
            "--db",
            str(db),
            f"--locale={locale}",
            *self.path,
            *options,
            *(["--", *positionals] if positionals else []),
        ]


def _kind(action: argparse.Action) -> str:
    if action.nargs == 0:
        return "boolean"
    converter = getattr(action.type, "__name__", "")
    if action.type is Path or converter == "_path":
        return "path"
    if action.type is int or converter.endswith("_integer"):
        return "integer"
    return "number" if action.type is float else "string"


def _command(path: tuple[str, ...], parser: argparse.ArgumentParser) -> Command:
    fields: dict[str, Field] = {}
    actions = [action for action in parser._actions if action.help != argparse.SUPPRESS and action.dest != "help"]
    for action in actions:
        default = action.default
        name = action.dest
        if path[0] == "market" and name == "save_key":
            continue
        upload = ("/".join(path), name) in UPLOAD_FIELDS
        fields[name] = Field(
            name=name,
            flags=tuple(action.option_strings),
            help=action.help or "",
            type="path" if upload else _kind(action),
            positional=not action.option_strings,
            multiple=isinstance(action, argparse._AppendAction),
            required=action.required,
            default=default
            if isinstance(default, (str, int, float, bool, list)) and default != argparse.SUPPRESS
            else None,
            choices=None if action.choices is None else tuple(action.choices),
            upload=upload,
            store_false=isinstance(action, argparse._StoreFalseAction),
        )
    mutex = []
    for group in parser._mutually_exclusive_groups:
        members = [action.dest for action in group._group_actions if action in actions]
        if len(members) > 1:
            mutex.append({"fields": members, "required": group.required})
    return Command(path, fields, tuple(mutex))


def command_registry(locale: str = "zh-CN") -> dict[str, Command]:
    def visit(parser: argparse.ArgumentParser, path: tuple[str, ...]) -> None:
        # The browser acts on server-owned job IDs, never arbitrary local input files.
        if path in {("loadout", "save"), ("loadout", "export")}:
            return
        for action in parser._actions:
            if isinstance(action, argparse._SubParsersAction):
                for name, child in action.choices.items():
                    visit(child, (*path, name))
                return
        registry["/".join(path)] = _command(path, parser)

    registry: dict[str, Command] = {}
    visit(build_parser(locale=locale), ())
    return registry
