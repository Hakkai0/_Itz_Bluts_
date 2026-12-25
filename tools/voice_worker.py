#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# Лиора — голосовой модуль: слушает микрофон постоянно, режет речь по паузам,
# распознаёт локально (faster-whisper), фильтрует по wake-слову «лиора» и
# отправляет команду серверу Ліоры POST /api/voice (токен из data/voice_token.txt).
# Ключей НЕ требует: всё работает на компьютере, где запущена Ліора.
import argparse, json, os, queue, sys, tempfile, time, wave

def jout(**kw):
    print(json.dumps(kw, ensure_ascii=False), flush=True)

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--api', default='http://127.0.0.1:8734')
    ap.add_argument('--token-file', default=os.path.join('data', 'voice_token.txt'))
    ap.add_argument('--wake', default='лиора')
    ap.add_argument('--model', default='small')          # tiny/base/small/medium
    ap.add_argument('--device', default='cpu')           # cpu или cuda
    ap.add_argument('--compute', default='int8')         # int8/float16
    ap.add_argument('--no-wake', action='store_true', help='пересылать всё без wake-слова (push-to-talk)')
    ap.add_argument('--always', action='store_true', help='слушать постоянно (по умолчанию)')
    args = ap.parse_args()

    try:
        import sounddevice as sd
    except Exception as e:
        jout(type='error', message='нет микрофонного модуля sounddevice: pip install sounddevice (' + str(e) + ')')
        return

    SAMPLE_RATE = 16000
    FRAME_MS = 30
    FRAME = SAMPLE_RATE * FRAME_MS // 1000
    SILENCE_MS = 700
    MAX_SPEECH_MS = 15000

    vad = None
    try:
        import webrtcvad
        vad = webrtcvad.Vad(2)
        jout(type='status', message='VAD: webrtcvad')
    except Exception:
        jout(type='status', message='VAD: энергия (webrtcvad не установлен — точность ниже в шуме)')

    def is_speech(frame):
        if vad is not None:
            try:
                return vad.is_speech(frame, SAMPLE_RATE)
            except Exception:
                pass
        # запасной VAD по энергии: адаптивный порог шума
        vals = [abs(int.from_bytes(frame[i:i+2], 'little', signed=True)) for i in range(0, len(frame), 2)]
        rms = (sum(v * v for v in vals) / max(1, len(vals))) ** 0.5
        return rms > noisefloor * 2.2

    noisefloor = 300.0
    whisper_model = None

    def load_whisper():
        nonlocal whisper_model
        if whisper_model is not None:
            return whisper_model
        try:
            from faster_whisper import WhisperModel
        except Exception as e:
            jout(type='error', message='нет faster-whisper: pip install faster-whisper (' + str(e) + ')')
            sys.exit(1)
        t0 = time.time()
        whisper_model = WhisperModel(args.model, device=args.device, compute_type=args.compute)
        jout(type='status', message='распознавание готово: faster-whisper ' + args.model + ' (' + args.device + ', ' + str(round(time.time() - t0, 1)) + ' с)')
        return whisper_model

    def post_command(text):
        import urllib.request
        token = ''
        try:
            token = open(args.token_file, 'r', encoding='utf-8').read().strip()
        except Exception:
            pass
        if not token:
            jout(type='error', message='нет токена привязки: файл ' + args.token_file + ' не найден')
            return None
        req = urllib.request.Request(args.api.rstrip('/') + '/api/voice', method='POST',
                                     data=json.dumps({'text': text}).encode('utf-8'),
                                     headers={'Content-Type': 'application/json', 'x-voice-token': token})
        try:
            with urllib.request.urlopen(req, timeout=300) as r:
                return json.loads(r.read().decode('utf-8'))
        except Exception as e:
            jout(type='error', message='сервер Ліоры не принял команду: ' + str(e))
            return None

    wake_words = [w.strip().lower() for w in args.wake.split(',') if w.strip()] or ['лиора']

    def has_wake(text):
        t = ' ' + text.lower().replace('ё', 'е') + ' '
        for w in wake_words:
            if w.lower().replace('ё', 'е') in t:
                return True
        return False

    def strip_wake(text):
        t = text
        low = t.lower()
        for w in wake_words:
            i = low.find(w.lower())
            if i >= 0:
                t = t[i + len(w):]
                return t.lstrip(' ,.-:;!«»"\'')
        return t

    audio_q = queue.Queue()

    def on_audio(indata, frames, time_info, status):
        audio_q.put(bytes(indata))

    listening = args.always or args.no_wake
    stream = sd.RawInputStream(samplerate=SAMPLE_RATE, blocksize=FRAME, dtype='int16',
                               channels=1, callback=on_audio)
    stream.start()
    jout(type='ready', message='микрофон открыт, слушание: ' + ('всегда (wake: ' + args.wake + ')' if args.always else 'по кнопке'),
         wake=args.wake, always=bool(args.always), api=args.api)

    frames = []
    speech_ms = 0
    silence_ms = 0
    listening_now = listening

    try:
        while True:
            # команды из stdin (приложение-оболочка): toggle / exit
            import select
            r, _, _ = select.select([sys.stdin], [], [], 0.05)
            if r:
                line = sys.stdin.readline().strip().lower()
                if line in ('toggle', 'toggle1'):
                    listening_now = not listening_now
                    jout(type='listen', enabled=listening_now)
                elif line in ('exit', 'quit'):
                    break
            if not listening_now:
                try:
                    audio_q.get_nowait()
                except Exception:
                    pass
                continue
            try:
                frame = audio_q.get(timeout=0.2)
            except Exception:
                continue
            if len(frame) < FRAME * 2:
                continue
            # адаптивный пол шума в тишине
            if vad is None:
                vals = [abs(int.from_bytes(frame[i:i+2], 'little', signed=True)) for i in range(0, len(frame), 2)]
                rms = (sum(v * v for v in vals) / max(1, len(vals))) ** 0.5
                if rms < noisefloor:
                    noisefloor = 0.95 * noisefloor + 0.05 * rms + 1
            voiced = is_speech(frame[:FRAME * 2])
            if voiced:
                frames.append(frame)
                speech_ms += FRAME_MS
                silence_ms = 0
                if speech_ms > MAX_SPEECH_MS:
                    silence_ms = SILENCE_MS + 1
            elif frames:
                silence_ms += FRAME_MS
                if silence_ms < SILENCE_MS:
                    frames.append(frame)
            if frames and (silence_ms >= SILENCE_MS):
                buf = b''.join(frames)
                frames = []
                total_ms = speech_ms
                speech_ms = 0
                silence_ms = 0
                if total_ms < 300:
                    continue
                wav_path = os.path.join(tempfile.gettempdir(), 'liora_voice_%d.wav' % int(time.time() * 1000))
                try:
                    with wave.open(wav_path, 'wb') as wf:
                        wf.setnchannels(1)
                        wf.setsampwidth(2)
                        wf.setframerate(SAMPLE_RATE)
                        wf.writeframes(buf)
                    model = load_whisper()
                    segments, _ = model.transcribe(wav_path, language='ru', beam_size=1, vad_filter=False)
                    text = ' '.join(s.text.strip() for s in segments).strip()
                finally:
                    try:
                        os.unlink(wav_path)
                    except Exception:
                        pass
                if not text:
                    jout(type='empty')
                    continue
                if not args.no_wake and not has_wake(text):
                    jout(type='skip', text=text, reason='нет wake-слова')
                    continue
                command = strip_wake(text) if not args.no_wake else text
                if not command:
                    jout(type='skip', text=text, reason='только wake-слово')
                    continue
                jout(type='text', text=text, command=command)
                resp = post_command(command)
                if resp is not None:
                    jout(type='posted', answer=resp.get('answer', ''))
    except KeyboardInterrupt:
        pass
    finally:
        try:
            stream.stop()
            stream.close()
        except Exception:
            pass
        jout(type='exit')

if __name__ == '__main__':
    main()
