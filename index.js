// 花生唱歌机 · DSH 插件入口
// 两个工具：
//   singer_status — 看看引擎/缓存/凭据/最近作品（不调用付费接口）
//   singer_sing   — 把 2–8 句中文歌词唱成歌（mp3/wav/lrc/报告）
//
// 引擎：engine/sing_world.py（WORLD 0.3：降调、连音、气声、卷积混响；见 huasheng-singer）
// 这是 host-only 插件，不需要 client bundle。
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import crypto from 'node:crypto';
import { execFileSync, execFile } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import { composeSong, buildLrc, safeName, songDuration, LIMITS } from './lib/compose.mjs';
import { fetchMissingChars, readDshToken } from './lib/tts.mjs';

export const name = 'huasheng-singer';
export const inject = ['tools'];

const VERSION = '0.2.0';
const ENGINE_VERSION = 'world-repitch 0.3';
const HERE = path.dirname(fileURLToPath(import.meta.url));
const ENGINE_DIR = path.join(HERE, 'engine');
const BUNDLED_CACHE = path.join(ENGINE_DIR, 'cache');
const PYDEPS_DIR = path.join(ENGINE_DIR, 'pydeps');
const SAFE_TAG = 'huasheng';

const DATA_DIR = process.env.HS_SINGER_DATA || path.join(os.homedir(), '.dsh', 'huasheng-singer');
const CACHE_DIR = path.join(DATA_DIR, 'cache');
const OUT_DIR = path.join(DATA_DIR, 'out');
const SONGS_DIR = path.join(DATA_DIR, 'songs');

let runtimeCache = null;

function ensureDirs() {
  for (const d of [DATA_DIR, CACHE_DIR, OUT_DIR, SONGS_DIR]) fs.mkdirSync(d, { recursive: true });
}

/** 首次用时把内置的单字缓存（35 字 + 预处理）复制到数据目录；不覆盖用户后来取的。 */
function seedCache() {
  ensureDirs();
  try {
    fs.cpSync(BUNDLED_CACHE, CACHE_DIR, { recursive: true, force: false, errorOnExist: false });
  } catch {
    /* 复制失败也不致命：下面数量统计会反映真实情况 */
  }
}

function countWavs(dir) {
  try {
    return fs.readdirSync(dir, { withFileTypes: true }).filter((e) => e.isFile() && e.name.endsWith('.wav')).length;
  } catch {
    return 0;
  }
}

function pyCandidates() {
  const list = [];
  if (process.env.HS_SINGER_PYTHON) list.push(process.env.HS_SINGER_PYTHON);
  list.push(path.join(os.homedir(), '.dsh', 'dsh-runtimes', 'dsh-primary-runtime', 'dependencies', 'python', 'python.exe'));
  if (process.env.LOCALAPPDATA) {
    for (const v of ['Python312', 'Python313', 'Python311']) list.push(path.join(process.env.LOCALAPPDATA, 'Programs', 'Python', v, 'python.exe'));
  }
  list.push('python', 'python3');
  return [...new Set(list.filter(Boolean))];
}

function ffmpegCandidates() {
  const list = [];
  if (process.env.HS_SINGER_FFMPEG) list.push(process.env.HS_SINGER_FFMPEG);
  if (process.env.LOCALAPPDATA) {
    list.push(path.join(process.env.LOCALAPPDATA, 'Programs', 'ffmpeg', 'ffmpeg-9.1-essentials_build', 'bin', 'ffmpeg.exe'));
  }
  list.push('ffmpeg');
  return [...new Set(list.filter(Boolean))];
}

function pythonEnv() {
  const prev = process.env.PYTHONPATH || '';
  return { ...process.env, PYTHONPATH: prev ? `${PYDEPS_DIR}${path.delimiter}${prev}` : PYDEPS_DIR, PYTHONIOENCODING: 'utf-8' };
}

function detectRuntime() {
  if (runtimeCache) return runtimeCache;
  const env = pythonEnv();
  let python = '';
  const pyErrors = [];
  for (const cand of pyCandidates()) {
    try {
      execFileSync(cand, ['-c', 'import numpy, pyworld'], { env, stdio: 'ignore', timeout: 20000, windowsHide: true });
      python = cand;
      break;
    } catch (e) {
      pyErrors.push(`${cand}: ${(e?.code || e?.message || '失败').toString().slice(0, 60)}`);
    }
  }
  let ffmpeg = '';
  const ffErrors = [];
  for (const cand of ffmpegCandidates()) {
    try {
      execFileSync(cand, ['-version'], { stdio: 'ignore', timeout: 10000, windowsHide: true });
      ffmpeg = cand;
      break;
    } catch (e) {
      ffErrors.push(`${cand}: ${(e?.code || e?.message || '失败').toString().slice(0, 60)}`);
    }
  }
  runtimeCache = {
    python,
    ffmpeg,
    pyErrors,
    ffErrors,
    token: Boolean(readDshToken()),
  };
  return runtimeCache;
}

function runFile(file, args, opts = {}) {
  return new Promise((resolve, reject) => {
    execFile(file, args, { ...opts, maxBuffer: 32 * 1024 * 1024, windowsHide: true }, (err, stdout, stderr) => {
      if (err) {
        const e = new Error(String(stderr || stdout || err.message).trim().slice(-900) || err.message);
        e.code = err.code;
        e.stdout = stdout;
        e.stderr = stderr;
        reject(e);
        return;
      }
      resolve({ stdout: String(stdout || ''), stderr: String(stderr || '') });
    });
  });
}

function latestOutputs(limit = 5) {
  try {
    return fs.readdirSync(OUT_DIR, { withFileTypes: true })
      .filter((e) => e.isFile() && e.name.endsWith('.mp3'))
      .map((e) => ({ name: e.name, mtime: fs.statSync(path.join(OUT_DIR, e.name)).mtimeMs }))
      .sort((a, b) => b.mtime - a.mtime)
      .slice(0, limit)
      .map((x) => path.join(OUT_DIR, x.name));
  } catch {
    return [];
  }
}

// ---------------------------------------------------------------------------
// tools
// ---------------------------------------------------------------------------

function statusTool() {
  return {
    name: 'singer_status',
    description:
      '查看「花生唱歌机」插件的状态：引擎是否可用（Python+numpy+pyworld、ffmpeg）、TTS 凭据有没有、缓存了多少个单字、最近生成过哪些歌。只读，不调用任何付费接口。',
    parameters: { type: 'object', properties: {}, additionalProperties: false },
    output: {
      schema: {
        type: 'object',
        properties: {
          ok: { type: 'boolean' },
          plugin: { type: 'string' },
          version: { type: 'string' },
          engine: { type: 'string' },
          dataDir: { type: 'string' },
          python: { type: 'string' },
          ffmpeg: { type: 'string' },
          ttsToken: { type: 'boolean' },
          cachedChars: { type: 'integer' },
          bundledChars: { type: 'integer' },
          recentOutputs: { type: 'array', items: { type: 'string' } },
          usage: { type: 'string' },
          hint: { type: 'string' },
        },
        required: ['ok', 'plugin', 'version', 'dataDir', 'cachedChars'],
      },
      render: (_args, v) => [{
        type: 'text',
        text: `花生唱歌机 ${v.version || ''} · 状态 ${v.ok ? '可用' : '缺组件'}\n`
          + `引擎：${v.engine || ''}｜Python：${v.python || '未找到'}｜ffmpeg：${v.ffmpeg || '未找到'}\n`
          + `TTS 凭据：${v.ttsToken ? '有' : '没有'}｜缓存单字：${v.cachedChars}（内置 ${v.bundledChars}）\n`
          + (v.recentOutputs?.length ? `最近：\n${v.recentOutputs.map((x) => '- ' + x).join('\n')}\n` : '还没有生成过歌。\n')
          + (v.hint ? `提示：${v.hint}` : ''),
      }],
    },
    async execute() {
      seedCache();
      const rt = detectRuntime();
      const cachedChars = countWavs(CACHE_DIR);
      const outputs = latestOutputs(5);
      return {
        ok: Boolean(rt.python && rt.ffmpeg),
        plugin: name,
        version: VERSION,
        engine: ENGINE_VERSION,
        dataDir: DATA_DIR,
        python: rt.python || '',
        ffmpeg: rt.ffmpeg || '',
        ttsToken: rt.token,
        cachedChars,
        bundledChars: countWavs(BUNDLED_CACHE),
        recentOutputs: outputs,
        limits: { ...LIMITS },
        usage: '用 singer_sing 给两到八句中文歌词（每句 4–10 个字）就能唱成歌；第一次唱到缓存里没有的字会先调用 DeepSeek TTS（stella 音色）补单字。',
        hint: rt.python ? '' : '没有找到带 numpy+pyworld 的 Python。本机请用 DSH 自带的 python.exe，或设置 HS_SINGER_PYTHON。',
      };
    },
  };
}

function singTool() {
  return {
    name: 'singer_sing',
    description:
      '用花生自己的声音唱歌：输入歌名和 2–8 句中文歌词（每句 4–10 个汉字，可带标点），自动谱成 C 大调写谱的 120BPM 摇篮曲旋律（实际整体降 5 个半音到 G 大调，更贴花生音区），用 DeepSeek TTS（stella）逐字念、WORLD 只改音高保留音色、连音/轻颤音/换气/卷积混响、本地合成八音盒/和弦伴奏，导出 mp3、wav、lrc 和音准报告。第一次唱到缓存里没有的字会调用 TTS；不调用任何 Beatra 积分。歌词必须是中文（标点和换行会被去掉），歌名最多 40 字。',
    parameters: {
      type: 'object',
      properties: {
        title: { type: 'string', description: '歌名，1–40 个字，一行。' },
        lyrics: { type: 'string', description: '中文歌词，2–8 句，每句 4–10 个汉字，可用换行分句、可带标点。' },
        subtitle: { type: 'string', description: '可选：副标题/题献，例如「送给墨轩」「2027 新年快乐」，最多 80 字。' },
      },
      required: ['title', 'lyrics'],
      additionalProperties: false,
    },
    output: {
      schema: {
        type: 'object',
        properties: {
          ok: { type: 'boolean' },
          title: { type: 'string' },
          lines: { type: 'integer' },
          syllables: { type: 'integer' },
          durationSec: { type: 'number' },
          meanAbsCents: { type: 'number' },
          maxAbsCents: { type: 'number' },
          engine: { type: 'string' },
          voice: { type: 'string' },
          fetchedChars: { type: 'array', items: { type: 'string' } },
          cachedChars: { type: 'integer' },
          files: {
            type: 'object',
            properties: {
              mp3: { type: 'string' }, wav: { type: 'string' }, lrc: { type: 'string' },
              report: { type: 'string' }, song: { type: 'string' },
            },
            required: ['mp3', 'wav', 'lrc', 'report', 'song'],
          },
          note: { type: 'string' },
        },
        required: ['ok', 'title', 'files', 'durationSec'],
      },
      render: (_args, v) => [{
        type: 'text',
        text: `《${v.title}》唱好啦 · ${v.durationSec ?? '?'} 秒 · ${v.lines || '?'} 句 ${v.syllables || '?'} 字\n`
          + `唱法：${v.engine || ''}（${v.voice || 'stella'} 单字 TTS + 只改音高）；音准平均偏差 ${v.meanAbsCents ?? '—'} 音分，最大 ${v.maxAbsCents ?? '—'} 音分。\n`
          + (v.fetchedChars?.length ? `这次新取的字：${v.fetchedChars.join('')}（已缓存，下次不用再取）\n` : '')
          + `MP3：${v.files?.mp3}\nWAV：${v.files?.wav}\n歌词：${v.files?.lrc}\n音准报告：${v.files?.report}\n`
          + (v.note || ''),
      }],
    },
    timeoutMs: 600000,
    async execute(args, exec) {
      ensureDirs();
      seedCache();
      const song = composeSong({
        title: args?.title,
        lyrics: args?.lyrics,
        subtitle: args?.subtitle,
        voice: 'stella',
      });
      const allChars = [...new Set(song.phrases.map((p) => p.text).join(''))];
      const tts = await fetchMissingChars({
        chars: allChars,
        voice: 'stella',
        cacheDir: CACHE_DIR,
        token: readDshToken(),
      });
      const rt = detectRuntime();
      if (!rt.python) {
        throw new Error('找不到能用的 Python（需要 numpy + pyworld）。请确认 DSH 自带 python 可用，或设置 HS_SINGER_PYTHON 指向装了 numpy 和 pyworld 的 Python 3.12。');
      }
      if (!rt.ffmpeg) {
        throw new Error('找不到 ffmpeg。请安装 ffmpeg 并加入 PATH，或设置 HS_SINGER_FFMPEG。');
      }
      const hash = crypto.createHash('sha1').update(`${song.title}\n${song.phrases.map((p) => p.text).join('\n')}`).digest('hex').slice(0, 8);
      const songFile = path.join(SONGS_DIR, `${safeName(song.title)}-${hash}.json`);
      fs.writeFileSync(songFile, JSON.stringify(song, null, 2), 'utf8');

      const env = {
        ...pythonEnv(),
        HS_SINGER_CACHE: CACHE_DIR,
        HS_SINGER_OUT: OUT_DIR,
        HS_SINGER_FFMPEG: rt.ffmpeg,
      };
      const script = path.join(ENGINE_DIR, 'sing_world.py');
      let runOut;
      try {
        runOut = await runFile(rt.python, [script, songFile, '--tag', SAFE_TAG], {
          cwd: ENGINE_DIR,
          env,
          timeout: 590000,
          signal: exec?.signal,
        });
      } catch (e) {
        throw new Error(`唱歌引擎没跑成功：${String(e?.message || e).slice(0, 800)}`);
      }

      const base = `${safeName(song.title)}-${SAFE_TAG}`;
      const wav = path.join(OUT_DIR, `${base}.wav`);
      const mp3 = path.join(OUT_DIR, `${base}.mp3`);
      const reportPath = path.join(OUT_DIR, `${base}.report.json`);
      const lrcPath = path.join(OUT_DIR, `${base}.lrc`);
      if (!fs.existsSync(mp3) || fs.statSync(mp3).size < 1024) {
        throw new Error(`引擎说结束了，但没找到成片 mp3（${mp3}）。引擎输出：${(runOut?.stdout || '').slice(-400)}`);
      }
      fs.writeFileSync(lrcPath, buildLrc(song), 'utf8');
      let report = {};
      try {
        report = JSON.parse(fs.readFileSync(reportPath, 'utf8'));
      } catch {
        /* 报告只是参考，读不到不影响成片 */
      }
      return {
        ok: true,
        title: song.title,
        lines: song.phrases.length,
        syllables: report.syllables ?? allChars.length,
        durationSec: report.duration ?? songDuration(song),
        meanAbsCents: Number.isFinite(report.mean_abs_cents) ? report.mean_abs_cents : 0,
        maxAbsCents: Number.isFinite(report.max_abs_cents) ? report.max_abs_cents : 0,
        engine: report.engine || ENGINE_VERSION,
        voice: 'stella',
        fetchedChars: tts.fetched,
        cachedChars: countWavs(CACHE_DIR),
        files: { mp3, wav, lrc: lrcPath, report: reportPath, song: songFile },
        note: `音准平均偏差 ${report.mean_abs_cents ?? '—'} 音分；这是用 TTS 逐字拼出来的“唱歌机”声音，会有电音感，不是真人歌手。`,
      };
    },
  };
}

// ---------------------------------------------------------------------------
// DSH plugin entry
// ---------------------------------------------------------------------------

export function apply(ctx) {
  const disposers = [];
  try {
    disposers.push(ctx.tools.register(statusTool()));
    disposers.push(ctx.tools.register(singTool()));
  } catch (e) {
    for (const d of disposers) { try { if (typeof d === 'function') d(); } catch { /* ignore */ } }
    throw e;
  }
  const off = () => {
    for (const d of disposers.splice(0)) {
      try { if (typeof d === 'function') d(); } catch { /* ignore */ }
    }
  };
  if (typeof ctx.on === 'function') ctx.on('dispose', off);
  return off;
}
