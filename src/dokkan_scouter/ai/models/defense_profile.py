"""Precomputed defensive profile and team-conditional defensive buff models."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, cast

from dokkan_scouter.ai.models._coerce import (
    safe_bool as _safe_bool,
)
from dokkan_scouter.ai.models._coerce import (
    safe_int as _safe_int,
)
from dokkan_scouter.ai.models._coerce import (
    safe_str as _safe_str,
)

if TYPE_CHECKING:
    from collections.abc import Sequence

    from dokkan_scouter.ai.models.card_models import CardForm, DokkanCard


@dataclass(frozen=True, slots=True)
class GeneralizedMechanicsSnapshot:
    """Comprehensive generalized card mechanics extracted from passive + SA text."""

    has_scouter: bool = False
    scouter_turns: int = 0
    has_ally_cover: bool = False
    has_counter: bool = False
    has_sa_nullify: bool = False
    has_ki_blast_absorb: bool = False
    has_survive_ko: bool = False
    has_action_break: bool = False
    has_heal: bool = False
    heal_hp_pct: int = 0
    has_giant_form: bool = False
    crit_chance_percent: int = 0
    is_effective_all_types: bool = False
    additional_sa_count: int = 0
    has_guaranteed_hit: bool = False
    cancels_enemy_evasion: bool = False
    disables_enemy_guard: bool = False
    has_per_orb_scaling: bool = False
    cannot_attack: bool = False
    ally_support_atk_pct: int = 0
    ally_support_def_pct: int = 0
    ally_support_dr_pct: int = 0
    ally_support_crit_pct: int = 0
    ally_support_ki: int = 0
    ally_support_turns: int = 1
    seals_sa: bool = False
    stuns_enemy: bool = False
    lowers_enemy_def: bool = False
    stacks_on_hit: bool = False
    stacks_on_attack: bool = False
    stacks_on_dodge: bool = False
    has_turn_decay: bool = False
    has_hp_conditional_defense: bool = False
    ki_sot: int = 0
    ki_per_sphere: int = 0
    ki_per_rainbow_sphere: int = 0
    ki_per_type_sphere: int = 0
    ki_buildup_max: int = 0
    max_ki_requirement: int = 0
    receive_ki_requirement: int = 0
    min_spheres_required: int = 0
    is_ki_self_sufficient: bool = False
    has_on_hit_offensive_or_support: bool = False
    has_on_evade_buildup: bool = False
    has_slot_2_3_orb_or_support: bool = False

    def to_dict(self) -> dict[str, Any]:
        """Serializes snapshot to a JSON-safe dictionary."""
        return {name: getattr(self, name) for name in self.__slots__}

    @classmethod
    def from_dict(cls, data: dict[str, Any] | Any) -> GeneralizedMechanicsSnapshot:
        """Deserializes snapshot from a dictionary."""
        if isinstance(data, cls):
            return data
        if not isinstance(data, dict):
            return cls()
        raw = cast("dict[str, Any]", data)
        kwargs: dict[str, Any] = {}
        for name, fld in cls.__dataclass_fields__.items():
            if isinstance(fld.default, bool):
                kwargs[name] = _safe_bool(raw.get(name), fld.default)
            else:
                kwargs[name] = _safe_int(raw.get(name), fld.default)
        return cls(**kwargs)


@dataclass(frozen=True, slots=True)
class ParsedTeamBuff:
    condition_type: str
    req_class: str | None = None
    req_categories: tuple[str, ...] = ()
    min_allies: int = 0
    all_allies: bool = False
    same_turn: bool = False
    has_orb_alternative: bool = False
    orb_count: int = 0
    dr_percent: int = 0
    is_pre_attack_only_dr: bool = False
    has_guard: bool = False
    dodge_percent: int = 0
    def_percent: int = 0
    is_on_receive_def: bool = False
    ki_with_orb_bonus: int = 0
    grants_additional_sa: bool = False
    ally_support_pct: int = 0
    per_ally_dr: int = 0
    per_ally_dodge: int = 0
    max_dr: int = 0
    max_dodge: int = 0
    name_substr: str = ""
    or_group_id: int = 0


@dataclass(frozen=True, slots=True)
class ParsedPassiveSnapshot:
    sot_def_pct: int = 0
    max_dr: int = 0
    dr_base_for_tags: int = 0
    permanent_dr: int = 0
    pre_hit_dr: int = 0
    is_dr_permanent: bool = False
    dr_turns_limit: int | None = None
    has_guard: bool = False
    has_tag_guard: bool = False
    pre_hit_guard: bool = False
    is_guard_permanent: bool = False
    is_guard_unconditional: bool = False
    guard_turns_limit: int | None = None
    has_domain_guard: bool = False
    has_domain_only_guard: bool = False
    has_orb_conditional_defense: bool = False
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
    is_dodge_permanent: bool = False
    dodge_turns_limit: int | None = None
    has_revive: bool = False
    has_taunt: bool = False
    has_support: bool = False
    has_standby: bool = False
    has_domain: bool = False
    has_orb_changing: bool = False
    has_rainbow_orb_changing: bool = False
    slot1_viable: bool = False
    has_active_skill: bool = False
    has_additionals_or_crit: bool = False
    is_aoe: bool = False
    lowers_enemy_atk: bool = False
    stacks_def: bool = False
    raises_def_on_sa: bool = False
    stacks_atk: bool = False
    raise_def_turns: int = 0
    raise_atk_turns: int = 0
    sa_raw_dodge: int = 0
    sa_effective_dodge: int = 0
    has_rng_guard_clause: bool = False
    has_disables_enemy_guard_only: bool = False
    has_normal_only_dr_clause: bool = False
    has_slot1_def_text_clause: bool = False
    has_slot1_guard_text: bool = False
    has_reversible_exchange: bool = False
    exchange_unlock_turn: int | None = None
    exchange_early_turn: int = 1
    exchange_from_entry_turn: bool = False
    exchange_unlock_categories: tuple[str, ...] = ()
    exchange_unlock_class: str | None = None
    exchange_unlock_min_allies: int = 1
    exchange_unlock_min_enemies: int = 0
    team_conditional_buffs: tuple[ParsedTeamBuff, ...] = ()
    mechanics: GeneralizedMechanicsSnapshot = field(default_factory=GeneralizedMechanicsSnapshot)


@dataclass(slots=True)
class TeamConditionalBuff:
    """Defensive buff conditionally activated by team composition or turn allies."""

    condition_type: str = "class_count"
    req_class: str | None = None
    req_categories: list[str] = field(default_factory=list[str])
    name_substr: str | None = None
    min_allies: int = 1
    all_allies: bool = False
    same_turn: bool = False
    has_orb_alternative: bool = False
    orb_count: int = 0
    dr_percent: int = 0
    is_pre_attack_only_dr: bool = False
    has_guard: bool = False
    dodge_percent: int = 0
    def_percent: int = 0
    is_on_receive_def: bool = False
    ki_with_orb_bonus: int = 0
    grants_additional_sa: bool = False
    ally_support_pct: int = 0
    per_ally_dr: int = 0
    per_ally_dodge: int = 0
    max_dr: int = 0
    max_dodge: int = 0
    is_pre_attack: bool = True
    or_group_id: int = 0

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
            "is_pre_attack_only_dr": self.is_pre_attack_only_dr,
            "has_guard": self.has_guard,
            "dodge_percent": self.dodge_percent,
            "def_percent": self.def_percent,
            "is_on_receive_def": self.is_on_receive_def,
            "ki_with_orb_bonus": self.ki_with_orb_bonus,
            "grants_additional_sa": self.grants_additional_sa,
            "ally_support_pct": self.ally_support_pct,
            "per_ally_dr": self.per_ally_dr,
            "per_ally_dodge": self.per_ally_dodge,
            "max_dr": self.max_dr,
            "max_dodge": self.max_dodge,
            "is_pre_attack": self.is_pre_attack,
            "or_group_id": self.or_group_id,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any] | Any) -> TeamConditionalBuff:
        if isinstance(data, cls):
            return data
        if not isinstance(data, dict):
            return cls()
        data = cast("dict[str, Any]", data)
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
            is_pre_attack_only_dr=_safe_bool(data.get("is_pre_attack_only_dr"), False),
            has_guard=_safe_bool(data.get("has_guard"), False),
            dodge_percent=_safe_int(data.get("dodge_percent"), 0),
            def_percent=_safe_int(data.get("def_percent"), 0),
            is_on_receive_def=_safe_bool(data.get("is_on_receive_def"), False),
            ki_with_orb_bonus=_safe_int(data.get("ki_with_orb_bonus"), 0),
            grants_additional_sa=_safe_bool(data.get("grants_additional_sa"), False),
            ally_support_pct=_safe_int(data.get("ally_support_pct"), 0),
            per_ally_dr=_safe_int(data.get("per_ally_dr"), 0),
            per_ally_dodge=_safe_int(data.get("per_ally_dodge"), 0),
            max_dr=_safe_int(data.get("max_dr"), 0),
            max_dodge=_safe_int(data.get("max_dodge"), 0),
            is_pre_attack=_safe_bool(data.get("is_pre_attack"), True),
            or_group_id=_safe_int(data.get("or_group_id"), 0),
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
            is_pre_attack_only_dr=b.is_pre_attack_only_dr,
            has_guard=b.has_guard,
            dodge_percent=b.dodge_percent,
            def_percent=b.def_percent,
            is_on_receive_def=b.is_on_receive_def,
            ki_with_orb_bonus=b.ki_with_orb_bonus,
            grants_additional_sa=b.grants_additional_sa,
            ally_support_pct=b.ally_support_pct,
            per_ally_dr=b.per_ally_dr,
            per_ally_dodge=b.per_ally_dodge,
            max_dr=b.max_dr,
            max_dodge=b.max_dodge,
            or_group_id=b.or_group_id,
        )
        for b in items
    ]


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
    exchange_unlock_turn: int | None = None
    exchange_early_turn: int = 1
    exchange_from_entry_turn: bool = False
    exchange_unlock_categories: tuple[str, ...] = ()
    exchange_unlock_class: str | None = None
    exchange_unlock_min_allies: int = 1
    exchange_unlock_min_enemies: int = 0
    team_conditional_buffs: tuple[TeamConditionalBuff, ...] = ()
    mechanics: GeneralizedMechanicsSnapshot = field(default_factory=GeneralizedMechanicsSnapshot)

    @property
    def has_team_exchange_condition(self) -> bool:
        """True when Reversible Exchange unlock turn depends on team categories or class count."""
        return bool(self.exchange_unlock_categories or self.exchange_unlock_class)

    @property
    def permanent_dr_percent(self) -> int:
        """Alias for ``permanent_dr`` matching ``PassiveTags.permanent_dr_percent``."""
        return self.permanent_dr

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
        or (is_once_only_dr and pre_hit_dr < 50 and not pre_hit_guard)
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
        exchange_unlock_turn=snap.exchange_unlock_turn,
        exchange_early_turn=snap.exchange_early_turn,
        exchange_from_entry_turn=snap.exchange_from_entry_turn,
        exchange_unlock_categories=snap.exchange_unlock_categories,
        exchange_unlock_class=snap.exchange_unlock_class,
        exchange_unlock_min_allies=snap.exchange_unlock_min_allies,
        exchange_unlock_min_enemies=snap.exchange_unlock_min_enemies,
        team_conditional_buffs=team_buffs,
        mechanics=snap.mechanics,
    )


def resolve_exchange_unlock_turn(
    card: DokkanCard,
    prof: DefenseProfile,
    selected_team: Sequence[DokkanCard] | None = None,
    phase: Any = None,
) -> int:
    """Resolve the effective unlock turn for a Reversible Exchange unit."""
    if prof.exchange_unlock_categories and selected_team:
        req_cats = {c.lower() for c in prof.exchange_unlock_categories}
        matched_allies = sum(
            1
            for ally in selected_team
            if ally.id != card.id and bool(req_cats & {c.lower() for c in (ally.categories or [])})
        )
        if matched_allies >= max(1, prof.exchange_unlock_min_allies):
            return prof.exchange_early_turn
    if prof.exchange_unlock_class and selected_team:
        want_super = prof.exchange_unlock_class == "Super"
        cls_cnt = sum(
            1
            for ally in selected_team
            if (
                bool(
                    getattr(ally, "is_super", False)
                    or (10 <= (getattr(ally, "element", 0) or 0) < 20)
                )
                if want_super
                else bool(
                    getattr(ally, "is_extreme", False) or (getattr(ally, "element", 0) or 0) >= 20
                )
            )
        )
        if cls_cnt >= max(1, prof.exchange_unlock_min_allies):
            return prof.exchange_early_turn
    if (
        prof.exchange_unlock_min_enemies > 0
        and phase is not None
        and int(getattr(phase, "enemy_count", 1) or 1) >= prof.exchange_unlock_min_enemies
    ):
        return prof.exchange_early_turn
    if prof.exchange_unlock_turn is not None:
        return prof.exchange_unlock_turn
    if card.transformations:
        return int(card.transformations[0].min_turn or 1)
    return 1


__all__ = [
    "DefenseProfile",
    "TeamConditionalBuff",
    "build_defense_profile",
    "team_buffs_from_parsed",
]
