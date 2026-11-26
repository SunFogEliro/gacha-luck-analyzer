"""Form conversions shared by the desktop editor and its integration tests."""
from __future__ import annotations

from copy import deepcopy

from .catalog import scope_id
from .errors import InputError


def selected_characters(data: dict) -> list[dict]:
    used = {segment["banner_id"] for segment in data["plan"]}
    characters = {}
    for banner in data["banners"]:
        if banner["id"] in used:
            for character in banner.get("characters", []):
                characters[character["id"]] = character
    return [characters[key] for key in sorted(characters)]


def form_integer(text: str, name: str) -> int:
    text = text.strip()
    if not text or not text.isascii() or not text.isdigit():
        raise InputError(f"请明确填写{name}，使用非负整数。")
    return int(text)


def fresh_document(banner: dict) -> dict:
    from .catalog import empty_input
    data = empty_input(deepcopy(banner), banner["rule_snapshot_id"])
    # These missing values intentionally force an explicit initial-condition
    # choice. Clicking the UI's new-banner button supplies the zero values.
    data["initial"]["pity"][banner["type"]] = None
    state = data["initial"]["scopes"][scope_id(banner)]
    state["normal_count"] = None
    state["expedited_remaining"] = None
    if banner["type"] != "standard":
        state["guarantee_pending"] = None
    data["plan"][0]["count"] = 120 if banner["type"] != "standard" else 80
    return data
