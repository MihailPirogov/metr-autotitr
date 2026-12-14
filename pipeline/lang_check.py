# -*- coding: utf-8 -*-
"""Проверка языка речи для архивных титров (backlog.py).
Решение пользователя 11.12.2026: «марийские передачи не делаем, если попадётся — пропускаем».

1) Whisper определяет язык по 3 окнам по 30 с из речевых участков (вероятность «ru»).
   Марийская речь в кириллице Whisper часто считает русской, поэтому одного этого мало.
2) Текст распознавания (до вычитки DeepSeek) сверяется со словарём русского языка
   ru_words_cp1251.txt (danakt/russian-words, ~1,5 млн словоформ): доля слов, найденных в словаре.
   На уже сделанных файлах: марийские/нерусские 0.23–0.75, русские ≥ 0.875.
Порог осторожный: файл считается нерусским, только если словарь явно говорит «не русский»
(или Whisper уверенно определил другой язык, а словарь не подтверждает русский).
"""
import re
from pathlib import Path

BASE = Path(__file__).resolve().parent
DICT = BASE / "ru_words_cp1251.txt"
MARI_LETTERS = re.compile(r"[ӱӧӓӹҥ]", re.I)

DICT_NOT_RU = 0.78        # доля словарных слов ниже — текст не русский
DICT_SURE_RU = 0.85       # доля выше — текст уверенно русский
MIN_WORDS = 6             # меньше слов — по словарю не судим
AUDIO_NOT_RU = 0.30       # средняя вероятность «ru» по окнам ниже — звук не русский
AUDIO_SURE_RU = 0.80

_dict = [None]


def load_dict():
    if _dict[0] is None:
        w = set()
        with open(DICT, encoding="cp1251", errors="replace") as f:
            for line in f:
                s = line.strip().lower()
                if s and not s.startswith("-") and s.replace("-", "").isalpha():
                    w.add(s)
        _dict[0] = w
    return _dict[0]


def _known(w, W):
    w = w.lower()
    if w in W or w.replace("ё", "е") in W:
        return True
    if "-" in w:
        parts = [x for x in w.split("-") if x]
        return bool(parts) and all(x in W or x.replace("ё", "е") in W for x in parts)
    return False


def text_stats(text):
    W = load_dict()
    words = [w.strip("-") for w in re.findall(r"[А-ЯЁа-яёӱӧӓӹҥA-Za-z-]+", text)]
    words = [w for w in words if w]
    latin = sum(1 for w in words if re.search(r"[a-z]", w, re.I))
    hit = sum(1 for w in words if _known(w, W))
    return dict(words=len(words), dict_ratio=round(hit / len(words), 3) if words else None,
                mari_letters=len(MARI_LETTERS.findall(text)), latin=latin)


def audio_lang(model, wav, k=3, sec=30):
    """[(определённый язык, вероятность ru, топ-3), ...] по окнам речи."""
    import numpy as np
    from faster_whisper import decode_audio
    from faster_whisper.vad import get_speech_timestamps, VadOptions
    audio = decode_audio(str(wav), sampling_rate=16000)
    ts = get_speech_timestamps(audio, VadOptions(min_silence_duration_ms=400))
    if not ts:
        return []
    speech = np.concatenate([audio[s["start"]:s["end"]] for s in ts])
    W = sec * 16000
    n = len(speech)
    wins = []
    if n <= W:
        wins = [speech]
    else:
        kk = min(k, max(1, n // W))
        for i in range(kk):
            c = int((i + 0.5) * n / kk)
            st = max(0, min(n - W, c - W // 2))
            wins.append(speech[st:st + W])
    res = []
    for w in wins:
        lang, prob, allp = model.detect_language(audio=w)
        d = dict(allp)
        top = [(a, round(float(b), 3)) for a, b in sorted(allp, key=lambda x: -x[1])[:3]]
        res.append((lang, round(float(d.get("ru", 0.0)), 3), top))
    return res


def judge(text, lang_windows):
    """Возвращает (не_русский: bool, описание: str)."""
    ts = text_stats(text)
    rus = [w[1] for w in (lang_windows or [])]
    ru_avg = round(sum(rus) / len(rus), 3) if rus else None
    ru_major = sum(1 for x in rus if x >= 0.5)
    n, dr = ts["words"], ts["dict_ratio"]
    not_ru, why = False, "русский"
    if ts["mari_letters"] >= 3:
        not_ru, why = True, "марийские буквы в тексте"
    elif dr is not None and n >= MIN_WORDS and dr < DICT_NOT_RU:
        not_ru, why = True, "мало словарных русских слов"
    elif ru_avg is not None and ru_avg < AUDIO_NOT_RU and ru_major * 2 < len(rus) \
            and not (dr is not None and n >= MIN_WORDS and dr >= DICT_SURE_RU):
        not_ru, why = True, "звук не русский"
    desc = (f"окон={len(rus)} ru={rus} ru_сред={ru_avg} языки={[w[0] for w in (lang_windows or [])]} "
            f"слов={n} словарь={dr} мар_букв={ts['mari_letters']} лат={ts['latin']} → "
            f"{'НЕ РУССКИЙ' if not_ru else 'русский'} ({why})")
    return not_ru, desc
