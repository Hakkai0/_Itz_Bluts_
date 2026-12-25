#!/usr/bin/env python3
# Лиора — модуль «Речь»: распознавание речи в тексте ЛОКАЛЬНО (faster-whisper).
# Ключей НЕ требует, после скачивания модели работает без интернета, Россия не важна.
# Запуск: python transcribe_helper.py <файл аудио/видео> [tiny|base|small|medium|large-v3] [--mirror]
# Печатает ОДНУ строку JSON: {"text": ..., "длительность_сек": ..., "модель": ...} или {"error": ...}
import sys, json, os

def main():
    if len(sys.argv) < 2:
        print(json.dumps({"error": "no-file", "детали": "нет пути к файлу"}, ensure_ascii=False))
        return
    path = sys.argv[1]
    model_size = "small"
    mirror = False
    for arg in sys.argv[2:]:
        if arg == "--mirror":
            mirror = True
        elif not arg.startswith("-"):
            model_size = arg
    if mirror:
        os.environ["HF_ENDPOINT"] = "https://hf-mirror.com"   # зеркало моделей: если huggingface.co не открывается (в том числе из России)
    try:
        from faster_whisper import WhisperModel
    except Exception as e:
        print(json.dumps({"error": "no-lib", "детали": str(e)[:200]}, ensure_ascii=False))
        return
    try:
        m = WhisperModel(model_size, device="cpu", compute_type="int8")
        segments, info = m.transcribe(path)
        parts = []
        end = 0.0
        for s in segments:
            t = s.text.strip()
            if t:
                parts.append(t)
            end = s.end
        print(json.dumps({"text": " ".join(parts).strip(), "длительность_сек": round(info.duration or end, 1), "модель": model_size}, ensure_ascii=False))
    except Exception as e:
        print(json.dumps({"error": "fail", "детали": str(e)[:300]}, ensure_ascii=False))

main()
