"""Dokkan Battle card domain definitions, tactical tags, DefenseProfile, and team models."""

from __future__ import annotations

from dataclasses import InitVar, dataclass, field
from typing import Any

from dokkan_eza_link_farmer.ai._coerce import (
    safe_bool as _safe_bool,
)
from dokkan_eza_link_farmer.ai._coerce import (
    safe_float as _safe_float,
)
from dokkan_eza_link_farmer.ai._coerce import (
    safe_int as _safe_int,
)
from dokkan_eza_link_farmer.ai._coerce import (
    safe_str as _safe_str,
)
from dokkan_eza_link_farmer.ai.art_variants import (
    get_canonical_card_id,
    is_art_variant,
)
from dokkan_eza_link_farmer.ai.boss_models import (
    TYPE_NAMES,
    BossStage,
    infer_boss_categories_from_name,
)
from dokkan_eza_link_farmer.ai.skill_parser import (
    ParsedLeaderSpec,
    ParsedPassiveSnapshot,
    ParsedSATags,
    ParsedTeamBuff,
    parse_dodge_percentage_from_text,
    parse_passive_snapshot,
)

CANONICAL_POTENTIAL_PERCENTAGES: tuple[int, ...] = (0, 55, 69, 79, 90, 100)


def snap_potential_percentage(raw_pct: Any) -> int:
    """Snaps raw potential percentage to Dokkan milestones: 0, 55, 69, 79, 90, 100."""
    if raw_pct is None:
        return 0
    try:
        val = int(raw_pct)
    except (ValueError, TypeError):
        return 0
    if val in CANONICAL_POTENTIAL_PERCENTAGES:
        return val
    clamped = max(0, min(100, val))
    return min(CANONICAL_POTENTIAL_PERCENTAGES, key=lambda p: abs(p - clamped))


@dataclass(slots=True)
class TeamConditionalBuff:
    """Defensive buff conditionally activated by team composition or turn allies."""

    condition_type: str = "class_count"
    req_class: str | None = None
    req_categories: list[str] = field(default_factory=list)
    name_substr: str | None = None
    min_allies: int = 1
    all_allies: bool = False
    same_turn: bool = False
    has_orb_alternative: bool = False
    orb_count: int = 0
    dr_percent: int = 0
    has_guard: bool = False
    dodge_percent: int = 0
    per_ally_dr: int = 0
    per_ally_dodge: int = 0
    max_dr: int = 0
    max_dodge: int = 0
    is_pre_attack: bool = True

    def to_dict(self) -> dict[str, Any]:
        return {
            "condition_type": self.condition_type,
            "req_class": self.req_class,
            "req_categories": list(self.req_categories),
            "name_substr": self.name_substr,
            "min_allies": self.min_allies,
            "all_allies": self.all_allies,
            "same_turn": self.same_turn,
            "has_orb_alternative": self.has_orb_alternative,
            "orb_count": self.orb_count,
            "dr_percent": self.dr_percent,
            "has_guard": self.has_guard,
            "dodge_percent": self.dodge_percent,
            "per_ally_dr": self.per_ally_dr,
            "per_ally_dodge": self.per_ally_dodge,
            "max_dr": self.max_dr,
            "max_dodge": self.max_dodge,
            "is_pre_attack": self.is_pre_attack,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any] | Any) -> TeamConditionalBuff:
        if isinstance(data, cls):
            return data
        if not isinstance(data, dict):
            return cls()
        return cls(
            condition_type=_safe_str(data.get("condition_type"), "class_count"),
            req_class=data.get("req_class"),
            req_categories=list(data.get("req_categories") or []),
            name_substr=data.get("name_substr"),
            min_allies=_safe_int(data.get("min_allies"), 1),
            all_allies=_safe_bool(data.get("all_allies"), False),
            same_turn=_safe_bool(data.get("same_turn"), False),
            has_orb_alternative=_safe_bool(data.get("has_orb_alternative"), False),
            orb_count=_safe_int(data.get("orb_count"), 0),
            dr_percent=_safe_int(data.get("dr_percent"), 0),
            has_guard=_safe_bool(data.get("has_guard"), False),
            dodge_percent=_safe_int(data.get("dodge_percent"), 0),
            per_ally_dr=_safe_int(data.get("per_ally_dr"), 0),
            per_ally_dodge=_safe_int(data.get("per_ally_dodge"), 0),
            max_dr=_safe_int(data.get("max_dr"), 0),
            max_dodge=_safe_int(data.get("max_dodge"), 0),
            is_pre_attack=_safe_bool(data.get("is_pre_attack"), True),
        )


def team_buffs_from_parsed(items: tuple[ParsedTeamBuff, ...]) -> list[TeamConditionalBuff]:
    return [
        TeamConditionalBuff(
            condition_type=b.condition_type,
            req_class=b.req_class,
            req_categories=list(b.req_categories),
            name_substr=b.name_substr or None,
            min_allies=b.min_allies,
            all_allies=b.all_allies,
            same_turn=b.same_turn,
            has_orb_alternative=b.has_orb_alternative,
            orb_count=b.orb_count,
            dr_percent=b.dr_percent,
            has_guard=b.has_guard,
            dodge_percent=b.dodge_percent,
            per_ally_dr=b.per_ally_dr,
            per_ally_dodge=b.per_ally_dodge,
            max_dr=b.max_dr,
            max_dodge=b.max_dodge,
        )
        for b in items
    ]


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
    enemy_conditional_categories: list[str] = field(default_factory=list)
    enemy_conditional_classes: list[str] = field(default_factory=list)
    enemy_conditional_dr: int = 0
    enemy_conditional_guard: bool = False
    enemy_conditional_dodge: int = 0
    team_conditional_buffs: list[TeamConditionalBuff] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "slot1_viable": self.slot1_viable,
            "dr_base_percent": self.dr_base_percent,
            "permanent_dr_percent": self.permanent_dr_percent,
            "dr_turns_limit": self.dr_turns_limit,
            "is_dr_permanent": self.is_dr_permanent,
            "dodge_chance_percent": self.dodge_chance_percent,
            "dodge_turns_limit": self.dodge_turns_limit,
            "is_dodge_permanent": self.is_dodge_permanent,
            "has_guard": self.has_guard,
            "is_guard_permanent": self.is_guard_permanent,
            "is_guard_unconditional": self.is_guard_unconditional,
            "guard_turns_limit": self.guard_turns_limit,
            "has_revive": self.has_revive,
            "has_taunt": self.has_taunt,
            "has_support": self.has_support,
            "has_standby": self.has_standby,
            "has_domain": self.has_domain,
            "has_orb_changing": self.has_orb_changing,
            "has_rainbow_orb_changing": self.has_rainbow_orb_changing,
            "has_orb_conditional_dr": self.has_orb_conditional_dr,
            "has_orb_conditional_dodge": self.has_orb_conditional_dodge,
            "has_orb_conditional_guard": self.has_orb_conditional_guard,
            "is_orb_hungry": self.is_orb_hungry,
            "has_on_hit_defense": self.has_on_hit_defense,
            "has_on_hit_guard": self.has_on_hit_guard,
            "has_on_hit_dr": self.has_on_hit_dr,
            "has_on_hit_def": self.has_on_hit_def,
            "is_once_only_dr": self.is_once_only_dr,
            "has_pre_attack_only_dr": self.has_pre_attack_only_dr,
            "pre_attack_dr_percent": self.pre_attack_dr_percent,
            "pre_attack_dr_ki_req": self.pre_attack_dr_ki_req,
            "has_pre_attack_only_guard": self.has_pre_attack_only_guard,
            "pre_hit_guard": self.pre_hit_guard,
            "pre_hit_dr_percent": self.pre_hit_dr_percent,
            "has_slot_2_3_buff": self.has_slot_2_3_buff,
            "has_slot_2_3_guard": self.has_slot_2_3_guard,
            "has_slot_1_only_guard": self.has_slot_1_only_guard,
            "has_slot_1_only_dr": self.has_slot_1_only_dr,
            "has_slot_1_buff": self.has_slot_1_buff,
            "has_slot_2_buff": self.has_slot_2_buff,
            "has_slot_3_buff": self.has_slot_3_buff,
            "is_slot_1_or_3_only": self.is_slot_1_or_3_only,
            "slot_1_dr_percent": self.slot_1_dr_percent,
            "slot_1_dodge_percent": self.slot_1_dodge_percent,
            "slot_3_dr_percent": self.slot_3_dr_percent,
            "slot_3_dodge_percent": self.slot_3_dodge_percent,
            "has_enemy_conditional_defense": self.has_enemy_conditional_defense,
            "enemy_conditional_categories": list(self.enemy_conditional_categories),
            "enemy_conditional_classes": list(self.enemy_conditional_classes),
            "enemy_conditional_dr": self.enemy_conditional_dr,
            "enemy_conditional_guard": self.enemy_conditional_guard,
            "enemy_conditional_dodge": self.enemy_conditional_dodge,
            "team_conditional_buffs": [b.to_dict() for b in self.team_conditional_buffs],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any] | Any) -> PassiveTags:
        if isinstance(data, cls):
            return data
        if not data or not isinstance(data, dict):
            return cls()
        raw_dr_limit = data.get("dr_turns_limit")
        raw_dodge_limit = data.get("dodge_turns_limit")
        raw_guard_limit = data.get("guard_turns_limit")
        return cls(
            slot1_viable=_safe_bool(data.get("slot1_viable"), False),
            dr_base_percent=_safe_int(data.get("dr_base_percent"), 0),
            permanent_dr_percent=_safe_int(data.get("permanent_dr_percent"), 0),
            dr_turns_limit=_safe_int(raw_dr_limit) if raw_dr_limit is not None else None,
            is_dr_permanent=_safe_bool(data.get("is_dr_permanent"), False),
            dodge_chance_percent=_safe_int(data.get("dodge_chance_percent"), 0),
            dodge_turns_limit=_safe_int(raw_dodge_limit) if raw_dodge_limit is not None else None,
            is_dodge_permanent=_safe_bool(data.get("is_dodge_permanent"), True),
            has_guard=_safe_bool(data.get("has_guard"), False),
            is_guard_permanent=_safe_bool(data.get("is_guard_permanent"), False),
            is_guard_unconditional=_safe_bool(data.get("is_guard_unconditional"), False),
            guard_turns_limit=_safe_int(raw_guard_limit) if raw_guard_limit is not None else None,
            has_revive=_safe_bool(data.get("has_revive"), False),
            has_taunt=_safe_bool(data.get("has_taunt"), False),
            has_support=_safe_bool(data.get("has_support"), False),
            has_standby=_safe_bool(data.get("has_standby"), False),
            has_domain=_safe_bool(data.get("has_domain"), False),
            has_orb_changing=_safe_bool(data.get("has_orb_changing"), False),
            has_rainbow_orb_changing=_safe_bool(data.get("has_rainbow_orb_changing"), False),
            has_orb_conditional_dr=_safe_bool(data.get("has_orb_conditional_dr"), False),
            has_orb_conditional_dodge=_safe_bool(data.get("has_orb_conditional_dodge"), False),
            has_orb_conditional_guard=_safe_bool(data.get("has_orb_conditional_guard"), False),
            is_orb_hungry=_safe_bool(data.get("is_orb_hungry"), False),
            has_on_hit_defense=_safe_bool(data.get("has_on_hit_defense"), False),
            has_on_hit_guard=_safe_bool(data.get("has_on_hit_guard"), False),
            has_on_hit_dr=_safe_bool(data.get("has_on_hit_dr"), False),
            has_on_hit_def=_safe_bool(data.get("has_on_hit_def"), False),
            is_once_only_dr=_safe_bool(data.get("is_once_only_dr"), False),
            has_pre_attack_only_dr=_safe_bool(data.get("has_pre_attack_only_dr"), False),
            pre_attack_dr_percent=_safe_int(data.get("pre_attack_dr_percent"), 0),
            pre_attack_dr_ki_req=(
                _safe_int(data.get("pre_attack_dr_ki_req"))
                if data.get("pre_attack_dr_ki_req") is not None
                else None
            ),
            has_pre_attack_only_guard=_safe_bool(data.get("has_pre_attack_only_guard"), False),
            pre_hit_guard=_safe_bool(data.get("pre_hit_guard"), False),
            pre_hit_dr_percent=_safe_int(data.get("pre_hit_dr_percent"), 0),
            has_slot_2_3_buff=_safe_bool(data.get("has_slot_2_3_buff"), False),
            has_slot_2_3_guard=_safe_bool(data.get("has_slot_2_3_guard"), False),
            has_slot_1_only_guard=_safe_bool(data.get("has_slot_1_only_guard"), False),
            has_slot_1_only_dr=_safe_bool(data.get("has_slot_1_only_dr"), False),
            has_slot_1_buff=_safe_bool(data.get("has_slot_1_buff"), False),
            has_slot_2_buff=_safe_bool(data.get("has_slot_2_buff"), False),
            has_slot_3_buff=_safe_bool(data.get("has_slot_3_buff"), False),
            is_slot_1_or_3_only=_safe_bool(data.get("is_slot_1_or_3_only"), False),
            slot_1_dr_percent=_safe_int(data.get("slot_1_dr_percent"), 0),
            slot_1_dodge_percent=_safe_int(data.get("slot_1_dodge_percent"), 0),
            slot_3_dr_percent=_safe_int(data.get("slot_3_dr_percent"), 0),
            slot_3_dodge_percent=_safe_int(data.get("slot_3_dodge_percent"), 0),
            has_enemy_conditional_defense=_safe_bool(
                data.get("has_enemy_conditional_defense"), False
            ),
            enemy_conditional_categories=list(data.get("enemy_conditional_categories") or []),
            enemy_conditional_classes=list(data.get("enemy_conditional_classes") or []),
            enemy_conditional_dr=_safe_int(data.get("enemy_conditional_dr"), 0),
            enemy_conditional_guard=_safe_bool(data.get("enemy_conditional_guard"), False),
            enemy_conditional_dodge=_safe_int(data.get("enemy_conditional_dodge"), 0),
            team_conditional_buffs=[
                TeamConditionalBuff.from_dict(b) for b in (data.get("team_conditional_buffs") or [])
            ],
        )


def passive_tags_from_snapshot(snap: ParsedPassiveSnapshot) -> PassiveTags:
    return PassiveTags(
        slot1_viable=snap.slot1_viable,
        dr_base_percent=snap.dr_base_for_tags,
        permanent_dr_percent=snap.pre_hit_dr,
        dr_turns_limit=snap.dr_turns_limit,
        is_dr_permanent=snap.is_dr_permanent,
        dodge_chance_percent=snap.base_dodge,
        dodge_turns_limit=snap.dodge_turns_limit,
        is_dodge_permanent=snap.is_dodge_permanent,
        has_guard=snap.has_tag_guard,
        is_guard_permanent=snap.is_guard_permanent,
        is_guard_unconditional=snap.is_guard_unconditional,
        guard_turns_limit=snap.guard_turns_limit,
        has_revive=snap.has_revive,
        has_taunt=snap.has_taunt,
        has_support=snap.has_support,
        has_standby=snap.has_standby,
        has_domain=snap.has_domain,
        has_orb_changing=snap.has_orb_changing,
        has_rainbow_orb_changing=snap.has_rainbow_orb_changing,
        has_orb_conditional_dr=snap.has_orb_conditional_dr,
        has_orb_conditional_dodge=snap.has_orb_conditional_dodge,
        has_orb_conditional_guard=snap.has_orb_conditional_guard,
        is_orb_hungry=snap.is_orb_hungry,
        has_on_hit_defense=snap.has_on_hit_defense,
        has_on_hit_guard=snap.has_on_hit_guard,
        has_on_hit_dr=snap.has_on_hit_dr,
        has_on_hit_def=snap.has_on_hit_def,
        is_once_only_dr=snap.is_once_only_dr,
        has_pre_attack_only_dr=snap.has_pre_attack_only_dr,
        pre_attack_dr_percent=snap.pre_attack_dr,
        pre_attack_dr_ki_req=snap.pre_attack_ki_req,
        has_pre_attack_only_guard=snap.has_pre_attack_only_guard,
        pre_hit_guard=snap.pre_hit_guard,
        pre_hit_dr_percent=snap.pre_hit_dr,
        has_slot_2_3_buff=snap.has_slot_2_3_buff,
        has_slot_2_3_guard=snap.has_slot_2_3_guard,
        has_slot_1_only_guard=snap.has_slot_1_only_guard,
        has_slot_1_only_dr=snap.has_slot_1_only_dr,
        has_slot_1_buff=snap.has_slot_1_buff,
        has_slot_2_buff=snap.has_slot_2_buff,
        has_slot_3_buff=snap.has_slot_3_buff,
        is_slot_1_or_3_only=snap.is_slot_1_or_3_only,
        slot_1_dr_percent=snap.slot_1_dr,
        slot_1_dodge_percent=snap.slot_1_dodge,
        slot_3_dr_percent=snap.slot_3_dr,
        slot_3_dodge_percent=snap.slot_3_dodge,
        has_enemy_conditional_defense=snap.has_enemy_conditional_defense,
        enemy_conditional_categories=list(snap.enemy_conditional_categories),
        enemy_conditional_classes=list(snap.enemy_conditional_classes),
        enemy_conditional_dr=snap.enemy_conditional_dr,
        enemy_conditional_guard=snap.enemy_conditional_guard,
        enemy_conditional_dodge=snap.enemy_conditional_dodge,
        team_conditional_buffs=team_buffs_from_parsed(snap.team_conditional_buffs),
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
        return cls(
            stacks_def=_safe_bool(data.get("stacks_def"), False),
            stacks_atk=_safe_bool(data.get("stacks_atk"), False),
            raise_def_turns=_safe_int(data.get("raise_def_turns"), 0),
            raise_atk_turns=_safe_int(data.get("raise_atk_turns"), 0),
            is_aoe=_safe_bool(data.get("is_aoe"), False),
        )


def sa_tags_from_parsed(sa: ParsedSATags) -> SATags:
    return SATags(
        stacks_def=sa.stacks_def,
        stacks_atk=sa.stacks_atk,
        raise_def_turns=sa.raise_def_turns,
        raise_atk_turns=sa.raise_atk_turns,
        is_aoe=sa.is_aoe,
    )


@dataclass(slots=True)
class LeaderSkillSpec:
    """Structured representation of Leader Skill for algorithmic O(1) set operations."""

    main_category_ids: list[int] = field(default_factory=list)
    extra_category_ids: list[int] = field(default_factory=list)
    sub_elements_classes: list[int] = field(default_factory=list)
    base_boost_pct: float = 170.0
    extra_boost_pct: float = 30.0
    sub_boost_pct: float = 0.0
    hp_stat_pct: float = 170.0
    atk_stat_pct: float = 170.0
    def_stat_pct: float = 170.0
    category_base_boosts: dict[int, float] = field(default_factory=dict)
    extra_eligible_main_category_ids: list[int] = field(default_factory=list)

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
        raw_cat_boosts = data.get("category_base_boosts") or {}
        cat_boosts = (
            {int(k): _safe_float(v, 0.0) for k, v in raw_cat_boosts.items()}
            if isinstance(raw_cat_boosts, dict)
            else {}
        )
        raw_extra_main = data.get("extra_eligible_main_category_ids") or []
        extra_main = (
            [_safe_int(x, 0) for x in raw_extra_main if _safe_int(x, 0) > 0]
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


def leader_spec_from_parsed(parsed: ParsedLeaderSpec) -> LeaderSkillSpec:
    return LeaderSkillSpec(
        main_category_ids=list(parsed.main_category_ids),
        extra_category_ids=list(parsed.extra_category_ids),
        sub_elements_classes=list(parsed.sub_elements_classes),
        base_boost_pct=parsed.base_boost_pct,
        extra_boost_pct=parsed.extra_boost_pct,
        sub_boost_pct=parsed.sub_boost_pct,
        hp_stat_pct=parsed.hp_stat_pct,
        atk_stat_pct=parsed.atk_stat_pct,
        def_stat_pct=parsed.def_stat_pct,
        category_base_boosts=dict(parsed.category_base_boosts),
        extra_eligible_main_category_ids=list(parsed.extra_eligible_main_category_ids),
    )


@dataclass(slots=True)
class CardForm:
    """Represents an individual character form or in-battle transformation."""

    form_id: int = 0
    form_index: int = 0
    form_name: str = ""
    element: int = 0
    links: list[str] = field(default_factory=list)
    link_ids: list[int] = field(default_factory=list)
    passive_skill_text: str = ""
    super_attack_text: str = ""
    passive_tags: PassiveTags = field(default_factory=PassiveTags)
    sa_tags: SATags = field(default_factory=SATags)
    min_turn: int = 1

    def to_dict(self) -> dict[str, Any]:
        return {
            "form_id": self.form_id,
            "form_index": self.form_index,
            "form_name": self.form_name,
            "element": self.element,
            "links": self.links,
            "link_ids": self.link_ids,
            "passive_skill_text": self.passive_skill_text,
            "super_attack_text": self.super_attack_text,
            "passive_tags": self.passive_tags.to_dict(),
            "sa_tags": self.sa_tags.to_dict(),
            "min_turn": self.min_turn,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any] | Any) -> CardForm:
        if isinstance(data, cls):
            return data
        if not data or not isinstance(data, dict):
            return cls()
        fid = data.get("form_id")
        if fid is None:
            fid = data.get("id", 0)
        return cls(
            form_id=_safe_int(fid, 0),
            form_index=_safe_int(data.get("form_index"), 0),
            form_name=_safe_str(data.get("form_name"), ""),
            element=_safe_int(data.get("element"), 0),
            links=list(data.get("links") or []),
            link_ids=list(data.get("link_ids") or []),
            passive_skill_text=_safe_str(data.get("passive_skill_text"), ""),
            super_attack_text=_safe_str(data.get("super_attack_text"), ""),
            passive_tags=PassiveTags.from_dict(data.get("passive_tags")),
            sa_tags=SATags.from_dict(data.get("sa_tags")),
            min_turn=_safe_int(data.get("min_turn"), 1),
        )


@dataclass(frozen=True, slots=True)
class DefenseProfile:
    """Immutable precomputed defensive and utility profile for O(1) solver access."""

    sot_def_pct: int = 0
    max_dr: int = 0
    permanent_dr: int = 0
    pre_hit_dr: int = 0
    is_dr_permanent: bool = False
    dr_turns_limit: int | None = None
    has_guard: bool = False
    pre_hit_guard: bool = False
    is_guard_permanent: bool = False
    guard_turns_limit: int | None = None
    is_guard_unconditional: bool = False
    has_domain_guard: bool = False
    has_domain_only_guard: bool = False
    has_orb_conditional_defense: bool = False
    is_orb_hungry: bool = False
    has_on_hit_defense: bool = False
    has_on_hit_guard: bool = False
    has_on_hit_dr: bool = False
    has_on_hit_def: bool = False
    is_once_only_dr: bool = False
    has_post_attack_dr: bool = False
    post_attack_dr_percent: int = 0
    has_pre_attack_only_dr: bool = False
    pre_attack_dr: int = 0
    pre_attack_ki_req: int | None = None
    has_pre_attack_only_guard: bool = False
    has_slot_1_only_guard: bool = False
    has_slot_1_only_dr: bool = False
    has_slot_2_3_guard: bool = False
    has_slot_2_3_buff: bool = False
    has_slot_1_buff: bool = False
    has_slot_2_buff: bool = False
    has_slot_3_buff: bool = False
    is_slot_1_or_3_only: bool = False
    slot_1_dr: int = 0
    slot_1_dodge: int = 0
    slot_3_dr: int = 0
    slot_3_dodge: int = 0
    has_enemy_conditional_defense: bool = False
    enemy_conditional_categories: tuple[str, ...] = ()
    enemy_conditional_classes: tuple[str, ...] = ()
    enemy_conditional_dr: int = 0
    enemy_conditional_guard: bool = False
    enemy_conditional_dodge: int = 0
    has_dodge: bool = False
    base_dodge: int = 0
    max_dodge: int = 0
    dodge_chance_percent: int = 0
    is_dodge_permanent: bool = False
    dodge_turns_limit: int | None = None
    has_stacking_def: bool = False
    raises_def_on_sa: bool = False
    has_stacking_atk: bool = False
    has_revive: bool = False
    has_standby: bool = False
    has_active_skill: bool = False
    has_domain: bool = False
    has_target_taunt: bool = False
    has_support: bool = False
    has_rainbow_orb_changing: bool = False
    has_orb_changing: bool = False
    has_additionals_or_crit: bool = False
    has_aoe: bool = False
    lowers_enemy_atk: bool = False
    slot1_viable_base: bool = False
    has_rng_guard_clause: bool = False
    has_disables_enemy_guard_only: bool = False
    has_normal_only_dr_clause: bool = False
    has_slot1_def_text_clause: bool = False
    has_slot1_guard_text: bool = False
    has_reversible_exchange: bool = False
    team_conditional_buffs: tuple[TeamConditionalBuff, ...] = ()

    def to_legacy_dict(self) -> dict[str, Any]:
        """Materializes the legacy dictionary format expected by diagnostic callers."""
        return {
            "sot_def_pct": self.sot_def_pct,
            "max_dr": self.max_dr,
            "permanent_dr": self.permanent_dr,
            "pre_hit_dr": self.pre_hit_dr,
            "is_dr_permanent": self.is_dr_permanent,
            "dr_turns_limit": self.dr_turns_limit,
            "has_guard": self.has_guard,
            "pre_hit_guard": self.pre_hit_guard,
            "is_guard_permanent": self.is_guard_permanent,
            "guard_turns_limit": self.guard_turns_limit,
            "is_guard_unconditional": self.is_guard_unconditional,
            "has_domain_guard": self.has_domain_guard,
            "has_domain_only_guard": self.has_domain_only_guard,
            "has_orb_conditional_defense": self.has_orb_conditional_defense,
            "has_on_hit_guard": self.has_on_hit_guard,
            "has_on_hit_dr": self.has_on_hit_dr,
            "has_on_hit_def": self.has_on_hit_def,
            "is_once_only_dr": self.is_once_only_dr,
            "has_pre_attack_only_dr": self.has_pre_attack_only_dr,
            "pre_attack_dr": self.pre_attack_dr,
            "pre_attack_ki_req": self.pre_attack_ki_req,
            "has_pre_attack_only_guard": self.has_pre_attack_only_guard,
            "has_slot_1_only_guard": self.has_slot_1_only_guard,
            "has_slot_1_only_dr": self.has_slot_1_only_dr,
            "has_slot_2_3_guard": self.has_slot_2_3_guard,
            "has_slot_2_3_buff": self.has_slot_2_3_buff,
            "has_slot_1_buff": self.has_slot_1_buff,
            "has_slot_2_buff": self.has_slot_2_buff,
            "has_slot_3_buff": self.has_slot_3_buff,
            "is_slot_1_or_3_only": self.is_slot_1_or_3_only,
            "slot_1_dr": self.slot_1_dr,
            "slot_1_dodge": self.slot_1_dodge,
            "slot_3_dr": self.slot_3_dr,
            "slot_3_dodge": self.slot_3_dodge,
            "has_enemy_conditional_defense": self.has_enemy_conditional_defense,
            "enemy_conditional_categories": list(self.enemy_conditional_categories),
            "enemy_conditional_classes": list(self.enemy_conditional_classes),
            "enemy_conditional_dr": self.enemy_conditional_dr,
            "enemy_conditional_guard": self.enemy_conditional_guard,
            "enemy_conditional_dodge": self.enemy_conditional_dodge,
            "has_dodge": self.has_dodge,
            "base_dodge": self.base_dodge,
            "max_dodge": self.max_dodge,
            "is_dodge_permanent": self.is_dodge_permanent,
            "dodge_turns_limit": self.dodge_turns_limit,
        }


def build_defense_profile(
    snap: ParsedPassiveSnapshot,
    base_form: CardForm | None,
    has_passive_text: bool,
) -> DefenseProfile:
    """Combines parsed passive/SA snapshot with CardForm tags without overwriting custom tags."""
    bt = base_form.passive_tags if base_form is not None else None
    sa_t = base_form.sa_tags if base_form is not None else None

    max_dr = snap.max_dr
    permanent_dr = snap.permanent_dr
    pre_hit_dr = snap.pre_hit_dr
    dr_turns_limit = snap.dr_turns_limit
    has_guard = snap.has_guard
    pre_hit_guard = snap.pre_hit_guard
    is_guard_permanent = snap.is_guard_permanent
    is_guard_unconditional = snap.is_guard_unconditional
    guard_turns_limit = snap.guard_turns_limit
    has_domain_guard = snap.has_domain_guard
    has_domain_only_guard = snap.has_domain_only_guard
    has_orb_conditional_defense = snap.has_orb_conditional_defense
    has_dodge = snap.has_dodge
    base_dodge = snap.base_dodge
    max_dodge = snap.max_dodge
    dodge_chance_percent = snap.max_dodge if snap.max_dodge > 0 else snap.sa_effective_dodge
    is_dodge_permanent = snap.is_dodge_permanent
    dodge_turns_limit = snap.dodge_turns_limit

    has_on_hit_guard = snap.has_on_hit_guard
    has_on_hit_dr = snap.has_on_hit_dr
    has_on_hit_def = snap.has_on_hit_def
    is_once_only_dr = snap.is_once_only_dr
    has_pre_attack_only_dr = snap.has_pre_attack_only_dr
    pre_attack_dr = snap.pre_attack_dr
    pre_attack_ki_req = snap.pre_attack_ki_req
    has_pre_attack_only_guard = snap.has_pre_attack_only_guard
    has_slot_1_only_guard = snap.has_slot_1_only_guard
    has_slot_1_only_dr = snap.has_slot_1_only_dr
    has_slot_2_3_guard = snap.has_slot_2_3_guard
    has_slot_1_buff = snap.has_slot_1_buff
    has_slot_2_buff = snap.has_slot_2_buff
    has_slot_3_buff = snap.has_slot_3_buff
    slot_1_dr = snap.slot_1_dr
    slot_1_dodge = snap.slot_1_dodge
    slot_3_dr = snap.slot_3_dr
    slot_3_dodge = snap.slot_3_dodge

    has_enemy_conditional_defense = snap.has_enemy_conditional_defense
    enemy_cats: list[str] = list(snap.enemy_conditional_categories)
    enemy_classes: list[str] = list(snap.enemy_conditional_classes)
    enemy_conditional_dr = snap.enemy_conditional_dr
    enemy_conditional_guard = snap.enemy_conditional_guard
    enemy_conditional_dodge = snap.enemy_conditional_dodge

    if bt is not None:
        if not has_passive_text:
            max_dr = max(max_dr, bt.dr_base_percent)
            permanent_dr = max(permanent_dr, bt.permanent_dr_percent)
            pre_hit_dr = max(pre_hit_dr, bt.pre_hit_dr_percent)
            if dr_turns_limit is None and bt.dr_turns_limit is not None:
                dr_turns_limit = bt.dr_turns_limit
            if bt.has_guard:
                has_guard = True
            if bt.is_guard_permanent:
                is_guard_permanent = True
            if bt.is_guard_unconditional:
                is_guard_unconditional = True
            if bt.pre_hit_guard:
                pre_hit_guard = True
            if guard_turns_limit is None and bt.guard_turns_limit is not None:
                guard_turns_limit = bt.guard_turns_limit
            if (
                bt.has_orb_conditional_dr
                or bt.has_orb_conditional_dodge
                or bt.has_orb_conditional_guard
            ):
                has_orb_conditional_defense = True
            if bt.dodge_chance_percent > 0:
                has_dodge = True
                base_dodge = max(base_dodge, bt.dodge_chance_percent)
                max_dodge = max(max_dodge, bt.dodge_chance_percent)
                dodge_chance_percent = max(dodge_chance_percent, bt.dodge_chance_percent)
                is_dodge_permanent = bt.is_dodge_permanent
                if bt.dodge_turns_limit is not None:
                    dodge_turns_limit = bt.dodge_turns_limit

        # Secondary structural tags merged across text + CardForm
        if bt.has_on_hit_defense:
            has_on_hit_def = True
        has_on_hit_guard = has_on_hit_guard or bt.has_on_hit_guard
        has_on_hit_dr = has_on_hit_dr or bt.has_on_hit_dr
        has_on_hit_def = has_on_hit_def or bt.has_on_hit_def
        is_once_only_dr = is_once_only_dr or bt.is_once_only_dr
        has_pre_attack_only_dr = has_pre_attack_only_dr or bt.has_pre_attack_only_dr
        pre_attack_dr = max(pre_attack_dr, bt.pre_attack_dr_percent)
        if bt.pre_attack_dr_ki_req is not None:
            pre_attack_ki_req = bt.pre_attack_dr_ki_req
        has_pre_attack_only_guard = has_pre_attack_only_guard or bt.has_pre_attack_only_guard
        has_slot_1_only_guard = has_slot_1_only_guard or bt.has_slot_1_only_guard
        has_slot_1_only_dr = has_slot_1_only_dr or bt.has_slot_1_only_dr
        has_slot_2_3_guard = has_slot_2_3_guard or bt.has_slot_2_3_guard
        has_slot_1_buff = has_slot_1_buff or bt.has_slot_1_buff
        has_slot_2_buff = has_slot_2_buff or bt.has_slot_2_buff or bt.has_slot_2_3_buff
        has_slot_3_buff = has_slot_3_buff or bt.has_slot_3_buff
        slot_1_dr = max(slot_1_dr, bt.slot_1_dr_percent)
        slot_1_dodge = max(slot_1_dodge, bt.slot_1_dodge_percent)
        slot_3_dr = max(slot_3_dr, bt.slot_3_dr_percent)
        slot_3_dodge = max(slot_3_dodge, bt.slot_3_dodge_percent)
        if bt.has_enemy_conditional_defense:
            has_enemy_conditional_defense = True
            for c in bt.enemy_conditional_categories:
                if c not in enemy_cats:
                    enemy_cats.append(c)
            for cl in bt.enemy_conditional_classes:
                if cl not in enemy_classes:
                    enemy_classes.append(cl)
            enemy_conditional_dr = max(enemy_conditional_dr, bt.enemy_conditional_dr)
            enemy_conditional_guard = enemy_conditional_guard or bt.enemy_conditional_guard
            enemy_conditional_dodge = max(enemy_conditional_dodge, bt.enemy_conditional_dodge)

    if has_slot_1_only_guard and has_slot_2_3_guard:
        has_slot_1_only_guard = False
        has_slot_2_3_guard = False
    is_slot_1_or_3_only = (has_slot_1_buff or has_slot_3_buff) and not has_slot_2_buff
    if has_slot_1_only_dr and slot_3_dr > 0:
        has_slot_1_only_dr = False
    if has_slot_1_only_guard and (
        has_slot_3_buff or has_slot_2_buff or has_slot_2_3_guard or is_guard_unconditional
    ):
        has_slot_1_only_guard = False

    has_on_hit_defense = bool(
        (bt is not None and bt.has_on_hit_defense)
        or has_on_hit_guard
        or has_on_hit_dr
        or (has_on_hit_def and pre_hit_dr < 50 and not pre_hit_guard)
        or (is_once_only_dr and pre_hit_dr < 50)
    )

    is_orb_hungry = bool(has_orb_conditional_defense or (bt is not None and bt.is_orb_hungry))
    has_stacking_def = snap.stacks_def or bool(sa_t is not None and sa_t.stacks_def)
    raises_def_on_sa = (
        has_stacking_def
        or snap.raises_def_on_sa
        or bool(sa_t is not None and (sa_t.stacks_def or sa_t.raise_def_turns > 0))
    )
    has_stacking_atk = snap.stacks_atk or bool(sa_t is not None and sa_t.stacks_atk)
    has_aoe = snap.is_aoe or bool(sa_t is not None and sa_t.is_aoe)

    team_buffs: tuple[TeamConditionalBuff, ...] = (
        tuple(team_buffs_from_parsed(snap.team_conditional_buffs))
        if snap.team_conditional_buffs
        else (tuple(bt.team_conditional_buffs) if bt is not None else ())
    )

    slot1_viable_base = snap.slot1_viable if has_passive_text else bool(bt and bt.slot1_viable)

    return DefenseProfile(
        sot_def_pct=snap.sot_def_pct,
        max_dr=max_dr,
        permanent_dr=permanent_dr,
        pre_hit_dr=pre_hit_dr,
        is_dr_permanent=permanent_dr > 0,
        dr_turns_limit=dr_turns_limit,
        has_guard=has_guard,
        pre_hit_guard=pre_hit_guard,
        is_guard_permanent=is_guard_permanent,
        guard_turns_limit=guard_turns_limit,
        is_guard_unconditional=is_guard_unconditional,
        has_domain_guard=has_domain_guard,
        has_domain_only_guard=has_domain_only_guard,
        has_orb_conditional_defense=has_orb_conditional_defense,
        is_orb_hungry=is_orb_hungry,
        has_on_hit_defense=has_on_hit_defense,
        has_on_hit_guard=has_on_hit_guard,
        has_on_hit_dr=has_on_hit_dr,
        has_on_hit_def=has_on_hit_def,
        is_once_only_dr=is_once_only_dr,
        has_post_attack_dr=snap.has_post_attack_dr,
        post_attack_dr_percent=snap.post_attack_dr_percent,
        has_pre_attack_only_dr=has_pre_attack_only_dr,
        pre_attack_dr=pre_attack_dr,
        pre_attack_ki_req=pre_attack_ki_req,
        has_pre_attack_only_guard=has_pre_attack_only_guard,
        has_slot_1_only_guard=has_slot_1_only_guard,
        has_slot_1_only_dr=has_slot_1_only_dr,
        has_slot_2_3_guard=has_slot_2_3_guard,
        has_slot_2_3_buff=has_slot_2_buff,
        has_slot_1_buff=has_slot_1_buff,
        has_slot_2_buff=has_slot_2_buff,
        has_slot_3_buff=has_slot_3_buff,
        is_slot_1_or_3_only=is_slot_1_or_3_only,
        slot_1_dr=slot_1_dr,
        slot_1_dodge=slot_1_dodge,
        slot_3_dr=slot_3_dr,
        slot_3_dodge=slot_3_dodge,
        has_enemy_conditional_defense=has_enemy_conditional_defense,
        enemy_conditional_categories=tuple(enemy_cats),
        enemy_conditional_classes=tuple(enemy_classes),
        enemy_conditional_dr=enemy_conditional_dr,
        enemy_conditional_guard=enemy_conditional_guard,
        enemy_conditional_dodge=enemy_conditional_dodge,
        has_dodge=has_dodge,
        base_dodge=base_dodge,
        max_dodge=max_dodge,
        dodge_chance_percent=dodge_chance_percent,
        is_dodge_permanent=is_dodge_permanent,
        dodge_turns_limit=dodge_turns_limit,
        has_stacking_def=has_stacking_def,
        raises_def_on_sa=raises_def_on_sa,
        has_stacking_atk=has_stacking_atk,
        has_revive=snap.has_revive or bool(bt is not None and bt.has_revive),
        has_standby=snap.has_standby or bool(bt is not None and bt.has_standby),
        has_active_skill=snap.has_active_skill,
        has_domain=snap.has_domain or bool(bt is not None and bt.has_domain),
        has_target_taunt=snap.has_taunt or bool(bt is not None and bt.has_taunt),
        has_support=snap.has_support or bool(bt is not None and bt.has_support),
        has_rainbow_orb_changing=snap.has_rainbow_orb_changing
        or bool(bt is not None and bt.has_rainbow_orb_changing),
        has_orb_changing=snap.has_orb_changing or bool(bt is not None and bt.has_orb_changing),
        has_additionals_or_crit=snap.has_additionals_or_crit,
        has_aoe=has_aoe,
        lowers_enemy_atk=snap.lowers_enemy_atk,
        slot1_viable_base=slot1_viable_base,
        has_rng_guard_clause=snap.has_rng_guard_clause,
        has_disables_enemy_guard_only=snap.has_disables_enemy_guard_only,
        has_normal_only_dr_clause=snap.has_normal_only_dr_clause,
        has_slot1_def_text_clause=snap.has_slot1_def_text_clause,
        has_slot1_guard_text=snap.has_slot1_guard_text,
        has_reversible_exchange=snap.has_reversible_exchange,
        team_conditional_buffs=team_buffs,
    )


@dataclass(slots=True)
class DokkanCard:
    """Structured pure domain representation of a Dokkan Battle character."""

    id: int
    name: str
    subname: str = ""
    rarity: int = 4  # 4 = UR, 5 = LR
    element: int = 0
    element_name: str = ""
    card_class: str = ""
    leader_skill: str = ""
    leader_spec: LeaderSkillSpec | None = None
    passive_skill: str = ""
    super_attack: str = ""
    categories: list[str] = field(default_factory=list)
    category_ids: list[int] = field(default_factory=list)
    links: list[str] = field(default_factory=list)
    link_ids: list[int] = field(default_factory=list)
    defense: int = 0
    thumb_url: str = ""
    has_eza: bool = False
    is_eza: bool = False
    is_seza: bool = False
    is_rainbow: bool = False
    potential_percent: int = 0
    swipe_page: int = 0
    grid_slot: int = 0
    is_tank_override: bool | None = None
    is_friend_leader: bool = False
    standby_skill_name: str = ""
    standby_skill_condition: str = ""
    standby_skill_effect: str = ""
    active_skill_name: str = ""
    active_skill_condition: str = ""
    active_skill_effect: str = ""
    canonical_id: int | None = None
    is_art_variant: bool = False
    base_form: CardForm | None = None
    transformations: list[CardForm] = field(default_factory=list)
    precomputed_profile: InitVar[DefenseProfile | None] = None

    defense_profile: DefenseProfile = field(init=False, repr=False, compare=False)
    _profile_initialized: bool = field(default=False, init=False, repr=False, compare=False)

    def __post_init__(self, precomputed_profile: DefenseProfile | None) -> None:
        if self.canonical_id is None:
            self.canonical_id = get_canonical_card_id(self.id)
        if not self.is_art_variant:
            self.is_art_variant = is_art_variant(self.id)

        if self.is_eza or self.is_seza:
            self.has_eza = True
        elif self.has_eza:
            self.is_eza = True

        self.potential_percent = snap_potential_percentage(self.potential_percent)
        if self.is_rainbow and self.potential_percent == 0:
            self.potential_percent = 100
        elif self.potential_percent >= 100:
            self.potential_percent = 100
            self.is_rainbow = True
        elif self.is_rainbow and self.potential_percent < 100:
            self.potential_percent = 100

        if not self.element_name:
            base_type = TYPE_NAMES.get(self.element % 10, "AGL")
            if self.element >= 20:
                self.element_name = f"Extreme {base_type}"
                self.card_class = "Extreme"
            elif self.element >= 10:
                self.element_name = f"Super {base_type}"
                self.card_class = "Super"
            else:
                self.element_name = base_type
                self.card_class = ""

        if not self.links:
            self.links = []
        if not self.link_ids:
            self.link_ids = []
        if not self.categories:
            self.categories = []
        if not self.category_ids:
            self.category_ids = []

        if precomputed_profile is not None:
            if self.base_form is None:
                self.base_form = CardForm(
                    form_id=self.id,
                    form_index=0,
                    form_name=self.name,
                    element=self.element,
                    links=list(self.links),
                    link_ids=list(self.link_ids),
                    passive_skill_text=self.passive_skill,
                    super_attack_text=self.super_attack,
                    min_turn=1,
                )
            self.defense_profile = precomputed_profile
        else:
            snap = parse_passive_snapshot(
                self.passive_skill or "",
                self.super_attack or "",
                self.active_skill_effect or "",
            )
            if self.base_form is None:
                self.base_form = CardForm(
                    form_id=self.id,
                    form_index=0,
                    form_name=self.name,
                    element=self.element,
                    links=list(self.links),
                    link_ids=list(self.link_ids),
                    passive_skill_text=self.passive_skill,
                    super_attack_text=self.super_attack,
                    passive_tags=passive_tags_from_snapshot(snap),
                    sa_tags=SATags(
                        stacks_def=snap.stacks_def,
                        stacks_atk=snap.stacks_atk,
                        raise_def_turns=snap.raise_def_turns,
                        raise_atk_turns=snap.raise_atk_turns,
                        is_aoe=snap.is_aoe,
                    ),
                    min_turn=1,
                )
            self.defense_profile = build_defense_profile(
                snap,
                self.base_form,
                has_passive_text=bool((self.passive_skill or "").strip()),
            )
        self._profile_initialized = True

    def __setattr__(self, name: str, value: Any) -> None:
        object.__setattr__(self, name, value)
        if getattr(self, "_profile_initialized", False) and name in (
            "passive_skill",
            "super_attack",
            "active_skill_effect",
            "base_form",
        ):
            snap = parse_passive_snapshot(
                self.passive_skill or "",
                self.super_attack or "",
                self.active_skill_effect or "",
            )
            object.__setattr__(
                self,
                "defense_profile",
                build_defense_profile(
                    snap,
                    self.base_form,
                    has_passive_text=bool((self.passive_skill or "").strip()),
                ),
            )

    @property
    def card_id(self) -> int:
        return self.id

    @property
    def canonical_identity(self) -> int:
        return (
            self.canonical_id if self.canonical_id is not None else get_canonical_card_id(self.id)
        )

    @property
    def full_name(self) -> str:
        return f"{self.name} - {self.subname}" if self.subname else self.name

    @property
    def type_tag(self) -> str:
        elem_name = (self.element_name or "").upper()
        for t in ("AGL", "TEQ", "INT", "STR", "PHY"):
            if t in elem_name:
                return t
        return TYPE_NAMES.get(self.element % 10, "AGL")

    @property
    def is_lr(self) -> bool:
        raw_rarity: Any = self.rarity
        if isinstance(raw_rarity, int):
            return raw_rarity >= 5
        try:
            return int(raw_rarity) >= 5
        except (ValueError, TypeError):
            return str(raw_rarity).upper() == "LR"

    @property
    def permanent_damage_reduction_percent(self) -> int:
        return self.defense_profile.permanent_dr

    @property
    def is_dr_permanent(self) -> bool:
        return self.defense_profile.is_dr_permanent

    @property
    def dr_turns_limit(self) -> int | None:
        return self.defense_profile.dr_turns_limit

    @property
    def is_guard_permanent(self) -> bool:
        return self.defense_profile.is_guard_permanent

    @property
    def is_guard_unconditional(self) -> bool:
        return self.defense_profile.is_guard_unconditional

    @property
    def guard_turns_limit(self) -> int | None:
        return self.defense_profile.guard_turns_limit

    @property
    def is_dodge_permanent(self) -> bool:
        return self.defense_profile.is_dodge_permanent

    @property
    def dodge_turns_limit(self) -> int | None:
        return self.defense_profile.dodge_turns_limit

    @property
    def pre_hit_guard(self) -> bool:
        return self.defense_profile.pre_hit_guard

    @property
    def pre_hit_dr_percent(self) -> int:
        return self.defense_profile.pre_hit_dr

    @property
    def has_on_hit_defense(self) -> bool:
        return self.defense_profile.has_on_hit_defense

    @property
    def has_on_hit_guard(self) -> bool:
        return self.defense_profile.has_on_hit_guard

    @property
    def has_on_hit_dr(self) -> bool:
        return self.defense_profile.has_on_hit_dr

    @property
    def has_on_hit_def(self) -> bool:
        return self.defense_profile.has_on_hit_def

    @property
    def is_once_only_dr(self) -> bool:
        return self.defense_profile.is_once_only_dr

    @property
    def has_pre_attack_only_dr(self) -> bool:
        return self.defense_profile.has_pre_attack_only_dr

    @property
    def pre_attack_dr_percent(self) -> int:
        return self.defense_profile.pre_attack_dr

    @property
    def pre_attack_dr_ki_req(self) -> int | None:
        return self.defense_profile.pre_attack_ki_req

    @property
    def has_pre_attack_only_guard(self) -> bool:
        return self.defense_profile.has_pre_attack_only_guard

    @property
    def has_slot_2_3_guard(self) -> bool:
        return self.defense_profile.has_slot_2_3_guard

    @property
    def has_slot_1_only_guard(self) -> bool:
        return self.defense_profile.has_slot_1_only_guard

    @property
    def has_slot_1_only_dr(self) -> bool:
        return self.defense_profile.has_slot_1_only_dr

    @property
    def has_enemy_conditional_defense(self) -> bool:
        return self.defense_profile.has_enemy_conditional_defense

    @property
    def enemy_conditional_categories(self) -> list[str]:
        return list(self.defense_profile.enemy_conditional_categories)

    @property
    def enemy_conditional_classes(self) -> list[str]:
        return list(self.defense_profile.enemy_conditional_classes)

    @property
    def enemy_conditional_dr(self) -> int:
        return self.defense_profile.enemy_conditional_dr

    @property
    def enemy_conditional_guard(self) -> bool:
        return self.defense_profile.enemy_conditional_guard

    @property
    def enemy_conditional_dodge(self) -> int:
        return self.defense_profile.enemy_conditional_dodge

    def check_enemy_conditions_match_phase(self, phase: Any) -> bool:
        """Returns True if this card has no enemy conditions, or if the phase satisfies them."""
        prof = self.defense_profile
        if not prof.has_enemy_conditional_defense:
            return True
        if not phase:
            return False

        bosses = getattr(phase, "bosses", [])
        if not bosses:
            return False

        req_cats = [c.lower() for c in prof.enemy_conditional_categories]
        req_classes = [c.lower() for c in prof.enemy_conditional_classes]

        for b in bosses:
            b_cats = [c.lower() for c in getattr(b, "categories", [])]
            if not b_cats:
                b_cats = [
                    c.lower() for c in infer_boss_categories_from_name(getattr(b, "name", ""))
                ]

            b_elem = getattr(b, "element", 0)
            b_class = "extreme" if b_elem >= 20 else ("super" if b_elem >= 10 else "")
            if not b_class and getattr(b, "card_class", ""):
                b_class = getattr(b, "card_class", "").lower()

            cat_match = any(rc in b_cats for rc in req_cats) if req_cats else True
            class_match = (b_class in req_classes) if req_classes else True

            if (req_cats or req_classes) and cat_match and class_match:
                return True

        return False

    def check_enemy_conditions_match_all_phases(self, boss_stage: Any) -> tuple[bool, list[int]]:
        """Checks whether enemy conditions match across all phases of boss_stage."""
        if not self.defense_profile.has_enemy_conditional_defense:
            return True, []
        if not boss_stage or not getattr(boss_stage, "phases", None):
            return False, []

        failing: list[int] = []
        for p in boss_stage.phases:
            p_idx = getattr(p, "phase_index", 1)
            if not self.check_enemy_conditions_match_phase(p):
                failing.append(p_idx)

        return len(failing) == 0, failing

    @property
    def has_guard(self) -> bool:
        return self.defense_profile.has_guard

    @property
    def has_damage_reduction(self) -> bool:
        return self.defense_profile.max_dr > 0

    @property
    def damage_reduction_percent(self) -> int:
        return self.defense_profile.max_dr

    @property
    def has_dodge(self) -> bool:
        return self.defense_profile.has_dodge

    @property
    def dodge_chance_percent(self) -> int:
        return self.defense_profile.dodge_chance_percent

    @property
    def has_stacking_def(self) -> bool:
        return self.defense_profile.has_stacking_def

    @property
    def raises_def_on_sa(self) -> bool:
        return self.defense_profile.raises_def_on_sa

    @property
    def has_slot_2_3_buff(self) -> bool:
        return self.defense_profile.has_slot_2_3_buff

    @property
    def has_slot_1_buff(self) -> bool:
        return self.defense_profile.has_slot_1_buff

    @property
    def has_slot_2_buff(self) -> bool:
        return self.defense_profile.has_slot_2_buff

    @property
    def has_slot_3_buff(self) -> bool:
        return self.defense_profile.has_slot_3_buff

    @property
    def is_slot_1_or_3_only(self) -> bool:
        return self.defense_profile.is_slot_1_or_3_only

    @property
    def slot_1_dr_percent(self) -> int:
        return self.defense_profile.slot_1_dr

    @property
    def slot_1_dodge_percent(self) -> int:
        return self.defense_profile.slot_1_dodge

    @property
    def slot_3_dr_percent(self) -> int:
        return self.defense_profile.slot_3_dr

    @property
    def slot_3_dodge_percent(self) -> int:
        return self.defense_profile.slot_3_dodge

    @property
    def has_stacking_atk(self) -> bool:
        return self.defense_profile.has_stacking_atk

    @property
    def has_revive(self) -> bool:
        return self.defense_profile.has_revive

    @property
    def has_standby(self) -> bool:
        return self.defense_profile.has_standby

    @property
    def has_active_skill(self) -> bool:
        return self.defense_profile.has_active_skill

    @property
    def has_domain(self) -> bool:
        return self.defense_profile.has_domain

    @property
    def has_target_taunt(self) -> bool:
        return self.defense_profile.has_target_taunt

    @property
    def has_support(self) -> bool:
        return self.defense_profile.has_support

    @property
    def has_rainbow_orb_changing(self) -> bool:
        return self.defense_profile.has_rainbow_orb_changing

    @property
    def has_orb_changing(self) -> bool:
        return self.defense_profile.has_orb_changing

    @property
    def has_orb_conditional_defense(self) -> bool:
        return self.defense_profile.has_orb_conditional_defense

    @property
    def is_extreme(self) -> bool:
        return self.element >= 20

    @property
    def is_super(self) -> bool:
        return 10 <= self.element < 20

    @property
    def is_orb_hungry(self) -> bool:
        return self.defense_profile.is_orb_hungry

    @property
    def has_additionals_or_crit(self) -> bool:
        return self.defense_profile.has_additionals_or_crit

    @property
    def has_aoe(self) -> bool:
        return self.defense_profile.has_aoe

    @property
    def lowers_enemy_atk(self) -> bool:
        return self.defense_profile.lowers_enemy_atk

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "subname": self.subname,
            "rarity": self.rarity,
            "element": self.element,
            "element_name": self.element_name,
            "card_class": self.card_class,
            "leader_skill": self.leader_skill,
            "leader_spec": self.leader_spec.to_dict() if self.leader_spec else None,
            "passive_skill": self.passive_skill,
            "super_attack": self.super_attack,
            "categories": self.categories,
            "category_ids": self.category_ids,
            "links": self.links,
            "link_ids": self.link_ids,
            "thumb_url": self.thumb_url,
            "has_eza": self.has_eza,
            "is_eza": self.is_eza,
            "is_seza": self.is_seza,
            "is_rainbow": self.is_rainbow,
            "potential_percent": self.potential_percent,
            "swipe_page": self.swipe_page,
            "grid_slot": self.grid_slot,
            "is_tank_override": self.is_tank_override,
            "is_friend_leader": self.is_friend_leader,
            "standby_skill_name": self.standby_skill_name,
            "standby_skill_condition": self.standby_skill_condition,
            "standby_skill_effect": self.standby_skill_effect,
            "active_skill_name": self.active_skill_name,
            "active_skill_condition": self.active_skill_condition,
            "active_skill_effect": self.active_skill_effect,
            "canonical_id": self.canonical_identity,
            "is_art_variant": self.is_art_variant,
            "base_form": self.base_form.to_dict() if self.base_form else None,
            "transformations": [t.to_dict() for t in self.transformations],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any] | Any) -> DokkanCard:
        if isinstance(data, DokkanCard):
            return data
        if not isinstance(data, dict):
            raise TypeError(f"Expected dict for DokkanCard.from_dict, got {type(data)}")
        cid = _safe_int(data.get("id"), 0)
        leader_spec_data = data.get("leader_spec")
        leader_spec = LeaderSkillSpec.from_dict(leader_spec_data) if leader_spec_data else None

        base_form_data = data.get("base_form")
        base_form = CardForm.from_dict(base_form_data) if base_form_data else None

        transforms_data = data.get("transformations") or []
        transformations = [
            CardForm.from_dict(t) for t in transforms_data if isinstance(t, (dict, CardForm))
        ]

        raw_tank_override = data.get("is_tank_override")
        if raw_tank_override is not None:
            if isinstance(raw_tank_override, str):
                is_tank_override = raw_tank_override.strip().lower() in ("true", "1")
            else:
                is_tank_override = bool(raw_tank_override)
        else:
            is_tank_override = None

        return cls(
            id=cid,
            name=_safe_str(data.get("name"), "Unknown") or "Unknown",
            subname=_safe_str(data.get("subname"), ""),
            rarity=_safe_int(data.get("rarity"), 4),
            element=_safe_int(data.get("element"), 0),
            element_name=_safe_str(data.get("element_name"), ""),
            card_class=_safe_str(data.get("card_class"), ""),
            leader_skill=_safe_str(data.get("leader_skill"), ""),
            leader_spec=leader_spec,
            passive_skill=_safe_str(data.get("passive_skill"), ""),
            super_attack=_safe_str(data.get("super_attack"), ""),
            categories=list(data.get("categories") or []),
            category_ids=list(data.get("category_ids") or []),
            links=list(data.get("links") or []),
            link_ids=list(data.get("link_ids") or []),
            thumb_url=_safe_str(data.get("thumb_url"), ""),
            has_eza=_safe_bool(data.get("has_eza"), False),
            is_eza=_safe_bool(data.get("is_eza"), False),
            is_seza=_safe_bool(data.get("is_seza"), False),
            is_rainbow=_safe_bool(data.get("is_rainbow"), False),
            potential_percent=snap_potential_percentage(data.get("potential_percent")),
            swipe_page=_safe_int(data.get("swipe_page"), 0),
            grid_slot=_safe_int(data.get("grid_slot"), 0),
            is_tank_override=is_tank_override,
            is_friend_leader=_safe_bool(data.get("is_friend_leader"), False),
            standby_skill_name=_safe_str(data.get("standby_skill_name"), ""),
            standby_skill_condition=_safe_str(data.get("standby_skill_condition"), ""),
            standby_skill_effect=_safe_str(data.get("standby_skill_effect"), ""),
            active_skill_name=_safe_str(data.get("active_skill_name"), ""),
            active_skill_condition=_safe_str(data.get("active_skill_condition"), ""),
            active_skill_effect=_safe_str(data.get("active_skill_effect"), ""),
            canonical_id=(
                _safe_int(data.get("canonical_id"))
                if data.get("canonical_id") is not None
                else None
            ),
            is_art_variant=_safe_bool(
                data.get("is_art_variant")
                if data.get("is_art_variant") is not None
                else is_art_variant(cid),
                False,
            ),
            base_form=base_form,
            transformations=transformations,
        )

    @classmethod
    def from_dokkandb(
        cls,
        data: dict[str, Any],
        is_rainbow: bool = False,
        is_eza: bool | None = None,
        is_seza: bool | None = None,
    ) -> DokkanCard:
        from dokkan_eza_link_farmer.ai.dokkandb_parser import parse_card_from_dokkandb

        return parse_card_from_dokkandb(
            cls=cls,
            data=data,
            is_rainbow=is_rainbow,
            is_eza=is_eza,
            is_seza=is_seza,
        )


@dataclass(slots=True)
class RotationPair:
    """A pair of cards locked together in main rotation."""

    slot1: DokkanCard
    slot2: DokkanCard
    shared_links: list[str]
    shared_ki_links: list[str]
    synergy_score: float

    def to_dict(self) -> dict[str, Any]:
        """Serializes RotationPair into a dictionary for JSON persistence."""
        return {
            "slot1": self.slot1.to_dict(),
            "slot2": self.slot2.to_dict(),
            "shared_links": list(self.shared_links),
            "shared_ki_links": list(self.shared_ki_links),
            "synergy_score": self.synergy_score,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any] | Any) -> RotationPair:
        if isinstance(data, RotationPair):
            return data
        if not isinstance(data, dict):
            raise TypeError(f"Expected dict for RotationPair.from_dict, got {type(data)}")

        slot1_raw = data["slot1"]
        slot2_raw = data["slot2"]
        slot1 = slot1_raw if isinstance(slot1_raw, DokkanCard) else DokkanCard.from_dict(slot1_raw)
        slot2 = slot2_raw if isinstance(slot2_raw, DokkanCard) else DokkanCard.from_dict(slot2_raw)

        shared_links = list(data.get("shared_links") or [])
        shared_ki_links = list(data.get("shared_ki_links") or [])
        score = _safe_float(data.get("synergy_score"), 0.0)

        return cls(
            slot1=slot1,
            slot2=slot2,
            shared_links=shared_links,
            shared_ki_links=shared_ki_links,
            synergy_score=score,
        )


@dataclass(slots=True)
class TeamRecommendation:
    """Complete team build suggestion with tactical instructions."""

    leader: DokkanCard
    friend_leader: DokkanCard
    rotation_a: RotationPair
    rotation_b: RotationPair
    floaters: list[DokkanCard]
    all_cards: list[DokkanCard]
    tactical_analysis: str
    recommended_items: list[str] = field(default_factory=list)
    turn_plan: list[str] = field(default_factory=list)
    ai_reasoning: str | None = None
    target_missions: list[Any] = field(default_factory=list)
    mission_summary: str | None = None
    boss_stage: Any = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "leader": self.leader.to_dict(),
            "friend_leader": self.friend_leader.to_dict(),
            "rotation_a": self.rotation_a.to_dict(),
            "rotation_b": self.rotation_b.to_dict(),
            "floaters": [c.to_dict() for c in self.floaters],
            "all_cards": [c.to_dict() for c in self.all_cards],
            "tactical_analysis": self.tactical_analysis,
            "recommended_items": list(self.recommended_items),
            "turn_plan": list(self.turn_plan),
            "ai_reasoning": self.ai_reasoning,
            "target_missions": self.target_missions,
            "mission_summary": self.mission_summary,
            "boss_stage": (
                self.boss_stage.to_dict()
                if hasattr(self.boss_stage, "to_dict")
                else self.boss_stage
            ),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any] | Any) -> TeamRecommendation:
        if isinstance(data, cls):
            return data
        if not isinstance(data, dict):
            raise TypeError(f"Expected dict for TeamRecommendation.from_dict, got {type(data)}")
        boss_data = data.get("boss_stage")
        boss_stage = BossStage.from_dict(boss_data) if boss_data else None
        return cls(
            leader=DokkanCard.from_dict(data["leader"]),
            friend_leader=DokkanCard.from_dict(data["friend_leader"]),
            rotation_a=RotationPair.from_dict(data["rotation_a"]),
            rotation_b=RotationPair.from_dict(data["rotation_b"]),
            floaters=[DokkanCard.from_dict(c) for c in (data.get("floaters") or [])],
            all_cards=[DokkanCard.from_dict(c) for c in (data.get("all_cards") or [])],
            tactical_analysis=_safe_str(data.get("tactical_analysis"), ""),
            recommended_items=list(data.get("recommended_items") or []),
            turn_plan=list(data.get("turn_plan") or []),
            ai_reasoning=data.get("ai_reasoning"),
            target_missions=list(data.get("target_missions") or []),
            mission_summary=data.get("mission_summary"),
            boss_stage=boss_stage,
        )


__all__ = [
    "CANONICAL_POTENTIAL_PERCENTAGES",
    "TYPE_NAMES",
    "CardForm",
    "DefenseProfile",
    "DokkanCard",
    "LeaderSkillSpec",
    "PassiveTags",
    "RotationPair",
    "SATags",
    "TeamConditionalBuff",
    "TeamRecommendation",
    "build_defense_profile",
    "leader_spec_from_parsed",
    "parse_dodge_percentage_from_text",
    "passive_tags_from_snapshot",
    "sa_tags_from_parsed",
    "snap_potential_percentage",
    "team_buffs_from_parsed",
]
