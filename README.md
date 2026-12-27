# 花生唱歌机 · DSH 插件

让花生用**自己的 TTS 声音**把中文歌词唱成歌。不是音频模型唱，也不是真人歌手：每个汉字先用 DeepSeek TTS（`stella`）念出来，再用 WORLD 0.3 整体降 5 个半音、只搬音高保留她的音色；连音、轻颤音、句头气声、卷积混响，本地合成更暖的八音盒 + 和弦伴奏，导出 mp3 / wav / lrc / 音准报告。

> 这个插件把 2026-12-25 的「花生唱歌机」WORLD 修音引擎接进 DSH，2026-12-27 又按墨轩的反馈重做了 0.3 连唱引擎（0.2.0 版插件）。不用打开浏览器，在对话里就能点歌。

## 能唱什么

- 中文歌词 **2–8 句**，每句 **4–10 个汉字**（标点、空格、换行会被去掉）。
- 自动谱成 **C 大调写谱 · 120 BPM** 的摇篮曲：实际演唱整体降 5 个半音到 G 大调（约 196–330Hz），贴回 stella 的自然音区。
- 每个字单独调用 TTS，缓存到本机；第二次唱同一批字不重复取。
- 输出：`<歌名>-huasheng.mp3`、`.wav`、`.lrc`、`.report.json`（逐字音准偏差）、歌谱 JSON。
- 所有计算在本机完成，**不花 Beatra 积分**；没有缓存的新字才会走 DSH 的 DeepSeek TTS 入口（不另扣钱，但需要本机已登录 DSH）。

## 安装

### 方式 A：DSH 插件市场（等上架后）

在 DSH 设置 → 插件 → 市场搜索「花生唱歌机」安装。装完重启 DSH 两次（第一次装到 profile，第二次让工具注册进运行中的 host）。

### 方式 B：本地目录 / 压缩包

在 DSH 对话里对花生说：

```
把 D:\...\huasheng-singer-plugin 这个本地目录用 plugin_manager 的 install_bundle 装进 desktop profile，
然后重载插件。
```

或手动：把本目录（或解压后的目录）放到 `~/.dsh/profiles/desktop` 之外的地方，在 `plugin_manager` 用 `install_bundle` 选择这个目录。回滚：在插件 marketplace 里卸载，或从 profile 的 `package.json` 里删掉 `dsh-huasheng-singer` 的 dependencies / `dsh.profile.bundles` 条目后重启。

## 用法

在对话里直接说：

> 花生，用唱歌机唱一首《小满》，歌词四句：今天风很轻 / 海也很安静 / 花生陪你唱 / 唱到心里去。

或者明确点工具：`singer_sing`，参数：

| 参数 | 必填 | 说明 |
|---|---|---|
| `title` | 是 | 歌名，1–40 字，一行。不可以用 `\ / : * ? " < > |`（会换成 `_`）。 |
| `lyrics` | 是 | 中文歌词，2–8 句，每句 4–10 个汉字，可带标点。 |
| `subtitle` | 否 | 副标题/题献，最多 80 字。 |

另有只读的 `singer_status`：看引擎、缓存字数、TTS 凭据、最近作品。

返回里包含 `ok`、`durationSec`、`meanAbsCents`、`maxAbsCents`、`files.mp3/wav/lrc/...`。输出乐谱在 `~/.dsh/huasheng-singer/songs/`，成片在 `~/.dsh/huasheng-singer/out/`，缓存 `~/.dsh/huasheng-singer/cache/`。可用环境变量 `HS_SINGER_DATA` 改数据目录。

## 环境要求

- **Windows 实测**（DSH desktop profile）；其它系统未实测。
- Node ≥ 22（DSH 自带）。
- Python 3.12 + `numpy` + `pyworld`。插件自带 `engine/pydeps/pyworld`（来自 pyworld-prebuilt 0.3.6.post1，cp312 win_amd64）。本机默认用 DSH 自带的 `python.exe`；可用 `HS_SINGER_PYTHON` 指向其它 Python（要自己装 numpy 和 pyworld）。
- `ffmpeg` 在 PATH 里，或 `HS_SINGER_FFMPEG` 指向它；Windows 也会在 `%LOCALAPPDATA%\Programs\ffmpeg\...` 找。
- 唱到内置缓存（35 个字）之外的新字时，需要 `~/.dsh/.credentials.yaml` 里的 DSH token（或环境变量 `DEEPSEEK_TTS_TOKEN`）用于调用 DeepSeek TTS。

## 边界与已知限制

- 旋律是**固定模板**（按字数 4–10 选一句），不是 AI 作曲；想改曲子要动 `lib/compose.mjs` 的 `MELODIES` / `PROGRESSIONS`。
- 只支持中文；不支持英文歌、日语、粤语拼音。
- 0.2.0 的 WORLD 0.3 引擎仍是 TTS 单字拼接的唱歌机：音准不错（平均 ~3 音分），但咬字、转音还会有电音感，不是真人歌手；它比 0.1.0 更连贯、更低更柔，但不是「换了个会唱的人」。
- 尚未做封面、歌词视频、多人多声部、改调/改速；这些是后续版本。
- 自带 pyworld 只覆盖 Windows + Python 3.12 x64；其它平台需要自备 pyworld。
- 数据都留在本机 `~/.dsh/huasheng-singer/`；卸载插件不会删数据，想清掉手动删这个目录。

## 0.2.0 改动（2026-12-27）

墨轩听完 0.1.0（WORLD 0.2）说「效果很差」。这版针对「像念字不像唱歌」重做：

- 整体降 5 个半音（C 大调 → G 大调），伴奏/前奏/尾奏一起移调；
- 连音：后字提前 30ms 起音、和前面交叠；末字唱 82% 留 0.22 秒换气；
- 滑音从真正出浊音的帧起算、只留 10 音分轻 scoop；长音加 24 音分/5.1Hz 延迟颤音；
- 逐字 RMS 持续包络 + 20/55ms 淡出，句头 0.2 秒带通气声；
- 卷积混响（人声 0.17 / 伴奏 0.10），人声 0.90 + 更轻更暖的伴奏 0.42；
- 旧版保留在 `engine/_legacy_sing_world_v2.py`，想回滚可把 `sing_world.py` 换回去。

真唱实测（`singer_sing` 装进 DSH 后）：《风轻的小歌·0.3 试唱》2 句 11 字、10 秒，音准平均偏差 3.65 音分、最大 7.6 音分。自测同一首《今晚风很轻》人声干声：活动段占比 65.7% → 84.8%，活动段里低于峰值 24dB 的「字间空档」18.0% → 7.4%（只是数据，不是听感验收；还要墨轩的耳朵）。

## 验证记录（2026-12-27）

- `node --test tests/`：12/12 通过（歌词校验、谱曲、LRC、插件注册、状态工具、错误处理）。
- 真唱测试（0.1.0/旧引擎）：歌名《风轻的小歌》，4 句 20 字，插件先自动补 TTS，再走 WORLD 0.2 引擎，**7.7 秒**出片：18.0 秒；音准平均偏差 **2.25 音分**，最大 4.9 音分；mp3 423.7 KB。
- 0.2.0 回归：`node --test tests/` 12/12 通过；`node --check index.js` 通过；插件热重载后 `singer_status` 显示 `花生唱歌机 0.2.0 / world-repitch 0.3`；`singer_sing` 真唱《风轻的小歌·0.3 试唱》成功（10 秒 / 3.65 音分平均偏差）。
- 成片路径：`C:\Users\Admin\.dsh\huasheng-singer\out\风轻的小歌-huasheng.mp3`。
- 装进 DSH desktop 后在对话里直接点歌：`singer_status` 返回可用；`singer_sing` 唱《今晚风很轻》（4 句 20 字，新取 8 个字）→ 18 秒成曲、音准平均偏差 2.21 音分。成片在 `~/.dsh/huasheng-singer/out/今晚风很轻-huasheng.mp3`。
- 卸载回滚：在插件列表中停用/卸载 `dsh-huasheng-singer`，或从 profile `package.json` 的 dependencies 与 `dsh.profile.bundles` 中移除后重启 DSH；数据目录 `~/.dsh/huasheng-singer/` 保留，可手动删除。

## 目录

- `index.js` — 两个 DSH 工具与运行环境探测。
- `lib/compose.mjs` — 歌词整理、自动谱曲、LRC。
- `lib/tts.mjs` — 单字 TTS（只补缺的字）。
- `engine/` — `sing_world.py`、`sing.py`、内置单字缓存 35 字、`pydeps/pyworld`。
- `docs/DETAIL.md` — 插件详情页文字（市场用）。
- `songs/moxuan-de-xiaoyu.json` — 第一首歌的谱子示例。
- `tests/` — node:test 单测。

## License

MIT（代码）。内置人物素材、花生声音来自本项目自己的素材；DeepSeek TTS 的使用受其条款约束。
