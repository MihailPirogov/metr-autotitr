# -*- coding: utf-8 -*-
"""Скачивает словарь русских слов (danakt/russian-words, MIT) для проверки языка (pipeline/lang_check.py).
Файл уже в кодировке windows-1251 — сохраняем как есть: pipeline/ru_words_cp1251.txt (≈18 МБ)."""
import urllib.request, pathlib
URL = "https://raw.githubusercontent.com/danakt/russian-words/master/russian.txt"
dst = pathlib.Path(__file__).resolve().parent.parent / "pipeline" / "ru_words_cp1251.txt"
dst.write_bytes(urllib.request.urlopen(URL, timeout=120).read())
print("сохранено:", dst, dst.stat().st_size, "байт")
