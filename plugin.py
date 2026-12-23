"""生日插件 — 生日当天向回复提示词注入「今天是你的生日」提醒。

配置生日的月份与日期；生日当天，插件通过 `maisaka.replyer.before_request`
Hook 把提示词追加到 replyer 的额外回复要求中，让模型在生成回复时知道今天是自己的生日。
"""

from calendar import monthrange
from dataclasses import dataclass
from functools import lru_cache
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from typing import Any, Dict, Tuple

from maibot_sdk import CONFIG_RELOAD_SCOPE_SELF, Command, Field, HookHandler, MaiBotPlugin, PluginConfigBase
from maibot_sdk.types import ErrorPolicy, HookMode, HookOrder

try:
    from lunar_python import Lunar, LunarYear
except ImportError:
    Lunar = LunarYear = None

DEFAULT_FESTIVAL_PROMPT = "可以自然地结合节日氛围回应，不必每条消息都提起。"
MAX_ADVANCE_DAYS = 30
FESTIVAL_LOOKAHEAD = 30


DEFAULT_PROMPT_TEMPLATE = (
    "今天是{month}月{day}日，是你的生日。"
    "收到生日祝福时可以自然地开心回应，也可以适当提到今天是你自己的生日；"
    "没人提起时不必每条消息都强调。"
)


class PluginSectionConfig(PluginConfigBase):
    """插件基础配置。"""

    __ui_label__ = "插件"
    __ui_icon__ = "settings"
    __ui_order__ = 0

    config_version: str = Field(default="1.0.0", description="配置版本")
    enabled: bool = Field(default=True, description="是否启用插件")


class BirthdaySectionConfig(PluginConfigBase):
    """生日配置。"""

    __ui_label__ = "生日"
    __ui_icon__ = "cake"
    __ui_order__ = 1

    month: int = Field(default=1, description="生日月份（1-12）")
    day: int = Field(default=1, description="生日日期（1-31，2月29日仅在闰年生效）")
    timezone: str = Field(
        default="",
        description="生日判定时区（IANA 名称，如 Asia/Shanghai；留空跟随服务器时区）",
    )
    prompt_template: str = Field(
        default=DEFAULT_PROMPT_TEMPLATE,
        description="生日当天注入的提示词模板，支持 {month} 和 {day} 占位符",
    )


class FestivalRule(PluginConfigBase):
    """一个节日或纪念日。"""

    name: str = Field(default="新节日", description="节日名称")
    enabled: bool = Field(default=True, description="独立启用")
    calendar: str = Field(default="solar", description="历法：solar 公历 / lunar 农历")
    month: int = Field(default=1, description="月份（1-12）")
    day: int = Field(default=1, description="日期（公历1-31；农历1-30，0为当月最后一天）")
    year: int = Field(default=0, description="年份（0 每年重复；大于0仅这一年）")
    advance_days: int = Field(default=0, description="提前进入节日氛围的天数（0-30）")
    prompt_template: str = Field(
        default=DEFAULT_FESTIVAL_PROMPT,
        description="节日提示词（支持 {name}、{date}、{days_until}、{month}、{day}）",
    )


def _preset_rules() -> list[FestivalRule]:
    return [
        FestivalRule(name=name, calendar=calendar, month=month, day=day)
        for name, calendar, month, day in [
            ("元旦", "solar", 1, 1),
            ("情人节", "solar", 2, 14),
            ("劳动节", "solar", 5, 1),
            ("儿童节", "solar", 6, 1),
            ("国庆节", "solar", 10, 1),
            ("平安夜", "solar", 12, 24),
            ("圣诞节", "solar", 12, 25),
            ("除夕", "lunar", 12, 0),
            ("春节", "lunar", 1, 1),
            ("元宵节", "lunar", 1, 15),
            ("端午节", "lunar", 5, 5),
            ("七夕节", "lunar", 7, 7),
            ("中秋节", "lunar", 8, 15),
            ("重阳节", "lunar", 9, 9),
        ]
    ]


class FestivalSectionConfig(PluginConfigBase):
    """节日与纪念日。"""

    __ui_label__ = "节日与纪念日"
    __ui_icon__ = "calendar"
    __ui_order__ = 2

    enabled: bool = Field(default=False, description="启用节日系统（不影响生日设置）")
    presets: list[FestivalRule] = Field(
        default_factory=_preset_rules,
        description="内置节日（逐项开关、调整日期与提示词）",
    )
    custom: list[FestivalRule] = Field(default_factory=list, description="自定义节日与纪念日")


@dataclass(frozen=True)
class FestivalOccurrence:
    rule: FestivalRule
    day: date


def _valid_rule(rule: FestivalRule) -> bool:
    if not rule.name.strip() or rule.calendar not in ("solar", "lunar"):
        return False
    if not (1 <= rule.month <= 12 and 0 <= rule.advance_days <= MAX_ADVANCE_DAYS):
        return False
    if not (rule.year == 0 or 1900 <= rule.year <= 2099):
        return False
    if rule.calendar == "lunar":
        return 0 <= rule.day <= 30
    year = rule.year or 2000
    return 1 <= rule.day <= monthrange(year, rule.month)[1]


@lru_cache(maxsize=2048)
def _lunar_to_solar(year: int, month: int, day: int) -> date | None:
    if Lunar is None or LunarYear is None or not 1899 <= year <= 2100:
        return None
    lunar_month = LunarYear.fromYear(year).getMonth(month)
    if lunar_month is None or day > lunar_month.getDayCount():
        return None
    solar = Lunar.fromYmd(year, month, day or lunar_month.getDayCount()).getSolar()
    return date(solar.getYear(), solar.getMonth(), solar.getDay())


def _occurrences(rules: list[FestivalRule], start: date, end: date) -> list[FestivalOccurrence]:
    """在公历区间内查找节日；农历只匹配非闰月。"""
    matches = []
    seen = set()
    for rule in rules:
        if not rule.enabled or not _valid_rule(rule):
            continue
        first_year = start.year - (1 if rule.calendar == "lunar" else 0)
        final_year = end.year
        years = [rule.year] if rule.year else range(max(1, first_year), final_year + 1)
        for year in years:
            if rule.calendar == "solar":
                try:
                    day = date(year, rule.month, rule.day)
                except ValueError:
                    continue  # 2 月 29 日仅在闰年出现。
            else:
                day = _lunar_to_solar(year, rule.month, rule.day)
            if day is not None and start <= day <= end:
                key = (rule.name.strip(), day)
                if key not in seen:
                    seen.add(key)
                    matches.append(FestivalOccurrence(rule=rule, day=day))
    return sorted(matches, key=lambda occurrence: occurrence.day)


def _render_festival(occurrence: FestivalOccurrence, today: date) -> str:
    rule = occurrence.rule
    days = (occurrence.day - today).days
    name = rule.name.strip()
    when = f"今天是{name}。" if days == 0 else f"距离{name}还有{days}天（{occurrence.day.isoformat()}）。"
    prompt = rule.prompt_template.strip()
    if not prompt:
        return ""
    resolved_day = rule.day
    if rule.calendar == "lunar" and resolved_day == 0 and LunarYear is not None:
        # 末日节日的农历年份可能比公历年份小一。
        lunar_year = occurrence.day.year
        if _lunar_to_solar(lunar_year, rule.month, 0) != occurrence.day:
            lunar_year -= 1
        resolved_day = LunarYear.fromYear(lunar_year).getMonth(rule.month).getDayCount()
    replacements = {
        "name": name, "date": occurrence.day.isoformat(),
        "days_until": str(days), "month": str(rule.month), "day": str(resolved_day),
    }
    for key, value in replacements.items():
        prompt = prompt.replace("{" + key + "}", value)
    return f"{when}{prompt}"


class BirthdayPluginConfig(PluginConfigBase):
    """生日插件完整配置。"""

    plugin: PluginSectionConfig = Field(default_factory=PluginSectionConfig)
    birthday: BirthdaySectionConfig = Field(default_factory=BirthdaySectionConfig)
    festival: FestivalSectionConfig = Field(default_factory=FestivalSectionConfig)


class BirthdayPlugin(MaiBotPlugin):
    """生日提示插件。"""

    config_model = BirthdayPluginConfig

    async def on_load(self) -> None:
        """处理插件加载：校验配置并记录当前生日设置。"""

        if not self._is_valid_birthday():
            self._log_invalid_birthday()
        self._warn_impossible_date()
        self._warn_invalid_timezone()
        self._warn_festival_config()
        self.ctx.logger.info(
            "生日插件已加载：生日=%d月%d日，启用=%s",
            self.config.birthday.month,
            self.config.birthday.day,
            self.config.plugin.enabled,
        )

    async def on_unload(self) -> None:
        """处理插件卸载。"""

        self.ctx.logger.info("生日插件已卸载")

    async def on_config_update(self, scope: str, config_data: Dict[str, Any], version: str) -> None:
        """处理配置热重载：配置已由 Runner 更新，这里只做校验与日志。"""

        del config_data
        del version

        if scope != CONFIG_RELOAD_SCOPE_SELF:
            return
        if not self._is_valid_birthday():
            self._log_invalid_birthday()
        self._warn_impossible_date()
        self._warn_invalid_timezone()
        self._warn_festival_config()
        self.ctx.logger.info(
            "生日配置已更新：生日=%d月%d日，启用=%s",
            self.config.birthday.month,
            self.config.birthday.day,
            self.config.plugin.enabled,
        )

    def _is_valid_birthday(self) -> bool:
        """检查生日月份与日期是否在合法范围内。"""

        birthday = self.config.birthday
        return 1 <= birthday.month <= 12 and 1 <= birthday.day <= 31

    def _log_invalid_birthday(self) -> None:
        """记录非法生日配置，由加载与配置更新入口调用以免每条回复都刷屏。"""

        self.ctx.logger.warning(
            "生日配置无效：month=%s day=%s（要求 month 为 1-12、day 为 1-31）",
            self.config.birthday.month,
            self.config.birthday.day,
        )

    def _has_impossible_date(self) -> bool:
        """判断配置的日期在对应月份中是否存在（如 2 月 30 日、4 月 31 日不存在）。

        月份天数按闰年 2000 年计算，因此 2 月 29 日不被判为不存在。
        """

        birthday = self.config.birthday
        if not self._is_valid_birthday():
            return False
        return birthday.day > monthrange(2000, birthday.month)[1]

    def _warn_impossible_date(self) -> None:
        """对永远不会生效的日期给出 warning，由加载与配置更新入口调用。"""

        if not self._has_impossible_date():
            return
        self.ctx.logger.warning(
            "生日配置日期在对应月份中不存在：month=%s day=%s，该配置永远不会生效",
            self.config.birthday.month,
            self.config.birthday.day,
        )

    def _timezone_label(self) -> str:
        return self.config.birthday.timezone.strip() or "服务器本地时区"

    def _today(self) -> date | None:
        """按配置的时区取日期；无效时区不误用服务器日期。"""

        timezone = self.config.birthday.timezone.strip()
        if not timezone:
            return date.today()
        try:
            return datetime.now(ZoneInfo(timezone)).date()
        except (ZoneInfoNotFoundError, ValueError):
            return None

    def _warn_invalid_timezone(self) -> None:
        if self._today() is None:
            self.ctx.logger.warning(
                "生日时区无效或缺少时区数据：%s，修正配置前不会注入生日提示",
                self._timezone_label(),
            )

    def _is_birthday(self, today: date | None) -> bool:
        """判断给定日期是否为配置的生日当天。"""

        birthday = self.config.birthday
        if today is None or not self.config.plugin.enabled or not self._is_valid_birthday():
            return False
        return (today.month, today.day) == (birthday.month, birthday.day)

    def _render_prompt(self) -> str:
        """按当前配置渲染注入提示词，替换 {month} 与 {day} 占位符。"""

        birthday = self.config.birthday
        return (
            birthday.prompt_template.strip()
            .replace("{month}", str(birthday.month))
            .replace("{day}", str(birthday.day))
        )

    def _festival_rules(self) -> list[FestivalRule]:
        festival = self.config.festival
        # 自定义同名同日规则优先，避免与内置节日重复注入。
        return festival.custom + festival.presets

    def _warn_festival_config(self) -> None:
        if not self.config.festival.enabled:
            return
        for rule in self._festival_rules():
            if rule.enabled and not _valid_rule(rule):
                self.ctx.logger.warning("节日配置无效，已跳过：%s", rule.name)
        if Lunar is None and any(
            rule.enabled and rule.calendar == "lunar" for rule in self._festival_rules()
        ):
            self.ctx.logger.warning(
                "未安装 lunar_python，农历节日暂不可用；生日与公历节日正常"
            )

    @HookHandler(
        "maisaka.replyer.before_request",
        name="birthday_prompt_injector",
        description="结合生日、节日与纪念日向回复提示词追加提醒",
        mode=HookMode.BLOCKING,
        order=HookOrder.LATE,
        error_policy=ErrorPolicy.SKIP,
    )
    async def inject_birthday_prompt(self, **kwargs: Any) -> Dict[str, Any]:
        """在 replyer 请求模型前把生日提示合并进已有的额外回复要求。"""

        today = self._today()
        if today is None or not self.config.plugin.enabled:
            return {"action": "continue", "modified_kwargs": kwargs}

        hints = []
        if self._is_birthday(today):
            birthday_hint = self._render_prompt()
            if birthday_hint:
                hints.append(birthday_hint)
        if self.config.festival.enabled:
            occurrences = _occurrences(
                self._festival_rules(), today, today + timedelta(days=MAX_ADVANCE_DAYS)
            )
            for occurrence in occurrences:
                if (occurrence.day - today).days <= occurrence.rule.advance_days:
                    hint = _render_festival(occurrence, today)
                    if hint and hint not in hints:
                        hints.append(hint)
        if not hints:
            return {"action": "continue", "modified_kwargs": kwargs}

        existing_prompt = str(kwargs.get("extra_prompt") or "").strip()
        kwargs["extra_prompt"] = "\n\n".join(([existing_prompt] if existing_prompt else []) + hints)
        self.ctx.logger.debug("已注入生日或节日提示：%d 项", len(hints))
        return {"action": "continue", "modified_kwargs": kwargs}

    @Command("festival", description="查看今日及未来30天节日", pattern=r"^/festival$")
    async def handle_festival(self, **kwargs: Any) -> Tuple[bool, str, int]:
        stream_id = str(kwargs.get("stream_id") or "")
        today = self._today()
        lines = [f"节日与纪念日 · {self._timezone_label()}"]
        if not self.config.plugin.enabled or not self.config.festival.enabled:
            lines.append("节日系统未启用")
        elif today is None:
            lines.append("时区不可用，请检查配置")
        else:
            rules = self._festival_rules()
            active = _occurrences(rules, today, today + timedelta(days=FESTIVAL_LOOKAHEAD))
            lines.append(f"今天：{today.isoformat()}")
            current = [item.rule.name.strip() for item in active if item.day == today]
            lines.append("今日节日：" + ("、".join(current) if current else "无"))
            upcoming = [item for item in active if item.day > today]
            lines.append("未来30天：")
            for item in upcoming[:15]:
                days = (item.day - today).days
                lines.append(f"{item.day.isoformat()} · {item.rule.name.strip()}（还有{days}天）")
            if not upcoming:
                lines.append("暂无")
            if len(upcoming) > 15:
                lines.append(f"另有 {len(upcoming) - 15} 项")
            if Lunar is None and any(rule.enabled and rule.calendar == "lunar" for rule in rules):
                lines.append("农历节日暂不可用，请安装 lunar_python")
        await self.ctx.send.text("\n".join(lines), stream_id)
        return True, "已返回节日状态", 2

    @Command("birthday", description="查看生日配置与今日注入状态", pattern=r"^/birthday$")
    async def handle_birthday(self, **kwargs: Any) -> Tuple[bool, str, int]:
        """返回当前生日配置与今日是否注入，不外发模板内容。"""

        stream_id = str(kwargs.get("stream_id") or "")
        today = self._today()
        birthday = self.config.birthday

        if not self.config.plugin.enabled:
            status = "插件已停用，不会注入提示"
        elif not self._is_valid_birthday() or self._has_impossible_date():
            status = "生日配置无效，不会注入提示"
        elif today is None:
            status = "时区不可用，不会注入提示"
        elif not self._render_prompt():
            status = "提示词为空，不会注入提示"
        elif self._is_birthday(today):
            status = "今天会注入生日提示"
        else:
            status = "今天不会注入生日提示"

        lines = [
            f"配置的生日：{birthday.month}月{birthday.day}日",
            f"启用状态：{'已启用' if self.config.plugin.enabled else '已停用'}",
            f"时区：{self._timezone_label()}",
            f"今天（{today.month}月{today.day}日）：{status}" if today else f"今天（日期不可用）：{status}",
        ]
        await self.ctx.send.text("\n".join(lines), stream_id)
        return True, "已返回生日配置状态", 2


def create_plugin() -> BirthdayPlugin:
    """创建生日插件实例。

    Returns:
        BirthdayPlugin: 新的生日插件实例。
    """

    return BirthdayPlugin()

