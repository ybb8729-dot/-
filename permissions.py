"""مصدر موحد لصلاحيات المطورين في YAMATO."""
from __future__ import annotations
import os
from telegram import User


def _ids(name: str) -> set[int]:
    raw = os.getenv(name, "")
    result: set[int] = set()
    for value in raw.replace(";", ",").split(","):
        value = value.strip()
        if value.isdigit():
            result.add(int(value))
    return result


def developer_ids() -> set[int]:
    return _ids("PRIMARY_DEV_IDS") | _ids("DEV_IDS") | _ids("SECONDARY_DEV_IDS") | _ids("PRIMARY_DEV_ID")


def is_primary_dev(user: User | None) -> bool:
    if user is None:
        return False
    ids = _ids("PRIMARY_DEV_IDS") | _ids("DEV_IDS") | _ids("PRIMARY_DEV_ID")
    username = os.getenv("PRIMARY_DEV_USERNAME", "rvvvrvvv").strip().lstrip("@").lower()
    if ids:
        return user.id in ids
    return bool(username and (user.username or "").lower() == username)


def is_secondary_dev(user: User | None) -> bool:
    return bool(user and user.id in _ids("SECONDARY_DEV_IDS"))


def is_developer(user: User | None) -> bool:
    return is_primary_dev(user) or is_secondary_dev(user)
