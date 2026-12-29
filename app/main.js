'use strict'
// Shell app: ONE frameless window that is the chat column. The game is not embedded (a parent / owner link would
// tie its input queue to ours, so a stalled game would freeze typing): tools/window_dock.py glues the game's own
// window to the left edge of this one, hides it when this one is minimised and hands it back when this one closes.
// Nothing here activates the game window or resizes it.
// While the minister plays, a transparent window of ours (the lock overlay) lies on the game and takes the user's
// clicks; it cannot take the keyboard. The minister's own input is posted to the game window and is not affected.
const { app, BrowserWindow, Menu, WebContentsView, ipcMain, screen, shell } = require('electron')
const { execFile, spawn, spawnSync } = require('node:child_process')
const fs = require('node:fs')
const os = require('node:os')
const path = require('node:path')

const TITLE = 'Stellaris Minister'               // tools/window_layout.py finds the window by this title
const STRIP = 34                                 // height of the title strip in index.html
const CHAT_URL = process.env.STELLARIS_CHAT_URL || 'https://claude.ai/code'
const INSIDE = ['claude.ai', 'claude.com', 'anthropic.com', 'accounts.google.com']   // pop-ups that stay in the app
const REPO = path.resolve(__dirname, '..')
const DATA = path.join(os.homedir(), '.stellaris_mcp', 'shell')     // sign-in cookies live here, outside the repo
const STATE_FILE = path.join(DATA, 'state.json')
// tools/window_dock.py writes here what the game window does ({mode, game: [l, t, r, b] in screen pixels})
const DOCK_STATE = path.join(process.env.STELLARIS_MCP_STATE ||
  path.join(process.env.LOCALAPPDATA || os.homedir(), 'stellaris_mcp'), 'dock_state.json')
const ONLY_SESSIONS = ['Prime Minister', 'Tooling']   // the chat's session list shows these and nothing else

app.setPath('userData', DATA)

let win = null
let view = null
let dock = null
let launchingUntil = 0
let gameRunning = false
let overlay = null
let locked = true                                // the user's mouse is kept off the game until "Take control"
let overlayRect = ''
let muted = null                                 // null = the game has no audio session (yet)

/** The repo's venv; from a git worktree that is the main checkout's, a few folders up. */
function python(windowless) {
  const exe = windowless ? 'pythonw.exe' : 'python.exe'
  for (let dir = REPO, i = 0; i < 6; i++, dir = path.dirname(dir)) {
    const found = path.join(dir, '.venv', 'Scripts', exe)
    if (fs.existsSync(found)) return found
  }
  return exe
}

function tool(name) {
  return path.join(REPO, 'tools', name)
}

/** Where the chat column goes, in screen pixels: what the game leaves free of the work area. */
function chatRect() {
  try {
    const out = spawnSync(python(false), [tool('window_dock.py'), '--plan'],
      { cwd: REPO, encoding: 'utf8', windowsHide: true, timeout: 15000 })
    const [left, top, right, bottom] = JSON.parse(out.stdout).chat
    if (right - left >= 400) return screen.screenToDipRect(null, { x: left, y: top, width: right - left, height: bottom - top })
  } catch (err) {
    console.error('layout plan failed:', err.message)
  }
  const area = screen.getPrimaryDisplay().workArea               // no plan: the right 40 % of the screen
  const width = Math.round(area.width * 0.4)
  return { x: area.x + area.width - width, y: area.y, width, height: area.height }
}

function readState() {
  try {
    return JSON.parse(fs.readFileSync(STATE_FILE, 'utf8'))
  } catch {
    return {}
  }
}

function host(url) {
  try {
    return new URL(url).hostname
  } catch {
    return ''
  }
}

function inside(url) {
  const h = host(url)
  return INSIDE.some((d) => h === d || h.endsWith('.' + d))
}

/** Reopen on the page the user was on (the minister's session), not on the session list. */
function rememberUrl(url) {
  if (host(url) !== 'claude.ai' || !new URL(url).pathname.startsWith('/code')) return
  fs.mkdirSync(DATA, { recursive: true })
  fs.writeFileSync(STATE_FILE, JSON.stringify({ url }))
}

function layout() {
  if (!win || !view) return
  const { width, height } = win.getContentBounds()
  view.setBounds({ x: 0, y: STRIP, width, height: Math.max(0, height - STRIP) })
}

function startDock() {
  if (dock || !win) return
  const hwnd = win.getNativeWindowHandle().readBigUInt64LE(0).toString()
  dock = spawn(python(true), [tool('window_dock.py'), '--chat-hwnd', hwnd],
    { cwd: REPO, stdio: 'ignore', windowsHide: true })
  dock.on('error', (err) => console.error('dock:', err.message))
  // the camera watcher frames the empire while nobody is at the game; launch_game.py starts it too, but not when the
  // game was already running as this app opened. A second watcher exits by itself.
  spawn(python(true), [tool('camera_home.py'), '--watch'],
    { cwd: REPO, detached: true, stdio: 'ignore', windowsHide: true }).on('error', () => {}).unref()
  dock.on('exit', () => {
    dock = null
    sendStatus()
  })
  sendStatus()
}

function launchGame() {
  if (gameRunning || Date.now() < launchingUntil) return
  launchingUntil = Date.now() + 60000
  spawn(python(true), [tool('launch_game.py')], { cwd: REPO, detached: true, stdio: 'ignore', windowsHide: true }).unref()
  sendStatus()
}

function sendStatus() {
  if (!win || win.isDestroyed()) return
  const launching = !gameRunning && Date.now() < launchingUntil
  const status = { game: gameRunning, launching, dock: Boolean(dock), locked, muted }
  win.webContents.send('status', status)
  if (overlay && !overlay.isDestroyed()) overlay.webContents.send('status', status)   // its mute button
}

function readDockState() {
  try {
    return JSON.parse(fs.readFileSync(DOCK_STATE, 'utf8'))
  } catch {
    return {}
  }
}

/** Lay the lock overlay exactly on the docked game, or take it away (unlocked, game hidden, moved or gone). */
function placeOverlay() {
  if (!overlay || overlay.isDestroyed() || !win) return
  const state = locked && dock && gameRunning && !win.isMinimized() ? readDockState() : {}
  const game = state.mode === 'docked' && Array.isArray(state.game) ? state.game : null
  if (!game) {
    if (overlay.isVisible()) overlay.hide()
    overlayRect = ''
    return
  }
  if (overlayRect !== game.join()) {
    const [left, top, right, bottom] = game
    overlay.setBounds(screen.screenToDipRect(null, { x: left, y: top, width: right - left, height: bottom - top }))
    overlayRect = game.join()
  }
  if (!overlay.isVisible()) {
    overlay.showInactive()
    overlay.moveTop()                            // above the game; moveTop does not activate
  }
}

function setLocked(value) {
  locked = value
  placeOverlay()
  sendStatus()
}

function audio(action) {
  execFile(python(false), [tool('game_audio.py'), action], { cwd: REPO, windowsHide: true, timeout: 10000 },
    (_err, stdout) => {
      try {
        const result = JSON.parse(stdout)
        muted = result.found ? Boolean(result.muted) : null
      } catch {
        muted = null
      }
      sendStatus()
    })
}

/** Keep the chat's session list to the two sessions of this project (text match on the list's links). */
function filterSessions(chat) {
  const names = JSON.stringify(ONLY_SESSIONS)
  chat.executeJavaScript(`(() => {
    if (window.__shellFilter) return
    const names = ${names}
    const apply = () => {
      for (const link of document.querySelectorAll('a[href^="/code/session_"]')) {
        const text = link.textContent || ''
        const keep = names.some((name) => text.includes(name))
        const row = link.closest('li') || link
        if (row.dataset.shellHidden !== String(!keep)) {
          row.dataset.shellHidden = String(!keep)
          row.style.display = keep ? '' : 'none'
        }
      }
    }
    window.__shellFilter = new MutationObserver(apply)
    window.__shellFilter.observe(document.documentElement, { childList: true, subtree: true })
    apply()
  })()`).catch((err) => console.error('session filter:', err.message))
}

/**
 * Quieter sidebar in the chat page: no navigation entries or section headings around the session rows, bigger rows,
 * an accent bar on the open one. The page is not ours and may change: every selector is by href / aria-label / data
 * attribute (never a generated class), and a selector that matches nothing leaves the page as it was. Nothing that
 * operates a session is hidden (composer, model picker, prompts, stop button, the sidebar toggle). CSS only.
 */
function styleChat(chat) {
  const css = `
/* hide navigation clutter: fail open, selectors by href / aria-label; the page is not ours */
aside[aria-label="Sidebar"] li:has(> a[href="/code"]),
aside[aria-label="Sidebar"] li:has(> button > span kbd),
aside[aria-label="Sidebar"] li:has(> a[href^="/code/projects"]),
aside[aria-label="Sidebar"] li:has(> a[href^="/code/sessions?"]),
aside[aria-label="Sidebar"] li:has(> a[href="/plugins"]),
aside[aria-label="Sidebar"] button[aria-label="More navigation items"],
aside[aria-label="Sidebar"] [data-sidebar-group-label]:has(button[aria-expanded="true"]) { display: none !important; }
aside[aria-label="Sidebar"] [data-testid="sidebar-recents"]:not(:has(li:not([data-shell-hidden="true"]) a[href^="/code/session_"])) { display: none !important; }
/* the two session rows */
aside[aria-label="Sidebar"] li:has(> a[href^="/code/session_"]):not([data-shell-hidden="true"]) {
  min-height: 46px; border-radius: 8px; margin: 2px 0; font-size: 15px; font-weight: 500;
  box-shadow: inset 3px 0 0 transparent; transition: background-color .12s, box-shadow .12s;
}
aside[aria-label="Sidebar"] li:has(> a[href^="/code/session_"]):not([data-shell-hidden="true"]) > a { min-height: 46px; align-items: center; }
aside[aria-label="Sidebar"] li:has(> a[href^="/code/session_"][aria-current="page"]) {
  box-shadow: inset 3px 0 0 #6aa3ff; background-color: rgba(106, 163, 255, 0.10);
}
`
  chat.insertCSS(css).catch((err) => console.error('chat style:', err.message))
}

/** Run a script file in the chat page and write what it returns beside it. */
function runProbe(chat, file) {
  let code
  try { code = fs.readFileSync(file, 'utf8') } catch { return }
  chat.executeJavaScript(code)
    .then((result) => fs.writeFileSync(file + '.out.json', JSON.stringify(result === undefined ? null : result, null, 1)))
    .catch((err) => fs.writeFileSync(file + '.out.json', JSON.stringify({ error: err.message })))
}

/**
 * Development only (nothing here runs unless one of the two variables is set).
 * STELLARIS_SHELL_PROBE = a script file: run once in the chat page after it loaded (to learn the page).
 * STELLARIS_SHELL_DEV = a folder: probe.js in it is run in the chat page every time it is saved, and saving a file
 * named "reload" there reloads the strip and the lock overlay, so styles can be tried without restarting the app.
 */
function probe(chat) {
  const file = process.env.STELLARIS_SHELL_PROBE
  if (file) setTimeout(() => runProbe(chat, file), Number(process.env.STELLARIS_SHELL_PROBE_DELAY || 9000))
  const dev = process.env.STELLARIS_SHELL_DEV
  if (!dev) return
  fs.watchFile(path.join(dev, 'probe.js'), { interval: 400 }, (now) => now.mtimeMs && runProbe(chat, path.join(dev, 'probe.js')))
  fs.watchFile(path.join(dev, 'reload'), { interval: 400 }, (now) => {
    if (!now.mtimeMs) return
    if (win && !win.isDestroyed()) win.webContents.reloadIgnoringCache()
    if (overlay && !overlay.isDestroyed()) overlay.webContents.reloadIgnoringCache()
  })
}

function pollGame() {
  execFile('tasklist', ['/FI', 'IMAGENAME eq stellaris.exe', '/FO', 'CSV', '/NH'], { windowsHide: true },
    (_err, stdout) => {
      const running = /stellaris\.exe/i.test(stdout || '')
      if (running && (!gameRunning || muted === null)) audio('status')
      if (!running) muted = null
      gameRunning = running
      sendStatus()
    })
}

function createWindow() {
  win = new BrowserWindow({
    ...chatRect(),
    title: TITLE,
    frame: false,
    thickFrame: false,                           // no shadow, rounding or resize border: it sits flush against the game
    resizable: false,
    maximizable: false,
    fullscreenable: false,
    show: false,
    backgroundColor: '#14161a',
    webPreferences: { preload: path.join(__dirname, 'preload.js'), contextIsolation: true, sandbox: true },
  })
  win.on('page-title-updated', (event) => event.preventDefault())
  win.webContents.on('will-navigate', (event) => event.preventDefault())
  win.webContents.setWindowOpenHandler(() => ({ action: 'deny' }))
  win.loadFile(path.join(__dirname, 'index.html'))

  view = new WebContentsView({ webPreferences: { partition: 'persist:claude', contextIsolation: true, sandbox: true } })
  win.contentView.addChildView(view)
  layout()
  win.on('resize', layout)
  const chat = view.webContents
  chat.setWindowOpenHandler(({ url }) => {
    if (inside(url)) return { action: 'allow' }                    // sign-in pop-ups
    if (/^https?:\/\//i.test(url)) shell.openExternal(url)         // everything else: the user's own browser
    return { action: 'deny' }
  })
  chat.on('did-navigate', (_event, url, code) => {
    console.log('chat:', code, url.split('?')[0])
    rememberUrl(url)
  })
  chat.on('did-fail-load', (_event, code, text, url, isMainFrame) => isMainFrame && console.log('chat failed:', code, text))
  chat.on('did-navigate-in-page', (_event, url, isMainFrame) => isMainFrame && rememberUrl(url))
  chat.on('dom-ready', () => {
    if (host(chat.getURL()) !== 'claude.ai') return
    filterSessions(chat)
    styleChat(chat)
  })
  chat.once('did-finish-load', () => probe(chat))
  chat.loadURL(readState().url || CHAT_URL)
  if (process.env.STELLARIS_SHELL_DEVTOOLS) chat.openDevTools({ mode: 'detach' })

  overlay = new BrowserWindow({
    parent: win,                                 // stays above the chat column and goes away with it
    transparent: true,
    frame: false,
    thickFrame: false,
    hasShadow: false,
    focusable: false,                            // a click on it never takes the keyboard from the chat
    skipTaskbar: true,
    resizable: false,
    movable: false,
    minimizable: false,
    maximizable: false,
    fullscreenable: false,
    show: false,
    webPreferences: { preload: path.join(__dirname, 'preload.js'), contextIsolation: true, sandbox: true },
  })
  overlay.webContents.on('will-navigate', (event) => event.preventDefault())
  overlay.webContents.setWindowOpenHandler(() => ({ action: 'deny' }))
  overlay.webContents.on('did-finish-load', sendStatus)   // the mute button's state, also after a reload
  overlay.loadFile(path.join(__dirname, 'overlay.html'))
  win.on('focus', () => locked || setLocked(true))   // back in the chat: the game is locked again

  win.once('ready-to-show', () => {
    if (process.env.STELLARIS_SHELL_INACTIVE) win.showInactive()   // tests: do not take the keyboard
    else win.show()
    startDock()
    pollGame()
  })
  win.on('closed', () => {
    win = view = overlay = null                  // the dock sees the window go, releases the game and exits
  })
}

ipcMain.on('shell', (event, cmd) => {
  if (overlay && !overlay.isDestroyed() && event.sender === overlay.webContents) {
    if (cmd === 'unlock') setLocked(false)       // the overlay has these two commands
    else if (cmd === 'mute') audio('toggle')
    return
  }
  if (!win || event.sender !== win.webContents || !view) return
  const chat = view.webContents
  if (cmd === 'launch') launchGame()
  else if (cmd === 'dock') startDock()
  else if (cmd === 'back') chat.navigationHistory.canGoBack() && chat.navigationHistory.goBack()
  else if (cmd === 'home') chat.loadURL(CHAT_URL)
  else if (cmd === 'reload') chat.reload()
  else if (cmd === 'lock') setLocked(true)
  else if (cmd === 'mute') audio('toggle')
  else if (cmd === 'min') win.minimize()
  else if (cmd === 'close') win.close()
})

if (!app.requestSingleInstanceLock()) {
  app.quit()
} else {
  app.on('second-instance', () => {
    if (!win) return
    if (win.isMinimized()) win.restore()
    win.focus()
  })
  app.whenReady().then(() => {
    Menu.setApplicationMenu(null)                // no Ctrl+W / Ctrl+R accelerators while typing in the chat
    createWindow()
    setInterval(pollGame, 4000)
    setInterval(placeOverlay, 200)
  })
  app.on('window-all-closed', () => app.quit())
}
