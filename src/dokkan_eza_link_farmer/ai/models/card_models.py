"""Dokkan Battle card domain definitions, tactical tags, and DefenseProfile."""

from __future__ import annotations

from dataclasses import InitVar, dataclass, field
from typing import TYPE_CHECKING, Any, cast

if TYPE_CHECKING:
    from dokkan_eza_link_farmer.ai.parsers.card_mechanics_parser import (
        ParsedExSuperAttack,
        ParsedUnitSuperAttack,
    )

from dokkan_eza_link_farmer.ai.combat.defense_profile import (
    DefenseProfile,
    TeamConditionalBuff,
    build_defense_profile,
    team_buffs_from_parsed,
)
from dokkan_eza_link_farmer.ai.models.art_variants import (
    get_canonical_card_id,
    is_art_variant,
)
from dokkan_eza_link_farmer.ai.models.boss_models import (
    TYPE_NAMES,
    infer_boss_categories_from_name,
)
from dokkan_eza_link_farmer.ai.parsers._coerce import (
    safe_bool as _safe_bool,
)
from dokkan_eza_link_farmer.ai.parsers._coerce import (
    safe_float as _safe_float,
)
from dokkan_eza_link_farmer.ai.parsers._coerce import (
    safe_int as _safe_int,
)
from dokkan_eza_link_farmer.ai.parsers._coerce import (
    safe_str as _safe_str,
)
from dokkan_eza_link_farmer.ai.parsers.skill_parser import (
    ParsedPassiveSnapshot,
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


@dataclass(slots=True)
class CardForm:
    """Represents an individual character form or in-battle transformation."""

    form_id: int = 0
    form_index: int = 0
    form_name: str = ""
    element: int = 0
    links: list[str] = field(default_factory=list[str])
    link_ids: list[int] = field(default_factory=list[int])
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
        data = cast("dict[str, Any]", data)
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
    categories: list[str] = field(default_factory=list[str])
    category_ids: list[int] = field(default_factory=list[int])
    links: list[str] = field(default_factory=list[str])
    link_ids: list[int] = field(default_factory=list[int])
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
    transformations: list[CardForm] = field(default_factory=list[CardForm])
    unit_super_attacks: tuple[ParsedUnitSuperAttack, ...] = ()
    ex_super_attack: ParsedExSuperAttack | None = None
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
                    passive_tags=PassiveTags.from_snapshot(snap),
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
        data = cast("dict[str, Any]", data)
        cid = _safe_int(data.get("id"), 0)
        leader_spec_data = data.get("leader_spec")
        leader_spec = LeaderSkillSpec.from_dict(leader_spec_data) if leader_spec_data else None

        base_form_data = data.get("base_form")
        base_form = CardForm.from_dict(base_form_data) if base_form_data else None

        transforms_data: Any = data.get("transformations") or []
        transformations = [
            t if isinstance(t, CardForm) else CardForm.from_dict(cast("dict[str, Any]", t))
            for t in cast("list[Any]", transforms_data)
            if isinstance(t, (dict, CardForm))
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
        from dokkan_eza_link_farmer.ai.parsers.dokkandb_parser import parse_card_from_dokkandb

        return parse_card_from_dokkandb(
            cls=cls,
            data=data,
            is_rainbow=is_rainbow,
            is_eza=is_eza,
            is_seza=is_seza,
        )


__all__ = [
    "CANONICAL_POTENTIAL_PERCENTAGES",
    "TYPE_NAMES",
    "CardForm",
    "DefenseProfile",
    "DokkanCard",
    "LeaderSkillSpec",
    "PassiveTags",
    "SATags",
    "TeamConditionalBuff",
    "build_defense_profile",
    "parse_dodge_percentage_from_text",
    "snap_potential_percentage",
    "team_buffs_from_parsed",
]
