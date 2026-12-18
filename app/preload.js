'use strict'
// The title strip's only way to the main process: named commands out, status in.
const { contextBridge, ipcRenderer } = require('electron')

contextBridge.exposeInMainWorld('shellApi', {
  send: (cmd) => ipcRenderer.send('shell', cmd),
  onStatus: (fn) => ipcRenderer.on('status', (_event, status) => fn(status)),
})
