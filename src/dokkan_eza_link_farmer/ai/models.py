"""Backward-compatible facade module re-exporting Dokkan AI domain models."""

from __future__ import annotations

from dokkan_eza_link_farmer.ai.boss_models import (
    DIFFICULTY_CODES,
    DIFFICULTY_NAMES,
    BossEnemy,
    BossMechanic,
    BossPhase,
    BossStage,
    ChallengeStageInfo,
    infer_boss_categories_from_name,
    parse_difficulty_code,
)
from dokkan_eza_link_farmer.ai.card_models import (
    CANONICAL_POTENTIAL_PERCENTAGES,
    TYPE_NAMES,
    CardForm,
    DokkanCard,
    LeaderSkillSpec,
    PassiveTags,
    RotationPair,
    SATags,
    TeamConditionalBuff,
    TeamRecommendation,
    parse_dodge_percentage_from_text,
    snap_potential_percentage,
)
from dokkan_eza_link_farmer.ai.damage_engine import calculate_damage_taken
from dokkan_eza_link_farmer.ai.llm_advisor import (
    AIConfig,
    AIModelFamily,
    FailureReport,
    SupportedAIModel,
)

__all__ = [
    "CANONICAL_POTENTIAL_PERCENTAGES",
    "DIFFICULTY_CODES",
    "DIFFICULTY_NAMES",
    "TYPE_NAMES",
    "AIConfig",
    "AIModelFamily",
    "BossEnemy",
    "BossMechanic",
    "BossPhase",
    "BossStage",
    "CardForm",
    "ChallengeStageInfo",
    "DokkanCard",
    "FailureReport",
    "LeaderSkillSpec",
    "PassiveTags",
    "RotationPair",
    "SATags",
    "SupportedAIModel",
    "TeamConditionalBuff",
    "TeamRecommendation",
    "calculate_damage_taken",
    "infer_boss_categories_from_name",
    "parse_difficulty_code",
    "parse_dodge_percentage_from_text",
    "snap_potential_percentage",
]
