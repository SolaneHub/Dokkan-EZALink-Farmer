from __future__ import annotations

import contextlib
import logging
import re
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Callable

import requests

from dokkan_eza_link_farmer.ai.llm_advisor import AIConfig

logger = logging.getLogger(__name__)


class DokkanAIClient:
    """Client for optional local Ollama / OpenAI-compatible AI inference."""

    def __init__(
        self,
        config: AIConfig | None = None,
        *,
        transport: Any | None = None,
        http_get: Callable[..., Any] | None = None,
        http_post: Callable[..., Any] | None = None,
    ) -> None:
        self.config = config or AIConfig()
        if transport is not None:
            self._http_get: Callable[..., Any] | None = transport.get
            self._http_post: Callable[..., Any] | None = transport.post
        else:
            self._http_get = http_get
            self._http_post = http_post

    def _get_endpoint(self, path: str = "chat/completions") -> str:
        return f"{self.config.base_url.rstrip('/')}/{path.lstrip('/')}"

    def _is_ollama(self) -> bool:
        return self.config.provider.lower() == "ollama" or "11434" in self.config.base_url

    def is_available(self, timeout: float = 3.0) -> bool:
        """Checks if the configured local AI inference server is responding."""
        http_get = self._http_get or requests.get
        if self._is_ollama():
            base_root = self.config.base_url.replace("/v1", "").rstrip("/")
            for probe_url in (f"{base_root}/api/tags", base_root):
                with contextlib.suppress(Exception):
                    if http_get(probe_url, timeout=timeout).status_code == 200:
                        return True
            return False

        headers = {
            "Authorization": f"Bearer {self.config.api_key}",
            "Accept": "application/json",
        }
        with contextlib.suppress(Exception):
            if (
                http_get(self._get_endpoint("models"), headers=headers, timeout=timeout).status_code
                == 200
            ):
                return True

        with contextlib.suppress(Exception):
            base_root = self.config.base_url.split("/v1")[0].rstrip("/")
            return http_get(base_root, timeout=timeout).status_code in (200, 404)
        return False

    def list_available_models(self, timeout: float = 5.0) -> list[str]:
        """Lists model IDs currently registered on the server."""
        http_get = self._http_get or requests.get
        headers = {
            "Authorization": f"Bearer {self.config.api_key}",
            "Accept": "application/json",
        }
        try:
            resp = http_get(self._get_endpoint("models"), headers=headers, timeout=timeout)
            if resp.status_code == 200:
                data = resp.json()
                if "data" in data and isinstance(data["data"], list):
                    return [str(m.get("id")) for m in data["data"] if "id" in m]
        except Exception as e:
            logger.debug("Failed to query models list: %s", e)
        return []

    def chat_completion(
        self,
        messages: list[dict[str, str]],
        temperature: float | None = None,
        max_tokens: int = 2048,
        response_format: dict[str, Any] | None = None,
    ) -> tuple[str, str | None]:
        """Sends a chat completion request and returns ``(content, reasoning_chain)``."""
        temp = self.config.temperature if temperature is None else temperature
        headers = {
            "Authorization": f"Bearer {self.config.api_key}",
            "Content-Type": "application/json",
        }

        if self._is_ollama():
            url = self.config.base_url.replace("/v1", "").rstrip("/") + "/api/chat"
            payload: dict[str, Any] = {
                "model": self.config.model_name,
                "messages": messages,
                "stream": False,
                "options": {
                    "num_ctx": int(self.config.num_ctx),
                    "temperature": temp,
                    "num_predict": max_tokens,
                },
                "think": bool(self.config.think),
                "keep_alive": str(self.config.keep_alive),
            }
            if response_format:
                if response_format.get("type") == "json_schema" and isinstance(
                    response_format.get("json_schema"), dict
                ):
                    payload["format"] = response_format["json_schema"].get("schema", "json")
                elif response_format.get("type") == "json_object":
                    payload["format"] = "json"
        else:
            url = self._get_endpoint("chat/completions")
            payload = {
                "model": self.config.model_name,
                "messages": messages,
                "temperature": temp,
                "max_tokens": max_tokens,
            }
            if response_format:
                payload["response_format"] = response_format

        http_post = self._http_post or requests.post
        try:
            resp = http_post(
                url, headers=headers, json=payload, timeout=self.config.timeout_seconds
            )
            if (
                resp.status_code == 400
                and self._is_ollama()
                and "think" in payload
                and "think" in (resp.text or "").lower()
            ):
                logger.debug(
                    "Model %s does not support 'think'; retrying without it.",
                    self.config.model_name,
                )
                retry_payload = {k: v for k, v in payload.items() if k != "think"}
                resp = http_post(
                    url, headers=headers, json=retry_payload, timeout=self.config.timeout_seconds
                )
            resp.raise_for_status()
            res_json = resp.json()

            if "message" in res_json:
                message = res_json["message"]
                raw_content = message.get("content", "") or ""
                reasoning_content = (
                    message.get("thinking") or message.get("reasoning_content") or None
                )
            else:
                choice = res_json.get("choices", [{}])[0]
                message = choice.get("message", {})
                raw_content = message.get("content", "") or ""
                reasoning_content = (
                    message.get("reasoning_content") or choice.get("reasoning") or None
                )

            if "<think>" in raw_content.lower():
                raw_content = re.sub(
                    r"(?i)<think>.*?</think>", "", raw_content, flags=re.DOTALL
                ).strip()

            return raw_content.strip(), (reasoning_content.strip() if reasoning_content else None)
        except requests.HTTPError as e:
            err_body = ""
            with contextlib.suppress(Exception):
                if e.response is not None:
                    err_body = e.response.text[:500]
            logger.exception(
                "HTTP error communicating with AI model (%s). Server response: %s",
                self.config.model_name,
                err_body,
            )
            raise
        except Exception:
            logger.exception("Error communicating with AI model (%s)", self.config.model_name)
            raise

    def analyze_team_strategy(
        self,
        team_summary: str,
        boss_info: str | None = None,
        language: str = "it",
    ) -> tuple[str, str | None]:
        """Generates concise tactical advice for a Dokkan team."""
        if language == "it":
            system_prompt = (
                "Sei l'assistente tattico esperto di Dragon Ball Z: Dokkan Battle.\n"
                "Genera una guida strategica in ITALIANO (max 20-30 righe), senza tabelle Markdown (usa elenchi puntati con emoji).\n"
                "REGOLE: Link Skill = solo statistiche (Ki/ATK/DEF); DR% agisce prima della DEF, Guardia dopo la DEF (0.5x + 0.8x Type Mod); "
                "mai mettere Naked Guard, on-hit buildup o Slot 2/3 Guard in Slot 1; mai mandare Slot-1-only in Slot 3; "
                "evita unità con passive condizionali su categorie nemiche assenti; in eventi multi-battaglia lo stacking si azzera.\n"
                "Oggetti: Whis (-40% danno 2T), Ghost Usher (salta turno nemico), Princess Snake (+55% HP, -30% danno 1T).\n"
                "Struttura: ### 🛡️ Rotazioni Tattiche & Flessibilità Dinamica (Rotazione A, Rotazione B, Floaters) e "
                "### ⚔️ Guida Fasi & Strategia di Combattimento (Avvio Scontro (Fase 1 / Battaglia 1), Fasi Intermedie, Fase Finale)."
            )
            user_content = f"Composizione del Team selezionato:\n{team_summary}\n"
            if boss_info:
                user_content += f"\nEvento / Boss target:\n{boss_info}\n"
        else:
            system_prompt = (
                "You are an expert tactical advisor for Dragon Ball Z: Dokkan Battle.\n"
                "Generate a concise strategy guide in English (max 20-30 lines), no Markdown tables (bullet points with emojis only).\n"
                "RULES: Link skills only grant stats (Ki/ATK/DEF); DR% applies before DEF, Guard after DEF (0.5x + 0.8x Type Mod); "
                "never put Naked Guard, on-hit buildup, or Slot 2/3 Guard in Slot 1; never float Slot-1-only units to Slot 3; "
                "avoid enemy-category conditional units when any phase does not match; stacking resets between separate battles.\n"
                "Items: Whis (-40% dmg 2T), Ghost Usher (delays enemy 1T), Princess Snake (+55% HP, -30% dmg 1T).\n"
                "Structure: ### 🛡️ Tactical Rotations & Dynamic Flexibility (Rotation A, Rotation B, Floaters) and "
                "### ⚔️ Phase-by-Phase Battle Strategy (Battle Opening (Phase 1 / Battle 1), Mid Phases, Final Phase)."
            )
            user_content = f"Selected Team Composition:\n{team_summary}\n"
            if boss_info:
                user_content += f"\nTarget Boss / Event:\n{boss_info}\n"

        return self.chat_completion(
            [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_content},
            ]
        )
