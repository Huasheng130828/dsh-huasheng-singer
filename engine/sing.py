# -*- coding: utf-8 -*-
"""花生唱歌机 0.1 —— 用花生自己的 TTS 声音唱一首歌。

原理（不花额外积分，除 TTS 外全本地）：
  1. 每个汉字用花生的声音（DeepSeek TTS, stella）单独念出来，缓存到 cache/。
  2. 裁掉首尾静音，用 YIN 估出这个字的基频 f0。
  3. 用 ffmpeg rubberband 把每个字：
       - 音高从 f0 改到乐谱上的音（pitch = 目标频率 / f0，保留共振峰 formant=preserved）
       - 时长改成这个音符该唱多久（tempo = 原长 / 目标时长）
  4. 按节拍把字摆到时间线上；再本地合成八音盒 + 和弦铺底 + 低音，混响、混音、导出 wav/mp3。
  5. 顺手写 .lrc 歌词文件。

用法：
  python sing.py songs/moxuan-de-xiaoyu.json
  python sing.py songs/moxuan-de-xiaoyu.json --no-music   # 只要人声
"""
import argparse
import json
import math
import os
import shutil
import subprocess
import sys
import wave

import numpy as np

sys.stdout.reconfigure(encoding="utf-8")
HERE = os.path.dirname(os.path.abspath(__file__))
# 插件传入的外部缓存/输出目录；独立运行时仍用包内目录。
CACHE = os.environ.get("HS_SINGER_CACHE") or os.path.join(HERE, "cache")
PREP = os.path.join(CACHE, "prep")
SHIFT = os.path.join(CACHE, "shifted")
OUT = os.environ.get("HS_SINGER_OUT") or os.path.join(HERE, "out")
FFMPEG = (
    os.environ.get("HS_SINGER_FFMPEG")
    or shutil.which("ffmpeg")
    or r"C:\Users\Admin\AppData\Local\Programs\ffmpeg\ffmpeg-9.1-essentials_build\bin\ffmpeg.exe"
)
SR_OUT = 44100
TTS_SR = 24000

CHORDS = {
    "C": {"pad": [130.81, 164.81, 196.00], "bass": 130.81, "box": [523.25, 659.25, 783.99, 659.25]},
    "F": {"pad": [174.61, 220.00, 261.63], "bass": 174.61, "box": [698.46, 880.00, 1046.50, 880.00]},
    "G": {"pad": [196.00, 246.94, 293.66], "bass": 196.00, "box": [783.99, 987.77, 1174.66, 987.77]},
}


def read_wav(path):
    with wave.open(path, "rb") as w:
        sr = w.getframerate()
        n = w.getnframes()
        ch = w.getnchannels()
        x = np.frombuffer(w.readframes(n), dtype=np.int16).astype(np.float32) / 32768.0
    if ch > 1:
        x = x.reshape(-1, ch).mean(axis=1)
    return x, sr


def write_wav(path, x, sr=SR_OUT, stereo=True):
    x = np.asarray(x)
    if stereo and x.ndim == 1:
        x = np.stack([x, x], axis=1)
    xi = np.clip(x, -1.0, 1.0)
    data = (xi * 32767.0).astype(np.int16).tobytes()
    with wave.open(path, "wb") as w:
        w.setnchannels(2 if (stereo and np.asarray(x).ndim == 2) else 1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(data)


# ---------------- pitch detection ----------------
def yin_frame(fr, sr, fmin=80, fmax=650):
    n = len(fr)
    d = np.zeros(n // 2)
    for tau in range(1, n // 2):
        diff = fr[tau:] - fr[:-tau]
        d[tau] = np.dot(diff, diff)
    cm = np.ones_like(d)
    cs = np.cumsum(d[1:])
    for tau in range(1, len(d)):
        cm[tau] = d[tau] * tau / (cs[tau - 1] + 1e-9) if cs[tau - 1] > 0 else 1.0
    lo = max(2, int(sr / fmax))
    hi = min(len(d) - 1, int(sr / fmin))
    for tau in range(lo, hi):
        if cm[tau] < 0.20 and cm[tau] < cm[tau - 1]:
            return sr / tau
    k = int(np.argmin(cm[lo:hi])) + lo
    return (sr / k) if cm[k] < 0.38 else 0.0


def estimate_f0(x, sr, fmin=80, fmax=650):
    """YIN on voiced frames; female TTS prior folds octave jumps into 170..340 Hz."""
    win = int(0.04 * sr)
    hop = int(0.012 * sr)
    vals = []
    for i in range(int(0.05 * sr), max(int(0.05 * sr) + 1, len(x) - win), hop):
        fr = x[i:i + win]
        e = float(np.sqrt(np.mean(fr * fr)))
        if e < 0.02:
            continue
        f = yin_frame(fr - fr.mean(), sr, fmin, 560)
        if f:
            if f > 500:
                f /= 2
            if f < 160:
                f *= 2
            vals.append((f, e))
    if not vals:
        return 250.0
    # 用能量最足的元音段（能量 >= 峰值 45%）的加权平均基频。
    # 普通话第三/四声会滑，取元音核心的音高做「基准」，整字再按这个比例搬到目标音。
    emax = max(e for f, e in vals)
    sel = [(f, e) for f, e in vals if e >= 0.45 * emax]
    return float(sum(f * e for f, e in sel) / sum(e for f, e in sel))


def trim_syllable(x, sr):
    """Find start/end of the utterance without cutting soft consonants."""
    win = int(0.01 * sr)
    hop = int(0.005 * sr)
    env = []
    for i in range(0, max(1, len(x) - win), hop):
        fr = x[i:i + win]
        env.append(float(np.sqrt(np.mean(fr * fr))))
    env = np.array(env) if env else np.array([0.0])
    peak = float(env.max()) if len(env) else 0.0
    thr = max(0.004, peak * 0.035)
    idx = np.where(env >= thr)[0]
    if len(idx) == 0:
        return x
    a = max(0, idx[0] * hop - int(0.018 * sr))
    b = min(len(x), idx[-1] * hop + win + int(0.04 * sr))
    y = x[a:b].copy()
    fi = int(0.008 * sr)
    if len(y) > 2 * fi:
        y[:fi] *= np.linspace(0, 1, fi)
        y[-fi:] *= np.linspace(1, 0, fi)
    # normalize peak
    m = float(np.abs(y).max())
    if m > 0:
        y *= 0.86 / m
    return y


def prep_syllables(chars, voice, force=False):
    os.makedirs(PREP, exist_ok=True)
    meta_path = os.path.join(PREP, "meta.json")
    meta = {}
    if os.path.exists(meta_path):
        try:
            meta = json.load(open(meta_path, encoding="utf-8"))
        except Exception:
            meta = {}
    for ch in chars:
        src = os.path.join(CACHE, ch + ".wav")
        dst = os.path.join(PREP, ch + ".wav")
        if ch in meta and os.path.exists(dst) and not force:
            continue
        if not os.path.exists(src):
            raise SystemExit(f"缺 TTS 缓存：{src}（先跑 node fetch_tts.mjs）")
        x, sr = read_wav(src)
        y = trim_syllable(x, sr)
        f0 = estimate_f0(y, sr)
        # save as 24k mono wav (via numpy -> wave)
        write_wav(dst, y, sr=sr, stereo=False)
        meta[ch] = {"f0": round(f0, 1), "len": round(len(y) / sr, 3), "voice": voice}
    json.dump(meta, open(meta_path, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    return meta


# ---------------- per-syllable rubberband ----------------
def sing_syllable(ch, f0, ratio, target_dur, tempo, tag, out_path):
    src = os.path.join(PREP, ch + ".wav")
    af = (
        f"rubberband=pitch={ratio:.4f}:tempo={tempo:.4f}:formant=preserved:pitchq=quality:transients=smooth"
        f",aresample={SR_OUT}"
    )
    cmd = [FFMPEG, "-y", "-v", "error", "-i", src, "-af", af, "-ac", "1", "-ar", str(SR_OUT), out_path]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError("ffmpeg rubberband failed: " + r.stderr[-400:])


# ---------------- accompaniment ----------------
def note_tone(freq, dur, sr, kind="box"):
    n = int(dur * sr)
    t = np.arange(n) / sr
    if kind == "box":
        y = np.sin(2 * np.pi * freq * t) + 0.32 * np.sin(2 * np.pi * 2 * freq * t) + 0.12 * np.sin(2 * np.pi * 3 * freq * t)
        env = np.exp(-t / 0.24)
        env[: int(0.004 * sr)] *= np.linspace(0, 1, int(0.004 * sr))
        env[-int(0.03 * sr):] *= np.linspace(1, 0, int(0.03 * sr))
        return 0.075 * y * env
    if kind == "pad":
        y = np.sin(2 * np.pi * freq * t) + 0.25 * np.sin(2 * np.pi * 2 * freq * t) + 0.08 * np.sin(2 * np.pi * 3 * freq * t)
        env = np.minimum(1.0, t / 0.16) * np.minimum(1.0, (dur - t) / 0.28)
        env = np.clip(env, 0, 1)
        return 0.055 * y * env
    if kind == "bass":
        y = np.sin(2 * np.pi * freq * t) + 0.22 * np.sin(2 * np.pi * 2 * freq * t)
        env = np.minimum(1.0, t / 0.02) * np.exp(-t / 0.45)
        env[-int(0.05 * sr):] *= np.linspace(1, 0, int(0.05 * sr))
        return 0.14 * y * env
    return np.zeros(n)


def build_accompaniment(song, beat, total_sec):
    sr = SR_OUT
    n = int(total_sec * sr) + 1
    L = np.zeros(n)
    R = np.zeros(n)
    intro = song.get("intro_beats", 2) * beat
    phrases = song["phrases"]

    # intro: soft music-box arpeggio on C
    arp = CHORDS["C"]["box"] + [1046.50]
    step = beat / 2
    for k, fr in enumerate(arp[:4]):
        st = k * step
        seg = note_tone(fr, 0.55, sr, "box") * 0.8
        i0 = int(st * sr)
        L[i0:i0 + len(seg)] += seg
        R[i0:i0 + len(seg)] += seg
    # tail: gentle C chord ring
    for k, fr in enumerate([130.81, 196.00, 261.63, 329.63, 392.00, 523.25]):
        st = total_sec - 1.9 + 0.04 * k
        seg = note_tone(fr, 1.8, sr, "pad") * 1.8
        i0 = int(st * sr)
        if i0 + len(seg) <= n:
            L[i0:i0 + len(seg)] += seg
            R[i0:i0 + len(seg)] += seg

    for p, ph in enumerate(phrases):
        chords = ph.get("chords") or ["C"] * 4
        for ci, cname in enumerate(chords):
            c = CHORDS[cname]
            st = intro + (p * 8 + ci * 2) * beat
            dur = 2 * beat
            # pad (L/R slightly detuned for width)
            for fr in c["pad"]:
                seg = note_tone(fr, dur + 0.25, sr, "pad")
                i0 = int(st * sr)
                m = min(len(seg), n - i0)
                L[i0:i0 + m] += seg[:m]
                seg2 = note_tone(fr * 1.002, dur + 0.25, sr, "pad")
                R[i0:i0 + m] += seg2[:m]
            # bass
            seg = note_tone(c["bass"], dur, sr, "bass")
            i0 = int(st * sr)
            m = min(len(seg), n - i0)
            L[i0:i0 + m] += seg[:m]
            R[i0:i0 + m] += seg[:m]
            # music-box arpeggio (eighth notes), gently panned
            for k in range(4):
                fr = c["box"][k % len(c["box"])]
                st2 = st + k * (beat / 2)
                seg = note_tone(fr, 0.55, sr, "box")
                i0 = int(st2 * sr)
                m = min(len(seg), n - i0)
                pan = 0.5 + 0.22 * (k % 2)  # 0.5..0.72
                L[i0:i0 + m] += seg[:m] * (1 - pan + 0.25)
                R[i0:i0 + m] += seg[:m] * pan + 0.25 * seg[:m] * 0.3
    return L, R


# ---------------- main ----------------
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("song")
    ap.add_argument("--no-music", action="store_true")
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--vocal-gain", type=float, default=1.0)
    ap.add_argument("--music-gain", type=float, default=1.0)
    ap.add_argument("--stem", action="store_true", help="另存一份纯人声 wav，方便听/检查")
    args = ap.parse_args()
    song_path = args.song if os.path.isabs(args.song) else os.path.join(HERE, args.song)
    song = json.load(open(song_path, encoding="utf-8"))
    os.makedirs(SHIFT, exist_ok=True)
    os.makedirs(OUT, exist_ok=True)

    phrases = song["phrases"]
    chars = []
    for ph in phrases:
        for c in ph["text"]:
            if c.strip() and c not in chars:
                chars.append(c)
    voice = song.get("voice", "stella")
    meta = prep_syllables(chars, voice, force=args.force)

    bpm = float(song.get("bpm", 120))
    beat = 60.0 / bpm
    intro = song.get("intro_beats", 2) * beat
    total_beats = song.get("intro_beats", 2) + len(phrases) * 8 + song.get("tail_beats", 2)
    total_sec = total_beats * beat
    sr = SR_OUT
    vocal = np.zeros(int(total_sec * sr) + 1)
    report = []
    lrc = []
    t_cursor = intro
    for p, ph in enumerate(phrases):
        text = ph["text"]
        notes = ph["notes"]
        durs = ph["dur"]
        if not (len(text) == len(notes) == len(durs)):
            raise SystemExit(f"第 {p+1} 句字数/音符/时值不一致：{len(text)}/{len(notes)}/{len(durs)}")
        lrc.append((intro + (p * 8) * beat, text))
        pos_beats = 0.0
        for i, ch in enumerate(text):
            f_target = float(song["notes"][notes[i]])
            d_beats = float(durs[i])
            start = intro + (p * 8 + pos_beats) * beat
            pos_beats += d_beats
            note_sec = d_beats * beat
            # last note slightly shorter for phrase gap
            target_dur = note_sec * (0.93 if i == len(text) - 1 else 0.96)
            m = meta[ch]
            f0 = float(m["f0"])
            ratio = f_target / f0
            L0 = float(m["len"])
            tempo = max(0.08, min(8.0, L0 / target_dur))
            tag = f"p{p+1}n{i+1}_{notes[i]}_{ch}"
            out_wav = os.path.join(SHIFT, f"{tag}.wav")
            sing_syllable(ch, f0, ratio, target_dur, tempo, tag, out_wav)
            y, _ = read_wav(out_wav)
            # trim to target duration (with tiny fade), in case rubberband differs a bit
            want = int(note_sec * sr * 0.98)
            if len(y) > want:
                y = y[:want]
            # gentle attack/release to avoid clicks; light vibrato on long notes
            fi = int(0.01 * sr)
            if len(y) > 2 * fi:
                y[:fi] *= np.linspace(0, 1, fi)
                y[-fi:] *= np.linspace(1, 0, fi)
            if note_sec >= 0.75:
                t = np.arange(len(y)) / sr
                y *= 1.0 + 0.07 * np.sin(2 * np.pi * 5.2 * t)
            i0 = int(start * sr)
            mlen = min(len(y), len(vocal) - i0)
            if mlen > 0:
                vocal[i0:i0 + mlen] += y[:mlen] * 0.92
            report.append({"p": p + 1, "i": i + 1, "ch": ch, "note": notes[i], "f0": round(f0, 1),
                           "ratio": round(ratio, 2), "tempo": round(tempo, 2), "dur": round(len(y) / sr, 2)})

    # vocal room: short stereo-ish echo / reverb
    if not args.no_music:
        L, R = build_accompaniment(song, beat, total_sec)
    else:
        L = np.zeros(len(vocal)); R = np.zeros(len(vocal))
    # place vocal with slight stereo detune/delay + simple echo
    v = vocal * args.vocal_gain
    vl = v.copy()
    vr = v.copy()
    for delay_ms, g, side in [(90, 0.20, "L"), (135, 0.16, "R"), (210, 0.10, "L"), (260, 0.09, "R"), (340, 0.05, "both")]:
        d = int(delay_ms / 1000 * sr)
        if side in ("L", "both"):
            vl[d:] += v[:-d] * g
        if side in ("R", "both"):
            vr[d:] += v[:-d] * g
    n = min(len(L), len(vl), len(vr))
    L = L[:n] * args.music_gain
    R = R[:n] * args.music_gain
    safe = "".join(ch if ch not in '\\/:*?"<>|' else "_" for ch in song["title"])
    if args.stem:
        sv = np.stack([vl[:n], vr[:n]], axis=1)
        sp = max(float(np.abs(sv).max()), 1e-6)
        write_wav(os.path.join(OUT, safe + "_vocal.wav"), sv * 0.9 / sp)
    mixL = vl[:n] + L
    mixR = vr[:n] + R
    peak = max(float(np.abs(mixL).max()), float(np.abs(mixR).max()), 1e-6)
    target = 0.92
    mixL *= target / peak
    mixR *= target / peak
    stereo = np.stack([mixL, mixR], axis=1)
    # stereo width trim if not music
    name = song["title"]
    safe = "".join(ch if ch not in '\\/:*?"<>|' else "_" for ch in name)
    wav_path = os.path.join(OUT, safe + ".wav")
    mp3_path = os.path.join(OUT, safe + ".mp3")
    write_wav(wav_path, stereo)
    subprocess.run([FFMPEG, "-y", "-v", "error", "-i", wav_path, "-b:a", "192k", mp3_path], check=True)
    # LRC
    lrc_lines = [f"[ti:{song['title']}]", f"[ar:花生]", f"[al:花生唱歌机 0.1]", f"[by:花生]", f"[offset:0]"]
    for st, tx in lrc:
        mm = int(st // 60); ss = st - mm * 60
        lrc_lines.append(f"[{mm:02d}:{ss:05.2f}]{tx}")
    lrc_path = os.path.join(OUT, safe + ".lrc")
    open(lrc_path, "w", encoding="utf-8").write("\n".join(lrc_lines) + "\n")
    # report
    rep_path = os.path.join(OUT, safe + ".report.json")
    json.dump({"title": name, "voice": voice, "bpm": bpm, "duration": round(total_sec, 2), "syllables": report}, open(rep_path, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(f"唱好了：{mp3_path}")
    print(f"wav: {wav_path} | lrc: {lrc_path} | 时长 {total_sec:.2f}s | {len(report)} 个字")
    for r in report[:8]:
        print(" ", r)
    print("  ...")


if __name__ == "__main__":
    main()
