'use strict'
// Shell app: ONE frameless window that is the chat column. The game is not embedded (a parent / owner link would
// tie its input queue to ours, so a stalled game would freeze typing): tools/window_dock.py glues the game's own
// window to the left edge of this one, hides it when this one is minimised and hands it back when this one closes.
// Nothing here activates the game window or resizes it.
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

app.setPath('userData', DATA)

let win = null
let view = null
let dock = null
let launchingUntil = 0
let gameRunning = false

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
  win.webContents.send('status', { game: gameRunning, launching, dock: Boolean(dock) })
}

function pollGame() {
  execFile('tasklist', ['/FI', 'IMAGENAME eq stellaris.exe', '/FO', 'CSV', '/NH'], { windowsHide: true },
    (_err, stdout) => {
      gameRunning = /stellaris\.exe/i.test(stdout || '')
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
  chat.loadURL(readState().url || CHAT_URL)
  if (process.env.STELLARIS_SHELL_DEVTOOLS) chat.openDevTools({ mode: 'detach' })

  win.once('ready-to-show', () => {
    if (process.env.STELLARIS_SHELL_INACTIVE) win.showInactive()   // tests: do not take the keyboard
    else win.show()
    startDock()
    pollGame()
  })
  win.on('closed', () => {
    win = view = null                            // the dock sees the window go, releases the game and exits
  })
}

ipcMain.on('shell', (event, cmd) => {
  if (!win || event.sender !== win.webContents || !view) return
  const chat = view.webContents
  if (cmd === 'launch') launchGame()
  else if (cmd === 'dock') startDock()
  else if (cmd === 'back') chat.navigationHistory.canGoBack() && chat.navigationHistory.goBack()
  else if (cmd === 'home') chat.loadURL(CHAT_URL)
  else if (cmd === 'reload') chat.reload()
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
  })
  app.on('window-all-closed', () => app.quit())
}
