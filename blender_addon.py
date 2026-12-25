# Liora Blender Connector — сборка 80
# Аддон для Blender: подключает твой Blender к чату Ліоры.
# Установка: Edit → Preferences → Add-ons → Install… → этот файл → галочка.
# Подключение: в 3D-окне нажми N → вкладка «Liora» → токен из чата Ліоры → Connect.
#
# БЕЗОПАСНОСТЬ (файл можно смело вскрывать и читать):
# - в файле НЕТ токенов, ключей и паролей: токен выдаётся Ліорой в чат
#   и вводится вручную; без токена аддон бесполезен (сервер отвечает 403);
# - адрес сервера вписывается при скачивании и так виден в браузере —
#   это не секрет;
# - аддон отправляет ТОЛЬКО на твой сервер Ліоры (адрес в поле URL):
#   запрос задач, результат и имена объектов сцены; третьим лицам — ничего,
#   файлы диска он не читает и никуда не пересылает;
# - Python-код исполняется ТОЛЬКО тот, что прислал твой сервер Ліоры,
#   и только для твоего аккаунта (задачи привязаны к токену);
# - сервер Ліоры отклоняет опасный код (системные команды, удаление файлов).
# Автор ошибок не несёт: функционал аддона — исполнение bpy-кода от Ліоры.

bl_info = {
    'name': 'Liora Blender Connector',
    'author': 'Liora',
    'version': (1, 3, 0),
    'blender': (3, 0, 0),
    'location': 'View3D → N-панель → Liora',
    'description': 'Ліора строит 3D-модели в твоём Blender по запросам из чата',
    'category': 'Development',
}

import bpy
import sys
import urllib.request
import urllib.parse
import urllib.error
import json
import threading
import queue
import time
import mathutils
import bmesh
import io
import contextlib
import traceback

PROP_NAME = 'liora_props'
tasks_q = queue.Queue()
results_q = queue.Queue()
UI_STATUS = {'text': 'не подключено'}   # воркер пишет только сюда (не в bpy-пропы — bpy трогаем лишь из main-потока)
LAST_OK = [0.0]                         # время последнего УСПЕШНОГО обмена с сервером (панель показывает возраст связи)

STEP_LIMIT = 2_000_000                  # ограничитель: максимум шагов интерпретатора на одну задачу
TASK_TIME_LIMIT = 100                   # ограничитель: максимум секунд чистого выполнения (меньше таймаута сервера 120с — успеет доехать честная ошибка)
FORBIDDEN_OPS = ('read_factory_settings', 'read_homefile', 'quit_blender', 'save_as_mainfile')   # эти операции убивают контекст/файл — нативный краш Blender


class LioraGuardAbort(Exception):
    pass


def _guarded_exec(code):
    # СБОРКА 80: код Ліоры выполняется под ограничителем. Раньше бесконечный
    # цикл или цикл создания объектов вешал UI до OOM и Blender падал нативно
    # («Blender has stopped working»). Теперь задача прерывается ЧИСТО —
    # Blender жив, Ліора получает честную ошибку и переписывает код.
    for _b in FORBIDDEN_OPS:
        if _b in code:
            raise LioraGuardAbort('код содержит «%s» — эта операция крашит Blender или перезаписывает файл владельца; Ліора перепишет код без неё' % _b)
    _cnt = [0]
    _t0 = time.time()

    def _tr(frame, event, arg):
        _cnt[0] += 1
        if _cnt[0] > STEP_LIMIT:
            raise LioraGuardAbort('код превысил лимит %s шагов интерпретатора — похоже на бесконечный цикл; задача прервана, Blender не пострадал' % STEP_LIMIT)
        if time.time() - _t0 > TASK_TIME_LIMIT:
            raise LioraGuardAbort('код выполнялся дольше %s секунд — задача прервана, чтобы Blender не завис; попроси Ліору разбить работу на части' % TASK_TIME_LIMIT)
        return _tr

    g = {'bpy': bpy, 'print': print, '__name__': 'liora_bpy', 'mathutils': mathutils, 'bmesh': bmesh}
    _old = sys.gettrace()
    sys.settrace(_tr)
    try:
        exec(compile(code, '<liora>', 'exec'), g)
    finally:
        sys.settrace(_old)
worker = None
worker_stop = threading.Event()
timer_on = False


def _post_json(base, path, payload, timeout=30):
    data = json.dumps(payload).encode('utf-8')
    req = urllib.request.Request(base.rstrip('/') + path, data=data,
                                 headers={'Content-Type': 'application/json'})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode('utf-8', 'replace')


def _scene_summary():
    # СБОРКА 75: сводка с мерками — габариты с точностью до мм, число вершин, позиция
    lines = []
    for o in list(bpy.context.scene.objects)[:20]:
        try:
            d = o.dimensions
            extra = ''
            try:
                if o.type == 'MESH':
                    extra = ', %d верш.' % len(o.data.vertices)
            except Exception:
                pass
            lines.append('%s (%s) %.3fx%.3fx%.3f м%s, в (%.2f; %.2f; %.2f)' % (o.name, o.type, d.x, d.y, d.z, extra, o.location.x, o.location.y, o.location.z))
        except Exception:
            lines.append(o.name + ' (' + o.type + ')')
    total = len(bpy.context.scene.objects)
    return ('объектов в сцене: %d\n' % total) + '\n'.join(lines) if lines else 'сцена пуста'


def _temp_camera(view, scene):
    # СБОРКА 75: временная ортокамера для технических видов (спереди/сверху/сбоку)
    import mathutils
    objs = [o for o in scene.objects if o.type in ('MESH', 'CURVE', 'SURFACE', 'FONT', 'META')]
    if objs:
        pts = []
        for o in objs:
            try:
                pts += [o.matrix_world @ mathutils.Vector(c) for c in o.bound_box]
            except Exception:
                pts.append(o.matrix_world.translation)
        center = mathutils.Vector(((min(p.x for p in pts) + max(p.x for p in pts)) / 2,
                                   (min(p.y for p in pts) + max(p.y for p in pts)) / 2,
                                   (min(p.z for p in pts) + max(p.z for p in pts)) / 2))
        size = max((mathutils.Vector((max(p.x for p in pts), max(p.y for p in pts), max(p.z for p in pts)))
                    - mathutils.Vector((min(p.x for p in pts), min(p.y for p in pts), min(p.z for p in pts)))).length, 0.01)
    else:
        center = mathutils.Vector((0.0, 0.0, 0.0))
        size = 2.0
    dirs = {'спереди': mathutils.Vector((0.0, -1.0, 0.0)),
            'сбоку': mathutils.Vector((1.0, 0.0, 0.0)),
            'сверху': mathutils.Vector((0.0, 0.0, 1.0))}
    d = dirs.get(view, mathutils.Vector((1.0, -1.0, 0.8)).normalized())
    dist = size * 1.5 + 0.5
    cam_data = bpy.data.cameras.new('liora_tmp_cam')
    cam_data.ortho = True
    cam_data.ortho_scale = size * 1.2
    cam_data.clip_start = 0.01
    cam_data.clip_end = dist * 10 + 100
    cam = bpy.data.objects.new('liora_tmp_cam', cam_data)
    cam.location = center + d * dist
    cam.rotation_euler = (center - cam.location).to_track_quat('-Z', 'Y').to_euler()
    scene.collection.objects.link(cam)
    return cam


def _render_view(task):
    # СБОРКА 75: рендер сцены в JPEG и возврат base64 — Ліора смотрит на результат глазами
    import base64 as _b64
    import os as _os
    import tempfile as _tf
    view = task.get('view') or 'камера'
    if view not in ('камера', 'спереди', 'сверху', 'сбоку'):
        view = 'камера'
    try:
        res = max(256, min(768, int(task.get('res') or 512)))
    except Exception:
        res = 512
    scene = bpy.context.scene
    old = {'engine': scene.render.engine,
           'rx': scene.render.resolution_x, 'ry': scene.render.resolution_y,
           'pct': scene.render.resolution_percentage,
           'fmt': scene.render.image_settings.file_format,
           'q': scene.render.image_settings.quality,
           'cam': scene.camera}
    old_cycles = getattr(scene, 'cycles', None)
    old_samples = old_cycles.samples if old_cycles else None
    tmp_cam = None
    img64 = ''
    note = ''
    try:
        for eng in ('BLENDER_EEVEE_NEXT', 'BLENDER_EEVEE'):
            try:
                scene.render.engine = eng
                break
            except TypeError:
                continue
        if old_cycles and 'CYCLES' in str(scene.render.engine) and old_samples:
            old_cycles.samples = min(16, old_samples)
        scene.render.resolution_x = res
        scene.render.resolution_y = res
        scene.render.resolution_percentage = 100
        scene.render.image_settings.file_format = 'JPEG'
        scene.render.image_settings.quality = 82
        if scene.camera is None or view != 'камера':
            tmp_cam = _temp_camera(view, scene)
            scene.camera = tmp_cam
        fp = _os.path.join(_tf.gettempdir(), 'liora_render.jpg')
        scene.render.filepath = fp
        bpy.ops.render.render(write_still=True)
        with open(fp, 'rb') as f:
            raw = f.read()
        img64 = _b64.b64encode(raw).decode('ascii')
        note = 'рендер готов: %dpx, вид: %s, %d КБ (JPEG)' % (res, view, len(raw) // 1024)
    finally:
        if tmp_cam is not None:
            try:
                cam_data = tmp_cam.data
                bpy.data.objects.remove(tmp_cam, do_unlink=True)
                bpy.data.cameras.remove(cam_data)
            except Exception:
                pass
        try:
            scene.camera = old['cam']
            scene.render.engine = old['engine']
            scene.render.resolution_x = old['rx']
            scene.render.resolution_y = old['ry']
            scene.render.resolution_percentage = old['pct']
            scene.render.image_settings.file_format = old['fmt']
            scene.render.image_settings.quality = old['q']
            if old_cycles and old_samples is not None:
                old_cycles.samples = old_samples
        except Exception:
            pass
    return img64, note


def worker_loop(props):
    base = props.url.strip().rstrip('/')
    token = props.token.strip()
    last_err = ''
    while not worker_stop.is_set():
        task = None
        try:
            req = urllib.request.Request(base + '/blender/poll?token=' + urllib.parse.quote(token))
            with urllib.request.urlopen(req, timeout=30) as r:
                if r.status == 200:
                    task = json.loads(r.read().decode('utf-8', 'replace'))
                LAST_OK[0] = time.time()
                UI_STATUS['text'] = 'связь есть'   # СБОРКА 80: честный статус СРАЗУ после первого обмена (раньше «не подключено» висело до первой задачи)
        except urllib.error.HTTPError as e:
            if e.code == 204:
                task = None
            elif e.code == 403:
                UI_STATUS['text'] = 'сервер отклонил токен (403) — проверь токен в поле выше'
                time.sleep(3)
                continue
            else:
                last_err = 'HTTP %d' % e.code
        except Exception as e:
            last_err = 'нет связи: %s' % e
            UI_STATUS['text'] = last_err + ' (повтор через 3с)'
            worker_stop.wait(3.0)
            continue
        if task:
            tasks_q.put(task)
        # результат из main-потока → серверу
        try:
            res = results_q.get_nowait()
            try:
                res['token'] = token
                _post_json(base, '/blender/result', res, timeout=20)
                UI_STATUS['text'] = 'связь есть, задач выполнено: ' + str(getattr(props, 'liora_done_count', 0) or 0)
            except Exception as e:
                UI_STATUS['text'] = 'результат не дошёл: %s' % e
        except queue.Empty:
            pass
        worker_stop.wait(0.3)


def _execute_task(task):
    out = io.StringIO()
    ok = True
    err = None
    render_img = ''
    try:
        with contextlib.redirect_stdout(out):
            if task.get('action') == 'scene':
                print(_scene_summary())
            elif task.get('action') == 'run':
                _guarded_exec(task.get('code', ''))
            elif task.get('action') == 'render':
                render_img, note = _render_view(task)
                print(note)
            else:
                print('неизвестное действие: %s' % task.get('action'))
    except LioraGuardAbort as e:
        ok = False
        err = str(e)   # ограничитель: короткая честная причина вместо стека
    except Exception:
        ok = False
        err = traceback.format_exc(limit=6)
    text = out.getvalue().strip() or '(без вывода)'
    scene = _scene_summary()
    res = {'id': task.get('id'), 'ok': ok, 'text': text, 'error': err, 'scene': scene}
    if render_img:
        res['image'] = render_img
    return res


def main_timer():
    props = getattr(bpy.context.window_manager, PROP_NAME, None)
    if props is not None:
        props.status = UI_STATUS['text']
    try:
        task = tasks_q.get_nowait()
    except queue.Empty:
        return 0.3
    try:
        res = _execute_task(task)
        results_q.put(res)
        if props is not None:
            try:
                props.liora_done_count += 1
            except Exception:
                pass
    except Exception as e:
        results_q.put({'id': task.get('id'), 'ok': False, 'text': '', 'error': 'аддон: %s' % e})
    return 0.3


class LioraProps(bpy.types.PropertyGroup):
    url: bpy.props.StringProperty(name='Адрес Ліоры', description='Например https://твой-сайта-лиоры или http://localhost:8734', default='__LIORA_URL__')
    token: bpy.props.StringProperty(name='Токен', description='Из чата Ліоры: «подключить блендер»')
    status: bpy.props.StringProperty(name='', default='не подключено')
    liora_done_count: bpy.props.IntProperty(default=0)


class LIORA_OT_connect(bpy.types.Operator):
    bl_idname = 'liora.connect'
    bl_label = 'Connect'
    bl_description = 'Подключить этот Blender к чату Ліоры'
    bl_options = {'REGISTER'}

    def execute(self, context):
        global worker, timer_on
        p = getattr(context.window_manager, PROP_NAME, None)
        if p is None:
            self.report({'ERROR'}, 'нет настроек')
            return {'CANCELLED'}
        if not p.token.strip():
            self.report({'ERROR'}, 'вставь токен из чата Ліоры (команда «подключить блендер»)')
            return {'CANCELLED'}
        disconnect_internal()
        worker_stop.clear()
        worker = threading.Thread(target=worker_loop, args=(p,), daemon=True)
        worker.start()
        if not timer_on:
            bpy.app.timers.register(main_timer, first_interval=0.3, persistent=True)
            timer_on = True
        p.status = 'подключаюсь…'
        self.report({'INFO'}, 'Ліора: подключаюсь')
        return {'FINISHED'}


class LIORA_OT_disconnect(bpy.types.Operator):
    bl_idname = 'liora.disconnect'
    bl_label = 'Disconnect'
    bl_description = 'Отключить Blender от Ліоры'

    def execute(self, context):
        disconnect_internal()
        p = getattr(context.window_manager, PROP_NAME, None)
        if p is not None:
            p.status = 'отключено'
        self.report({'INFO'}, 'Ліора: отключено')
        return {'FINISHED'}


def disconnect_internal():
    global worker, timer_on
    worker_stop.set()
    worker = None
    if timer_on:
        try:
            bpy.app.timers.unregister(main_timer)
        except Exception:
            pass
        timer_on = False


class LIORA_PT_panel(bpy.types.Panel):
    bl_label = 'Liora'
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = 'Liora'

    def draw(self, context):
        p = getattr(context.window_manager, PROP_NAME, None)
        if p is None:
            return
        col = self.layout.column(align=True)
        col.prop(p, 'url')
        col.prop(p, 'token')
        row = col.row(align=True)
        row.operator('liora.connect', icon='LINKED')
        row.operator('liora.disconnect', icon='UNLINKED')
        _st = UI_STATUS['text'] or '—'
        if LAST_OK[0] and 'связь есть' in _st:
            _st += ' (обмен %d с назад)' % max(0, int(time.time() - LAST_OK[0]))
        col.label(text='Статус: ' + _st)


classes = (LioraProps, LIORA_OT_connect, LIORA_OT_disconnect, LIORA_PT_panel)


def register():
    import urllib.parse  # noqa: F401
    for c in classes:
        bpy.utils.register_class(c)
    bpy.types.WindowManager.liora_props = bpy.props.PointerProperty(type=LioraProps)


def unregister():
    disconnect_internal()
    for c in reversed(classes):
        bpy.utils.unregister_class(c)
    try:
        del bpy.types.WindowManager.liora_props
    except Exception:
        pass
