"""Dokkan Battle skill, passive, super attack, and leader skill models."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, cast

from dokkan_scouter.ai.models._coerce import (
    safe_bool as _safe_bool,
)
from dokkan_scouter.ai.models._coerce import (
    safe_float as _safe_float,
)
from dokkan_scouter.ai.models._coerce import (
    safe_int as _safe_int,
)
from dokkan_scouter.ai.models.defense_profile import (
    ParsedPassiveSnapshot,
    TeamConditionalBuff,
    team_buffs_from_parsed,
)


@dataclass(frozen=True, slots=True)
class ParsedUnitSuperAttack:
    """Structured Unit Super Attack condition & bonus metadata."""

    name: str = ""
    effect: str = ""
    condition: str = ""
    required_ally_names: tuple[str, ...] = ()
    excluded_ally_names: tuple[str, ...] = ()
    required_categories: tuple[str, ...] = ()
    same_turn: bool = True
    stacks_def: bool = False
    raises_def_temp: bool = False
    ally_support_pct: int = 0
    has_action_break: bool = False
    lowers_enemy_atk: bool = False
    seals_or_stuns: bool = False
    is_aoe: bool = False


@dataclass(frozen=True, slots=True)
class ParsedExSuperAttack:
    """Structured EX Super Attack ('causes ultimate damage' in special_descriptions) metadata."""

    name: str = ""
    effect: str = ""
    stacks_def: bool = False
    raises_def_temp: bool = False
    has_guaranteed_dodge_turn: bool = False
    has_action_break: bool = False
    is_aoe: bool = False
    ally_support_pct: int = 0
    is_permanent_battle_support: bool = False
    full_heal: bool = False


@dataclass(slots=True)
class PassiveTags:
    """Tactical tags extracted from passive skill description."""

    slot1_viable: bool = False
    dr_base_percent: int = 0
    permanent_dr_percent: int = 0
    dr_turns_limit: int | None = None
    is_dr_permanent: bool = False
    dodge_chance_percent: int = 0
    dodge_turns_limit: int | None = None
    is_dodge_permanent: bool = True
    has_guard: bool = False
    is_guard_permanent: bool = False
    is_guard_unconditional: bool = False
    guard_turns_limit: int | None = None
    has_revive: bool = False
    has_taunt: bool = False
    has_support: bool = False
    has_standby: bool = False
    has_domain: bool = False
    has_orb_changing: bool = False
    has_rainbow_orb_changing: bool = False
    has_orb_conditional_dr: bool = False
    has_orb_conditional_dodge: bool = False
    has_orb_conditional_guard: bool = False
    is_orb_hungry: bool = False
    has_on_hit_defense: bool = False
    has_on_hit_guard: bool = False
    has_on_hit_dr: bool = False
    has_on_hit_def: bool = False
    is_once_only_dr: bool = False
    has_post_attack_dr: bool = False
    post_attack_dr_percent: int = 0
    has_pre_attack_only_dr: bool = False
    pre_attack_dr_percent: int = 0
    pre_attack_dr_ki_req: int | None = None
    has_pre_attack_only_guard: bool = False
    pre_hit_guard: bool = False
    pre_hit_dr_percent: int = 0
    has_slot_2_3_buff: bool = False
    has_slot_2_3_guard: bool = False
    has_slot_1_only_guard: bool = False
    has_slot_1_only_dr: bool = False
    has_slot_1_buff: bool = False
    has_slot_2_buff: bool = False
    has_slot_3_buff: bool = False
    is_slot_1_or_3_only: bool = False
    slot_1_dr_percent: int = 0
    slot_1_dodge_percent: int = 0
    slot_3_dr_percent: int = 0
    slot_3_dodge_percent: int = 0
    has_enemy_conditional_defense: bool = False
    enemy_conditional_categories: list[str] = field(default_factory=list[str])
    enemy_conditional_classes: list[str] = field(default_factory=list[str])
    enemy_conditional_dr: int = 0
    enemy_conditional_guard: bool = False
    enemy_conditional_dodge: int = 0
    team_conditional_buffs: list[TeamConditionalBuff] = field(
        default_factory=list[TeamConditionalBuff]
    )

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {name: getattr(self, name) for name in self.__slots__}
        payload["enemy_conditional_categories"] = list(self.enemy_conditional_categories)
        payload["enemy_conditional_classes"] = list(self.enemy_conditional_classes)
        payload["team_conditional_buffs"] = [b.to_dict() for b in self.team_conditional_buffs]
        return payload

    @classmethod
    def from_dict(cls, data: dict[str, Any] | Any) -> PassiveTags:
        if isinstance(data, cls):
            return data
        if not data or not isinstance(data, dict):
            return cls()
        data = cast("dict[str, Any]", data)
        kwargs: dict[str, Any] = {}
        for name, fld in cls.__dataclass_fields__.items():
            if name in ("enemy_conditional_categories", "enemy_conditional_classes"):
                kwargs[name] = list(cast("list[str]", data.get(name) or []))
            elif name == "team_conditional_buffs":
                kwargs[name] = [
                    TeamConditionalBuff.from_dict(b)
                    for b in cast("list[Any]", data.get("team_conditional_buffs") or [])
                ]
            elif isinstance(fld.default, bool):
                kwargs[name] = _safe_bool(data.get(name), fld.default)
            elif isinstance(fld.default, int):
                kwargs[name] = _safe_int(data.get(name), fld.default)
            else:
                raw_val = data.get(name)
                kwargs[name] = _safe_int(raw_val) if raw_val is not None else None
        return cls(**kwargs)

    @classmethod
    def from_snapshot(cls, snap: ParsedPassiveSnapshot) -> PassiveTags:
        """Builds PassiveTags from a ParsedPassiveSnapshot."""
        overrides: dict[str, Any] = {
            "dr_base_percent": snap.dr_base_for_tags,
            "permanent_dr_percent": snap.pre_hit_dr,
            "dodge_chance_percent": snap.base_dodge,
            "has_guard": snap.has_tag_guard,
            "pre_attack_dr_percent": snap.pre_attack_dr,
            "pre_attack_dr_ki_req": snap.pre_attack_ki_req,
            "pre_hit_dr_percent": snap.pre_hit_dr,
            "slot_1_dr_percent": snap.slot_1_dr,
            "slot_1_dodge_percent": snap.slot_1_dodge,
            "slot_3_dr_percent": snap.slot_3_dr,
            "slot_3_dodge_percent": snap.slot_3_dodge,
            "enemy_conditional_categories": list(snap.enemy_conditional_categories),
            "enemy_conditional_classes": list(snap.enemy_conditional_classes),
            "team_conditional_buffs": team_buffs_from_parsed(snap.team_conditional_buffs),
        }
        return cls(
            **{
                name: overrides[name] if name in overrides else getattr(snap, name)
                for name in cls.__slots__
            }
        )


@dataclass(slots=True)
class SATags:
    """Tactical tags extracted from Super Attack description."""

    stacks_def: bool = False
    stacks_atk: bool = False
    raise_def_turns: int = 0
    raise_atk_turns: int = 0
    is_aoe: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "stacks_def": self.stacks_def,
            "stacks_atk": self.stacks_atk,
            "raise_def_turns": self.raise_def_turns,
            "raise_atk_turns": self.raise_atk_turns,
            "is_aoe": self.is_aoe,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any] | Any) -> SATags:
        if isinstance(data, cls):
            return data
        if not data or not isinstance(data, dict):
            return cls()
        data = cast("dict[str, Any]", data)
        return cls(
            stacks_def=_safe_bool(data.get("stacks_def"), False),
            stacks_atk=_safe_bool(data.get("stacks_atk"), False),
            raise_def_turns=_safe_int(data.get("raise_def_turns"), 0),
            raise_atk_turns=_safe_int(data.get("raise_atk_turns"), 0),
            is_aoe=_safe_bool(data.get("is_aoe"), False),
        )


@dataclass(slots=True)
class LeaderSkillSpec:
    """Structured representation of Leader Skill for algorithmic O(1) set operations."""

    main_category_ids: list[int] = field(default_factory=list[int])
    extra_category_ids: list[int] = field(default_factory=list[int])
    sub_elements_classes: list[int] = field(default_factory=list[int])
    base_boost_pct: float = 170.0
    extra_boost_pct: float = 30.0
    sub_boost_pct: float = 0.0
    hp_stat_pct: float = 170.0
    atk_stat_pct: float = 170.0
    def_stat_pct: float = 170.0
    category_base_boosts: dict[int, float] = field(default_factory=dict[int, float])
    extra_eligible_main_category_ids: list[int] = field(default_factory=list[int])

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "main_category_ids": self.main_category_ids,
            "extra_category_ids": self.extra_category_ids,
            "sub_elements_classes": self.sub_elements_classes,
            "base_boost_pct": self.base_boost_pct,
            "extra_boost_pct": self.extra_boost_pct,
            "sub_boost_pct": self.sub_boost_pct,
            "hp_stat_pct": self.hp_stat_pct,
            "atk_stat_pct": self.atk_stat_pct,
            "def_stat_pct": self.def_stat_pct,
        }
        if self.category_base_boosts:
            payload["category_base_boosts"] = {
                str(int(k)): float(v) for k, v in self.category_base_boosts.items()
            }
        if self.extra_eligible_main_category_ids:
            payload["extra_eligible_main_category_ids"] = list(
                self.extra_eligible_main_category_ids
            )
        return payload

    @classmethod
    def from_dict(cls, data: dict[str, Any] | Any) -> LeaderSkillSpec:
        if isinstance(data, cls):
            return data
        if not data or not isinstance(data, dict):
            return cls()
        data = cast("dict[str, Any]", data)
        raw_cat_boosts: Any = data.get("category_base_boosts") or {}
        cat_boosts = (
            {int(k): _safe_float(v, 0.0) for k, v in cast("dict[Any, Any]", raw_cat_boosts).items()}
            if isinstance(raw_cat_boosts, dict)
            else {}
        )
        raw_extra_main: Any = data.get("extra_eligible_main_category_ids") or []
        extra_main = (
            [_safe_int(x, 0) for x in cast("list[Any]", raw_extra_main) if _safe_int(x, 0) > 0]
            if isinstance(raw_extra_main, list)
            else []
        )
        return cls(
            main_category_ids=list(data.get("main_category_ids") or []),
            extra_category_ids=list(data.get("extra_category_ids") or []),
            sub_elements_classes=list(data.get("sub_elements_classes") or []),
            base_boost_pct=_safe_float(data.get("base_boost_pct"), 170.0),
            extra_boost_pct=_safe_float(data.get("extra_boost_pct"), 30.0),
            sub_boost_pct=_safe_float(data.get("sub_boost_pct"), 0.0),
            hp_stat_pct=_safe_float(data.get("hp_stat_pct"), 170.0),
            atk_stat_pct=_safe_float(data.get("atk_stat_pct"), 170.0),
            def_stat_pct=_safe_float(data.get("def_stat_pct"), 170.0),
            category_base_boosts=cat_boosts,
            extra_eligible_main_category_ids=extra_main,
        )


__all__ = [
    "LeaderSkillSpec",
    "PassiveTags",
    "SATags",
]
