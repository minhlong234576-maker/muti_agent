import httpx
import pytest

from app.core.models import NotificationConfig, ProjectInfo, ProjectStatus
from app.core.notifier import TelegramNotifier
from app.core.storage import SecretStore


@pytest.mark.asyncio
async def test_telegram_post_and_callmebot_opt_in():
    captured_requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured_requests.append(request)
        return httpx.Response(200, json={"ok": True})

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport) as client:
        secrets = SecretStore(use_keyring=False)
        secrets.set_secret("telegram_bot_token", "12345:SECRET_BOT_TOKEN")
        secrets.set_secret("callmebot_user", "@myuser")

        notifier = TelegramNotifier(secrets=secrets, client=client, call_cooldown_seconds=60.0)
        proj = ProjectInfo(id="p1", name="Secret-Alpha-Project", status=ProjectStatus.COMPLETED)

        # Voice call disabled by default -> only Telegram POST
        cfg_no_call = NotificationConfig(telegram_enabled=True, telegram_chat_id="999", enable_voice_call=False)
        res1 = await notifier.notify_project_event(cfg_no_call, proj, ["PRD_Backlog.md"])
        assert res1.telegram_sent is True
        assert res1.voice_call_triggered is False
        assert len(captured_requests) == 1
        assert captured_requests[0].method == "POST"

        # Voice call opted-in -> triggers CallMeBot GET with generic redacted text
        cfg_with_call = NotificationConfig(telegram_enabled=True, telegram_chat_id="999", enable_voice_call=True)
        res2 = await notifier.notify_project_event(cfg_with_call, proj, ["PRD_Backlog.md"])
        assert res2.voice_call_triggered is True
        assert len(captured_requests) == 3
        call_req = captured_requests[2]
        assert call_req.method == "GET"
        assert "Secret-Alpha-Project" not in str(call_req.url)

        # Second call within cooldown is skipped
        ok_cd, msg_cd = await notifier.trigger_voice_call()
        assert ok_cd is False
        assert "cooldown" in msg_cd.lower()
