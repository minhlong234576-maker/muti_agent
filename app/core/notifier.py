"""Telegram Bot API (primary) and opt-in CallMeBot Voice Call notifier."""

from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass

import httpx

from .models import NotificationConfig, ProjectInfo, ProjectStatus
from .storage import SecretStore

logger = logging.getLogger(__name__)

TELEGRAM_API_BASE = "https://api.telegram.org"
CALLMEBOT_API_URL = "https://api.callmebot.com/start.php"


@dataclass
class NotifyResult:
    telegram_sent: bool = False
    voice_call_triggered: bool = False
    message: str = ""


class TelegramNotifier:
    """Sends project completion/approval alerts via Telegram Bot POST and optional CallMeBot voice call."""

    def __init__(
        self,
        secrets: SecretStore,
        client: httpx.AsyncClient | None = None,
        call_cooldown_seconds: float = 60.0,
    ) -> None:
        self.secrets = secrets
        self._client = client
        self.call_cooldown_seconds = call_cooldown_seconds
        self._last_call_ts: float = 0.0

    async def _get_client(self) -> tuple[httpx.AsyncClient, bool]:
        if self._client is not None:
            return self._client, False
        return httpx.AsyncClient(timeout=45.0), True

    async def send_telegram_message(self, chat_id: str, text: str) -> tuple[bool, str]:
        token = self.secrets.get_secret("telegram_bot_token")
        if not token or not chat_id.strip():
            return False, "Missing telegram_bot_token or telegram_chat_id."
        clean_token = token.strip()
        if clean_token.lower().startswith("bot") and ":" in clean_token:
            clean_token = clean_token[3:]

        client, should_close = await self._get_client()
        try:
            resp = await client.post(
                f"{TELEGRAM_API_BASE}/bot{clean_token}/sendMessage",
                json={"chat_id": chat_id.strip(), "text": text},
            )
            if resp.status_code == 200:
                return True, "Telegram message sent."
            return False, f"Telegram Bot API HTTP {resp.status_code}: {resp.text[:200]}"
        except httpx.HTTPError as exc:
            return False, f"Telegram request error: {exc}"
        finally:
            if should_close:
                await client.aclose()

    async def trigger_voice_call(self, lang: str = "vi-VN-Standard-A", status_label: str = "completed") -> tuple[bool, str]:
        """Trigger an opt-in CallMeBot Telegram voice call with a redacted generic message."""
        callmebot_user = self.secrets.get_secret("callmebot_user")
        if not callmebot_user:
            return False, "Missing callmebot_user."

        now = time.monotonic()
        if self._last_call_ts > 0 and (now - self._last_call_ts) < self.call_cooldown_seconds:
            return False, "Voice call skipped due to cooldown rate limit."

        # Intentionally keep TTS text generic so sensitive project names never appear in GET query logs.
        if lang.lower().startswith("vi"):
            status_vi = {
                "completed": "đã hoàn tất",
                "failed": "gặp lỗi",
                "budget_exceeded": "vượt giới hạn token",
                "waiting_approval": "đang chờ bạn duyệt",
                "needs_human_review": "cần bạn kiểm tra",
                "test": "đang kiểm tra kết nối",
            }.get(status_label, status_label)
            tts_text = (
                f"Thông báo từ hệ thống. Quy trình {status_vi}. "
                "Vui lòng mở Telegram để xem chi tiết."
            )
        else:
            tts_text = (
                f"Agent Office notification. Workflow status is {status_label}. "
                "Please check your Telegram messages for details."
            )
        client, should_close = await self._get_client()
        try:
            resp = await client.get(
                CALLMEBOT_API_URL,
                params={
                    "user": callmebot_user.strip(),
                    "text": tts_text[:256],
                    "lang": lang,
                    "rpt": "2",
                },
            )
            if resp.status_code == 200:
                raw_body = resp.text.strip()
                clean_body = " ".join(
                    re.sub(r"<script.*?</script>|<style.*?</style>|<[^>]+>", " ", raw_body, flags=re.S).split()
                )
                low_body = clean_body.lower()
                if "error" in low_body or "not authorized" in low_body or "not received" in low_body or "sorry" in low_body:
                    return False, f"CallMeBot rejected: {clean_body[:220]}"
                self._last_call_ts = now
                preview = f" ({clean_body[:120]})" if clean_body else ""
                return True, f"CallMeBot voice call triggered.{preview}"
            return False, f"CallMeBot HTTP {resp.status_code}: {resp.text[:200]}"
        except httpx.HTTPError as exc:
            return False, f"CallMeBot request error ({type(exc).__name__}): {exc}"
        finally:
            if should_close:
                await client.aclose()

    async def notify_project_event(
        self,
        config: NotificationConfig,
        project: ProjectInfo,
        artifact_names: list[str] | None = None,
        reason: str = "",
    ) -> NotifyResult:
        if not config.telegram_enabled and not config.enable_voice_call:
            return NotifyResult(message="Notifications disabled.")

        status_str = project.status.value
        status_vi_map = {
            "completed": "Hoàn tất",
            "failed": "Thất bại",
            "budget_exceeded": "Vượt giới hạn token",
            "waiting_approval": "Chờ duyệt tay",
            "needs_human_review": "Cần người kiểm tra",
            "cancelled": "Đã hủy",
        }
        details = [
            "Cập nhật Agent Office",
            f"• Dự án: {project.name}",
            f"• Trạng thái: {status_vi_map.get(status_str, status_str)}",
            f"• Token: {project.total_tokens}/{project.max_project_tokens}",
        ]
        if reason:
            details.append(f"• Ghi chú: {reason}")
        if artifact_names:
            details.append("• Tệp đầu ra: " + ", ".join(artifact_names))

        result = NotifyResult()
        messages: list[str] = []

        if config.telegram_enabled:
            ok, msg = await self.send_telegram_message(config.telegram_chat_id, "\n".join(details))
            result.telegram_sent = ok
            messages.append(msg)

        if config.enable_voice_call and project.status in {
            ProjectStatus.COMPLETED,
            ProjectStatus.FAILED,
            ProjectStatus.BUDGET_EXCEEDED,
            ProjectStatus.WAITING_APPROVAL,
        }:
            ok, msg = await self.trigger_voice_call(lang=config.callmebot_lang, status_label=status_str)
            result.voice_call_triggered = ok
            messages.append(msg)

        result.message = " | ".join(messages)
        return result
