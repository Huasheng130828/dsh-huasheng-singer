# -*- coding: utf-8 -*-
"""花生唱歌机 0.2 试验版：用 WORLD 声码器直接改写基频，替代 0.1 的 rubberband 整段变调。

0.1 的问题（12-25 听感：电音重、个别字音准偏半音~全音）：
  - rubberband 把整段（连清音/气声）一起相位搬移 => 金属味；
  - 一字一音、字内原音高滑动被保留 => 唱出来"不到位"。

0.2 做法：
  1) WORLD 分解：dio+stonemask 取 f0，cheaptrick 取频谱包络 sp，d4c 取非周期性 ap；
  2) 只改 f0 曲线（对数域）：目标音 + 字间 70ms 滑音 + 长音渐入颤音；清音帧保持 0；
  3) 时长靠重采样 f0/sp/ap 时间轴（不动音高），且只拉长浊音段（元音），字头清音不拉长；
  4) sp/ap 原样保留 => 音色不被搬走。

用法：python sing_world.py songs/moxuan-de-xiaoyu.json [--tag 0.2]
"""
import argparse
import json
import os
import subprocess
import sys

import numpy as np
import pyworld as pw

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import sing as S  # noqa: E402  复用伴奏、读写与和弦表

SR = S.SR_OUT
FP = 5.0  # ms / frame


PREP44 = os.path.join(S.CACHE, "prep441")
os.makedirs(PREP44, exist_ok=True)


def ensure_44k(path):
    """把源字音统一重采样到 44.1k（TTS 原始是 24k，混进 44.1k 时间轴会变快变高）。"""
    base = os.path.splitext(os.path.basename(path))[0]
    dst = os.path.join(PREP44, base + ".wav")
    src_mtime = os.path.getmtime(path)
    if os.path.exists(dst) and os.path.getmtime(dst) >= src_mtime:
        return dst
    subprocess.run([S.FFMPEG, "-y", "-v", "error", "-i", path, "-ac", "1",
                    "-ar", str(SR), "-sample_fmt", "s16", dst], check=True)
    return dst


def analyze(y, sr):
    f0, t = pw.dio(y, sr, f0_floor=71.0, f0_ceil=800.0,
                   channels_in_octave=2.0, frame_period=FP, speed=1, allowed_range=0.1)
    f0 = pw.stonemask(y, f0, t, sr)
    sp = pw.cheaptrick(y, f0, t, sr)
    ap = pw.d4c(y, f0, t, sr)
    return f0, sp, ap


def interp_rows(arr, idx):
    """按浮点帧索引插值（arr: [T, ...]）。"""
    i0 = np.floor(idx).astype(int)
    i1 = np.minimum(i0 + 1, arr.shape[0] - 1)
    w = (idx - i0).reshape((-1,) + (1,) * (arr.ndim - 1))
    return arr[i0] * (1.0 - w) + arr[i1] * w


def stretch_plan(T, v0, v1, T_out, tail_cap=4):
    """返回浮点源帧索引：字头不拉、浊音段拉长、字尾短收。"""
    if T_out <= 2 or T < 3:
        return np.linspace(0, T - 1, max(2, T_out))
    head = int(max(1, min(v0, T_out // 3)))
    tail = int(min(max(0, T - 1 - v1), tail_cap, max(0, T_out // 4)))
    vowel_out = T_out - head - tail
    if vowel_out < 2:
        return np.linspace(0, T - 1, T_out)
    span = max(1, v1 - v0)
    src = np.empty(T_out, dtype=np.float64)
    src[:head] = np.linspace(0, max(0, v0 - 1), head)
    src[head:head + vowel_out] = v0 + np.arange(vowel_out) * span / max(1, vowel_out - 1)
    if tail > 0:
        src[head + vowel_out:] = (v1 + 1) + np.arange(tail) * min(1.0, max(0.0, (T - 2 - v1) / max(1, tail)))
    return np.clip(src, 0, T - 1)


def pitch_curve(n, target_hz, prev_hz=None, glide_s=0.07, vib_cents=0.0,
                vib_hz=5.4, vib_delay_s=0.15, scoop_cents=28.0, scoop_s=0.05):
    """浊音帧基频（Hz）。字间滑音 + 起音轻微上滑(scoop) + 延迟颤音。"""
    t = np.arange(n) * FP / 1000.0
    log_t = np.log(target_hz)
    curve = np.full(n, log_t)
    start_hz = prev_hz if (prev_hz and abs(1200 * np.log2(prev_hz / target_hz)) > 50) else None
    if start_hz:
        g = np.clip(t / glide_s, 0, 1)
        curve = np.log(start_hz) + (log_t - np.log(start_hz)) * g
    # scoop：起音略低再滑上来，像真人"咬"上去
    sc = np.clip(1.0 - t / scoop_s, 0, 1) * (scoop_cents / 1200.0)
    curve = curve - sc
    if vib_cents > 0:
        env = np.clip((t - vib_delay_s) / 0.35, 0, 1)
        curve = curve + (vib_cents / 1200.0) * env * np.sin(2 * np.pi * vib_hz * t)
    return np.exp(curve)


def cents(a, b):
    return 1200.0 * np.log2(np.asarray(a, dtype=np.float64) / b)


def build_syllable(path, target_hz, target_dur, prev_hz, vib_cents):
    y, sr = S.read_wav(path) if hasattr(S, "read_wav") else (None, None)
    if y is None:
        raise RuntimeError("read_wav unavailable")
    y = np.asarray(y, dtype=np.float64)
    if y.ndim > 1:
        y = y.mean(axis=1)
    f0, sp, ap = analyze(y, sr)
    voiced = f0 > 0
    if voiced.sum() < 3:
        # 纯清音字（如"的"轻读）：只能整体保形
        To = max(1, int(round(target_dur * sr)))
        out = np.zeros(To)
        m = min(len(y), To)
        out[:m] = y[:m]
        return out, None
    idx = np.flatnonzero(voiced)
    v0, v1 = int(idx[0]), int(idx[-1])
    T_out = max(2, int(round(target_dur * 1000.0 / FP)))  # 帧数 = 秒 / 帧移(秒)
    src = stretch_plan(f0.shape[0], v0, v1, T_out)
    f0s = np.exp(interp_rows(np.log(np.maximum(f0, 1e-3)), src))
    voiced_s = interp_rows(voiced.astype(np.float64).reshape(-1, 1), src)[:, 0] > 0.5
    sps = interp_rows(sp, src)
    aps = interp_rows(ap, src)
    curve = pitch_curve(len(src), target_hz, prev_hz=prev_hz, vib_cents=vib_cents)
    new_f0 = np.where(voiced_s, curve, 0.0)
    out = pw.synthesize(new_f0.astype(np.float64), sps, aps, sr, frame_period=FP)
    # 轻微包络，避免咔哒
    fi = int(0.008 * sr)
    if len(out) > 2 * fi:
        out[:fi] *= np.linspace(0, 1, fi)
        out[-fi:] *= np.linspace(1, 0, fi)
    return out, (new_f0, sr)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("song")
    ap.add_argument("--tag", default="0.2")
    ap.add_argument("--vocal-gain", type=float, default=1.0)
    args = ap.parse_args()

    song_path = args.song if os.path.isabs(args.song) else os.path.join(HERE, args.song)
    song = json.load(open(song_path, encoding="utf-8"))
    bpm = float(song.get("bpm", 120))
    beat = 60.0 / bpm
    intro = song.get("intro_beats", 2) * beat
    phrases = song["phrases"]
    total_beats = song.get("intro_beats", 2) + len(phrases) * 8 + song.get("tail_beats", 2)
    total_sec = total_beats * beat
    sr = SR
    vocal = np.zeros(int(total_sec * sr) + 1)
    report = []
    prev_hz = None
    total_hz = 0.0
    for p, ph in enumerate(phrases):
        text, notes, durs = ph["text"], ph["notes"], ph["dur"]
        if not (len(text) == len(notes) == len(durs)):
            raise SystemExit("第 %d 句字数/音符/时值不一致" % (p + 1))
        pos = 0.0
        for i, ch in enumerate(text):
            f_target = float(song["notes"][notes[i]])
            d_beats = float(durs[i])
            start = intro + (p * 8 + pos) * beat
            pos += d_beats
            note_sec = d_beats * beat
            target_dur = note_sec * (0.92 if i == len(text) - 1 else 0.95)
            src_path = os.path.join(S.PREP, ch + ".wav")
            if not os.path.exists(src_path):
                src_path = os.path.join(S.CACHE, ch + ".wav")
            src_path = ensure_44k(src_path)
            vib = 20.0 if note_sec >= 0.7 else 0.0
            y, _ = build_syllable(src_path, f_target, target_dur, prev_hz, vib)
            prev_hz = f_target
            # 量一下唱出来的实际音高
            f0b, _t = pw.dio(np.ascontiguousarray(y, dtype=np.float64), sr,
                             f0_floor=71.0, f0_ceil=900.0, frame_period=FP)
            f0b = pw.stonemask(y, f0b, _t, sr)
            vb = f0b[f0b > 0]
            med = float(np.median(vb)) if vb.size else 0.0
            err = float(cents(med, f_target)) if med else None
            if err is not None:
                total_hz += 1
            report.append({"p": p + 1, "i": i + 1, "ch": ch, "note": notes[i],
                           "target_hz": round(f_target, 1), "sung_hz": round(med, 1),
                           "cents_off": None if err is None else round(err, 1),
                           "dur": round(len(y) / sr, 2),
                           "glide_from": round(prev_hz, 1) if prev_hz else None})
            i0 = int(start * sr)
            m = min(len(y), len(vocal) - i0)
            if m > 0:
                vocal[i0:i0 + m] += y[:m] * 0.92

    L, R = S.build_accompaniment(song, beat, total_sec)
    v = vocal * args.vocal_gain
    vl, vr = v.copy(), v.copy()
    for delay_ms, g, side in [(90, 0.20, "L"), (135, 0.16, "R"), (210, 0.10, "L"),
                              (260, 0.09, "R"), (340, 0.05, "both")]:
        d = int(delay_ms / 1000 * sr)
        if side in ("L", "both"):
            vl[d:] += v[:-d] * g
        if side in ("R", "both"):
            vr[d:] += v[:-d] * g
    n = min(len(L), len(vl), len(vr))
    mixL = vl[:n] + L[:n]
    mixR = vr[:n] + R[:n]
    peak = max(float(np.abs(mixL).max()), float(np.abs(mixR).max()), 1e-6)
    out_dir = S.OUT
    os.makedirs(out_dir, exist_ok=True)
    safe = "".join(c if c not in '\\/:*?"<>|' else "_" for c in song["title"])
    stereo = np.stack([mixL * 0.92 / peak, mixR * 0.92 / peak], axis=1)
    wav_path = os.path.join(out_dir, "%s-%s.wav" % (safe, args.tag))
    mp3_path = os.path.join(out_dir, "%s-%s.mp3" % (safe, args.tag))
    stem_path = os.path.join(out_dir, "%s-%s_vocal.wav" % (safe, args.tag))
    S.write_wav(wav_path, stereo)
    S.write_wav(stem_path, np.stack([vl[:n], vr[:n]], axis=1) * 0.9 / max(float(np.abs(vl[:n]).max()), 1e-6))
    subprocess.run([S.FFMPEG, "-y", "-v", "error", "-i", wav_path, "-b:a", "192k", mp3_path], check=True)
    rep_path = os.path.join(out_dir, "%s-%s.report.json" % (safe, args.tag))
    errs = [abs(r["cents_off"]) for r in report if r["cents_off"] is not None]
    summary = {
        "title": song["title"], "tag": args.tag, "bpm": bpm,
        "duration": round(total_sec, 2), "syllables": len(report),
        "mean_abs_cents": round(float(np.mean(errs)), 2) if errs else None,
        "max_abs_cents": round(float(np.max(errs)), 2) if errs else None,
        "engine": "world-repitch 0.2",
        "detail": report,
    }
    json.dump(summary, open(rep_path, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(json.dumps({k: summary[k] for k in ("title", "tag", "duration", "syllables",
                                              "mean_abs_cents", "max_abs_cents")},
                     ensure_ascii=False))
    print("wav:", wav_path)
    print("mp3:", mp3_path)


if __name__ == "__main__":
    main()
