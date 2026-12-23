const toast = document.querySelector('[role=alert]');
let latestIncoming;
document.body.addEventListener('htmx:afterSwap', ({detail}) => {
  if (detail.target.id !== 'chat') return;
  const incoming = detail.target.querySelector('[name=revision]')?.dataset.incoming;
  if (latestIncoming !== undefined && incoming !== latestIncoming) {
    htmx.trigger('#files', 'refreshFiles');
  }
  latestIncoming = incoming;
});

const copyGemini = document.getElementById('copy-gemini');
const copyResult = document.getElementById('copy-result');
let copyTimer;

async function copyText(text) {
  try {
    await navigator.clipboard.writeText(text);
  } catch {
    const previous = document.activeElement;
    const area = document.createElement('textarea');
    area.value = text;
    area.readOnly = true;
    area.style.cssText = 'position:fixed;left:-9999px;top:0';
    document.body.append(area);
    try {
      area.select();
      if (!document.execCommand('copy')) throw new Error('Буфер обмена недоступен');
    } finally {
      area.remove();
      previous?.focus({preventScroll:true});
    }
  }
}

copyGemini.addEventListener('click', async () => {
  copyGemini.disabled = true;
  clearTimeout(copyTimer);
  copyResult.hidden = true;
  try {
    const response = await fetch(copyGemini.dataset.url, {cache:'no-store'});
    if (!response.ok) throw new Error('Контекст недоступен');
    await copyText(await response.text());
    copyResult.classList.remove('error');
    copyResult.textContent = 'Скопировано для Gemini';
    copyTimer = setTimeout(() => copyResult.hidden = true, 2500);
  } catch {
    copyResult.classList.add('error');
    copyResult.textContent = 'Не удалось скопировать контекст. Проверьте доступ к файлам и буферу обмена.';
  } finally {
    copyResult.hidden = false;
    copyGemini.disabled = false;
  }
});

document.body.addEventListener('change', ({target}) => {
  if (target.matches('.save-link select')) {
    target.form.querySelector('button').textContent = 'В ссылки';
  }
});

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
  if (d.target.id === 'links' && d.elt.matches('.save-link')) {
    d.elt.querySelector('button').textContent = 'Сохранено';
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
