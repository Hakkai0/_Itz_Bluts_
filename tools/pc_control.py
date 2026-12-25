#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# Лиора — управление компьютером: скриншот, клик, ввод текста, сочетания клавиш,
# зажатая мышь (рисование/выделение). Вызывается сервером Ліоры
# (инструменты pc_screenshot / pc_click / pc_type / pc_keys / pc_drag).
import sys
import json
import os

# Linux: если DISPLAY есть, а ~/.Xauthority нет — python3-xlib падает с
# XauthError. Подсовываем пустой файл авторизации (сервер без auth его примет).
if sys.platform != 'win32' and os.environ.get('DISPLAY') and not os.environ.get('XAUTHORITY'):
    _xa = os.path.join(os.path.expanduser('~'), '.Xauthority')
    if not os.path.exists(_xa):
        try:
            _tmp = os.path.join(os.environ.get('TMPDIR', '/tmp'), '.liora_xauth')
            if not os.path.exists(_tmp):
                open(_tmp, 'w').close()
            os.environ['XAUTHORITY'] = _tmp
        except Exception:
            pass

def list_monitors():
    # список мониторов: Windows — ctypes EnumDisplayMonitors (точные bbox),
    # иначе один экран из pyautogui. x,y — глобальные координаты рабочего стола.
    mons = []
    if sys.platform == 'win32':
        try:
            import ctypes
            from ctypes import wintypes
            user32 = ctypes.windll.user32
            RECT = wintypes.RECT
            MONINFO = ctypes.Structure
            class MONITORINFO(MONINFO):
                _fields_ = [('cbSize', wintypes.DWORD), ('rcMonitor', RECT),
                            ('rcWork', RECT), ('dwFlags', wintypes.DWORD)]
            MonEnumProc = ctypes.WINFUNCTYPE(
                ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p,
                ctypes.POINTER(RECT), ctypes.c_void_p)
            rects = []

            def cb(hMon, hdc, lprc, data):
                rects.append((lprc.contents.left, lprc.contents.top,
                              lprc.contents.right, lprc.contents.bottom))
                return 1
            if user32.EnumDisplayMonitors(0, 0, MonEnumProc(cb), 0):
                for x1, y1, x2, y2 in rects:
                    mons.append({'x': int(x1), 'y': int(y1),
                                 'w': int(x2) - int(x1), 'h': int(y2) - int(y1)})
        except Exception:
            pass
    if not mons:
        try:
            import pyautogui
            mons.append({'x': 0, 'y': 0, 'w': int(pyautogui.size().width),
                         'h': int(pyautogui.size().height)})
        except Exception:
            pass
    for m in mons:   # главный — тот, кто содержит начало координат (0,0)
        if m['x'] <= 0 <= m['x'] + m['w'] and m['y'] <= 0 <= m['y'] + m['h']:
            m['primary'] = True
            break
    return mons

def op_monitors():
    mons = list_monitors()
    out = {'monitors': [{'index': i + 1, 'x': m['x'], 'y': m['y'],
                         'w': m['w'], 'h': m['h'],
                         'primary': bool(m.get('primary'))}
                        for i, m in enumerate(mons)]}
    print(json.dumps(out, ensure_ascii=False))
    return 0

def op_screenshot(path, monitor=None):
    try:
        from PIL import ImageGrab
    except Exception:
        print('нет Pillow: pip install pillow', file=sys.stderr)
        return 2
    bbox = None
    mons = list_monitors()
    if monitor is not None:
        n = int(monitor)
        if n < 1 or n > len(mons):
            print('нет монитора №%d (определено: %d)' % (n, len(mons)), file=sys.stderr)
            return 1
        m = mons[n - 1]
        bbox = (m['x'], m['y'], m['x'] + m['w'], m['y'] + m['h'])
    if bbox:
        img = ImageGrab.grab(all_screens=True, bbox=bbox)   # конкретный монитор
    elif len(mons) > 1:
        img = ImageGrab.grab(all_screens=True)              # весь рабочий стол (координаты = глобальные)
    else:
        img = ImageGrab.grab()
    img.save(path)
    print('ok ' + path)
    return 0

def op_click(x, y, double=False):
    try:
        import pyautogui
    except Exception:
        print('нет pyautogui: pip install pyautogui', file=sys.stderr)
        return 2
    pyautogui.FAILSAFE = False
    if double:
        pyautogui.doubleClick(int(x), int(y))
    else:
        pyautogui.click(int(x), int(y))
    print('ok click %s %s' % (x, y))
    return 0

def op_type(text):
    try:
        import pyautogui
    except Exception:
        print('нет pyautogui: pip install pyautogui', file=sys.stderr)
        return 2
    pyautogui.FAILSAFE = False
    # русский и юникод: через буфер обмена + ctrl+v (надёжно на любой раскладке)
    try:
        import ctypes
        if sys.platform == 'win32':
            CF_UNICODETEXT = 13
            GMOBJ_MOVEABLE = 0x2
            k32 = ctypes.windll.kernel32
            u32 = ctypes.windll.user32
            buf = ctypes.create_unicode_buffer(text)
            h = k32.GlobalAlloc(GMOBJ_MOVEABLE, ctypes.sizeof(buf))
            dst = k32.GlobalLock(h)
            ctypes.memmove(dst, buf, ctypes.sizeof(buf))
            k32.GlobalUnlock(h)
            u32.OpenClipboard(0)
            u32.EmptyClipboard()
            u32.SetClipboardData(CF_UNICODETEXT, h)
            u32.CloseClipboard()
            pyautogui.hotkey('ctrl', 'v')
            print('ok type (clipboard+paste, %d симв.)' % len(text))
            return 0
        import pyperclip  # необязательный, для linux/mac
        pyperclip.copy(text)
        pyautogui.hotkey('ctrl', 'v')
        print('ok type (clipboard+paste, %d симв.)' % len(text))
        return 0
    except Exception:
        pass
    # запасной путь без буфера (латиница)
    pyautogui.write(text, interval=0.01)
    print('ok type (write, %d симв.)' % len(text))
    return 0

def op_key(combo):
    try:
        import pyautogui
    except Exception:
        print('нет pyautogui: pip install pyautogui', file=sys.stderr)
        return 2
    pyautogui.FAILSAFE = False
    keys = [k.strip() for k in combo.replace(' ', '').split('+') if k.strip()]
    if not keys:
        print('пустое сочетание', file=sys.stderr)
        return 1
    pyautogui.hotkey(*keys)
    print('ok key ' + combo)
    return 0

def op_drag(x1, y1, x2, y2, steps=24):
    # зажатая мышь: press → плавное движение → release (рисование, выделение)
    x1, y1, x2, y2 = int(x1), int(y1), int(x2), int(y2)
    steps = int(steps)
    try:
        import pyautogui
    except Exception:
        print('нет pyautogui: pip install pyautogui', file=sys.stderr)
        return 2
    pyautogui.FAILSAFE = False
    steps = max(2, min(200, int(steps)))
    pyautogui.moveTo(int(x1), int(y1))
    pyautogui.mouseDown()
    try:
        pyautogui.moveRel(0, 0, duration=0.05)   # дать ОС увидеть нажатие
        dx = (int(x2) - int(x1)) / steps
        dy = (int(y2) - int(y1)) / steps
        for i in range(1, steps + 1):
            pyautogui.moveTo(int(x1 + dx * i), int(y1 + dy * i), duration=0.008)
    finally:
        pyautogui.mouseUp()
    print('ok drag %s,%s -> %s,%s' % (x1, y1, x2, y2))
    return 0

def main():
    if len(sys.argv) < 2:
        print('использование: pc_control.py <monitors|screenshot|click|type|key|drag> ...', file=sys.stderr)
        return 1
    op = sys.argv[1]
    if op == 'monitors':
        return op_monitors()
    if op == 'screenshot' and len(sys.argv) >= 3:
        return op_screenshot(sys.argv[2], sys.argv[3] if len(sys.argv) >= 4 else None)
    if op == 'click' and len(sys.argv) >= 4:
        return op_click(sys.argv[2], sys.argv[3], 'double' in sys.argv[4:])
    if op == 'type' and len(sys.argv) >= 3:
        return op_type(sys.argv[2])
    if op == 'key' and len(sys.argv) >= 3:
        return op_key(sys.argv[2])
    if op == 'drag' and len(sys.argv) >= 6:
        return op_drag(sys.argv[2], sys.argv[3], sys.argv[4], sys.argv[5],
                       sys.argv[6] if len(sys.argv) >= 7 else 24)
    print('неизвестная операция: ' + op, file=sys.stderr)
    return 1

if __name__ == '__main__':
    sys.exit(main())
