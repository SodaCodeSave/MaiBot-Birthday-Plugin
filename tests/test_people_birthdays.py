"""模拟官方入站/回复 Hook 载荷，用真实 SDK 验证身份隔离和生日规则。"""
import unittest
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import Mock, patch

import plugin


def person(name="小苏", qq_id="123456789", **kwargs):
    return {"name": name, "qq_id": qq_id, "month": 12, "day": 25, **kwargs}


class PeopleBirthdayTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.plugin = plugin.create_plugin()
        self.logger = Mock()
        self.plugin._set_context(SimpleNamespace(logger=self.logger))
        self.configure(person())
        self.clock = patch.object(plugin, "datetime", now=Mock(side_effect=lambda tz:
            datetime(2026, 12, 25, 12, tzinfo=timezone.utc).astimezone(tz)))
        self.clock.start()
        self.addCleanup(self.clock.stop)

    def configure(self, *people, enabled=True, plugin_enabled=True, festival=False, birthday=(5, 1)):
        self.plugin.set_plugin_config({
            "plugin": {"config_version": "1.0.0", "enabled": plugin_enabled},
            "birthday": {"month": birthday[0], "day": birthday[1], "timezone": "Asia/Shanghai"},
            "festival": {"enabled": festival},
            "people_birthdays": {"enabled": enabled, "people": list(people)},
        })

    async def receive(self, qq="123456789", session="private-a", mid="msg-a", *,
                      group=False, platform="qq", nickname="小苏", valid=True):
        message = {
            "session_id": session, "message_id": mid, "platform": platform,
            "message_info": {
                "user_info": {"user_id": qq, "user_nickname": nickname},
                "group_info": {"group_id": "group-a"} if group else None,
            },
            "processed_plain_text": "这段正文不应被保存",
        }
        if not valid:
            del message["message_info"]["group_info"]
        result = await self.plugin.capture_reply_identity(message=message)
        self.assertEqual(result, {"action": "continue"})

    async def reply(self, session="private-a", mid="msg-a", **kwargs):
        result = await self.plugin.inject_birthday_prompt(
            session_id=session, reply_message_id=mid, **kwargs
        )
        return result["modified_kwargs"].get("extra_prompt", "")

    async def test_default_list_empty_and_sdk_schema(self):
        config = self.plugin.get_default_config()
        self.assertEqual(config["people_birthdays"]["people"], [])
        fields = self.plugin.get_webui_config_schema()["sections"]["people_birthdays"]["fields"]["people"]
        self.assertEqual(fields["item_type"], "object")
        self.assertIn("qq_id", fields["item_fields"])
        components = {item["name"]: item for item in self.plugin.get_components()}
        self.assertEqual(components["birthday_capture_reply_identity"]["metadata"]["hook"], "chat.receive.after_process")

    async def test_exact_target_correctly_named(self):
        await self.receive()
        text = await self.reply(extra_prompt="其他提示")
        self.assertTrue(text.startswith("其他提示\n\n"))
        self.assertIn("今天是小苏的生日", text)
        self.assertIn("当前回复对象是小苏", text)
        self.assertIn("不是麦麦自己的生日", text)
        self.assertNotIn("123456789", text)

    async def test_wrong_person_or_forged_nickname(self):
        await self.receive(qq="987654321", nickname="小苏")
        self.assertEqual(await self.reply(), "")

    async def test_same_message_id_different_chat(self):
        await self.receive()
        self.assertEqual(await self.reply(session="private-b"), "")

    async def test_private_no_reply_id_uses_verified_identity(self):
        await self.receive()
        self.assertIn("小苏的生日", await self.reply(mid=""))
        self.assertEqual(await self.reply(mid="unknown"), "")

    async def test_group_opt_in_and_exact_reply(self):
        await self.receive(session="group", group=True)
        self.assertEqual(await self.reply(session="group"), "")
        self.configure(person(allow_group=True))
        await self.receive(session="group", group=True)
        await self.receive(qq="987654321", session="group", mid="msg-b", group=True)
        self.assertIn("小苏的生日", await self.reply(session="group"))
        self.assertEqual(await self.reply(session="group", mid="msg-b"), "")
        self.assertEqual(await self.reply(session="group", mid=""), "")

    async def test_wrong_platform_and_missing_metadata(self):
        await self.receive(platform="telegram")
        self.assertEqual(await self.reply(), "")
        await self.receive(valid=False)
        self.assertEqual(await self.reply(), "")

    async def test_empty_binding_explicit_awareness(self):
        self.configure(person(qq_id=""))
        self.assertEqual(await self.reply(), "")
        self.configure(person(qq_id="", all_chats=True))
        text = await self.reply()
        self.assertIn("小苏的生日", text)
        self.assertIn("不要默认当前聊天对象就是此人", text)
        self.assertNotIn("当前回复对象是小苏", text)

    async def test_bound_cannot_leak_even_when_all_chats_true(self):
        self.configure(person(all_chats=True))
        self.assertEqual(await self.reply(), "")

    async def test_cache_expiration(self):
        with patch.object(plugin, "monotonic", return_value=0):
            await self.receive()
        with patch.object(plugin, "monotonic", return_value=plugin.IDENTITY_CACHE_TTL+1):
            self.assertEqual(await self.reply(), "")
            self.assertEqual(await self.reply(mid=""), "")

    async def test_cache_bounded_and_no_body_storage(self):
        with patch.object(plugin, "IDENTITY_CACHE_LIMIT", 2):
            for n in range(4):
                await self.receive(mid=f"msg-{n}", session=f"private-{n}")
            self.assertEqual(len(self.plugin._reply_identities), 2)
            self.assertEqual(len(self.plugin._private_identities), 2)
            self.assertNotIn("这段正文", repr(self.plugin._reply_identities))
            self.assertEqual(await self.reply(session="private-0", mid="msg-0"), "")

    async def test_config_reload_clears_cache(self):
        await self.receive()
        self.assertIn("小苏的生日", await self.reply())
        await self.plugin.on_config_update(plugin.CONFIG_RELOAD_SCOPE_SELF, {}, "2")
        self.assertEqual(await self.reply(), "")

    async def test_independent_toggle_and_same_day_overlap(self):
        self.configure(person(), enabled=False, festival=True, birthday=(12, 25))
        await self.receive()
        text = await self.reply()
        self.assertIn("是你的生日", text)
        self.assertIn("圣诞节", text)
        self.assertNotIn("小苏", text)
        self.configure(person(), festival=True, birthday=(12, 25))
        await self.receive()
        text = await self.reply()
        self.assertIn("是你的生日", text)
        self.assertIn("圣诞节", text)
        self.assertIn("小苏的生日", text)

    async def test_advance_and_template(self):
        self.configure(person(advance_days=2, prompt_template="{name}的生日还有{days_until}天。"))
        with patch.object(plugin, "datetime", now=Mock(side_effect=lambda tz:
            datetime(2026, 12, 23, 12, tzinfo=timezone.utc).astimezone(tz))):
            await self.receive()
            text = await self.reply()
        self.assertIn("距离小苏的生日还有2天", text)
        self.assertIn("小苏的生日还有2天。", text)

    async def test_lunar_birthday(self):
        self.configure({"name":"小苏","qq_id":"123456789","calendar":"lunar","month":1,"day":1})
        with patch.object(plugin, "datetime", now=Mock(side_effect=lambda tz:
            datetime(2027, 2, 6, 12, tzinfo=timezone.utc).astimezone(tz))):
            await self.receive()
            self.assertIn("小苏的生日", await self.reply())

    async def test_missing_or_invalid_date_skips(self):
        self.configure({"name":"小苏","qq_id":"123456789","month":2,"day":30})
        await self.receive()
        self.assertEqual(await self.reply(), "")
        await self.plugin.on_load()
        self.logger.warning.assert_called()

    async def test_no_global_switch_or_other_user_injection_when_plugin_disabled(self):
        self.configure(person(qq_id="", all_chats=True), plugin_enabled=False)
        self.assertEqual(await self.reply(), "")

    async def test_distinct_people_same_date(self):
        self.configure(person(), person(name="另一人", qq_id="987654321"))
        await self.receive()
        text = await self.reply()
        self.assertIn("小苏的生日", text)
        self.assertNotIn("另一人", text)
