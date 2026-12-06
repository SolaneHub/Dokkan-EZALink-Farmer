"""Optional local LLM Advisor and deterministic fallback engine.

Provides prompt formatting for local Ollama/OpenAI-compatible inference,
<think> tag stripping, structured JSON parsing, and zero-crash deterministic
fallback to Candidate #1 when disabled, offline, timed out, malformed, or
returning hallucinated IDs.
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import re
from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING, Any

import requests

from dokkan_eza_link_farmer.ai.card_heuristics import (
    get_tactical_form_timeline,
    is_slot1_viable,
)
from dokkan_eza_link_farmer.ai.damage_engine import calculate_damage_taken
from dokkan_eza_link_farmer.ai.passive_parser import calculate_team_conditional_defense
from dokkan_eza_link_farmer.ai.tactical_dictionary import SLOT_2_3_LOCKED_IDS

if TYPE_CHECKING:
    from dokkan_eza_link_farmer.ai.boss_models import BossStage
    from dokkan_eza_link_farmer.ai.card_models import DokkanCard
    from dokkan_eza_link_farmer.ai.client import DokkanAIClient
    from dokkan_eza_link_farmer.ai.solver import CandidateEvaluation

logger = logging.getLogger(__name__)


class AIModelFamily(StrEnum):
    """Supported AI model architectures."""

    QWEN = "qwen"
    LLAMA = "llama"
    GEMMA = "gemma"
    PHI = "phi"
    GRANITE = "granite"

    @classmethod
    def from_model_name(cls, model_name: str) -> AIModelFamily:
        low = str(model_name or "").lower()
        for family in (cls.LLAMA, cls.GEMMA, cls.PHI, cls.GRANITE):
            if family.value in low:
                return family
        return cls.QWEN


class SupportedAIModel(StrEnum):
    """Officially supported models for local AI inference."""

    LLAMA_3_2_3B = "llama3.2:3b"
    QWEN_2_5_3B = "qwen2.5:3b"
    GEMMA_2_2B = "gemma2:2b"
    PHI_4_MINI = "phi4-mini"
    QWEN_3_5_4B = "qwen3.5:4b"
    QWEN_3_5_9B = "qwen3.5:9b"
    GRANITE_4_MICRO_H = "granite4:micro-h"

    @classmethod
    def list_models(cls) -> list[str]:
        return [m.value for m in cls]

    @classmethod
    def normalize(cls, raw: str = "") -> str:
        """Validates and maps input to one of the supported local models."""
        cleaned = (raw or "").strip().lower()
        if not cleaned:
            return cls.LLAMA_3_2_3B.value
        for m in cls:
            if cleaned in (m.value, m.value.split(":")[0]):
                return m.value
        if "qwen3.5" in cleaned and "9b" in cleaned:
            return cls.QWEN_3_5_9B.value
        aliases: tuple[tuple[str, SupportedAIModel], ...] = (
            ("llama", cls.LLAMA_3_2_3B),
            ("qwen2", cls.QWEN_2_5_3B),
            ("gemma", cls.GEMMA_2_2B),
            ("phi", cls.PHI_4_MINI),
            ("granite", cls.GRANITE_4_MICRO_H),
        )
        for token, model in aliases:
            if token in cleaned:
                return model.value
        return cls.QWEN_3_5_4B.value


@dataclass
class AIConfig:
    """Settings for the optional local Ollama AI inference engine."""

    enabled: bool = False
    provider: str = "ollama"
    base_url: str = "http://localhost:11434/v1"
    model_family: AIModelFamily = AIModelFamily.LLAMA
    model_name: str = SupportedAIModel.LLAMA_3_2_3B.value
    api_key: str = "ollama"
    temperature: float = 0.6
    timeout_seconds: float = 120.0
    max_attempts: int = 10
    num_ctx: int = 8192
    think: bool = False
    keep_alive: str = "30s"

    def to_dict(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled,
            "provider": self.provider,
            "base_url": self.base_url,
            "model_family": self.model_family.value,
            "model_name": self.model_name,
            "api_key": self.api_key,
            "temperature": self.temperature,
            "timeout_seconds": self.timeout_seconds,
            "max_attempts": self.max_attempts,
            "num_ctx": self.num_ctx,
            "think": self.think,
            "keep_alive": self.keep_alive,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> AIConfig:
        if not data:
            return cls()

        raw_model = str(data.get("model_name") or SupportedAIModel.LLAMA_3_2_3B.value)
        model_name = SupportedAIModel.normalize(raw_model)
        family_raw = data.get("model_family")
        valid_families = {f.value for f in AIModelFamily}
        if family_raw and str(family_raw).lower() in valid_families:
            family = AIModelFamily(str(family_raw).lower())
        else:
            family = AIModelFamily.from_model_name(model_name)

        raw_url = str(data.get("base_url") or "http://localhost:11434/v1")
        if raw_url and not raw_url.endswith(("/v1", "/v1/")):
            base_url = f"{raw_url.rstrip('/')}/v1"
        else:
            base_url = raw_url

        return cls(
            enabled=bool(data.get("enabled", False)),
            provider=str(data.get("provider", "ollama")),
            base_url=base_url,
            model_family=family,
            model_name=model_name,
            api_key=str(data.get("api_key", "ollama")),
            temperature=float(data.get("temperature", 0.6)),
            timeout_seconds=float(data.get("timeout_seconds", 120.0)),
            max_attempts=int(data.get("max_attempts", 10)),
            num_ctx=int(data.get("num_ctx", 8192)),
            think=bool(data.get("think", False)),
            keep_alive=str(data.get("keep_alive", "30s")),
        )


@dataclass
class FailureReport:
    """Structured report of combat defeat for AI telemetry and Advisor."""

    defeat_turn: int = 1
    phase_index: int = 1
    boss_element: int = 0
    boss_hp_percent: float = 100.0
    culprit_card_id: int | None = None
    classification: str = ""
    reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "defeat_turn": self.defeat_turn,
            "phase_index": self.phase_index,
            "boss_element": self.boss_element,
            "boss_hp_percent": self.boss_hp_percent,
            "culprit_card_id": self.culprit_card_id,
            "classification": self.classification,
            "reason": self.reason,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> FailureReport:
        if not data:
            return cls()
        return cls(
            defeat_turn=int(data.get("defeat_turn", 1)),
            phase_index=int(data.get("phase_index", 1)),
            boss_element=int(data.get("boss_element", 0)),
            boss_hp_percent=float(data.get("boss_hp_percent", 100.0)),
            culprit_card_id=(
                int(data["culprit_card_id"]) if data.get("culprit_card_id") is not None else None
            ),
            classification=str(data.get("classification", "")),
            reason=str(data.get("reason", "")),
        )


def strip_think_tags(text: str) -> str:
    """Strips <think>...</think> reasoning tags from LLM output."""
    if not text:
        return ""
    prev = None
    while prev != text:
        prev = text
        text = re.sub(r"(?is)<\s*think\b[^>]*>(?:(?!<\s*think\b).)*?<\s*/\s*think\s*>", "", text)
    text = re.sub(r"(?is)<\s*think\b[^>]*>.*$", "", text)
    text = re.sub(r"(?is)<\s*/\s*think\s*>", "", text)
    return text.strip()


def is_ai_advisor_enabled(
    ai_client: Any | None = None,
    settings_path: str = "config/settings.yaml",
) -> bool:
    """Checks whether the Ollama AI Advisor is enabled in ai_client config or settings.yaml."""
    if ai_client and hasattr(ai_client, "config") and ai_client.config is not None:
        return bool(getattr(ai_client.config, "enabled", False))

    if os.path.exists(settings_path):
        try:
            import yaml

            with open(settings_path, encoding="utf-8") as f:
                data = yaml.safe_load(f) or {}
            ai_section = data.get("ai", {})
            if isinstance(ai_section, dict):
                return bool(ai_section.get("enabled", False))
        except Exception as e:
            logger.debug("Could not read settings from %s: %s", settings_path, e)
    return False


_DAMAGE_THRESHOLDS: tuple[tuple[str, int], ...] = (
    ("2.5M", 2_500_000),
    ("3.5M", 3_500_000),
    ("4.2M", 4_200_000),
)


def _compute_damage_simulations(
    sim_guard: bool, sim_dr: float, sim_def: float
) -> dict[str, dict[str, Any]]:
    simulations: dict[str, dict[str, Any]] = {}
    for label, atk_val in _DAMAGE_THRESHOLDS:
        calc_dmg = calculate_damage_taken(
            enemy_atk=atk_val,
            type_matchup=0,
            has_passive_guard=sim_guard,
            dr_pct=sim_dr,
            def_stat=sim_def,
            is_super_vs_extreme=True,
        )
        calc_status = (
            "LETHAL"
            if calc_dmg >= 700_000
            else ("SURVIVES" if calc_dmg < 500_000 else "VULNERABLE")
        )
        simulations[label] = {
            "damage_taken": calc_dmg,
            "damage": calc_dmg,
            "status": calc_status,
            "survived": calc_status != "LETHAL",
        }
    return simulations


def _build_candidate_entry(
    rank: int,
    ev: CandidateEvaluation,
    current_team: list[DokkanCard],
    mission_fields: dict[str, Any],
) -> dict[str, Any]:
    card = ev.card
    card_id = getattr(card, "id", None) or getattr(card, "card_id", 0)
    has_s23_guard = getattr(card, "has_slot_2_3_guard", False) or card_id in SLOT_2_3_LOCKED_IDS
    has_s1_guard = getattr(card, "has_slot_1_only_guard", False)
    intro_turns = getattr(card, "guard_turns_limit", None) or getattr(card, "dr_turns_limit", None)
    guard_type = getattr(ev, "guard_type", "none")

    if has_s23_guard:
        tactical_guard_type = "slot_2_3_locked"
    elif has_s1_guard:
        tactical_guard_type = "slot_1_only"
    elif intro_turns:
        tactical_guard_type = f"turn_limited_{intro_turns}T"
    elif getattr(card, "is_guard_unconditional", False):
        tactical_guard_type = "unconditional"
    else:
        tactical_guard_type = guard_type

    has_intro_cliff = bool(intro_turns is not None and intro_turns > 0)
    cliff_turn = intro_turns

    team_def = calculate_team_conditional_defense(card, current_team) if current_team else {}
    bypasses_orbs = bool(team_def.get("bypasses_orb_requirement", False))

    if bypasses_orbs:
        slot1_score = 9.8
        slot1_status = "VIABLE"
    elif has_s23_guard or not ev.base_slot1_viable:
        slot1_score = 0.0
        slot1_status = "LETHAL"
    else:
        slot1_score = 7.5 if is_slot1_viable(card) else 5.0
        slot1_status = "VIABLE"

    slot2_score = (
        9.5 if has_s23_guard else (3.0 if has_s1_guard and not ev.base_slot1_viable else 8.0)
    )
    slot3_score = (
        8.5 if has_s23_guard else (5.0 if has_s1_guard and not ev.base_slot1_viable else 7.0)
    )

    dr_pct = (
        int(team_def.get("dr", getattr(card, "damage_reduction_percent", 0)))
        if bypasses_orbs
        else (getattr(card, "damage_reduction_percent", 0) or 0)
    )
    sim_guard = False if has_s23_guard else bool(getattr(card, "has_guard", False) or bypasses_orbs)
    sim_def = getattr(card, "defense", 250_000) or 250_000
    damage_simulations = _compute_damage_simulations(sim_guard, dr_pct, sim_def)

    orb_vulnerable = (
        getattr(card, "has_orb_conditional_defense", False)
        and not bypasses_orbs
        and not getattr(card, "pre_hit_guard", False)
        and getattr(card, "pre_hit_dr_percent", 0) < 50
    )

    slot_1_penalty: str | None = None
    if has_s23_guard:
        slot_1_penalty = (
            "-45.0: Slot 2/3 restricted guard - Fatal Slot 1 trap, do NOT place in Slot 1"
        )
    elif slot1_status == "LETHAL":
        if has_s1_guard:
            slot_1_penalty = "-50.0: Slot-1 restricted naked guard without DR/Dodge against lethal boss SA - Fatal Slot 1 trap, do NOT place in Slot 1"
        else:
            slot_1_penalty = "-50.0: Fatal Slot 1 vulnerability - Catastrophic lethal damage against endgame boss SA, do NOT place in Slot 1"
    elif has_s1_guard and not ev.base_slot1_viable:
        slot_1_penalty = (
            "-20.0: Slot-1 restricted naked guard without DR/Dodge against lethal boss SA"
        )
    elif orb_vulnerable:
        slot_1_penalty = "-25.0: Relies on Ki Spheres for defense - inactive pre-attack in Slot 1"

    if bypasses_orbs:
        slot_restrictions = "SLOT_1_SAFE"
    elif has_s23_guard or orb_vulnerable:
        slot_restrictions = "SLOT_2_LOCKED"
    elif has_intro_cliff and cliff_turn is not None and cliff_turn <= 5:
        slot_restrictions = "INTRO_CLIFF_TURN_5"
    elif ev.base_slot1_viable and slot1_score >= 5.0 and slot1_status != "LETHAL":
        slot_restrictions = "SLOT_1_SAFE"
    else:
        slot_restrictions = "SLOT_2_LOCKED"

    return {
        "rank": rank,
        "card_id": card.id,
        "name": card.full_name,
        "element": card.element_name,
        **mission_fields,
        "leader_coverage_pct": ev.lead_boost_pct,
        "base_slot1_viable": ev.base_slot1_viable,
        "solver_score": ev.score,
        "passive_skill": card.passive_skill or "",
        "super_attack": card.super_attack or "",
        "counter_points": ev.counter_points,
        "penalty_points": ev.penalty_points,
        "guard_type": guard_type,
        "tactical_guard_type": tactical_guard_type,
        "defensive_tier": getattr(ev, "defensive_tier", ""),
        "estimated_sa_damage_taken": getattr(ev, "estimated_damage_taken", None),
        "dr_percent": dr_pct,
        "has_slot_1_only_guard": has_s1_guard,
        "has_slot_2_3_guard": has_s23_guard,
        "intro_turns": intro_turns,
        "slot_1_penalty": slot_1_penalty,
        "slot1_score": slot1_score,
        "slot2_score": slot2_score,
        "slot3_score": slot3_score,
        "has_intro_cliff": has_intro_cliff,
        "cliff_turn": cliff_turn,
        "slot1_status": slot1_status,
        "slot_restrictions": slot_restrictions,
        "damage_simulations": damage_simulations,
        "tactical_timeline": get_tactical_form_timeline(card),
        "transformations": [
            {
                "form_id": t.form_id,
                "form_name": t.form_name,
                "min_turn": t.min_turn,
                "passive_summary": t.passive_skill_text[:200] if t.passive_skill_text else "",
            }
            for t in getattr(card, "transformations", [])
        ],
        "active_skill": (
            {
                "name": card.active_skill_name,
                "effect": card.active_skill_effect,
                "condition": card.active_skill_condition,
            }
            if getattr(card, "active_skill_name", "")
            else None
        ),
        "standby_skill": (
            {
                "name": card.standby_skill_name,
                "effect": card.standby_skill_effect,
                "condition": card.standby_skill_condition,
            }
            if getattr(card, "standby_skill_name", "")
            else None
        ),
    }


def build_advisor_payload(
    boss_stage: BossStage,
    current_team: list[DokkanCard],
    top_candidates: list[CandidateEvaluation],
    failure_report: FailureReport | None = None,
    mission_batch: Any | None = None,
) -> dict[str, Any]:
    """Constructs the compact JSON payload sent to the optional LLM Advisor."""
    phases_payload = [
        {
            "phase_index": p.phase_index,
            "element": p.element,
            "element_name": p.element_name,
            "cancels_dodge": p.cancels_dodge,
            "has_aoe": p.has_aoe,
            "locks_slots": p.locks_slots,
            "enemy_count": getattr(p, "enemy_count", 1),
            "is_multi_enemy": getattr(p, "is_multi_enemy", False),
            "is_rainbow": getattr(p, "is_rainbow", False),
            **(
                {
                    "enemies": [
                        {
                            "name": b.name,
                            "element": b.type_name,
                            "hp": b.hp,
                            "atk": b.atk,
                        }
                        for b in getattr(p, "bosses", [])
                    ]
                }
                if getattr(p, "is_multi_enemy", False)
                else {}
            ),
        }
        for p in boss_stage.phases
    ]

    failure_payload = failure_report.to_dict() if failure_report is not None else None

    mission_payload = None
    req_cat_lowers: set[str] = set()
    if mission_batch is not None:
        raw_req_cats = getattr(mission_batch, "required_categories", [])
        req_cat_lowers = {str(cat).strip().lower() for _, cat in raw_req_cats if str(cat).strip()}
        mission_payload = {
            "summary": getattr(mission_batch, "summary", ""),
            "required_categories": [
                {"count": count, "category": cat} for count, cat in raw_req_cats
            ],
            "requires_rainbow": bool(getattr(mission_batch, "requires_rainbow", False)),
            "requires_all_super": bool(getattr(mission_batch, "requires_all_super", False)),
            "requires_all_extreme": bool(getattr(mission_batch, "requires_all_extreme", False)),
            "requires_no_items": bool(getattr(mission_batch, "requires_no_items", False)),
            "max_turns": getattr(mission_batch, "max_turns", None),
        }

    def _mission_category_fields(
        card_obj: DokkanCard, max_items: int = 6, *, include_match_flag: bool = True
    ) -> dict[str, Any]:
        if not req_cat_lowers:
            return {}
        raw_cats = [
            str(cat).strip()
            for cat in (getattr(card_obj, "categories", []) or [])
            if str(cat).strip()
        ]
        matched = [cat for cat in raw_cats if cat.lower() in req_cat_lowers]
        others = [cat for cat in raw_cats if cat.lower() not in req_cat_lowers]
        fields: dict[str, Any] = {
            "categories": [*matched, *others[: max(0, max_items - len(matched))]],
        }
        if include_match_flag:
            fields["matches_mission_categories"] = bool(matched)
        return fields

    def _team_role(c: DokkanCard) -> str:
        if is_slot1_viable(c) or (
            c.base_form and c.base_form.passive_tags and c.base_form.passive_tags.slot1_viable
        ):
            return "Slot 1 Tank"
        if getattr(c, "has_on_hit_defense", False):
            return "Slot 2 Specialist (On-Hit Buildup / Stacker - Attacks First, Post-SA Tank)"
        if getattr(c, "has_stacking_def", False):
            return "Slot 2 Stacker"
        return "Damage/Support"

    team_payload = [
        {
            "card_id": c.id,
            "name": c.full_name,
            "element": c.element_name,
            "role": _team_role(c),
            **_mission_category_fields(c, include_match_flag=False),
        }
        for c in current_team
    ]

    candidates_payload = [
        _build_candidate_entry(
            rank=i + 1,
            ev=ev,
            current_team=current_team,
            mission_fields=_mission_category_fields(ev.card, include_match_flag=True),
        )
        for i, ev in enumerate(top_candidates[:5])
    ]

    payload: dict[str, Any] = {
        "boss_stage": {
            "event_name": boss_stage.event_name,
            "stage_name": boss_stage.stage_name,
            "difficulty": boss_stage.difficulty,
            "phases": phases_payload,
        },
        "failure_report": failure_payload,
        "current_team": team_payload,
        "top_5_candidates": candidates_payload,
    }
    if mission_payload is not None:
        payload["mission_batch"] = mission_payload
    return payload


def build_advisor_messages(
    boss_stage: BossStage,
    current_team: list[DokkanCard],
    payload: dict[str, Any],
    failure_report: FailureReport | None = None,
    mission_batch: Any | None = None,
) -> list[dict[str, str]]:
    """Constructs system and user prompt messages for local LLM inference."""
    team_names = [f"[{c.element_name}] {c.full_name}" for c in current_team]
    phases_desc = []
    for p in boss_stage.phases:
        desc = f"Phase {p.phase_index}: {p.element_name}"
        if getattr(p, "is_multi_enemy", False):
            hp_val = getattr(p, "hp", 0)
            hp_str = (
                f"{hp_val / 1_000_000:.0f}M"
                if hp_val >= 1_000_000
                else (f"{hp_val:,}" if hp_val else "N/A")
            )
            actions_val = getattr(p, "actions_per_turn", 0)
            act_str = f"{actions_val}/turn" if actions_val else "standard"
            desc += f" - Total HP: {hp_str}, Actions: {act_str}"
        desc += (
            f" (Cancels Dodge: {p.cancels_dodge}, AoE: {p.has_aoe}, Locks Slots: {p.locks_slots})"
        )
        phases_desc.append(desc)

    mission_constraint_rules = ""
    mission_user_section = ""
    if mission_batch is not None:
        summary = getattr(mission_batch, "summary", "")
        req_cats = getattr(mission_batch, "required_categories", [])
        req_cats_str = ", ".join(f"{cnt}x '{cat}'" for cnt, cat in req_cats) if req_cats else "None"
        mission_constraint_rules = (
            "CRITICAL MANDATORY REQUIREMENT: Active mission constraints are in effect. "
            "ALWAYS select a candidate with matches_mission_categories=true and satisfy all "
            "rainbow/Super/Extreme mission rules. "
        )
        mission_user_section = (
            "=== ACTIVE MISSION CONSTRAINTS (MANDATORY) ===\n"
            f"Summary: {summary}\n"
            f"Required Categories: {req_cats_str}\n"
            f"Requires Rainbow (All 5 Types): {getattr(mission_batch, 'requires_rainbow', False)}\n"
            f"Requires All Super: {getattr(mission_batch, 'requires_all_super', False)}\n"
            f"Requires All Extreme: {getattr(mission_batch, 'requires_all_extreme', False)}\n\n"
        )

    system_msg = (
        "You are an expert Dokkan Battle AI Advisor. "  # noqa: S608 - natural-language LLM prompt (not SQL)
        "CRITICAL MANDATORY REQUIREMENT: You MUST evaluate unit survivability and effectiveness across ALL battles and ALL phases of the stage. "
        "A candidate that is strong against the final boss but has severe type disadvantage or dies in Phase 1 is UNACCEPTABLE. "
        "CRITICAL DOKKAN DAMAGE FORMULA & ORDER OF OPERATIONS: "
        "Damage Taken = {[(Enemy ATK * Variance * Type Modifier) * (1 - DR%)] - Ally DEF} * Guard Reduction. "
        "DR% applies BEFORE Ally DEF; Guard applies AFTER DEF (0.5x + 0.8x Type Mod). "
        "NEVER equate Guard to 50% DR: Naked Guard without DR/high pre-SA DEF dies in Slot 1; "
        "Natural Type Advantage already grants Natural Guard. "
        "CRITICAL POST-10TH ANNIVERSARY TACTICAL MATRIX & DAMAGE BENCHMARKS (2.5M, 3.5M, 4.2M SA): "
        "Inspect slot1_score, slot1_status, slot_restrictions ('SLOT_1_SAFE', 'SLOT_2_LOCKED', 'INTRO_CLIFF_TURN_5'), "
        "and damage_simulations. Candidates with slot1_score == 0.0, slot1_status == 'LETHAL', on-hit buildup, "
        "or has_slot_2_3_guard (Slot 2/3 conditional guard, e.g. 1030481 or 1015201) MUST NEVER be selected or advised for Slot 1. "
        "CRITICAL INTRO CLIFF EFFECT: Units with temporary intro guard/DR drop off after Turn 4/5 and must rotate to Slot 2/3. "
        "CRITICAL SLOT 1-RESTRICTED DEFENSE: has_slot_1_only_guard units lose defense if floated to Slot 3. "
        "CRITICAL KI SPHERE CONDITIONAL DEFENSE: "
        "Ki-sphere-dependent units DO NOT have that defense active pre-attack in Slot 1; "
        "pair orb-hungry units with Rainbow Ki Sphere Changers or place in Slot 2/3. "
        "CRITICAL DUAL CONDITIONAL PASSIVES (OR-CONDITIONS): "
        "Units like Majin Vegeta (1033061) bypass orb requirements when team conditions are met. "
        + mission_constraint_rules
        + "When multi-enemy phases are present, strongly prioritize AoE attackers and unconditional Guard that protect against rainbow attacks. "
        "Select exactly ONE card from the provided top_5_candidates JSON list and return ONLY valid JSON: "
        '{"selected_card_id": <int>, "reasoning": "<concise explanation in Italian>"}'
    )

    failure_text = ""
    if failure_report:
        failure_text = (
            "=== PREVIOUS DEFEAT REPORT ===\n"
            f"Turn: {failure_report.defeat_turn}, Phase: {failure_report.phase_index}, "
            f"Boss HP: {failure_report.boss_hp_percent}%\n"
            f"Accused Culprit ID: {failure_report.culprit_card_id}\n"
            f"Defeat Cause: {failure_report.reason}\n\n"
        )

    user_content = (
        "=== TARGET BOSS STAGE ===\n"
        f"Event: {boss_stage.event_name}\n"
        f"Stage: {boss_stage.stage_name} (Difficulty: {boss_stage.difficulty})\n"
        "Phases:\n"
        + "\n".join(f"- {pd}" for pd in phases_desc)
        + "\n\n"
        + failure_text
        + mission_user_section
        + "=== CURRENT TEAM ROSTER (5 MEMBERS) ===\n"
        + "\n".join(f"- {tn}" for tn in team_names)
        + "\n\n"
        "=== TOP 5 CANDIDATES PRE-FILTERED BY SOLVER ===\n"
        f"{json.dumps(payload['top_5_candidates'], ensure_ascii=False, indent=2)}\n\n"
        "Select the best candidate ID and explain why its passive conditions fit this exact matchup."
    )

    return [
        {"role": "system", "content": system_msg},
        {"role": "user", "content": user_content},
    ]


_PRIMARY_ID_KEYS = (
    "selected_card_id",
    "best_candidate_id",
    "recommended_card_id",
    "recommended_id",
    "choice_id",
    "target_id",
    "choice",
)
_SECONDARY_ID_KEYS = ("candidate_id", "card_id", "card", "id")


def _extract_int_id(val: Any) -> int | None:
    if isinstance(val, int) and not isinstance(val, bool):
        return val
    if isinstance(val, str) and val.strip().isdigit():
        return int(val.strip())
    if isinstance(val, dict) and "id" in val:
        try:
            return int(val["id"])
        except (ValueError, TypeError):
            return None
    return None


def _scan_dict_for_keys(mapping: dict[str, Any], keys: tuple[str, ...]) -> int | None:
    for k in keys:
        extracted = _extract_int_id(mapping.get(k))
        if extracted is not None:
            return extracted
    for subval in mapping.values():
        if isinstance(subval, dict):
            for k in keys:
                extracted = _extract_int_id(subval.get(k))
                if extracted is not None:
                    return extracted
    return None


def _parse_candidate_dict(
    parsed: dict[str, Any], top_candidates: list[CandidateEvaluation]
) -> tuple[int | None, str]:
    """Extracts card ID and reasoning from a parsed JSON dictionary."""
    sel_id = _scan_dict_for_keys(parsed, _PRIMARY_ID_KEYS) or _scan_dict_for_keys(
        parsed, _SECONDARY_ID_KEYS
    )

    if sel_id is None:
        for field in ("recommendation", "message"):
            val = parsed.get(field)
            if val is None:
                continue
            if field == "recommendation" and isinstance(val, int) and not isinstance(val, bool):
                sel_id = val
                break
            text_val = str(val)
            for ev in top_candidates[:5]:
                if re.search(rf"\b{re.escape(str(ev.card.id))}\b", text_val):
                    sel_id = ev.card.id
                    break
            if sel_id is not None:
                break

    expl = (
        parsed.get("reasoning")
        or parsed.get("reason")
        or parsed.get("explanation")
        or parsed.get("message")
        or parsed.get("recommendation")
    )
    advisor_reason = ""
    if isinstance(expl, dict):
        advisor_reason = str(
            expl.get("matchup_analysis")
            or expl.get("summary")
            or expl.get("text")
            or expl.get("reason")
            or next(iter(expl.values()))
        )
    elif expl:
        advisor_reason = str(expl).strip()

    return sel_id, advisor_reason


def _extract_json_from_text(
    text: str, top_candidates: list[CandidateEvaluation]
) -> tuple[int | None, str]:
    """Attempts structured JSON extraction from a text block (raw, fenced, or embedded)."""
    if not text:
        return None, ""

    candidates_to_try: list[str] = []
    if "```" in text:
        m = re.search(r"```(?:json)?\s*(\{[\s\S]*?\})\s*```", text)
        if m:
            candidates_to_try.append(m.group(1).strip())
    if text.startswith("{") and text.endswith("}"):
        candidates_to_try.append(text)
    if "{" in text:
        m_keyed = re.search(
            r"\{[^{}]*(?:selected_card_id|best_candidate_id|recommended_card_id)[^{}]*\}",
            text,
        )
        if m_keyed:
            candidates_to_try.append(m_keyed.group(0).strip())
        m_outer = re.search(r"(\{[\s\S]*\})", text)
        if m_outer:
            candidates_to_try.append(m_outer.group(1).strip())

    for raw_json in candidates_to_try:
        with contextlib.suppress(Exception):
            parsed = json.loads(raw_json)
            if isinstance(parsed, dict):
                sel_id, reason = _parse_candidate_dict(parsed, top_candidates)
                if sel_id is not None:
                    return sel_id, reason
    return None, ""


def extract_advisor_candidate(
    content: str,
    reasoning: str | None,
    top_candidates: list[CandidateEvaluation],
) -> tuple[int | None, str, str | None]:
    """Extracts candidate ID and reasoning from LLM advisor output.

    Returns:
        (selected_card_id, reasoning_str, error_type)
        where error_type is None on success, or "malformed" / "hallucinated".

    """
    clean_content = strip_think_tags(content)
    clean_reasoning = strip_think_tags(reasoning) if reasoning else ""
    combined_raw = f"{clean_content}\n{clean_reasoning}".strip()

    sel_id, advisor_reason = _extract_json_from_text(clean_content, top_candidates)
    if sel_id is None and clean_reasoning:
        sel_id, advisor_reason = _extract_json_from_text(clean_reasoning, top_candidates)

    if sel_id is None:
        reg_match = re.search(
            r"(?:selected_card_id|best_candidate_id|recommended_card_id|recommended_id|choice_id|card_id|candidate_id|selected_id|choice)[\"'\s]*[:=][\"'\s]*(\d+)",
            combined_raw,
            re.IGNORECASE,
        )
        if reg_match:
            sel_id = int(reg_match.group(1))
            reason_match = re.search(
                r"reasoning[\"'\s]*[:=][\"'\s]*\"?([^\"}\r\n]+)",
                combined_raw,
                re.IGNORECASE,
            )
            if not advisor_reason:
                advisor_reason = (
                    reason_match.group(1).strip() if reason_match else combined_raw.strip()
                )

    if sel_id is None:
        for ev in top_candidates[:5]:
            if re.search(rf"\b{re.escape(str(ev.card.id))}\b", combined_raw):
                sel_id = ev.card.id
                if not advisor_reason:
                    advisor_reason = combined_raw.strip()
                break

    if not sel_id:
        return None, "", "malformed"

    shortlist_ids = {ev.card.id for ev in top_candidates[:5]}
    if sel_id not in shortlist_ids:
        return sel_id, advisor_reason, "hallucinated"

    return sel_id, advisor_reason, None


def parse_advisor_response(
    content: str,
    reasoning: str | None,
    top_candidates: list[CandidateEvaluation],
) -> tuple[int, str] | None:
    """Parses candidate ID and reasoning from LLM advisor output, or None on failure."""
    sel_id, advisor_reason, error_type = extract_advisor_candidate(
        content=content,
        reasoning=reasoning,
        top_candidates=top_candidates,
    )
    if error_type is not None or sel_id is None:
        return None
    return sel_id, advisor_reason


_ADVISOR_RESPONSE_FORMAT: dict[str, Any] = {
    "type": "json_schema",
    "json_schema": {
        "name": "advisor_choice",
        "schema": {
            "type": "object",
            "properties": {
                "selected_card_id": {
                    "anyOf": [
                        {"type": "integer"},
                        {"type": "string", "pattern": "^[0-9]+$"},
                        {"type": "null"},
                    ]
                },
                "reasoning": {"type": "string"},
            },
            "required": ["selected_card_id", "reasoning"],
            "additionalProperties": False,
        },
    },
}


def consult_ollama_advisor(
    top_candidates: list[CandidateEvaluation],
    current_team: list[DokkanCard],
    boss_stage: BossStage,
    ai_client: DokkanAIClient | None = None,
    failure_report: FailureReport | None = None,
    mission_batch: Any | None = None,
    settings_path: str = "config/settings.yaml",
) -> tuple[DokkanCard, str]:
    """Consults the optional local LLM as a semantic tie-breaker across Top 5 candidates.

    Falls back deterministically to Candidate #1 when disabled, offline, timed out,
    malformed, or hallucinated.
    """
    if not top_candidates:
        raise ValueError("No candidates provided for Ollama Advisor.")

    fallback_choice = top_candidates[0].card

    cfg = getattr(ai_client, "config", None) if ai_client else None
    if cfg is not None:
        if getattr(cfg, "enabled", True) is False:
            return (
                fallback_choice,
                "Algorithmic Solver Top-Ranked Choice (AI Advisor Disabled in Settings)",
            )
    elif (
        not is_ai_advisor_enabled(ai_client=ai_client, settings_path=settings_path)
        and ai_client is None
    ):
        return (
            fallback_choice,
            "Algorithmic Solver Top-Ranked Choice (AI Advisor Disabled in Settings)",
        )

    if not ai_client or not ai_client.is_available():
        logger.info("Ollama AI server not responding; using Algorithmic Solver Candidate #1.")
        return (
            fallback_choice,
            "Algorithmic Solver Top-Ranked Choice (Offline / Graceful Fallback)",
        )

    try:
        payload = build_advisor_payload(
            boss_stage=boss_stage,
            current_team=current_team,
            top_candidates=top_candidates,
            failure_report=failure_report,
            mission_batch=mission_batch,
        )
        messages = build_advisor_messages(
            boss_stage=boss_stage,
            current_team=current_team,
            payload=payload,
            failure_report=failure_report,
            mission_batch=mission_batch,
        )
        content, reasoning = ai_client.chat_completion(
            messages,
            temperature=0.3,
            max_tokens=2048,
            response_format=_ADVISOR_RESPONSE_FORMAT,
        )
    except (requests.exceptions.Timeout, TimeoutError) as e:
        logger.warning("Ollama Advisor call timed out: %s. Falling back to Candidate #1.", e)
        return (
            fallback_choice,
            "Algorithmic Solver Top-Ranked Choice (Ollama Timeout Fallback (>75s))",
        )
    except Exception as e:
        logger.warning("Ollama Advisor call failed: %s. Falling back to Candidate #1.", e)
        return (
            fallback_choice,
            "Algorithmic Solver Top-Ranked Choice (Offline / Graceful Fallback)",
        )

    sel_id, advisor_reason, error_type = extract_advisor_candidate(
        content=content,
        reasoning=reasoning,
        top_candidates=top_candidates,
    )

    if error_type == "malformed" or sel_id is None:
        logger.warning("Ollama Advisor returned malformed response; falling back to Candidate #1.")
        return (
            fallback_choice,
            "Algorithmic Solver Top-Ranked Choice (Malformed Response Fallback)",
        )

    if error_type == "hallucinated":
        logger.warning(
            "Ollama returned ID %s not in candidates shortlist; falling back to Candidate #1.",
            sel_id,
        )
        return (
            fallback_choice,
            "Algorithmic Solver Top-Ranked Choice (Invalid / Hallucinated ID Fallback)",
        )

    for ev in top_candidates[:5]:
        if ev.card.id == sel_id:
            full_reason = (
                f"Qwen Advisor: {advisor_reason}"
                if advisor_reason
                else f"Qwen Advisor selected card {sel_id}"
            )
            logger.info("LLM Advisor selected card %s (%s)", sel_id, ev.card.name)
            return ev.card, full_reason

    return fallback_choice, "Algorithmic Solver Top-Ranked Choice (Offline / Graceful Fallback)"


def recommend_candidate(
    top_candidates: list[CandidateEvaluation],
    current_team: list[DokkanCard],
    boss_stage: BossStage,
    ai_client: DokkanAIClient | None = None,
    failure_report: FailureReport | None = None,
    mission_batch: Any | None = None,
    settings_path: str = "config/settings.yaml",
) -> tuple[DokkanCard, str]:
    """Recommends candidate using Ollama Advisor with deterministic fallback."""
    return consult_ollama_advisor(
        top_candidates=top_candidates,
        current_team=current_team,
        boss_stage=boss_stage,
        ai_client=ai_client,
        failure_report=failure_report,
        mission_batch=mission_batch,
        settings_path=settings_path,
    )


__all__ = [
    "AIConfig",
    "AIModelFamily",
    "FailureReport",
    "SupportedAIModel",
    "build_advisor_messages",
    "build_advisor_payload",
    "consult_ollama_advisor",
    "extract_advisor_candidate",
    "is_ai_advisor_enabled",
    "parse_advisor_response",
    "recommend_candidate",
    "strip_think_tags",
]
