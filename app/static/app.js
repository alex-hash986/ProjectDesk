const toast = document.querySelector('[role=alert]');
let timer;
document.body.addEventListener('htmx:configRequest', ({detail:d}) => {
  if (d.target.id !== 'decisions' || d.verb !== 'post') return;
  const payload = JSON.stringify([d.parameters.mid, d.parameters.text]);
  if (d.elt.dataset.payload !== payload) {
    d.elt.dataset.operation = crypto.randomUUID();
    d.elt.dataset.payload = payload;
  }
  d.parameters.op_id = d.elt.dataset.operation;
});
document.body.addEventListener('htmx:responseError', ({detail}) => {
  if (detail.target.id === 'focus-bar' && detail.xhr.status === 404 &&
      detail.elt.getAttribute('hx-post')?.endsWith('/focus/refresh') &&
      detail.xhr.responseText.includes('"Not Found"')) {
    const status = detail.target.querySelector('[role=status]');
    status.textContent = 'Перезапустите сервер ProjectDesk и обновите страницу';
    status.hidden = false;
    return;
  }
  if (detail.target.id === 'assistant') {
    const error = document.getElementById('assistant-error');
    error.textContent = detail.xhr.responseText;
    error.hidden = false;
    return;
  }
  toast.textContent = detail.xhr.responseText;
  toast.hidden = false;
  clearTimeout(timer);
  timer = setTimeout(() => toast.hidden = true, 6000);
});
document.body.addEventListener('htmx:afterRequest', ({detail:d}) => {
  if (!d.successful) return;
  if (d.target.id === 'decisions') delete d.elt.dataset.payload;
  if (d.target.id === 'chat' && d.elt.closest('#chat-compose')) {
    const input = document.querySelector('#chat-compose textarea');
    if (input.value === d.requestConfig.parameters.text) input.value = '';
    d.target.scrollTop = 0;
    return;
  }
  if (d.elt.matches('form')) {
    if (d.target.id === 'assistant' && d.requestConfig.parameters.action !== 'codex') {
      document.getElementById('assistant-error').hidden = true;
    }
    const sent = d.requestConfig.parameters;
    if (sent.action !== 'codex' &&
        (d.target.id !== 'assistant' || d.elt.elements.namedItem('text').value === sent.text)) {
      d.elt.reset();
    }
    d.target.scrollTop = 0;
  }
  if (d.target.id === 'decisions') d.target.scrollTop = d.target.scrollHeight;
});
