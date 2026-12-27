// 花生唱歌机 · 单字 TTS
// 新字用 DeepSeek 的 /v1/tools/tts（voice_id=stella）逐个念出来，缓存成 24kHz 单声道 wav。
// 凭据只从本机 ~/.dsh/.credentials.yaml 或环境变量读取，不写进日志/输出。
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';

export const TTS_URL = 'https://api.deepseek.com/v1/tools/tts';

function dshHome() {
  return process.env.DSH_HOME || path.join(os.homedir(), '.dsh');
}

/** 读 DSH 的登录 token；读不到就返回空字符串。 */
export function readDshToken() {
  if (process.env.DEEPSEEK_TTS_TOKEN) return process.env.DEEPSEEK_TTS_TOKEN.trim();
  const p = path.join(dshHome(), '.credentials.yaml');
  try {
    const yaml = fs.readFileSync(p, 'utf8');
    const m = yaml.match(/^\s*token:\s*['"]?([^\s'"#]+)/m);
    return m ? m[1] : '';
  } catch {
    return '';
  }
}

/** 把 24k 16bit 单声道 PCM 包成 wav（44 字节头）。 */
export function wavFromPcm(pcm) {
  const hdr = Buffer.alloc(44);
  hdr.write('RIFF', 0);
  hdr.writeUInt32LE(36 + pcm.length, 4);
  hdr.write('WAVE', 8);
  hdr.write('fmt ', 12);
  hdr.writeUInt32LE(16, 16);
  hdr.writeUInt16LE(1, 20);
  hdr.writeUInt16LE(1, 22);
  hdr.writeUInt32LE(24000, 24);
  hdr.writeUInt32LE(48000, 28);
  hdr.writeUInt16LE(2, 32);
  hdr.writeUInt16LE(16, 34);
  hdr.write('data', 36);
  hdr.writeUInt32LE(pcm.length, 40);
  return Buffer.concat([hdr, pcm]);
}

/**
 * 只给缓存里没字的歌词补 TTS。
 * 返回 { fetched: string[], skipped: string[], token: boolean }
 */
export async function fetchMissingChars({ chars, voice = 'stella', cacheDir, token = readDshToken(), log = () => {} }) {
  fs.mkdirSync(cacheDir, { recursive: true });
  const unique = [...new Set([...chars])].filter((c) => /[\u3400-\u9fff]/.test(c));
  const missing = unique.filter((c) => !fs.existsSync(path.join(cacheDir, `${c}.wav`)));
  const skipped = unique.length - missing.length;
  if (missing.length === 0) return { fetched: [], skipped, token: Boolean(token) };
  if (!token) {
    throw new Error(
      `有 ${missing.length} 个字（${missing.slice(0, 10).join('')}…）还没缓存的单字声音，但没找到 DSH 的 TTS 凭据。`
      + '请先在本机登录 DSH（~/.dsh/.credentials.yaml 里有 token），或先用内置缓存里已有的字来写歌词。'
    );
  }
  const fetched = [];
  const failed = [];
  for (const ch of missing) {
    log(`tts ${ch}`);
    let lastErr = '';
    let ok = false;
    for (let attempt = 1; attempt <= 2; attempt += 1) {
      try {
        const resp = await fetch(TTS_URL, {
          method: 'POST',
          headers: {
            'content-type': 'application/json',
            'x-dsh-auth-token': token,
            'x-client-platform': 'desktop-win',
            'x-client-version': '0.3.0-rc.3',
            'x-client-locale': 'zh_CN',
          },
          body: JSON.stringify({ text: ch, voice_id: voice, format: 'pcm', filter_markdown: false }),
          signal: AbortSignal.timeout(30000),
        });
        const ct = resp.headers.get('content-type') || '';
        if (!resp.ok || !ct.includes('pcm')) {
          lastErr = `HTTP ${resp.status} ${ct}`;
          continue;
        }
        const pcm = Buffer.from(await resp.arrayBuffer());
        if (pcm.length < 1200) { lastErr = `返回太短 (${pcm.length} bytes)`; continue; }
        fs.writeFileSync(path.join(cacheDir, `${ch}.wav`), wavFromPcm(pcm));
        fetched.push(ch);
        ok = true;
        break;
      } catch (e) {
        lastErr = e?.message || String(e);
      }
    }
    if (!ok) failed.push(`${ch}（${lastErr}）`);
  }
  if (failed.length) {
    throw new Error(`有 ${failed.length} 个字的 TTS 没取到：${failed.slice(0, 6).join('、')}。可以先删掉这些字再试，或稍后重试。`);
  }
  return { fetched, skipped, token: true };
}
