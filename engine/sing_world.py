# -*- coding: utf-8 -*-
"""花生唱歌机 0.3：把「逐字念」改成更像「连着唱」的版本。

0.2 听感问题（墨轩 12-27：效果很差）：
  - 每字独立合成、硬拼接，字间有缝，像念字不像唱歌；
  - 旋律在 C4–A4（262–440Hz），比 stella 自然音高（中位约 232Hz）高了 7–11 个半音，
    又尖又飘；
  - 每个字都从自己音高「滑上去」，滑音发生在辅音里，听起来发虚；
  - 每句结束直接卡断，没有换气；伴奏只有干巴巴的八音盒 + 纯正弦 pad。

0.3 做法：
  1. 整体降 5 个半音（C 大调 → G 大调），音域约 196–330Hz，贴回 stella 的舒服音区；
     和弦、低音、八音盒、前奏、尾奏一起移调，不是只改人声；
  2. 连音：后一个字提前 30ms 起音，和前一个字尾巴交叠，并做 30ms 释放淡出；
  3. 滑音从「真正出浊音的那一帧」开始：以字头清辅音为起点、55ms smoothstep 滑到目标音；
     去掉了原来每字硬压的 28 音分 scoop，改成 10 音分很轻的起音；
  4. 句末长音 0.82 时长 + 0.22 秒换气空隙，句头叠一点气声（带通噪声）；
  5. 更长、更软的颤音（长音 22 音分 / 5.1Hz，延迟 0.22s 渐入），乐句做轻微强弱弧线；
  6. 混响从 5 个离散回声改成 FFT 卷积的柔和厅堂混响（人声多、伴奏少）；
  7. 伴奏重写：电平更轻、更暖，八音盒高次谐波减弱，留出人声位置。

用法：python sing_v3.py songs/xxx.json [--tag huasheng]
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

import sing as S  # noqa: E402

SR = S.SR_OUT
FP = 5.0  # ms / frame
PREP44 = os.path.join(S.CACHE, "prep441")
os.makedirs(PREP44, exist_ok=True)


def ensure_44k(path):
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
    i0 = np.floor(idx).astype(int)
    i1 = np.minimum(i0 + 1, arr.shape[0] - 1)
    w = (idx - i0).reshape((-1,) + (1,) * (arr.ndim - 1))
    return arr[i0] * (1.0 - w) + arr[i1] * w


def stretch_plan(T, v0, v1, T_out, tail_cap=4):
    """字头清辅音基本保持；浊音段（元音）拉长；字尾最多留 4 帧。"""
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


def pitch_curve(n, target_hz, prev_hz=None, first_voiced=0,
                glide_s=0.055, vib_cents=0.0, vib_hz=5.1, vib_delay_s=0.22,
                scoop_cents=10.0, scoop_s=0.035):
    """出浊音之后的基频曲线：从上一音高滑进来 → 目标音 → 延迟渐入的轻颤音。"""
    t = np.maximum(0.0, (np.arange(n) - first_voiced) * FP / 1000.0)
    log_t = np.log(target_hz)
    curve = np.full(n, log_t, dtype=np.float64)
    start_hz = None
    if prev_hz and abs(1200.0 * np.log2(prev_hz / target_hz)) > 45.0:
        start_hz = prev_hz
    if start_hz is not None:
        u = np.clip(t / glide_s, 0.0, 1.0)
        g = u * u * (3.0 - 2.0 * u)  # smoothstep，不是线性的硬拐
        curve = np.log(start_hz) + (log_t - np.log(start_hz)) * g
    # 起音很轻地低 10 音分再滑上来（比 0.2 的 28 音分柔和很多）
    sc = np.clip(1.0 - t / scoop_s, 0.0, 1.0) * (scoop_cents / 1200.0)
    curve = curve - sc
    if vib_cents > 0:
        env = np.clip((t - vib_delay_s) / 0.38, 0.0, 1.0)
        # 颤音频率微微波动，不要机械等幅
        phase = 2.0 * np.pi * vib_hz * t + 0.25 * np.sin(2.0 * np.pi * 0.33 * t)
        curve = curve + (vib_cents / 1200.0) * env * np.sin(phase)
    return np.exp(curve)


def cents(a, b):
    return 1200.0 * np.log2(np.asarray(a, dtype=np.float64) / b)


def sustain_envelope(y, sr, strength=1.05, ref_pct=55.0):
    """把「念字」的衰减尾巴托起来，让元音像唱歌一样持续。

    TTS 念单字时能量在 0.3s 左右就掉下去了；直接拼起来像一字一字喘。
    这里用 10ms RMS 估出每个字自己的包络，按中位能量把衰减段轻轻补上来；
    只增益有声区间（>6% 参考能量），静音/气口不动，避免把底噪放大。
    """
    hop = max(1, int(0.010 * sr))
    n = len(y) // hop * hop
    if n <= hop * 2:
        return y
    rms = np.sqrt(np.mean(y[:n].reshape(-1, hop) ** 2, axis=1) + 1e-12)
    peak = float(rms.max())
    if peak <= 1e-5:
        return y
    active = rms > peak * 0.04
    ref = float(np.percentile(rms[active], ref_pct)) if active.any() else peak
    gain = (ref / np.maximum(rms, ref * 0.075)) ** strength
    gain = np.clip(gain, 0.80, 6.0)
    # 再平滑一下，别让增益跳变产生嗡声
    gain = np.convolve(gain, np.ones(3) / 3.0, mode="same")
    soft = rms > peak * 0.022
    gain = np.where(soft, gain, 1.0)
    env = np.repeat(gain, hop)
    env = np.pad(env, (0, len(y) - len(env)), mode="edge")
    return y * env


def build_syllable(path, target_hz, target_dur, prev_hz, vib_cents=0.0,
                   fade_out_s=0.030, sustain=1.05):
    """返回 (波形, 报告/None)：把单字 TTS 用 WORLD 改成 target_hz、target_dur 的「唱」。"""
    y, sr = S.read_wav(path)
    y = np.asarray(y, dtype=np.float64)
    if y.ndim > 1:
        y = y.mean(axis=1)
    f0, sp, ap = analyze(y, sr)
    voiced = f0 > 0
    n_out = int(round(target_dur * sr))
    if voiced.sum() < 3:
        out = np.zeros(max(1, n_out))
        m = min(len(y), n_out)
        out[:m] = y[:m]
        return out, None
    idx = np.flatnonzero(voiced)
    v0, v1 = int(idx[0]), int(idx[-1])
    T_out = max(2, int(round(target_dur * 1000.0 / FP)))
    src = stretch_plan(f0.shape[0], v0, v1, T_out)
    f0s = np.exp(interp_rows(np.log(np.maximum(f0, 1e-3)), src))
    voiced_f = interp_rows(voiced.astype(np.float64).reshape(-1, 1), src)[:, 0]
    voiced_s = voiced_f > 0.45
    sps = interp_rows(sp, src)
    aps = interp_rows(ap, src)
    first_voiced = int(np.argmax(voiced_s)) if voiced_s.any() else 0
    curve = pitch_curve(len(src), target_hz, prev_hz=prev_hz, first_voiced=first_voiced,
                        vib_cents=vib_cents)
    new_f0 = np.where(voiced_s, curve, 0.0)
    out = pw.synthesize(new_f0.astype(np.float64), sps, aps, sr, frame_period=FP)
    # 对齐到精确的输出采样数（给拼接用）
    if len(out) < n_out:
        out = np.pad(out, (0, n_out - len(out)))
    else:
        out = out[:n_out]
    if sustain > 0:
        out = sustain_envelope(out, sr, strength=sustain)
    # 起音/收尾做极短淡入淡出，交叠时不会咔哒
    fi = max(1, int(0.004 * sr))
    fo = max(1, int(fade_out_s * sr))
    if len(out) > fi + fo:
        out[:fi] *= np.linspace(0.0, 1.0, fi)
        out[-fo:] *= np.linspace(1.0, 0.0, fo)
    return out, (new_f0, sr)


# ---------------------------------------------------------------------------
# 伴奏（0.3：一起移调；更轻更暖）
# ---------------------------------------------------------------------------

def build_accompaniment(song, beat, total_sec, factor):
    sr = SR
    n = int(total_sec * sr) + 1
    L = np.zeros(n)
    R = np.zeros(n)
    intro = song.get("intro_beats", 2) * beat
    phrases = song["phrases"]
    ch = {k: {kk: (np.asarray(vv) * factor if kk != "bass" else float(vv) * factor)
              for kk, vv in v.items()} for k, v in S.CHORDS.items()}

    # 前奏：很轻的八音盒琶音
    arp = list(ch["C"]["box"]) + [1046.50 * factor]
    step = beat / 2
    for k, fr in enumerate(arp[:4]):
        st = k * step
        seg = S.note_tone(float(fr), 0.7, sr, "box") * 0.58
        i0 = int(st * sr)
        m = min(len(seg), n - i0)
        L[i0:i0 + m] += seg[:m]
        R[i0:i0 + m] += seg[:m]
    # 尾奏：轻轻合上的主和弦
    for k, fr in enumerate([130.81, 196.00, 261.63, 329.63, 392.00, 523.25]):
        st = total_sec - 2.0 + 0.045 * k
        seg = S.note_tone(fr * factor, 1.9, sr, "pad") * 1.7
        i0 = int(st * sr)
        if i0 >= 0 and i0 + len(seg) <= n:
            L[i0:i0 + len(seg)] += seg
            R[i0:i0 + len(seg)] += seg

    for p, ph in enumerate(phrases):
        chords = ph.get("chords") or ["C"] * 4
        for ci, cname in enumerate(chords):
            c = ch[cname]
            st = intro + (p * 8 + ci * 2) * beat
            dur = 2 * beat
            # pad：左右轻微失谐，做宽
            for fr in c["pad"]:
                for side, arr in (("L", L), ("R", R)):
                    f2 = float(fr) * (1.0015 if side == "R" else 1.0)
                    seg = S.note_tone(f2, dur + 0.32, sr, "pad") * 0.82
                    i0 = int(st * sr)
                    m = min(len(seg), n - i0)
                    arr[i0:i0 + m] += seg[:m]
            # bass：轻一点，暖
            seg = S.note_tone(float(c["bass"]), dur, sr, "bass") * 0.78
            i0 = int(st * sr)
            m = min(len(seg), n - i0)
            L[i0:i0 + m] += seg[:m]
            R[i0:i0 + m] += seg[:m]
            # 八音盒分解和弦：8 分音符，轻微左右；0.3 更轻
            for k in range(4):
                fr = float(c["box"][k % len(c["box"])])
                st2 = st + k * (beat / 2)
                seg = S.note_tone(fr, 0.62, sr, "box") * 0.85
                i0 = int(st2 * sr)
                m = min(len(seg), n - i0)
                pan = 0.5 + 0.20 * (k % 2)
                L[i0:i0 + m] += seg[:m] * (0.95 - pan)
                R[i0:i0 + m] += seg[:m] * (0.45 + pan)
    return L, R


# ---------------------------------------------------------------------------
# 混响 / 换气
# ---------------------------------------------------------------------------

def fft_convolve(x, h):
    n = len(x) + len(h) - 1
    nfft = 1 << (n - 1).bit_length()
    y = np.fft.irfft(np.fft.rfft(x, nfft) * np.fft.rfft(h, nfft), nfft)
    return y[:len(x)]


def make_ir(sr, length_s=1.7, decay=0.55, seed=7):
    rng = np.random.default_rng(seed)
    n = int(length_s * sr)
    t = np.arange(n) / sr
    ir = rng.standard_normal(n) * np.exp(-t / decay)
    # 用频域低通把尾巴做暖（越往后越闷，像小房间的木墙）
    spec = np.fft.rfft(ir)
    freqs = np.fft.rfftfreq(n, 1.0 / sr)
    spec *= 1.0 / np.sqrt(1.0 + (freqs / 4200.0) ** 2)
    ir = np.fft.irfft(spec, n)
    ir[: int(0.012 * sr)] = 0.0
    ir /= np.sqrt(np.sum(ir * ir)) + 1e-9
    return ir


def add_reverb(stereo, sr, wet=0.18, seed=7):
    """FFT 卷积混响：湿声小一点，让声音不干不炸。"""
    L = stereo[:, 0].astype(np.float64)
    R = stereo[:, 1].astype(np.float64)
    irL = make_ir(sr, seed=seed)
    irR = make_ir(sr, seed=seed + 11)
    wL = fft_convolve(L, irL)
    wR = fft_convolve(R, irR)
    return np.stack([L + wet * wL, R + wet * wR], axis=1)


def breath(sr, dur=0.16, gain=0.05, seed=3):
    rng = np.random.default_rng(seed)
    n = int(dur * sr)
    x = rng.standard_normal(n)
    spec = np.fft.rfft(x)
    freqs = np.fft.rfftfreq(n, 1.0 / sr)
    mask = np.exp(-((np.log(np.maximum(freqs, 1.0) / 1600.0)) ** 2) / (2 * 0.42 ** 2))
    x = np.fft.irfft(spec * mask, n)
    t = np.arange(n) / sr
    env = np.clip(t / 0.06, 0, 1) * np.clip((dur - t) / 0.07, 0, 1)
    x = x / (np.sqrt(np.mean(x * x)) + 1e-9) * env
    return x * gain


# ---------------------------------------------------------------------------
# main
# ---------------------------------------------------------------------------

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("song")
    ap.add_argument("--tag", default="huasheng")
    ap.add_argument("--vocal-gain", type=float, default=1.0)
    ap.add_argument("--no-music", action="store_true")
    args = ap.parse_args()

    song_path = args.song if os.path.isabs(args.song) else os.path.join(HERE, args.song)
    song = json.load(open(song_path, encoding="utf-8"))
    bpm = float(song.get("bpm", 120))
    beat = 60.0 / bpm
    intro = song.get("intro_beats", 2) * beat
    phrases = song["phrases"]
    total_beats = song.get("intro_beats", 2) + len(phrases) * 8 + song.get("tail_beats", 2)
    total_sec = total_beats * beat
    semi = float(song.get("transpose_semitones", -5))
    factor = 2.0 ** (semi / 12.0)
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
        nch = len(text)
        for i, ch in enumerate(text):
            f_abs = float(song["notes"][notes[i]]) * factor
            d_beats = float(durs[i])
            start = intro + (p * 8 + pos) * beat
            pos += d_beats
            note_sec = d_beats * beat
            is_last = i == nch - 1
            # 连音：非末字唱到 98.5%（略过线，和下一字交叠 22ms）；末字唱 82%，留换气空隙
            target_dur = note_sec * (0.82 if is_last else 0.985)
            sim = 0.30 if is_last else 0.975
            # 用 sim 作为实际写字间隔（由 start 控制），保证节奏不漂
            prev_hz_for = prev_hz
            src_path = os.path.join(S.PREP, ch + ".wav")
            if not os.path.exists(src_path):
                src_path = os.path.join(S.CACHE, ch + ".wav")
            src_path = ensure_44k(src_path)
            vib = 24.0 if note_sec >= 0.85 else (16.0 if note_sec >= 0.62 else 0.0)
            y, _ = build_syllable(src_path, f_abs, target_dur, prev_hz_for, vib_cents=vib,
                                  fade_out_s=(0.055 if is_last else 0.020))
            prev_hz = f_abs

            # 量实际音高（用字元音后半段，避开起音/滑音）
            f0b, _t = pw.dio(np.ascontiguousarray(y, dtype=np.float64), sr,
                             f0_floor=60.0, f0_ceil=700.0, frame_period=FP)
            f0b = pw.stonemask(y, f0b, _t, sr)
            vb = f0b[f0b > 0]
            if vb.size:
                k = max(1, len(vb) // 2)
                med = float(np.median(vb[k:]))  # 后半段更接近稳定音高
            else:
                med = 0.0
            err = float(cents(med, f_abs)) if med else None
            if err is not None:
                total_hz += 1
            report.append({"p": p + 1, "i": i + 1, "ch": ch, "note": notes[i], "note_transposed": "",
                           "target_hz": round(f_abs, 1), "sung_hz": round(med, 1),
                           "cents_off": None if err is None else round(err, 1),
                           "dur": round(len(y) / sr, 2),
                           "glide_from": None if prev_hz_for is None else round(prev_hz_for, 1)})

            # 强弱弧线：一句里轻轻起伏，末字收一点
            arc = 0.86 + 0.14 * np.sin(np.pi * (i + 0.5) / nch)
            gain = arc * (0.90 if is_last else 0.96)
            if i > 0:
                start_play = start - 0.030
            else:
                start_play = start
            i0 = int(round(start_play * sr))
            m = min(len(y), len(vocal) - i0)
            if m > 0:
                vocal[i0:i0 + m] += y[:m] * gain

        # 句头换气（第一句从 0.1s 前开始；后面放在上一句尾巴空出来的空隙里）
        b = breath(sr, dur=0.20, gain=0.035, seed=11 + p)
        bi = int((intro + p * 8 * beat - 0.16) * sr)
        if bi >= 0:
            mm = min(len(b), len(vocal) - bi)
            vocal[bi:bi + mm] += b[:mm]

    L, R = build_accompaniment(song, beat, total_sec, factor)
    v = vocal * args.vocal_gain
    if args.no_music:
        L[:] = 0
        R[:] = 0
    n = min(len(L), len(R), len(v))
    vv = np.stack([v[:n], v[:n]], axis=1)
    vv = add_reverb(vv, sr, wet=0.17, seed=9)
    mm = np.stack([L[:n], R[:n]], axis=1)
    mm = add_reverb(mm, sr, wet=0.10, seed=21)

    out_dir = S.OUT
    os.makedirs(out_dir, exist_ok=True)
    safe = "".join(c if c not in '\\/:*?"<>|' else "_" for c in song["title"])
    # 平衡：先按人声峰值做基准，再让伴奏略低于人声（不抢字）
    vpk = max(float(np.abs(vv).max()), 1e-6)
    vv = vv / vpk
    mpk = max(float(np.abs(mm).max()), 1e-6)
    mm = mm / mpk
    mix = vv * 0.90 + mm * (0.42 if not args.no_music else 0.0)
    # 软限幅 + 峰值归一到 -1.5 dB
    mix = np.tanh(mix * 1.15) / 1.15
    peak = max(float(np.abs(mix).max()), 1e-6)
    mix = mix * (0.84 / peak)
    wav_path = os.path.join(out_dir, "%s-%s.wav" % (safe, args.tag))
    mp3_path = os.path.join(out_dir, "%s-%s.mp3" % (safe, args.tag))
    stem_path = os.path.join(out_dir, "%s-%s_vocal.wav" % (safe, args.tag))
    S.write_wav(wav_path, mix)
    S.write_wav(stem_path, np.stack([vv[:, 0] * 0.9, vv[:, 1] * 0.9], axis=1))
    subprocess.run([S.FFMPEG, "-y", "-v", "error", "-i", wav_path, "-b:a", "192k", mp3_path], check=True)
    rep_path = os.path.join(out_dir, "%s-%s.report.json" % (safe, args.tag))
    errs = [abs(r["cents_off"]) for r in report if r["cents_off"] is not None]
    summary = {
        "title": song["title"], "tag": args.tag, "bpm": bpm,
        "duration": round(total_sec, 2), "syllables": len(report),
        "mean_abs_cents": round(float(np.mean(errs)), 2) if errs else None,
        "max_abs_cents": round(float(np.max(errs)), 2) if errs else None,
        "engine": "world-repitch 0.3",
        "transpose_semitones": semi,
        "detail": report,
    }
    json.dump(summary, open(rep_path, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(json.dumps({k: summary[k] for k in ("title", "tag", "duration", "syllables",
                                              "mean_abs_cents", "max_abs_cents", "engine")},
                     ensure_ascii=False))
    print("wav:", wav_path)
    print("mp3:", mp3_path)


if __name__ == "__main__":
    main()
