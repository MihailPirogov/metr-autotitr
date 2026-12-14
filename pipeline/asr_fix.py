"""asr_fix — фильтр галлюцинаций по предложениям + дозаполнение пропущенной речи.
Общий для backlog.py и autotitr.py."""
import re
import numpy as np

HALLU = re.compile(r"(субтитр\w*\s+(сделал|создавал|подогнал|делал|предоставил|подготовил)|редактор\w* субтитров|"
                   r"корректор\s+[а-я]\.|продолжение следует|спасибо за просмотр|подписывайтесь на канал|"
                   r"dimatorzok|amara\.org|игорь негода|динамичная музыка|спокойная музыка|играет музыка|"
                   r"^\W*музыка\W*$|^\W*аплодисменты\W*$)", re.I)

GAP_MIN = 1.5      # сек речи без слов, чтобы считать «дырой»
PAD = 0.4


def _sentences(words):
    cur = []
    for w in words:
        cur.append(w)
        if re.search(r"[.!?…]$", w.word.strip()):
            yield cur
            cur = []
    if cur:
        yield cur


def seg_words(s, offset=0.0, strict=False):
    """Слова сегмента без галлюцинаторных предложений."""
    if s.no_speech_prob > 0.7 and s.avg_logprob < -1.0:
        return []
    if strict and (s.avg_logprob < -0.9 or s.no_speech_prob > 0.6 or s.compression_ratio > 2.4):
        return []
    out = []
    for sent in _sentences([w for w in (s.words or []) if w.word.strip()]):
        txt = " ".join(w.word.strip() for w in sent)
        if HALLU.search(txt):
            continue
        out += [(float(w.start) + offset, float(w.end) + offset, w.word.strip()) for w in sent]
    return out


def _speech(audio):
    from faster_whisper.vad import get_speech_timestamps, VadOptions
    ts = get_speech_timestamps(audio, VadOptions(min_silence_duration_ms=400, speech_pad_ms=200))
    return [(t["start"] / 16000, t["end"] / 16000) for t in ts]


def gaps(words, speech):
    """Отрезки речи (VAD), не покрытые ни одним словом."""
    covered = sorted((a, b) for a, b, _ in words)
    res = []
    for s0, s1 in speech:
        t = s0
        for a, b in covered:
            if b < t or a > s1:
                continue
            if a - t >= GAP_MIN:
                res.append((t, a))
            t = max(t, b)
        if s1 - t >= GAP_MIN:
            res.append((t, s1))
    return res


def refill(model, wav, words, language="ru", log=None):
    """Повторно распознать (последовательно) куски речи, где слов нет. Возвращает объединённые слова."""
    from faster_whisper.audio import decode_audio
    audio = decode_audio(str(wav), sampling_rate=16000)
    holes = gaps(words, _speech(audio))
    added = []
    for g0, g1 in holes:
        a0 = max(0.0, g0 - PAD); a1 = min(len(audio) / 16000, g1 + PAD)
        chunk = audio[int(a0 * 16000):int(a1 * 16000)]
        if len(chunk) < 16000:
            continue
        segs, _ = model.transcribe(chunk, language=language, beam_size=5, vad_filter=False,
                                   word_timestamps=True, condition_on_previous_text=False,
                                   temperature=0.0, without_timestamps=False)
        new = []
        for s in segs:
            new += seg_words(s, offset=a0, strict=True)
        # только слова внутри дыры (без дублей соседних)
        new = [w for w in new if w[0] >= g0 - 0.25 and w[1] <= g1 + 0.25]
        if new:
            added += new
            if log:
                log("  дозаполнено %.1f–%.1f с: %s", g0, g1, " ".join(w[2] for w in new)[:120])
    allw = sorted(words + added, key=lambda w: w[0])
    return allw, len(holes), len(added)
