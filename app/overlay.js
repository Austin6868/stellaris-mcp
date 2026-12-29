'use strict'
for (const button of document.querySelectorAll('button[data-cmd]')) {
  button.addEventListener('click', () => window.shellApi.send(button.dataset.cmd))
}
// Same mute state as the strip's button: hidden while the game has no audio session.
window.shellApi.onStatus((status) => {
  const mute = document.getElementById('mute')
  mute.hidden = !status.game || status.muted === null
  mute.className = status.muted ? 'icon active' : 'icon'
  mute.title = status.muted ? 'The game is muted - click to unmute it' : 'Mute the game in the Windows volume mixer'
  mute.setAttribute('aria-label', status.muted ? 'Unmute game' : 'Mute game')
  mute.setAttribute('aria-pressed', String(Boolean(status.muted)))
})
