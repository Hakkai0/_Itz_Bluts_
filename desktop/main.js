// Ліора — приложение для ПК (Electron): окно сайта + иконка в трее + голос.
// Сервер (server.js) запускается сам, окно показывает тот же интерфейс, что в браузере.
// Голос: tools/voice_worker.py слушает микрофон (wake-слово «лиора»), команды уходят в чат.
const { app, BrowserWindow, Tray, Menu, globalShortcut, shell, Notification, nativeImage } = require('electron');
const path = require('path');
const fs = require('fs');
const http = require('http');
const { spawn, spawnSync } = require('child_process');

const ROOT = path.join(__dirname, '..');
const SETTINGS = path.join(ROOT, 'cloud_settings.txt');
const TOKEN_FILE = path.join(ROOT, 'data', 'voice_token.txt');
const URL_APP = 'http://127.0.0.1:8734';

let win = null;
let tray = null;
let serverProc = null;
let voiceProc = null;
let quitting = false;
let listening = false;
let voiceReady = false;
let serverStartAt = 0;
let serverFails = 0;

function logLine(msg) {
  try { fs.appendFileSync(path.join(ROOT, 'data', 'desktop.log'), new Date().toISOString() + ' ' + msg + '\n'); } catch (e) { }
}

function readSetting(key) {
  try {
    const m = new RegExp('^\\s*' + key + '[ \\t]*=[ \\t]*(.*)$', 'm').exec(fs.readFileSync(SETTINGS, 'utf8'));
    return m ? m[1].trim() : '';
  } catch (e) { return ''; }
}

function memoryPath() {
  const raw = readSetting('MEMORY_PATH');
  return raw && path.isAbsolute(raw) ? raw : path.join(ROOT, 'data', 'memory');
}

function startServer() {
  const env = Object.assign({}, process.env);
  const cert = path.join(ROOT, 'certs', 'mincifry_ca.pem');
  if (fs.existsSync(cert)) env.NODE_EXTRA_CA_CERTS = cert;
  const nodeCmd = process.platform === 'win32' ? 'node.exe' : 'node';
  serverProc = spawn(nodeCmd, [path.join(ROOT, 'server.js')], { cwd: ROOT, env, windowsHide: true });
  logLine('сервер запущен (pid ' + serverProc.pid + ')');
  serverStartAt = Date.now();
  serverProc.on('exit', (code) => {
    logLine('сервер вышел (код ' + code + ')');
    serverProc = null;
    if (quitting) return;
    // защита от цикла падений (например, порт 8734 занят другим сервером): не молотить перезапуск каждые 3 с
    if (Date.now() - serverStartAt > 60000) serverFails = 0; else serverFails++;
    const wait = Math.min(30000, 3000 * serverFails);
    if (serverFails >= 2) logLine('сервер падает сразу (' + serverFails + ' раз подряд) — следующий запуск через ' + (wait / 1000) + ' с');
    setTimeout(startServer, wait);
  });
}

function waitForServer(cb, tries) {
  const n = tries || 60;
  let done = false; // защита от двойного вызова cb (ответ пришёл, а потом socket-ошибка → не создавать второе окно)
  const finish = (ok) => { if (done) return; done = true; cb(ok); };
  const tryOnce = (left) => {
    const r = http.get(URL_APP + '/api/health', { timeout: 1500 }, (res) => { res.resume(); finish(true); });
    r.on('timeout', () => { try { r.destroy(new Error('timeout')); } catch (e) { } }); // таймаут без уничтожения висел бы вечно
    r.on('error', () => {
      if (left <= 0) return finish(false);
      setTimeout(() => tryOnce(left - 1), 1000);
    });
  };
  tryOnce(n);
}

function pickPython() {
  const candidates = process.platform === 'win32' ? ['python', 'py'] : ['python3', 'python'];
  for (const c of candidates) {
    try {
      const r = spawnSync(c, ['-c', 'print(1)'], { timeout: 4000, windowsHide: true });
      if (r.status === 0) return c;
    } catch (e) { }
  }
  return '';
}

function stopVoice() {
  listening = false;
  voiceReady = false;
  if (voiceProc) {
    const p = voiceProc; // фикс: kill по сохранённой ссылке — раньше после null процесс мог остаться жить
    voiceProc = null;
    try { p.stdin.write('exit\n'); } catch (e) { }
    setTimeout(() => { try { p.kill(); } catch (e) { } }, 700);
  }
  if (tray) rebuildTray();
}

function startVoice() {
  if (voiceProc) stopVoice();
  const wake = readSetting('VOICE_WAKE') || 'лиора';
  const py = pickPython();
  if (!py) {
    listening = false;
    const n = new Notification({ title: 'Ліора — голос', body: 'Python не найден: голос работать не будет. Установи Python с python.org (галочка «Add to PATH») и включи диктовку заново.', icon: path.join(ROOT, 'public', 'icon-192.png') });
    n.show();
    rebuildTray();
    return;
  }
  voiceProc = spawn(py, [path.join(ROOT, 'tools', 'voice_worker.py'),
    '--api', URL_APP, '--token-file', TOKEN_FILE,
    '--wake', wake, '--model', 'small', '--device', 'cpu', '--always'], { cwd: ROOT, windowsHide: true });
  listening = true;
  let buf = '';
  voiceProc.stdout.on('data', (d) => {
    buf += String(d);
    let i;
    while ((i = buf.indexOf('\n')) >= 0) {
      const line = buf.slice(0, i).trim(); buf = buf.slice(i + 1);
      if (!line) continue;
      let ev = {};
      try { ev = JSON.parse(line); } catch (e) { continue; }
      if (ev.type === 'ready') voiceReady = true;
      if (ev.type === 'error') {
        const n = new Notification({ title: 'Ліора — голос', body: String(ev.message || 'ошибка голосового модуля').slice(0, 220), icon: path.join(ROOT, 'public', 'icon-192.png') });
        n.show();
      }
      if (ev.type === 'text') logLine('голос: ' + String(ev.text || '').slice(0, 80));
      if (ev.type === 'posted') postVoiceAnswer(ev);
    }
  });
  voiceProc.stderr.on('data', (d) => logLine('voice stderr: ' + String(d).slice(0, 200)));
  voiceProc.on('exit', () => { voiceProc = null; voiceReady = false; if (listening && !quitting) { listening = false; rebuildTray(); } });
  rebuildTray();
}

function postVoiceAnswer(ev) {
  const answer = String(ev.answer || '').slice(0, 220);
  if (answer) {
    const n = new Notification({ title: 'Ліора', body: answer, icon: path.join(ROOT, 'public', 'icon-192.png'), silent: false });
    n.on('click', () => showWindow());
    n.show();
  }
}

function rebuildTray() {
  if (!tray) return;
  const icon = nativeImage.createFromPath(path.join(ROOT, 'public', 'icon-192.png'));
  tray.setImage(icon);
  const auto = app.getLoginItemSettings().openAtLogin;
  tray.setContextMenu(Menu.buildFromTemplate([
    { label: 'Открыть Ліору', click: () => showWindow() },
    { type: 'separator' },
    { label: listening ? 'Голос: слушает (выключить)' : 'Голос: выключен (включить)', click: () => { if (listening) stopVoice(); else startVoice(); } },
    { label: 'Открыть папку памяти', click: () => { const p = memoryPath(); fs.mkdirSync(p, { recursive: true }); shell.openPath(p); } },
    { type: 'separator' },
    { label: 'Автозапуск с Windows', type: 'checkbox', checked: auto, click: (mi) => app.setLoginItemSettings({ openAtLogin: mi.checked, path: process.execPath }) },
    { type: 'separator' },
    { label: 'Выход', click: () => { quitting = true; app.quit(); } }
  ]));
  tray.setToolTip(listening ? 'Ліора — слушает микрофон' : 'Ліора');
}

function showWindow() {
  if (!win) createWindow();
  if (win.isMinimized()) win.restore();
  win.show();
  win.focus();
}

function createWindow() {
  win = new BrowserWindow({
    width: 1280, height: 820, minWidth: 700, minHeight: 500,
    title: 'Ліора',
    icon: path.join(ROOT, 'public', 'icon-512.png'),
    autoHideMenuBar: true,
    backgroundColor: '#101418',
    webPreferences: { contextIsolation: true, nodeIntegration: false }
  });
  win.loadURL(URL_APP);
  win.on('close', (e) => {
    if (!quitting) { e.preventDefault(); win.hide(); }
  });
}

const gotLock = app.requestSingleInstanceLock();
if (!gotLock) {
  app.quit();
} else {
  app.on('second-instance', () => showWindow());
  app.whenReady().then(() => {
    startServer();
    const icon = nativeImage.createFromPath(path.join(ROOT, 'public', 'icon-192.png'));
    tray = new Tray(icon);
    rebuildTray();
    waitForServer((ok) => {
      createWindow();
      if (!ok) logLine('сервер не поднялся за 60 с — окно может показать ошибку соединения');
      try { startVoice(); } catch (e) { logLine('голос не запустился: ' + e.message); }
    });
    try { globalShortcut.register('CommandOrControl+Shift+L', () => { if (listening) stopVoice(); else startVoice(); }); } catch (e) { }
  });
  app.on('window-all-closed', () => { /* живём в трее */ });
  app.on('before-quit', () => { quitting = true; try { globalShortcut.unregisterAll(); } catch (e) { } if (serverProc) { try { serverProc.kill(); } catch (e) { } } if (voiceProc) { try { voiceProc.stdin.write('exit\n'); } catch (e) { } setTimeout(() => { try { voiceProc.kill(); } catch (e) { } }, 500); } });
}
