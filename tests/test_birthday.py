"""生日插件回归测试：真实 SDK 配置与入口，模拟时钟和消息传输。"""
import unittest
from datetime import date, datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import plugin


def at(instant: datetime):
    """固定 UTC 时刻，保留 datetime.now(tz) 的时区换算。"""
    return patch.object(
        plugin, "datetime",
        now=Mock(side_effect=lambda tz: instant.astimezone(tz)),
    )


class BirthdayTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.plugin = plugin.create_plugin()
        self.send = AsyncMock()
        self.logger = Mock()
        self.plugin._set_context(
            SimpleNamespace(logger=self.logger, send=SimpleNamespace(text=self.send))
        )
        self.configure()

    def configure(self, *, month=2, day=29, zone="Asia/Shanghai",
                  enabled=True, prompt=None):
        birthday = {"month": month, "day": day}
        if zone is not None:
            birthday["timezone"] = zone
        if prompt is not None:
            birthday["prompt_template"] = prompt
        self.plugin.set_plugin_config({
            "plugin": {"config_version": "1.0.0", "enabled": enabled},
            "birthday": birthday,
        })

    async def inject(self, **kwargs):
        return (await self.plugin.inject_birthday_prompt(**kwargs))["modified_kwargs"]

    async def test_old_config_defaults_to_server_date(self):
        self.configure(zone=None)
        self.assertEqual(self.plugin.config.birthday.timezone, "")
        with patch.object(plugin, "date", today=Mock(return_value=date(2028, 2, 29))):
            result = await self.inject(extra_prompt="已有要求")
        self.assertIn("已有要求\n\n今天是2月29日", result["extra_prompt"])

    async def test_timezone_field_available_in_webui(self):
        field = self.plugin.get_webui_config_schema()["sections"]["birthday"]["fields"]["timezone"]
        self.assertEqual(field["default"], "")
        self.assertEqual(field["type"], "string")

    async def test_shanghai_before_midnight(self):
        with at(datetime(2028, 2, 28, 15, 59, 59, tzinfo=timezone.utc)):
            result = await self.inject(extra_prompt="原内容")
        self.assertEqual(result, {"extra_prompt": "原内容"})

    async def test_shanghai_at_midnight(self):
        with at(datetime(2028, 2, 28, 16, 0, tzinfo=timezone.utc)):
            result = await self.inject(extra_prompt="原内容", stream_id="s")
        self.assertIn("原内容\n\n今天是2月29日", result["extra_prompt"])
        self.assertEqual(result["stream_id"], "s")

    async def test_shanghai_next_midnight_stops(self):
        with at(datetime(2028, 2, 29, 16, 0, tzinfo=timezone.utc)):
            self.assertEqual(await self.inject(extra_prompt="原内容"), {"extra_prompt": "原内容"})

    async def test_new_york_different_day(self):
        self.configure(zone="America/New_York")
        with at(datetime(2028, 2, 28, 16, 0, tzinfo=timezone.utc)):
            self.assertEqual(await self.inject(), {})

    async def test_non_leap_year(self):
        with at(datetime(2027, 2, 28, 16, 0, tzinfo=timezone.utc)):
            self.assertEqual(await self.inject(), {})

    async def test_invalid_zone_logs_and_skips(self):
        self.configure(zone="Invalid/Timezone")
        await self.plugin.on_load()
        self.logger.warning.assert_called()
        self.assertEqual(await self.inject(extra_prompt="原内容"), {"extra_prompt": "原内容"})
        await self.plugin.handle_birthday(stream_id="s")
        self.assertIn("时区不可用", self.send.await_args.args[0])

    async def test_hot_reload_changes_zone(self):
        moment = datetime(2028, 2, 28, 16, tzinfo=timezone.utc)
        self.configure(zone="America/New_York")
        with at(moment):
            self.assertEqual(await self.inject(), {})
            self.configure(zone="Asia/Shanghai")
            await self.plugin.on_config_update(plugin.CONFIG_RELOAD_SCOPE_SELF, {}, "1")
            self.assertIn("今天是2月29日", (await self.inject())["extra_prompt"])

    async def test_disabled_plugin(self):
        self.configure(enabled=False)
        with at(datetime(2028, 2, 28, 16, tzinfo=timezone.utc)):
            self.assertEqual(await self.inject(), {})

    async def test_empty_prompt(self):
        self.configure(prompt="    ")
        with at(datetime(2028, 2, 28, 16, tzinfo=timezone.utc)):
            self.assertEqual(await self.inject(), {})
            await self.plugin.handle_birthday(stream_id="s")
        self.assertIn("提示词为空", self.send.await_args.args[0])

    async def test_impossible_date(self):
        self.configure(month=2, day=30)
        await self.plugin.on_load()
        self.logger.warning.assert_called()
        with at(datetime(2028, 2, 29, 12, tzinfo=timezone.utc)):
            self.assertEqual(await self.inject(), {})
            await self.plugin.handle_birthday(stream_id="s")
        self.assertIn("生日配置无效", self.send.await_args.args[0])

    async def test_custom_template_and_command_status(self):
        self.configure(prompt="生日：{month}/{day}")
        with at(datetime(2028, 2, 28, 16, tzinfo=timezone.utc)):
            self.assertEqual(await self.inject(), {"extra_prompt": "生日：2/29"})
            result = await self.plugin.handle_birthday(stream_id="s")
        self.assertTrue(result[0])
        message, stream_id = self.send.await_args.args
        self.assertEqual(stream_id, "s")
        self.assertIn("Asia/Shanghai", message)
        self.assertIn("今天会注入生日提示", message)
        self.assertNotIn("生日：2/29", message)

    async def test_dst_boundary(self):
        self.configure(month=3, day=12, zone="America/New_York")
        # 2028-03-12 is the US spring-forward day.
        with at(datetime(2028, 3, 12, 4, 59, tzinfo=timezone.utc)):
            self.assertEqual(await self.inject(), {})
        with at(datetime(2028, 3, 12, 5, 0, tzinfo=timezone.utc)):
            self.assertIn("3月12日", (await self.inject())["extra_prompt"])
        with at(datetime(2028, 3, 12, 7, 0, tzinfo=timezone.utc)):
            self.assertIn("3月12日", (await self.inject())["extra_prompt"])
        with at(datetime(2028, 3, 13, 4, 0, tzinfo=timezone.utc)):
            self.assertEqual(await self.inject(), {})
