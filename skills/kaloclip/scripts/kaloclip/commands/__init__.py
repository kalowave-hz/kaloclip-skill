"""Command registry: every module contributes Command objects."""

from __future__ import annotations

from ..core import Command
from . import assets, characters, creation, ledger, meta, remake, tiktok

COMMANDS: list[Command] = []
for _mod in (assets, characters, creation, ledger, remake, tiktok, meta):
    COMMANDS.extend(_mod.COMMANDS)

# noun -> default subcommand when invoked bare
DEFAULT_SUB = {"config": "show", "job": "get", "credit": "balance", "asset": "list", "character": "list", "voice": "list", "tiktok": "accounts"}

ALIASES = {
    "assets": "asset",
    "characters": "character",
    "voices": "voice",
    "credits": "credit",
    "images": "image",
    "products": "product",
    "scripts": "script",
    "videos": "video",
    "jobs": "job",
    "remakes": "remake",
}
