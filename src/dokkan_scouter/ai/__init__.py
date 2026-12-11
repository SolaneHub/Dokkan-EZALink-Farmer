from __future__ import annotations

from dokkan_scouter.ai.catalogs.boss_catalog import (
    DEFAULT_STAGE_CACHE_TTL_SECONDS,
    LEGACY_STAGE_ALIASES,
    get_boss_stage,
    get_stage_cache_dir,
    list_boss_stages,
    load_boss_catalog,
    resolve_stage_input,
)
from dokkan_scouter.ai.catalogs.syncer import (
    DokkanSyncer,
    parse_leader_spec,
    parse_passive_tags,
    parse_sa_tags,
)
from dokkan_scouter.ai.combat.damage_engine import calculate_damage_taken
from dokkan_scouter.ai.endgame.telemetry import FailureReport
from dokkan_scouter.ai.models.boss_models import (
    TYPE_NAMES,
    BossEnemy,
    BossMechanic,
    BossPhase,
    BossStage,
    ChallengeStageInfo,
    infer_boss_categories_from_name,
)
from dokkan_scouter.ai.models.card_models import (
    CardForm,
    DokkanCard,
    LeaderSkillSpec,
    PassiveTags,
    SATags,
    parse_dodge_percentage_from_text,
)
from dokkan_scouter.ai.models.team_models import RotationPair, TeamRecommendation
from dokkan_scouter.ai.solver.engine import (
    CandidateEvaluation,
    ConstraintSolverResult,
    DokkanConstraintSolver,
)
from dokkan_scouter.ai.solver.mission_solver import (
    ChallengeMission,
    MissionBatch,
    MissionBundler,
    MissionParser,
)
from dokkan_scouter.ai.solver.team_builder import TeamBuilder

__all__ = [
    "DEFAULT_STAGE_CACHE_TTL_SECONDS",
    "LEGACY_STAGE_ALIASES",
    "TYPE_NAMES",
    "BossEnemy",
    "BossMechanic",
    "BossPhase",
    "BossStage",
    "CandidateEvaluation",
    "CardForm",
    "ChallengeMission",
    "ChallengeStageInfo",
    "ConstraintSolverResult",
    "DokkanCard",
    "DokkanConstraintSolver",
    "DokkanSyncer",
    "FailureReport",
    "LeaderSkillSpec",
    "MissionBatch",
    "MissionBundler",
    "MissionParser",
    "PassiveTags",
    "RotationPair",
    "SATags",
    "TeamBuilder",
    "TeamRecommendation",
    "calculate_damage_taken",
    "get_boss_stage",
    "get_stage_cache_dir",
    "infer_boss_categories_from_name",
    "list_boss_stages",
    "load_boss_catalog",
    "parse_dodge_percentage_from_text",
    "parse_leader_spec",
    "parse_passive_tags",
    "parse_sa_tags",
    "resolve_stage_input",
]
