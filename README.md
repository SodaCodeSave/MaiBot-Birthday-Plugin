# 生日快乐，麦麦

在配置的生日当天，向麦麦生成回复的提示词中注入「今天是你的生日」提醒。还可独立启用节日系统，让麦麦感知公历、农历节日以及自定义纪念日，并为他人设置生日。

- 注入时机：`maisaka.replyer.before_request`（replyer 请求模型前）
- 注入方式：追加到已有的额外回复要求之后，不覆盖其他插件写入的内容
- 生日生效范围：仅生日当天、且插件启用、日期合法、模板非空时注入；节日可配置提前天数。

## 安装

1. 把本仓库根目录整个复制到 MaiBot 的 `plugins/` 目录下（克隆或直接复制均可）：
   ```
   <MaiBot根目录>/
   └── plugins/
       └── <本仓库根目录>/
           ├── _manifest.json
           ├── plugin.py
           ├── requirements.txt
           └── README.md
   ```
   MaiBot 按 `_manifest.json` 识别插件，目录名任意、不影响加载；为便于对照文档，建议将目录命名为 `birthday_plugin`。
2. 如需农历节日，在 MaiBot 的 Python 环境中安装依赖：
   ```bash
   pip install -r plugins/birthday_plugin/requirements.txt
   ```
   如果使用 uv 管理 MaiBot 环境，可用 `uv pip install -r plugins/birthday_plugin/requirements.txt`。农历依赖为 [lunar-python](https://github.com/6tail/lunar-python)，不联网计算日期；未安装时生日及公历节日仍正常。
3. 启动 MaiBot（`uv run bot.py`），插件会被自动发现并加载；首次加载会在插件目录下生成运行时配置 `config.toml`。

## 启用

两种方式任选其一：

- WebUI：「插件管理」中找到「生日插件」，开启启用开关。
- 配置文件：编辑 `plugins/birthday_plugin/config.toml`：
  ```toml
  [plugin]
  config_version = "1.0.0"
  enabled = true
  ```

## 配置

同一份 `config.toml` 中的 `[birthday]` 段，或在 WebUI 的插件配置页编辑：

```toml
[birthday]
month = 10      # 生日月份，1-12
day = 8         # 生日日期，1-31（2月29日仅在闰年生效）
timezone = "Asia/Shanghai" # IANA 时区；留空使用服务器本地时区
prompt_template = "今天是{month}月{day}日，是你的生日。收到生日祝福时可以自然地开心回应，也可以适当提到今天是你自己的生日；没人提起时不必每条消息都强调。"
```

- `timezone` 支持 IANA 时区（例如 `Asia/Shanghai`、`Asia/Tokyo`、`America/New_York`）。旧配置没有该项时仍跟随服务器本地时区。时区无效时不注入提示，日志中会有提醒。若 Windows 等系统缺少时区数据库，可在 MaiBot 的 Python 环境安装 `tzdata`（`pip install tzdata`）。
- `prompt_template` 支持 `{month}`、`{day}` 两个占位符，会分别替换为配置的月份和日期。
- 保存后插件会收到配置热重载回调，无需重启。

## 节日与纪念日

在 WebUI 的插件配置中打开「节日与纪念日 → 启用节日系统」。旧配置默认关闭节日系统，生日及已有设置保持不变。全局插件开关仍优先。

内置 14 个节日，可以逐项编辑名称、日期、开关、提前天数和提示词：

- 公历：元旦、情人节、劳动节、儿童节、国庆节、平安夜、圣诞节。
- 农历：除夕、春节、元宵节、端午节、七夕节、中秋节、重阳节。

自定义节日既可在 WebUI 列表中添加，也可以编辑配置文件：

```toml
[festival]
enabled = true

[[festival.custom]]
name = "相遇纪念日"
enabled = true
calendar = "solar" # solar 公历 / lunar 农历
month = 6
day = 18
year = 0          # 0 = 每年；指定 1900–2099 的年份 = 一次性
advance_days = 3  # 0–30，提前进入节日氛围
prompt_template = "可以自然地聊聊我们的纪念日，不必每条消息都提。"
```

- 生日与节日共用 `[birthday].timezone`；生日和多个节日同时发生时会合并注入。
- 农历节日仅匹配普通月份，不重复匹配闰月；农历日期为 0 表示当月最后一天（除夕为腊月最后一天），30 日在小月自动跳过。公历 2 月 29 日仅闰年生效。农历计算支持 1900–2099 年。
- 节日提示词支持 `{name}`、`{date}`（实际公历日期）、`{days_until}`、`{month}`、`{day}`（配置历法日期）。空模板不注入。同名同日的启用项优先使用自定义规则。
- 提前期间明确告知麦麦还剩几天，节日过后自动停止。不会主动发消息，只在正常回复时追加提示。
- `/festival` 查看今日及未来 30 天的已启用节日，不展示私有提示词。

## 他人生日

在 WebUI 插件配置中打开「他人生日」，添加一位朋友或家人。该列表默认为空，不影响旧配置，也不依赖节日系统开关。

```toml
[people_birthdays]
enabled = true

[[people_birthdays.people]]
name = "朋友"
enabled = true
calendar = "solar" # solar 公历 / lunar 农历
month = 3
day = 8
advance_days = 2
qq_id = ""        # 可填对方的 QQ 数字账号，精准匹配回复对象
allow_group = false
all_chats = false
prompt_template = "可以自然地给{name}送上生日祝福。"
```

- 生日每年重复，共用 `[birthday].timezone`，支持提前 0–30 天及节日模板相同的日期占位符。农历依赖同节日系统。
- **QQ 绑定**：填写 QQ 数字账号后，默认仅在麦麦回复此人的 QQ 私聊时注入专属提示；勾选 `allow_group` 才会在明确回复该人的群聊中生效。不会用相同昵称、消息正文或其他会话的消息推断身份。
- **不绑定 QQ**：如果只想让麦麦知道今天是某人的生日，可显式打开 `all_chats`，允许在所有聊天中感知该生日，但不会默认当前聊天对象就是此人。填了 QQ 后始终走 QQ 绑定逻辑。
- 生日按真实入站消息的会话、消息 ID 与账号匹配。无明确回复消息时，仅对近期已确认身份的 QQ 私聊生效；绑定信息只在内存中短期有效（30 分钟），重载设置后重新记录，不保存消息内容，不输出 QQ 号到提示词。遇到缺失身份或群聊无明确回复对象时不注入。
- 麦麦自己的生日、节日和匹配的他人生日可以同时注入；其他人的生日不会当成麦麦自己的生日。插件仍不主动发送消息。

## 命令

| 命令 | 说明 |
| --- | --- |
| `/birthday` | 查看配置的生日、时区、启用状态与今天是否注入（不展示提示词模板全文） |
| `/festival` | 查看今日和未来 30 天的节日及纪念日 |

## 常见问题

**Q：今天是配置的生日，为什么回复里没有体现？**
依次检查：`[plugin] enabled` 是否为 `true`；`month`/`day` 是否合法（1-12 / 1-31）；`prompt_template` 是否为空。检查 `timezone` 是否准确。可在聊天里发 `/birthday` 直接查看判定结果。

**Q：配置了 2 月 29 日，平时为什么不生效？**
2 月 29 日按精确日期匹配，仅在闰年的 2 月 29 日当天注入。

**Q：配置了 2 月 30 日、4 月 31 日这类日期会怎样？**
这类日期在任何年份都不存在，永远不会匹配。插件不做范围之外的拦截，但会在插件加载和保存配置时输出 warning，提示该配置永远不会生效。

**Q：注入会覆盖其他插件的要求吗？**
不会。生日提示以追加方式合入已有的 `extra_prompt`，原有内容保留在前。

**Q：怎么确认真的注入了？**
把日志级别调到 debug，生日或节日当天生成回复前会打印注入的提示数量；`/birthday` 只展示状态，不展示模板内容，模板全文请到 WebUI 插件配置页查看。

**Q：改了配置要重启吗？**
不需要。保存 `config.toml` 或在 WebUI 保存后会触发热重载，插件日志会输出「生日配置已更新」。


## 开发测试

在已安装兼容 MaiBot SDK 的 Python 环境中安装 `requirements.txt` 后运行：

```bash
python -m unittest discover -s tests -v
```

