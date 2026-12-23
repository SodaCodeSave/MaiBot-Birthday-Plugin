"""节日系统：真实 SDK、真实农历转换、固定时钟与模拟消息发送。"""
import unittest
from datetime import date, datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import plugin


def at(year, month, day, hour=12):
    instant = datetime(year, month, day, hour, tzinfo=timezone.utc)
    return patch.object(plugin, "datetime", now=Mock(side_effect=lambda tz: instant.astimezone(tz)))


def rule(name, month, day, **kwargs):
    return {"name": name, "month": month, "day": day, **kwargs}


class FestivalTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.plugin = plugin.create_plugin()
        self.send = AsyncMock()
        self.logger = Mock()
        self.plugin._set_context(SimpleNamespace(logger=self.logger, send=SimpleNamespace(text=self.send)))
        self.configure()

    def configure(self, custom=None, presets=None, *, enabled=True, plugin_enabled=True,
                  birthday=(1, 1), zone="Asia/Shanghai", festival=True):
        config = {
            "plugin": {"config_version": "1.0.0", "enabled": plugin_enabled},
            "birthday": {"month": birthday[0], "day": birthday[1], "timezone": zone},
        }
        if festival:
            config["festival"] = {"enabled": enabled, "custom": custom or []}
            if presets is not None:
                config["festival"]["presets"] = presets
        self.plugin.set_plugin_config(config)

    async def prompt(self, **kwargs):
        result = await self.plugin.inject_birthday_prompt(**kwargs)
        self.assertEqual(result["action"], "continue")
        return result["modified_kwargs"].get("extra_prompt", "")

    async def test_old_config_defaults_to_off(self):
        self.configure(festival=False, birthday=(12, 25))
        with at(2026, 12, 25):
            result = await self.prompt()
        self.assertIn("今天是12月25日，是你的生日", result)
        self.assertNotIn("圣诞节", result)
        self.assertFalse(self.plugin.config.festival.enabled)

    async def test_webui_schema_contains_editable_rules(self):
        fields = self.plugin.get_webui_config_schema()["sections"]["festival"]["fields"]
        for name in ("presets", "custom"):
            self.assertEqual(fields[name]["item_type"], "object")
            self.assertSetEqual(set(fields[name]["item_fields"]),
                {"name", "enabled", "calendar", "month", "day", "year", "advance_days", "prompt_template"})
        self.assertEqual(len(self.plugin.get_default_config()["festival"]["presets"]), 14)

    async def test_sdk_component_registration(self):
        components = {item["name"]: item for item in self.plugin.get_components()}
        self.assertEqual(components["festival"]["metadata"]["command_pattern"], "^/festival$")
        self.assertEqual(components["birthday_prompt_injector"]["metadata"]["hook"], "maisaka.replyer.before_request")
        with at(2026, 12, 24):
            handler = getattr(self.plugin, components["festival"]["metadata"]["handler_name"])
            self.assertTrue((await handler(stream_id="s"))[0])
        self.assertIn("今日节日：平安夜", self.send.await_args.args[0])

    async def test_solar_and_birthday_preserve_existing(self):
        self.configure(birthday=(12, 25))
        with at(2026, 12, 25):
            result = await self.prompt(extra_prompt="其他插件提示")
        self.assertTrue(result.startswith("其他插件提示\n\n"))
        self.assertIn("是你的生日", result)
        self.assertIn("今天是圣诞节。", result)
        self.assertNotIn("平安夜", result)

    async def test_lunar_new_year_on_correct_dates(self):
        for year, month, day in ((2026, 2, 17), (2027, 2, 6)):
            with at(year, month, day):
                result = await self.prompt()
            self.assertIn("今天是春节。", result)
        with at(2026, 2, 18):
            self.assertNotIn("春节", await self.prompt())

    async def test_lunar_eve_uses_actual_month_end(self):
        with at(2026, 2, 16):
            self.assertIn("今天是除夕。", await self.prompt())
        with at(2027, 2, 5):
            self.assertIn("今天是除夕。", await self.prompt())

    async def test_mid_autumn(self):
        with at(2026, 9, 25):
            self.assertIn("今天是中秋节。", await self.prompt())
        with at(2026, 9, 26):
            self.assertNotIn("中秋节", await self.prompt())

    async def test_lunar_regular_month_not_leap(self):
        self.configure(custom=[rule("农历纪念日", 6, 1, calendar="lunar")], presets=[])
        with at(2025, 6, 25):
            self.assertIn("农历纪念日", await self.prompt())
        with at(2025, 7, 25):
            self.assertNotIn("农历纪念日", await self.prompt())

    async def test_advance_days_and_stop_after(self):
        self.configure(custom=[rule("纪念日", 12, 25, advance_days=3,
            prompt_template="{name} {date} {days_until} {month}/{day}")], presets=[])
        with at(2026, 12, 21):
            self.assertEqual(await self.prompt(), "")
        with at(2026, 12, 22):
            self.assertIn("距离纪念日还有3天（2026-12-25）。纪念日 2026-12-25 3 12/25", await self.prompt())
        with at(2026, 12, 25):
            self.assertIn("今天是纪念日。纪念日 2026-12-25 0 12/25", await self.prompt())
        with at(2026, 12, 26):
            self.assertEqual(await self.prompt(), "")

    async def test_year_boundary_advance(self):
        self.configure(custom=[rule("新年", 1, 1, advance_days=3)], presets=[], birthday=(5, 5))
        with at(2026, 12, 30):
            self.assertIn("距离新年还有2天（2027-01-01）", await self.prompt())

    async def test_custom_one_off_and_multiple(self):
        self.configure(custom=[rule("一次性", 6, 1, year=2026), rule("周年", 6, 1)], presets=[])
        with at(2026, 6, 1):
            text = await self.prompt()
            self.assertIn("一次性", text)
            self.assertIn("周年", text)
        with at(2027, 6, 1):
            text = await self.prompt()
            self.assertNotIn("一次性", text)
            self.assertIn("周年", text)

    async def test_independent_toggles(self):
        self.configure(custom=[rule("关闭", 12, 25, enabled=False)], presets=[], birthday=(12, 25))
        with at(2026, 12, 25):
            text = await self.prompt()
            self.assertIn("是你的生日", text)
            self.assertNotIn("关闭", text)
            self.configure(enabled=False, birthday=(12, 25))
            self.assertNotIn("圣诞节", await self.prompt())
            self.configure(plugin_enabled=False, birthday=(12, 25))
            self.assertEqual(await self.prompt(extra_prompt="保持"), "保持")

    async def test_duplicates_custom_priority(self):
        self.configure(custom=[rule("圣诞节", 12, 25,prompt_template="特别祝福")])
        with at(2026, 12, 25):
            text = await self.prompt()
            self.assertEqual(text.count("今天是圣诞节"), 1)
            self.assertIn("特别祝福", text)

    async def test_invalid_rule_and_empty_template(self):
        self.configure(custom=[
            rule("非法", 13, 1),
            rule("空", 12, 25, prompt_template=" "),
            rule("提前非法", 12, 25, advance_days=31),
        ], presets=[])
        await self.plugin.on_load()
        self.assertGreaterEqual(self.logger.warning.call_count, 2)
        with at(2026, 12, 25):
            self.assertEqual(await self.prompt(), "")

    async def test_solar_leap_day_and_lunar_small_month(self):
        self.configure(custom=[rule("闰年", 2, 29), rule("小月不匹配", 12, 30, calendar="lunar")], presets=[])
        with at(2028, 2, 29):
            self.assertIn("闰年", await self.prompt())
        self.assertIsNone(plugin._lunar_to_solar(2027, 12, 30))

    async def test_command_today_and_future(self):
        self.configure(custom=[rule("家庭纪念日", 12, 31, prompt_template="私有提示词")])
        with at(2026, 12, 24):
            result = await self.plugin.handle_festival(stream_id="s")
        self.assertTrue(result[0])
        text, stream_id = self.send.await_args.args
        self.assertEqual(stream_id, "s")
        self.assertIn("今日节日：平安夜", text)
        self.assertIn("2026-12-25 · 圣诞节", text)
        self.assertIn("2026-12-31 · 家庭纪念日", text)
        self.assertNotIn("私有提示词", text)

    async def test_missing_dependency_keeps_other_features(self):
        self.configure(birthday=(12, 25))
        plugin._lunar_to_solar.cache_clear()
        try:
            with patch.object(plugin, "Lunar", None), patch.object(plugin, "LunarYear", None), at(2026, 12, 25):
                await self.plugin.on_load()
                text = await self.prompt()
                self.assertIn("是你的生日", text)
                self.assertIn("圣诞节", text)
                await self.plugin.handle_festival(stream_id="s")
                self.assertIn("农历节日暂不可用", self.send.await_args.args[0])
        finally:
            plugin._lunar_to_solar.cache_clear()

    async def test_timezone_cross_midnight_and_hot_reload(self):
        self.configure(zone="America/New_York")
        with at(2026, 12, 24, 16):
            self.assertIn("平安夜", await self.prompt())
            self.configure(zone="Asia/Shanghai")
            await self.plugin.on_config_update(plugin.CONFIG_RELOAD_SCOPE_SELF, {}, "1")
            self.assertIn("圣诞节", await self.prompt())

    async def test_invalid_timezone_blocks_festival(self):
        self.configure(zone="Wrong/Zone")
        with at(2026, 12, 25):
            self.assertEqual(await self.prompt(), "")
            await self.plugin.handle_festival(stream_id="s")
        self.assertIn("时区不可用", self.send.await_args.args[0])
