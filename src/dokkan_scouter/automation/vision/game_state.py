from __future__ import annotations

import enum
from typing import TYPE_CHECKING, Any

from dokkan_scouter.automation.vision import screen_finders

if TYPE_CHECKING:
    from collections.abc import Sequence

    import numpy as np

    from dokkan_scouter.automation.vision.engine import VisionProtocol


class GameState(enum.Enum):
    UNKNOWN = "UNKNOWN"
    LOADING = "LOADING"
    TITLE_SCREEN = "TITLE_SCREEN"
    HOME_SCREEN = "HOME_SCREEN"
    STAGE_SELECT = "STAGE_SELECT"
    FRIEND_SELECT = "FRIEND_SELECT"
    TEAM_CONFIRM = "TEAM_CONFIRM"
    STAMINA_EMPTY = "STAMINA_EMPTY"
    MAP_SCREEN = "MAP_SCREEN"
    BATTLE_SCREEN = "BATTLE_SCREEN"
    DOKKAN_MODE = "DOKKAN_MODE"
    KO_SCREEN = "KO_SCREEN"
    RESULTS_SCREEN = "RESULTS_SCREEN"
    FRIEND_REQUEST = "FRIEND_REQUEST"
    GAME_OVER = "GAME_OVER"
    EZA_SELECT = "EZA_SELECT"
    Z_BATTLE_LIST = "Z_BATTLE_LIST"
    EVENT_SELECT = "EVENT_SELECT"
    MODE_SELECT = "MODE_SELECT"
    TEAM_EDIT = "TEAM_EDIT"
    CHARACTER_BOX = "CHARACTER_BOX"
    FILTER_MODAL = "FILTER_MODAL"
    QUEST_SELECT = "QUEST_SELECT"


class StateDetector:
    """Detects current screen state in Dokkan Battle."""

    _CRITICAL_STATES: tuple[GameState, ...] = (
        GameState.FRIEND_REQUEST,
        GameState.STAMINA_EMPTY,
        GameState.GAME_OVER,
    )

    _CRITICAL_STATES_SET: frozenset[GameState] = frozenset(_CRITICAL_STATES)

    _BATTLE_AND_RESULT_STATES: frozenset[GameState] = frozenset(
        (
            GameState.FILTER_MODAL,
            GameState.RESULTS_SCREEN,
            GameState.BATTLE_SCREEN,
            GameState.MAP_SCREEN,
            GameState.KO_SCREEN,
        )
    )

    _TEAM_AND_BOX_STATES: frozenset[GameState] = frozenset(
        (
            GameState.TEAM_CONFIRM,
            GameState.TEAM_EDIT,
            GameState.CHARACTER_BOX,
            GameState.FRIEND_SELECT,
        )
    )

    _DEFAULT_ORDER: tuple[GameState, ...] = (
        GameState.FILTER_MODAL,
        GameState.RESULTS_SCREEN,
        GameState.BATTLE_SCREEN,
        GameState.TEAM_CONFIRM,
        GameState.TEAM_EDIT,
        GameState.CHARACTER_BOX,
        GameState.STAGE_SELECT,
        GameState.QUEST_SELECT,
        GameState.FRIEND_SELECT,
        GameState.MAP_SCREEN,
        GameState.EZA_SELECT,
        GameState.Z_BATTLE_LIST,
        GameState.EVENT_SELECT,
        GameState.MODE_SELECT,
        GameState.KO_SCREEN,
        GameState.TITLE_SCREEN,
        GameState.HOME_SCREEN,
    )

    def __init__(self, vision: VisionProtocol) -> None:
        self.vision = vision

    def _populate_common_popup_buttons(
        self, screen: np.ndarray, meta: dict[str, Any], *, cache: dict[str, Any]
    ) -> None:
        """Lazily populates OK / Cancel / Close / Attempt Again buttons into meta."""
        if cache.get("_popups_loaded"):
            return
        cache["_popups_loaded"] = True

        if "ok_match" not in cache:
            cache["ok_match"] = screen_finders.find_ok_button(self.vision, screen)
        ok_match = cache["ok_match"]
        if ok_match:
            meta["ok_button"] = (ok_match[0], ok_match[1])

        if "attempt_again_match" not in cache:
            cache["attempt_again_match"] = screen_finders.find_attempt_again_button(
                self.vision, screen, ok_match=ok_match
            )
        attempt_again_match = cache["attempt_again_match"]
        if attempt_again_match:
            meta["attempt_again_button"] = attempt_again_match

        if "cancel_match" not in cache:
            cache["cancel_match"] = self.vision.find_template(screen, "button_cancel")
        cancel_match = cache["cancel_match"]
        if cancel_match:
            meta["cancel_button"] = (cancel_match[0], cancel_match[1])

        if "close_match" not in cache:
            cache["close_match"] = self.vision.find_template(screen, "button_close")
        close_match = cache["close_match"]
        if close_match:
            meta["close_button"] = (close_match[0], close_match[1])
            if "ok_button" not in meta:
                meta["ok_button"] = (close_match[0], close_match[1])

    def _get_back_green(
        self, screen: np.ndarray, meta: dict[str, Any], cache: dict[str, Any]
    ) -> tuple[int, int, float] | None:
        if "back_green_match" not in cache:
            match = self.vision.find_template(screen, "button_back_green", threshold=0.80)
            cache["back_green_match"] = match
            if match:
                meta["back_green_button"] = (match[0], match[1])
        return cache["back_green_match"]

    def _check_critical_interrupts(
        self,
        state: GameState,
        screen: np.ndarray,
        meta: dict[str, Any],
        cache: dict[str, Any],
    ) -> bool:
        if state == GameState.FRIEND_REQUEST:
            dont_send_match = self.vision.find_template(screen, "button_dont_send")
            if dont_send_match:
                meta["dont_send_button"] = (dont_send_match[0], dont_send_match[1])
            if dont_send_match or self.vision.find_template(screen, "popup_friend_request"):
                self._populate_common_popup_buttons(screen, meta, cache=cache)
                return True
            return False

        if state == GameState.STAMINA_EMPTY:
            stamina_empty_match = (
                self.vision.find_template(screen, "popup_stamina_empty")
                or self.vision.find_template(screen, "header_restore_sta")
                or self.vision.find_template(screen, "header_select_sta_item")
            )
            meat_match = self.vision.find_template(screen, "button_use_meat")
            change_meat_match = self.vision.find_template(screen, "button_change_sta_item")
            if stamina_empty_match or meat_match or change_meat_match:
                if meat_match:
                    meta["meat_button"] = (meat_match[0], meat_match[1])
                if change_meat_match:
                    meta["change_sta_item_button"] = (change_meat_match[0], change_meat_match[1])
                self._populate_common_popup_buttons(screen, meta, cache=cache)
                return True
            return False

        if state == GameState.GAME_OVER:
            if self.vision.find_template(screen, "popup_game_over"):
                self._populate_common_popup_buttons(screen, meta, cache=cache)
                return True
            return False

        return False

    def _check_battle_and_results(
        self,
        state: GameState,
        screen: np.ndarray,
        meta: dict[str, Any],
        cache: dict[str, Any],
    ) -> bool:
        if state == GameState.FILTER_MODAL:
            filter_modal_match = self.vision.find_template(
                screen, "button_remove_all"
            ) or self.vision.find_template(screen, "header_link_skill_level")
            if filter_modal_match:
                self._populate_common_popup_buttons(screen, meta, cache=cache)
                if "ok_button" in meta:
                    meta["filter_ok_button"] = meta["ok_button"]
                return True
            return False

        if state == GameState.RESULTS_SCREEN:
            if "ok_match" not in cache:
                cache["ok_match"] = screen_finders.find_ok_button(self.vision, screen)
            ok_match = cache["ok_match"]
            if "attempt_again_match" not in cache:
                cache["attempt_again_match"] = screen_finders.find_attempt_again_button(
                    self.vision, screen, ok_match=ok_match
                )
            if "close_match" not in cache:
                cache["close_match"] = self.vision.find_template(screen, "button_close")
            results_match = (
                ok_match is not None
                or cache["attempt_again_match"] is not None
                or cache["close_match"] is not None
                or self.vision.find_template(screen, "header_clear") is not None
                or self.vision.find_template(screen, "header_rewards") is not None
            )
            if results_match:
                self._populate_common_popup_buttons(screen, meta, cache=cache)
                return True
            return False

        if state == GameState.BATTLE_SCREEN:
            battle_menu = self.vision.find_template(screen, "button_battle_menu", threshold=0.75)
            auto_battle = (
                self.vision.find_template(screen, "btn_auto_battle_on", threshold=0.75)
                or self.vision.find_template(screen, "btn_auto_battle_off", threshold=0.75)
                or self.vision.find_template(screen, "button_auto_battle", threshold=0.75)
                or self.vision.find_template(screen, "battle_auto_on")
                or self.vision.find_template(screen, "battle_auto_off")
            )
            item_button = self.vision.find_template(screen, "button_item", threshold=0.75)
            speed_toggle = self.vision.find_template(
                screen, "battle_speed_2x"
            ) or self.vision.find_template(screen, "battle_speed_1x")
            if not (battle_menu or auto_battle or item_button or speed_toggle):
                return False
            if auto_battle:
                meta["auto_button"] = (auto_battle[0], auto_battle[1])
            if speed_toggle:
                meta["speed_button"] = (speed_toggle[0], speed_toggle[1])
            if battle_menu:
                meta["battle_menu"] = (battle_menu[0], battle_menu[1])
            return True

        if state == GameState.MAP_SCREEN:
            auto_map = (
                self.vision.find_template(screen, "btn_auto_map_on")
                or self.vision.find_template(screen, "btn_auto_map_off")
                or self.vision.find_template(screen, "map_auto_on")
                or self.vision.find_template(screen, "map_auto_off")
            )
            if not auto_map:
                return False
            meta["auto_map_button"] = (auto_map[0], auto_map[1])
            return True

        if state == GameState.KO_SCREEN:
            return bool(self.vision.find_template(screen, "banner_ko"))

        return False

    def _check_team_and_box_states(
        self,
        state: GameState,
        screen: np.ndarray,
        meta: dict[str, Any],
        w: int,
        h: int,
        cache: dict[str, Any],
    ) -> bool:
        if state == GameState.TEAM_CONFIRM:
            start_match = self.vision.find_template(screen, "button_start")
            if not start_match:
                return False
            meta["start_button"] = (start_match[0], start_match[1])
            refresh_btn = self.vision.find_template(screen, "button_friend_refresh", threshold=0.80)
            if refresh_btn:
                meta["friend_refresh_button"] = (refresh_btn[0], refresh_btn[1])
            edit_team = self.vision.find_template(screen, "button_edit_team")
            if edit_team:
                meta["edit_team_button"] = (edit_team[0], edit_team[1])
            formation_btn = self.vision.find_template(screen, "button_team_formation")
            if formation_btn:
                meta["team_formation_button"] = (formation_btn[0], formation_btn[1])
            switch_disp = self.vision.find_template(screen, "button_switch_display")
            if switch_disp:
                meta["switch_display_button"] = (switch_disp[0], switch_disp[1])
            boost_off = self.vision.find_template(screen, "button_boost_off")
            if boost_off:
                meta["boost_off"] = (boost_off[0], boost_off[1])
            return True

        if state == GameState.TEAM_EDIT:
            confirm_btn = self.vision.find_template(screen, "button_confirm_formation")
            deck_remove_all = self.vision.find_template(screen, "button_deck_remove_all")
            team_edit_match = (
                self.vision.find_template(screen, "header_team_formation", threshold=0.85)
                or self.vision.find_template(screen, "button_auto_formation")
                or confirm_btn
                or deck_remove_all
            )
            if not team_edit_match:
                return False
            if confirm_btn:
                meta["button_confirm_formation"] = (confirm_btn[0], confirm_btn[1])
            if deck_remove_all:
                meta["button_deck_remove_all"] = (deck_remove_all[0], deck_remove_all[1])
            tag_sort_rel = screen_finders.find_yellow_sort_button(self.vision, screen)
            if tag_sort_rel:
                meta["tag_sort_released"] = tag_sort_rel
                meta["filter_button"] = tag_sort_rel
            else:
                meta["filter_button"] = (int(w * 0.80), int(h * 0.958))
            filter_on = self.vision.find_template(screen, "tag_filter_on")
            if filter_on:
                meta["filter_on"] = (filter_on[0], filter_on[1])
            return True

        if state == GameState.CHARACTER_BOX:
            box_match = self.vision.find_template(
                screen, "header_character_list"
            ) or self.vision.find_template(screen, "button_filter")
            return bool(box_match)

        if state == GameState.FRIEND_SELECT:
            friend_header = self.vision.find_template(screen, "header_select_friend")
            refresh_match = self.vision.find_template(
                screen, "button_friend_refresh", threshold=0.92
            ) or self.vision.find_template(screen, "button_friend_auto")
            diff_super = cache.get("diff_super")
            diff_z_hard = cache.get("diff_z_hard")
            if friend_header or (refresh_match and not diff_super and not diff_z_hard):
                if refresh_match:
                    meta["friend_refresh_button"] = (refresh_match[0], refresh_match[1])
                return True
            return False

        return False

    def _check_navigation_and_menu_states(
        self,
        state: GameState,
        screen: np.ndarray,
        meta: dict[str, Any],
        w: int,
        h: int,
        cache: dict[str, Any],
    ) -> bool:
        if state == GameState.STAGE_SELECT:
            diff_super = self.vision.find_template(screen, "diff_super", threshold=0.50)
            diff_z_hard = self.vision.find_template(screen, "diff_z_hard", threshold=0.50)
            cache["diff_super"] = diff_super
            cache["diff_z_hard"] = diff_z_hard
            diff_super2 = self.vision.find_template(screen, "diff_super2", threshold=0.50)
            saiyan_training = self.vision.find_template(screen, "stage_saiyan_training")
            stage_39_3 = screen_finders.find_stage_area39_3(self.vision, screen)
            stage_35_1 = screen_finders.find_stage_area35_1(self.vision, screen)
            boost_off = self.vision.find_template(screen, "button_boost_off")
            stage_match = (
                diff_super
                or diff_z_hard
                or diff_super2
                or saiyan_training
                or stage_39_3
                or stage_35_1
                or boost_off
            )
            if not stage_match:
                return False
            if diff_super:
                meta["diff_super"] = (diff_super[0], diff_super[1])
            if diff_z_hard:
                meta["diff_z_hard"] = (diff_z_hard[0], diff_z_hard[1])
            if diff_super2:
                meta["diff_super2"] = (diff_super2[0], diff_super2[1])
            if saiyan_training:
                meta["stage_saiyan_training"] = (saiyan_training[0], saiyan_training[1])
            if stage_39_3:
                meta["stage_area39_3"] = stage_39_3
            if stage_35_1:
                meta["stage_area35_1"] = stage_35_1
            if boost_off:
                meta["boost_off"] = (boost_off[0], boost_off[1])
            return True

        if state == GameState.QUEST_SELECT:
            badge_39 = screen_finders.find_badge_area_39(self.vision, screen)
            badge_35 = screen_finders.find_badge_area_35(self.vision, screen)
            chapter_6 = screen_finders.find_chapter_6(self.vision, screen)
            back_green_match = self._get_back_green(screen, meta, cache)
            is_quest_area_list = (
                back_green_match is not None
                and back_green_match[1] < int(h * 0.88)
                and not self.vision.find_template(screen, "tab_zbattle_inactive")
                and not self.vision.find_template(screen, "tab_zbattle_active")
            )
            if not (badge_39 or badge_35 or chapter_6 or is_quest_area_list):
                return False
            if badge_39:
                meta["badge_area_39"] = badge_39
            if badge_35:
                meta["badge_area_35"] = badge_35
            if chapter_6:
                meta["chapter_6"] = chapter_6
            return True

        if state == GameState.EZA_SELECT:
            eza_battle_info = self.vision.find_template(screen, "button_eza_battle_info")
            eza_select_lv = self.vision.find_template(screen, "button_eza_select_lv")
            eza_fight = self.vision.find_template(screen, "button_eza_fight")
            text_fight = self.vision.find_template(screen, "text_eza_fight")
            eza_screen = (
                eza_battle_info
                or eza_select_lv
                or eza_fight
                or text_fight
                or self.vision.find_template(screen, "button_eza_challenge")
                or self.vision.find_template(screen, "button_eza_next_level")
            )
            if not eza_screen:
                return False
            if eza_fight:
                meta["eza_button"] = (int(eza_fight[0]), int(eza_fight[1]))
            elif text_fight:
                meta["eza_button"] = (int(text_fight[0]), int(text_fight[1] + 25))
            else:
                meta["eza_button"] = (int(w * 0.50), int(h * 0.69))
            return True

        if state == GameState.Z_BATTLE_LIST:
            zbattle_active = self.vision.find_template(screen, "tab_zbattle_active")
            if not zbattle_active:
                return False
            meta["zbattle_tab"] = (zbattle_active[0], zbattle_active[1])
            return True

        if state == GameState.EVENT_SELECT:
            zbattle_inactive = self.vision.find_template(screen, "tab_zbattle_inactive")
            if not zbattle_inactive:
                return False
            meta["zbattle_tab"] = (zbattle_inactive[0], zbattle_inactive[1])
            bonus_tab = self.vision.find_template(screen, "tab_bonus")
            if bonus_tab:
                meta["bonus_tab"] = (bonus_tab[0], bonus_tab[1])
            growth_tab = self.vision.find_template(screen, "tab_growth")
            if growth_tab:
                meta["growth_tab"] = (growth_tab[0], growth_tab[1])
            return True

        if state == GameState.MODE_SELECT:
            button_event = self.vision.find_template(screen, "button_event")
            button_quest = self.vision.find_template(screen, "button_quest")
            if not (button_event or button_quest):
                return False
            if button_event:
                meta["event_button"] = (button_event[0], button_event[1])
            if button_quest:
                meta["quest_button"] = (button_quest[0], button_quest[1])
            return True

        if state == GameState.TITLE_SCREEN:
            touch_start = self.vision.find_template(screen, "text_touch_start")
            if not touch_start:
                return False
            meta["touch_start"] = (touch_start[0], touch_start[1])
            return True

        if state == GameState.HOME_SCREEN:
            home_match = (
                self.vision.find_template(screen, "nav_start_quest")
                or self.vision.find_template(screen, "nav_start")
                or self.vision.find_template(screen, "nav_events")
            )
            if not home_match:
                return False
            meta["start_button"] = (home_match[0], home_match[1])
            return True

        return False

    def _check_state(
        self,
        state: GameState,
        screen: np.ndarray,
        meta: dict[str, Any],
        w: int,
        h: int,
        cache: dict[str, Any],
    ) -> bool:
        if state in self._CRITICAL_STATES_SET:
            return self._check_critical_interrupts(state, screen, meta, cache)
        if state in self._BATTLE_AND_RESULT_STATES:
            return self._check_battle_and_results(state, screen, meta, cache)
        if state in self._TEAM_AND_BOX_STATES:
            return self._check_team_and_box_states(state, screen, meta, w, h, cache)
        return self._check_navigation_and_menu_states(state, screen, meta, w, h, cache)

    def detect(
        self,
        screen: np.ndarray,
        expected_states: Sequence[GameState] | None = None,
        prev_state: GameState | None = None,
    ) -> tuple[GameState, dict[str, Any]]:
        """
        Analyzes the screen and returns (GameState, action_metadata).
        action_metadata contains coordinates of relevant clickable elements (e.g. 'start_button', 'ok_button').

        When `expected_states` or `prev_state` is provided, critical popups are checked first,
        followed by the expected/previous states, avoiding redundant template matching on every frame.
        """
        h, w = screen.shape[:2]
        meta: dict[str, Any] = {"screen_width": w, "screen_height": h}
        cache: dict[str, Any] = {}

        with self.vision.frame_context(screen):
            checked: set[GameState] = set()

            # 1. Always check critical interrupting popups first
            for state in self._CRITICAL_STATES:
                checked.add(state)
                if self._check_state(state, screen, meta, w, h, cache):
                    return (state, meta)

            # 2. Check expected_states and prev_state before full fallback scan
            priority_states: list[GameState] = []
            if expected_states:
                for st in expected_states:
                    if st not in checked and st not in priority_states:
                        priority_states.append(st)
            if (
                prev_state is not None
                and prev_state not in checked
                and prev_state not in priority_states
            ):
                priority_states.append(prev_state)

            for state in priority_states:
                checked.add(state)
                if self._check_state(state, screen, meta, w, h, cache):
                    return (state, meta)

            # 3. Full fallback scan in canonical priority order
            for state in self._DEFAULT_ORDER:
                if state in checked:
                    continue
                checked.add(state)
                if self._check_state(state, screen, meta, w, h, cache):
                    return (state, meta)

            return (GameState.UNKNOWN, meta)
