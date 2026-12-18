'use strict'
for (const button of document.querySelectorAll('button[data-cmd]')) {
  button.addEventListener('click', () => window.shellApi.send(button.dataset.cmd))
}
