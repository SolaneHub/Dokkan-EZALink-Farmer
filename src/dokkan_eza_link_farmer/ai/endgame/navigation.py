"""Live ADB/Vision navigation and battle-turn helpers for EndgameRunner."""

from __future__ import annotations

import contextlib
from typing import TYPE_CHECKING, Any

import numpy as np

from dokkan_eza_link_farmer.ai.combat.card_heuristics import is_slot1_viable
from dokkan_eza_link_farmer.ai.models.boss_models import DIFFICULTY_NAMES
from dokkan_eza_link_farmer.automation.vision.game_state import GameState, StateDetector

if TYPE_CHECKING:
    from dokkan_eza_link_farmer.ai.endgame.runner import EndgameRunner
    from dokkan_eza_link_farmer.ai.models.team_models import TeamRecommendation
    from dokkan_eza_link_farmer.ai.solver.mission_solver import MissionBatch


def ensure_banner_template(runner: EndgameRunner, target_event: dict[str, Any]) -> None:
    if runner.target_banner_img is not None or not target_event or not runner.dokkandb:
        return
    with contextlib.suppress(Exception):
        banner_path = runner.dokkandb.download_banner(target_event)
        if banner_path:
            from dokkan_eza_link_farmer.automation.vision import Vision

            runner.target_banner_img = Vision.load_banner_template(banner_path)


def navigate_to_challenge_banner(runner: EndgameRunner, w: int, h: int) -> bool:
    """Searches for the target Challenge banner in the Challenge tab by scanning and scrolling."""
    if runner.target_banner_img is None or runner.adb is None or runner.vision is None:
        return False

    ev_name = runner.target_event.get("name") or (
        runner.boss_stage.event_name if runner.boss_stage else "Challenge Event"
    )
    runner.log(f"Searching banner for '{ev_name}' on screen...")

    max_scrolls = 12
    prev_screen = None

    for attempt in range(max_scrolls):
        if runner.is_stopped():
            return False

        curr_screen = runner.adb.screencap()
        match = runner.vision.find_banner_on_screen(
            curr_screen,
            runner.target_banner_img,
            threshold=0.70,
        )
        if match:
            _cx, cy, conf = match
            runner.log(f"✓ Found target banner '{ev_name}' (conf: {conf:.2f}) at Y={cy}!")
            tap_x = int(w * 0.50)
            tap_y = max(int(h * 0.25), min(int(h * 0.78), cy))
            runner.adb.tap(tap_x, tap_y, delay_after=2.5)
            runner.banner_selected = True
            return True

        runner.log(f"Scrolling down Challenge list (attempt {attempt + 1}/{max_scrolls})...")
        runner.adb.swipe(
            int(w * 0.50), int(h * 0.65), int(w * 0.50), int(h * 0.35), duration_ms=250
        )
        runner.wait_check(1.0)

        if prev_screen is not None:
            diff = float(np.mean(np.abs(prev_screen.astype(float) - curr_screen.astype(float))))
            if diff < 3.0:
                runner.log("Reached end of Challenge event list.")
                break
        prev_screen = curr_screen

    return False


def resolve_preferred_difficulty_key(runner: EndgameRunner) -> str:
    """Resolves normalized template suffix (e.g. 'super3', 'z_hard', 'hard')."""
    pref_diff = (runner.preferred_difficulty or "").lower().strip().replace("-", "_")
    if not pref_diff and runner.difficulty is not None:
        pref_diff = DIFFICULTY_NAMES.get(runner.difficulty, "").lower().replace("-", "_")
    return pref_diff


def select_difficulty_on_stage_select(
    runner: EndgameRunner, screen: Any, w: int, h: int, meta: dict[str, Any]
) -> None:
    """Selects the requested difficulty template (or highest fallback) on STAGE_SELECT."""
    if runner.adb is None or runner.vision is None:
        return
    pref_diff = resolve_preferred_difficulty_key(runner)
    if pref_diff:
        pref_key = f"diff_{pref_diff}"
        template_match = meta.get(pref_key) or runner.vision.find_template(screen, pref_key)
        if template_match:
            runner.adb.tap(template_match[0], template_match[1], delay_after=1.5)
            return

    diff_super2 = meta.get("diff_super2") or runner.vision.find_template(screen, "diff_super2")
    diff_super = meta.get("diff_super") or runner.vision.find_template(screen, "diff_super")
    diff_z_hard = meta.get("diff_z_hard") or runner.vision.find_template(screen, "diff_z_hard")
    if diff_super2 and pref_diff in ("", "super2", "super3"):
        runner.adb.tap(diff_super2[0], diff_super2[1], delay_after=1.5)
    elif diff_super:
        runner.adb.tap(diff_super[0], diff_super[1], delay_after=1.5)
    elif diff_z_hard:
        runner.adb.tap(diff_z_hard[0], diff_z_hard[1], delay_after=1.5)
    else:
        runner.adb.tap(int(w * 0.50), int(h * 0.35), delay_after=1.5)


def handle_smart_battle_turn(
    runner: EndgameRunner,
    screen_w: int,
    screen_h: int,
    screen: Any,
    turn_num: int,
    team_rec: TeamRecommendation | None,
    batch: MissionBatch,
    attempt_num: int = 1,
) -> None:
    """Executes tactical turn logic: rotation positioning, item check, and ki collection."""
    if runner.adb is None or runner.vision is None:
        return

    if not batch.requires_no_items:
        item_turns = (1, 3, 5) if attempt_num == 1 else (1, 2, 4)
        if turn_num in item_turns:
            item_icon = runner.vision.find_template(screen, "button_item", threshold=0.75)
            if item_icon:
                runner.log(
                    f"Turn {turn_num} (Attempt #{attempt_num}): Using defensive support item (Whis/Usher)..."
                )
                runner.adb.tap(item_icon[0], item_icon[1], delay_after=0.8)
                runner.adb.tap(int(screen_w * 0.35), int(screen_h * 0.65), delay_after=0.8)
                runner.adb.tap(int(screen_w * 0.50), int(screen_h * 0.70), delay_after=1.0)

    y_slot = int(screen_h * 0.75)
    x_slot1 = int(screen_w * 0.25)
    x_slot2 = int(screen_w * 0.50)
    if team_rec and is_slot1_viable(team_rec.rotation_a.slot1):
        runner.adb.swipe(x_slot2, y_slot, x_slot1, y_slot, duration_ms=300)

    col_x = [0.18, 0.34, 0.50, 0.66, 0.82]
    orb_y = int(screen_h * 0.53)
    for card_idx in range(3):
        target_col = col_x[min(card_idx + 1, 4)]
        runner.adb.tap(int(screen_w * target_col), orb_y, delay_after=0.8)


def run_stage_attempt(
    runner: EndgameRunner,
    batch: MissionBatch,
    team_rec: TeamRecommendation | None,
    attempt_num: int = 1,
) -> bool:
    """Executes one live run of the stage: entering, playing battle, handling defeat/victory."""
    if runner.adb is None or runner.vision is None:
        raise RuntimeError("Live stage attempt requires initialized ADB and Vision.")

    helper = runner.get_task_helper()
    detector = runner.detector or StateDetector(runner.vision)
    consecutive_unknowns = 0
    in_battle_turns = 0
    victory_seen = False
    post_victory_dismissals = 0

    while not runner.is_stopped():
        screen = runner.adb.screencap()
        state, meta = detector.detect(screen)
        w = meta.get("screen_width", 1080)
        h = meta.get("screen_height", 1920)

        if state == GameState.HOME_SCREEN:
            if victory_seen:
                return True
            runner.log("Home screen detected. Tapping Start...")
            if "start_button" in meta:
                runner.adb.tap(*meta["start_button"], delay_after=2.0)
            else:
                runner.adb.tap(int(w * 0.50), int(h * 0.64), delay_after=2.0)

        elif state == GameState.MODE_SELECT:
            if victory_seen:
                return True
            runner.log("Mode select screen detected. Tapping Event button...")
            if "event_button" in meta:
                runner.adb.tap(*meta["event_button"], delay_after=2.0)
            else:
                runner.adb.tap(int(w * 0.50), int(h * 0.32), delay_after=2.0)

        elif state == GameState.EVENT_SELECT:
            if victory_seen:
                return True
            runner.log("Event screen detected. Switching to Challenge tab...")
            runner.adb.tap(int(w * 0.50), int(h * 0.19), delay_after=2.0)
            if not runner.navigate_to_challenge_banner(w, h):
                runner.log("Target banner not found via scan, tapping top banner fallback.")
                runner.adb.tap(int(w * 0.50), int(h * 0.35), delay_after=2.5)

        elif state == GameState.STAGE_SELECT:
            if victory_seen:
                return True
            runner.select_difficulty_on_stage_select(screen, w, h, meta)

        elif state == GameState.FRIEND_SELECT:
            helper.handle_friend_select(w, h, meta)

        elif state == GameState.TEAM_CONFIRM:
            helper.tap_start_team(w, h, meta)

        elif state == GameState.MAP_SCREEN:
            helper.handle_map(w, h, meta)

        elif state == GameState.BATTLE_SCREEN:
            in_battle_turns += 1
            handle_smart_battle_turn(
                runner, w, h, screen, in_battle_turns, team_rec, batch, attempt_num=attempt_num
            )
            runner.wait_check(2.0)

        elif state == GameState.GAME_OVER:
            runner.log("Defeat detected (GAME_OVER popup). Dismissing...")
            if "cancel_button" in meta:
                runner.adb.tap(*meta["cancel_button"], delay_after=1.5)
            elif "ok_button" in meta:
                runner.adb.tap(int(w * 0.28), int(h * 0.60), delay_after=1.5)
            else:
                runner.adb.tap(int(w * 0.50), int(h * 0.65), delay_after=1.5)
            return False

        elif state in (GameState.RESULTS_SCREEN, GameState.KO_SCREEN):
            victory_seen = True
            post_victory_dismissals += 1
            runner.log(
                f"Victory screen detected ({state.value}). Dismissing popups ({post_victory_dismissals})..."
            )
            helper.dismiss_results_and_popups(w, h, meta, prefer_again=False)
            if post_victory_dismissals >= 3:
                return True

        elif state == GameState.FRIEND_REQUEST:
            helper.dismiss_results_and_popups(w, h, meta)
            if victory_seen:
                return True

        elif "close_button" in meta or "ok_button" in meta:
            helper.dismiss_results_and_popups(w, h, meta)

        elif state == GameState.UNKNOWN:
            consecutive_unknowns += 1
            if victory_seen and consecutive_unknowns >= 3:
                return True
            if consecutive_unknowns >= 8:
                runner.adb.tap(int(w * 0.50), int(h * 0.50), delay_after=1.0)
                consecutive_unknowns = 0

        runner.wait_check(1.5)

    return victory_seen
