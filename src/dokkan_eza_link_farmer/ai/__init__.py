from __future__ import annotations

from dokkan_eza_link_farmer.ai.boss_catalog import (
    DEFAULT_STAGE_CACHE_TTL_SECONDS,
    LEGACY_STAGE_ALIASES,
    get_boss_stage,
    get_stage_cache_dir,
    list_boss_stages,
    load_boss_catalog,
    resolve_stage_input,
)
from dokkan_eza_link_farmer.ai.boss_models import (
    TYPE_NAMES,
    BossEnemy,
    BossMechanic,
    BossPhase,
    BossStage,
    ChallengeStageInfo,
    infer_boss_categories_from_name,
)
from dokkan_eza_link_farmer.ai.card_models import (
    CardForm,
    DokkanCard,
    LeaderSkillSpec,
    PassiveTags,
    SATags,
    TeamRecommendation,
    parse_dodge_percentage_from_text,
)
from dokkan_eza_link_farmer.ai.client import DokkanAIClient
from dokkan_eza_link_farmer.ai.damage_engine import calculate_damage_taken
from dokkan_eza_link_farmer.ai.llm_advisor import (
    AIConfig,
    AIModelFamily,
    FailureReport,
    SupportedAIModel,
)
from dokkan_eza_link_farmer.ai.mission_solver import (
    ChallengeMission,
    MissionBatch,
    MissionBundler,
    MissionParser,
)
from dokkan_eza_link_farmer.ai.solver import (
    CandidateEvaluation,
    ConstraintSolverResult,
    DokkanConstraintSolver,
)
from dokkan_eza_link_farmer.ai.syncer import (
    DokkanSyncer,
    parse_leader_spec,
    parse_passive_tags,
    parse_sa_tags,
)
from dokkan_eza_link_farmer.ai.synergy import RotationPair
from dokkan_eza_link_farmer.ai.team_builder import TeamBuilder
from dokkan_eza_link_farmer.automation.tasks.box_scanner import (
    DEFAULT_BOX_SCAN_LOG_PATH,
    BoxScannerTask,
)

__all__ = [
    "DEFAULT_BOX_SCAN_LOG_PATH",
    "DEFAULT_STAGE_CACHE_TTL_SECONDS",
    "LEGACY_STAGE_ALIASES",
    "TYPE_NAMES",
    "AIConfig",
    "AIModelFamily",
    "BossEnemy",
    "BossMechanic",
    "BossPhase",
    "BossStage",
    "BoxScannerTask",
    "CandidateEvaluation",
    "CardForm",
    "ChallengeMission",
    "ChallengeStageInfo",
    "ConstraintSolverResult",
    "DokkanAIClient",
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
    "SupportedAIModel",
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
