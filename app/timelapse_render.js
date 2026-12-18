'use strict';
// Timelapse renderer: PNG frames (tools/timelapse.py record) -> a video and a GIF, in a hidden Electron window.
//   electron.exe app/timelapse_render.js --frames DIR --out FILE.mp4|FILE.webm [--gif FILE.gif] [--fps 12]
//                [--gif-width 480] [--gif-fps 8] [--no-caption]
// The work happens in timelapse_page.js. This process only parses the arguments, owns a throw-away profile
// (it must not share ~/.stellaris_mcp/shell with the shell app and is not blocked by it), blocks every request
// that is not a local file, and turns the page's verdict into the exit code (0 only when all self-checks pass).
const { app, BrowserWindow, dialog, ipcMain, session } = require('electron');
const fs = require('fs');
const os = require('os');
const path = require('path');

// A crash must never open an error dialog (it would take the foreground from the user): log and exit non-zero.
dialog.showErrorBox = () => {};
const die = (e) => {
  process.stderr.write(`timelapse render: ${e && e.stack ? e.stack : e}\n`);
  process.exit(1);
};
process.on('uncaughtException', die);
process.on('unhandledRejection', die);

function parseArgs(argv) {
  const o = { frames: null, out: null, gif: null, fps: 12, gifWidth: 480, gifFps: 8, caption: true };
  for (let i = 0; i < argv.length; i++) {
    const a = argv[i];
    const val = () => argv[++i];
    if (a === '--frames') o.frames = val();
    else if (a === '--out') o.out = val();
    else if (a === '--gif') o.gif = val();
    else if (a === '--fps') o.fps = Number(val());
    else if (a === '--gif-width') o.gifWidth = Number(val());
    else if (a === '--gif-fps') o.gifFps = Number(val());
    else if (a === '--no-caption') o.caption = false;
  }
  return o;
}

const opts = parseArgs(process.argv.slice(2));
const problems = [];
if (!opts.frames || !fs.existsSync(opts.frames)) problems.push('--frames DIR is missing or does not exist');
if (!opts.out) problems.push('--out FILE is missing');
if (!(opts.fps > 0 && opts.gifFps > 0 && opts.gifWidth > 0)) problems.push('--fps, --gif-fps and --gif-width must be positive');
if (problems.length) {
  console.error('timelapse_render: ' + problems.join('; '));
  process.exit(2);
}

const profile = fs.mkdtempSync(path.join(os.tmpdir(), 'stellaris_timelapse_'));
app.setPath('userData', profile);
app.commandLine.appendSwitch('autoplay-policy', 'no-user-gesture-required');

let finished = false;
function finish(code) {
  if (finished) return;
  finished = true;
  app.exit(code);
  try { fs.rmSync(profile, { recursive: true, force: true }); } catch (e) { /* locked until the process is gone */ }
}

ipcMain.on('tl-log', (_e, line) => console.log(line));
ipcMain.on('tl-done', (_e, ok, message) => {
  if (message) (ok ? console.log : console.error)(message);
  finish(ok ? 0 : 1);
});

app.whenReady().then(() => {
  session.defaultSession.webRequest.onBeforeRequest((details, cb) => {
    cb({ cancel: !/^(file|blob|data|devtools):/i.test(details.url) });
  });
  const win = new BrowserWindow({
    show: false,
    width: 1280,
    height: 720,
    webPreferences: { nodeIntegration: true, contextIsolation: false, backgroundThrottling: false, webSecurity: true },
  });
  win.webContents.on('render-process-gone', (_e, d) => { console.error('renderer gone: ' + d.reason); finish(1); });
  win.webContents.on('console-message', (e) => {
    if (e.level === 'error') console.error('page: ' + e.message);
  });
  win.loadFile(path.join(__dirname, 'timelapse_render.html'), { hash: encodeURIComponent(JSON.stringify(opts)) });
  const frames = fs.readdirSync(opts.frames).filter((f) => /\.png$/i.test(f)).length;
  setTimeout(() => { console.error('timelapse_render: timed out'); finish(1); },
    (600 + frames * (2 / opts.fps + 1)) * 1000).unref();
});
