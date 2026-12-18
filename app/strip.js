'use strict'
for (const button of document.querySelectorAll('button[data-cmd]')) {
  button.addEventListener('click', () => window.shellApi.send(button.dataset.cmd))
}
window.shellApi.onStatus((status) => {
  document.getElementById('dot').className = status.game ? 'on' : 'off'
  document.getElementById('state').textContent =
    status.launching ? 'Starting the game…' : status.game ? 'Game running' : 'Game not running'
  document.getElementById('launch').hidden = status.game || status.launching
  document.getElementById('dock').hidden = status.dock || !status.game
})
