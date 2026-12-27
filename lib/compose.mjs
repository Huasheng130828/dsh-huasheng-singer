// 花生唱歌机 · 自动谱曲
// 把一句句中文歌词放进固定的 C 大调摇篮曲旋律里（120 BPM，每句 8 拍）。
// 旋律只用 C4 D4 E4 F4 G4 A4，伴奏只用 sing.py 里已有的 C / F / G 和弦。

export const LIMITS = Object.freeze({
  minLines: 2,
  maxLines: 8,
  minChars: 4,
  maxChars: 10,
  maxTitle: 40,
  maxSubtitle: 80,
});

export const NOTE_HZ = Object.freeze({
  C4: 261.63,
  D4: 293.66,
  E4: 329.63,
  F4: 349.23,
  G4: 392.0,
  A4: 440.0,
});

// 按字数选一句好听的旋律；每个音都是五声音阶内的音。
export const MELODIES = Object.freeze({
  4: ['E4', 'G4', 'A4', 'G4'],
  5: ['E4', 'G4', 'A4', 'G4', 'E4'],
  6: ['C4', 'D4', 'E4', 'G4', 'A4', 'G4'],
  7: ['C4', 'C4', 'G4', 'G4', 'A4', 'A4', 'G4'],
  8: ['C4', 'D4', 'E4', 'G4', 'A4', 'G4', 'E4', 'D4'],
  9: ['C4', 'D4', 'E4', 'G4', 'A4', 'G4', 'E4', 'D4', 'C4'],
  10: ['C4', 'D4', 'E4', 'G4', 'A4', 'A4', 'G4', 'E4', 'D4', 'C4'],
});

// 四小节和弦走向；最后一句固定收在 C。
export const PROGRESSIONS = Object.freeze([
  ['C', 'C', 'F', 'C'],
  ['F', 'C', 'G', 'C'],
  ['G', 'F', 'C', 'G'],
]);
export const FINAL_PROGRESSION = Object.freeze(['F', 'C', 'G', 'C']);

const PUNCT = /[\s\u3000，。！？、；：,.!?;:…·—\-~～"'“”‘’「」『』《》〈〉（）()【】\[\]{}|\\/]+/g;

/**
 * 把用户输入整理成规范的中文歌词句。
 * 允许标点和空白，会去掉；其它非中文字符直接报错（不偷偷吞字）。
 */
export function normalizeLyrics(input) {
  if (typeof input !== 'string') throw new TypeError('lyrics 必须是文字。');
  const rawLines = input.replace(/\r\n?/g, '\n').split('\n');
  const lines = [];
  let lineNo = 0;
  for (const raw of rawLines) {
    if (!raw.trim()) continue;
    lineNo += 1;
    const leftover = raw.trim().replace(PUNCT, '');
    if (!leftover) continue; // 只有标点/空白的行忽略
    if (!/^[\u3400-\u9fff]+$/.test(leftover)) {
      const bad = [...new Set([...leftover.replace(/[\u3400-\u9fff]/g, '')])].slice(0, 6).join('');
      throw new Error(`第 ${lineNo} 句里有不支持的字符「${bad}」；目前只支持中文歌词（可带标点）。`);
    }
    const chars = [...leftover];
    if (chars.length < LIMITS.minChars || chars.length > LIMITS.maxChars) {
      throw new Error(`第 ${lineNo} 句有 ${chars.length} 个字，每句要在 ${LIMITS.minChars}–${LIMITS.maxChars} 个字之间。`);
    }
    lines.push(chars.join(''));
  }
  if (lines.length < LIMITS.minLines || lines.length > LIMITS.maxLines) {
    throw new Error(`歌词要 ${LIMITS.minLines}–${LIMITS.maxLines} 句（现在 ${lines.length} 句）。`);
  }
  return lines;
}

/** 生成 sing_world.py 认识的歌谱对象。 */
export function composeSong({ title, lyrics, subtitle, voice = 'stella' } = {}) {
  const cleanTitle = String(title ?? '').replace(/\s+/g, ' ').trim();
  if (!cleanTitle) throw new Error('title 不能为空。');
  if ([...cleanTitle].length > LIMITS.maxTitle) throw new Error(`title 最多 ${LIMITS.maxTitle} 个字。`);
  if (/[\r\n\t]/.test(cleanTitle)) throw new Error('title 只能是一行。');
  const lines = normalizeLyrics(lyrics);
  const phrases = lines.map((text, p) => {
    const chars = [...text];
    const n = chars.length;
    const notes = [...MELODIES[n]];
    // 前 n-1 个字一起分 6 拍，最后一个字唱 2 拍，共 8 拍。
    const each = Number((6 / (n - 1)).toFixed(4));
    const dur = [...Array(n - 1).fill(each), 2];
    const chords = [...(p === lines.length - 1 ? FINAL_PROGRESSION : PROGRESSIONS[p % PROGRESSIONS.length])];
    return { text, notes, dur, chords };
  });
  const cleanSub = String(subtitle ?? '').replace(/\s+/g, ' ').trim();
  const finalSubtitle = (cleanSub || '词曲/编曲/演唱：花生 · WORLD 0.2').slice(0, LIMITS.maxSubtitle);
  return {
    title: cleanTitle,
    subtitle: finalSubtitle,
    voice,
    bpm: 120,
    intro_beats: 2,
    tail_beats: 2,
    notes: { ...NOTE_HZ },
    phrases,
  };
}

/** 生成逐句 LRC；时间与 sing_world.py 的排布一致：2 拍前奏、每句 8 拍。 */
export function buildLrc(song) {
  const bpm = Number(song?.bpm) || 120;
  const beat = 60 / bpm;
  const intro = (Number(song?.intro_beats) || 2) * beat;
  const phrases = song?.phrases || [];
  const ts = (sec) => {
    const m = Math.floor(sec / 60);
    const s = sec - m * 60;
    return `${String(m).padStart(2, '0')}:${s.toFixed(2).padStart(5, '0')}`;
  };
  const out = [`[ti:${song?.title ?? ''}]`, '[ar:花生]', '[by:花生唱歌机]'];
  phrases.forEach((p, i) => {
    out.push(`[${ts(intro + i * 8 * beat)}]${p.text}`);
  });
  return out.join('\n') + '\n';
}

/** 总时长（秒）。 */
export function songDuration(song) {
  const bpm = Number(song?.bpm) || 120;
  const beat = 60 / bpm;
  const totalBeats = (song?.intro_beats ?? 2) + (song?.phrases?.length ?? 0) * 8 + (song?.tail_beats ?? 2);
  return Number((totalBeats * beat).toFixed(2));
}

/** 文件名安全化：去掉 Windows 不允许的字符，限制长度。 */
export function safeName(text, fallback = '花生的小歌') {
  const s = String(text ?? '').replace(/[\\/:*?"<>|\r\n\t]/g, '_').replace(/[. ]+$/g, '').trim();
  return (s || fallback).slice(0, 48);
}
