import test from 'node:test';
import assert from 'node:assert/strict';
import {
  composeSong, normalizeLyrics, buildLrc, songDuration, safeName,
  MELODIES, FINAL_PROGRESSION, NOTE_HZ, LIMITS,
} from '../lib/compose.mjs';

test('normalizeLyrics：删标点、去空行、保留汉字', () => {
  const lines = normalizeLyrics('  我是一条小鱼，\r\n\n住在你的电脑里！\n');
  assert.deepEqual(lines, ['我是一条小鱼', '住在你的电脑里']);
});

test('normalizeLyrics：非中文直接报错，不偷偷吞字', () => {
  assert.throws(() => normalizeLyrics('我是一条fish\n住在你的电脑里'), /不支持的字符/);
});

test('normalizeLyrics：每句 4–10 字、2–8 句', () => {
  assert.throws(() => normalizeLyrics('小鱼\n住在你的电脑里'), /4–10/);
  assert.throws(() => normalizeLyrics('我是一条小小小小小小小小小鱼\n住在你的电脑里'), /4–10/);
  assert.throws(() => normalizeLyrics('我是一条小鱼'), /2–8/);
  const eight = ['一'.repeat(4), '二'.repeat(4), '三'.repeat(4), '四'.repeat(4), '五'.repeat(4), '六'.repeat(4), '七'.repeat(4), '八'.repeat(4)];
  assert.equal(normalizeLyrics(eight.join('\n')).length, 8);
  assert.throws(() => normalizeLyrics([...eight, '九'.repeat(4)].join('\n')), /2–8/);
});

test('composeSong：每个字一个音，8 拍一句，最后一句收在 C', () => {
  const song = composeSong({ title: '测试的小歌', lyrics: '我是一条小鱼\n住在你的电脑里\n每天陪你听歌\n每天都开开心心' });
  assert.equal(song.title, '测试的小歌');
  assert.equal(song.bpm, 120);
  assert.equal(song.phrases.length, 4);
  for (const p of song.phrases) {
    const n = [...p.text].length;
    assert.equal(p.notes.length, n);
    assert.equal(p.dur.length, n);
    assert.ok(Math.abs(p.dur.reduce((a, b) => a + b, 0) - 8) < 0.001, '每句 8 拍');
    for (const note of p.notes) assert.ok(note in NOTE_HZ, `音名 ${note} 要在音域里`);
    assert.equal(p.chords.length, 4);
    assert.ok(p.chords.every((c) => ['C', 'F', 'G'].includes(c)));
  }
  assert.deepEqual(song.phrases.at(-1).chords, [...FINAL_PROGRESSION]);
  assert.equal(song.phrases.at(-1).dur.at(-1), 2);
});

test('composeSong：4–10 字的旋律都覆盖到', () => {
  for (let n = 4; n <= 10; n += 1) {
    assert.equal(MELODIES[n].length, n);
    const lines = Array.from({ length: 2 }, (_, i) => '鱼'.repeat(n - i * 0));
    const song = composeSong({ title: `测试${n}`, lyrics: lines.join('\n') });
    assert.equal(song.phrases[0].notes.length, n);
  }
});

test('composeSong：title 必填且最多 40 字', () => {
  assert.throws(() => composeSong({ title: ' ', lyrics: '我是一条小鱼\n住在你的电脑里' }), /title/);
  assert.throws(() => composeSong({ title: '长'.repeat(41), lyrics: '我是一条小鱼\n住在你的电脑里' }), /40/);
});

test('buildLrc：2 拍前奏，每句隔 4 秒；songDuration 正确', () => {
  const song = composeSong({ title: '墨轩的小鱼', lyrics: '我是一条小鱼\n住在你的电脑里' });
  const lrc = buildLrc(song);
  assert.match(lrc, /\[ti:墨轩的小鱼\]/);
  assert.match(lrc, /\[00:01\.00\]我是一条小鱼/);
  assert.match(lrc, /\[00:05\.00\]住在你的电脑里/);
  assert.equal(songDuration(song), 10); // (2 + 16 + 2) 拍 * 0.5 秒
});

test('safeName：去掉 Windows 非法字符', () => {
  assert.equal(safeName('a/b:c*?"<>|d'), 'a_b_c______d');
  assert.equal(safeName('   '), '花生的小歌');
  assert.ok([...safeName('长'.repeat(100))].length <= 48);
});
