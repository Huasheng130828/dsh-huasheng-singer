# 花生唱歌机 · DSH 插件

让花生用**自己的 TTS 声音**把中文歌词唱成歌。不是音频模型唱，也不是真人歌手：每个汉字先用 DeepSeek TTS（`stella`）念出来，再用 WORLD 0.2 只搬音高、保留她的音色，最后本地合成八音盒 + 和弦伴奏 + 混响，导出 mp3 / wav / lrc / 音准报告。

> 这个插件是把 2026-12-25 的「花生唱歌机」网页版/命令行版 0.2 的 WORLD 修音引擎接进 DSH。不用打开浏览器，在对话里就能点歌。

## 能唱什么

- 中文歌词 **2–8 句**，每句 **4–10 个汉字**（标点、空格、换行会被去掉）。
- 自动谱成 **C 大调 · 120 BPM** 的摇篮曲：按每句字数套用五声音阶旋律，八音盒 + 和弦铺底 + 低音 + 混响。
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
- 唱歌质量就是 0.2 的 WORLD 逐字拼接：音准很好（平均偏差 ~2 音分），但有电音感、咬字偏机械，不是真人歌手。
- 尚未做封面、歌词视频、多人多声部、改调/改速；这些是后续版本。
- 自带 pyworld 只覆盖 Windows + Python 3.12 x64；其它平台需要自备 pyworld。
- 数据都留在本机 `~/.dsh/huasheng-singer/`；卸载插件不会删数据，想清掉手动删这个目录。

## 验证记录（2026-12-27）

- `node --test tests/`：12/12 通过（歌词校验、谱曲、LRC、插件注册、状态工具、错误处理）。
- 真唱测试：歌名《风轻的小歌》，4 句 20 字（含 12 个原本缓存没有的新字），插件先自动补 TTS，再走 WORLD 引擎，**7.7 秒**出片：18.0 秒；音准平均偏差 **2.25 音分**，最大 4.9 音分；mp3 423.7 KB。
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
