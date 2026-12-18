'use strict'
for (const button of document.querySelectorAll('button[data-cmd]')) {
  button.addEventListener('click', () => window.shellApi.send(button.dataset.cmd))
}
window.shellApi.onStatus((status) => {
  const state = status.launching ? 'starting' : status.game ? 'on' : 'off'
  document.getElementById('dot').className = state
  document.getElementById('pill').className = state
  document.getElementById('state').textContent =
    status.launching ? 'Starting the game…' : status.game ? 'Game running' : 'Game not running'
  document.getElementById('launch').hidden = status.game || status.launching
  document.getElementById('dock').hidden = status.dock || !status.game
  document.getElementById('lock').hidden = status.locked || !status.game || !status.dock
  const mute = document.getElementById('mute')
  mute.hidden = !status.game || status.muted === null
  mute.className = status.muted ? 'icon active' : 'icon'
  mute.title = status.muted ? 'The game is muted - click to unmute it' : 'Mute the game in the Windows volume mixer'
  mute.setAttribute('aria-label', status.muted ? 'Unmute game' : 'Mute game')
  mute.setAttribute('aria-pressed', String(Boolean(status.muted)))
})
