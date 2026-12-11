"""Boss category inference, difficulty parsing, and stage item-slot heuristics."""

from __future__ import annotations

from typing import Any


def infer_boss_categories_from_name(name: str) -> list[str]:
    """Infers canonical Dokkan categories from a boss character's name when not explicitly returned by API."""
    if not name:
        return []
    n = name.lower()
    cats: set[str] = set()

    # Pure Saiyans / Hybrid Saiyans
    saiyan_names = (
        "goku",
        "vegeta",
        "broly",
        "turles",
        "raditz",
        "nappa",
        "bardock",
        "paragus",
        "cabba",
        "caulifla",
        "kale",
        "kefla",
    )
    hybrid_names = ("gohan", "goten", "trunks", "pan", "bulli", "bra", "goku jr", "vegeta jr")
    if (
        any(k in n for k in saiyan_names)
        and not any(k in n for k in hybrid_names)
        and "goku black" not in n
        and "cell" not in n
    ):
        cats.add("Pure Saiyans")
    if any(k in n for k in hybrid_names):
        cats.add("Hybrid Saiyans")

    # Movie Bosses
    if any(
        k in n
        for k in (
            "broly",
            "cooler",
            "metal cooler",
            "janemba",
            "turles",
            "lord slug",
            "slug",
            "hirudegarn",
            "android 13",
            "android 14",
            "android 15",
            "fusion android 13",
            "garlic jr",
            "wheelo",
            "dr. wheelo",
            "bio-broly",
            "hatchiyack",
            "tapion",
        )
    ):
        cats.add("Movie Bosses")
    # Beerus & Whis from Z movies
    if "beerus" in n or "whis" in n:
        cats.add("Movie Bosses")
        cats.add("Realm of Gods")
        cats.add("Super Bosses")
    if "golden frieza" in n and not ("angel" in n or "tournament" in n or "universe" in n):
        cats.add("Movie Bosses")

    # Future Saga / Goku Black / Zamasu
    if "goku black" in n or "zamasu" in n:
        cats.update(
            [
                "Future Saga",
                "Realm of Gods",
                "Super Bosses",
                "Worldwide Chaos",
                "Time Travelers",
                "Inhuman Deeds",
            ]
        )
        if "fused" in n or "potara" in n or "fusion" in n:
            cats.add("Potara")

    # Universe Survival Saga / Universe 11
    if "toppo" in n:
        cats.update(
            [
                "Universe Survival Saga",
                "Realm of Gods",
                "Universe 11",
                "Defenders of Justice",
                "Special Pose",
                "Super Bosses",
            ]
        )
    if "jiren" in n:
        cats.update(
            [
                "Universe Survival Saga",
                "Realm of Gods",
                "Universe 11",
                "Defenders of Justice",
                "Super Bosses",
            ]
        )
    if "dyspo" in n:
        cats.update(
            [
                "Universe Survival Saga",
                "Universe 11",
                "Defenders of Justice",
                "Special Pose",
                "Super Bosses",
            ]
        )
    if "hit" in n:
        cats.update(
            ["Universe Survival Saga", "Universe 6", "Space-Traveling Warriors", "Super Bosses"]
        )
    if any(k in n for k in ("caulifla", "kale", "kefla", "cabba")):
        cats.update(["Universe Survival Saga", "Universe 6", "Pure Saiyans"])

    # Androids / Cell Saga
    if "cell" in n and "cell jr" not in n:
        cats.update(
            [
                "Androids/Cell Saga",
                "Androids",
                "Target: Goku",
                "Artificial Life Forms",
                "Time Travelers",
                "Power Absorption",
                "Sworn Enemies",
            ]
        )
    elif "cell jr" in n:
        cats.update(["Androids/Cell Saga", "Artificial Life Forms", "Sworn Enemies"])
    if any(
        k in n
        for k in ("android 16", "android 17", "android 18", "android 19", "android 20", "dr. gero")
    ):
        cats.update(["Androids", "Target: Goku"])

    # Majin Buu Saga / Buu
    if (
        "buu" in n
        or "majin buu" in n
        or "kid buu" in n
        or "super buu" in n
        or "buuhan" in n
        or "buutenks" in n
    ):
        cats.update(
            [
                "Majin Buu Saga",
                "Majin Power",
                "Sworn Enemies",
                "Artificial Life Forms",
                "Power Absorption",
            ]
        )

    # Wicked Bloodline / Frieza / Cooler
    if any(k in n for k in ("frieza", "cooler", "cold", "king cold", "chilled")):
        cats.update(["Wicked Bloodline", "Space-Traveling Warriors", "Terrifying Conquerors"])
        if "frieza" in n:
            cats.add("Sworn Enemies")

    # GT Bosses
    if any(
        k in n
        for k in (
            "omega shenron",
            "syn shenron",
            "eis shenron",
            "nuova shenron",
            "shadow dragon",
            "baby",
            "super 17",
            "rildo",
            "general rildo",
        )
    ):
        cats.add("GT Bosses")

    return sorted(cats)


DIFFICULTY_NAMES: dict[int, str] = {
    0: "Normal",
    1: "Hard",
    2: "Z-Hard",
    3: "Super",
    4: "Super2",
    5: "Super3",
}

DIFFICULTY_CODES: dict[str, int] = {
    "normal": 0,
    "hard": 1,
    "z-hard": 2,
    "zhard": 2,
    "super": 3,
    "super1": 3,
    "super2": 4,
    "super3": 5,
}


def parse_difficulty_code(val: Any) -> int | None:
    """Parses difficulty string, flag, or integer into standard Dokkan difficulty code (0-5)."""
    if val is None:
        return None
    if isinstance(val, int):
        return val if val in DIFFICULTY_NAMES else None
    s = str(val).strip().lower().lstrip("-")
    if s.isdigit():
        code = int(s)
        return code if code in DIFFICULTY_NAMES else None
    return DIFFICULTY_CODES.get(s)


def infer_difficulty_from_stage_id(stage_id: Any) -> int | None:
    """Infers difficulty code (0-5) from standard 8-digit Dokkan stage_id (last digit)."""
    if not stage_id:
        return None
    s = str(stage_id).strip()
    if s and s[-1].isdigit():
        digit = int(s[-1])
        if digit in DIFFICULTY_NAMES:
            return digit
    return None


def infer_max_item_slots(event_name: str, stage_name: str) -> int | None:
    text = f"{event_name} {stage_name}".lower()
    if "seriously serious" in text:
        return 0
    if any(k in text for k in ("super battle road", "sbr")):
        return 4
    if any(
        k in text
        for k in (
            "supreme magnificent battle",
            "red zone",
            "anniversary battle",
            "spectacle",
        )
    ):
        return 1
    if any(
        k in text
        for k in (
            "fighting legend",
            "boss rush",
            "infinite dragon ball history",
            "idbh",
        )
    ):
        return 2
    return None


def infer_allow_support_memory(event_name: str, stage_name: str) -> bool:
    """Returns False for challenge series that prohibit Support Memories."""
    text = f"{event_name} {stage_name}".lower()
    return "seriously serious" not in text
