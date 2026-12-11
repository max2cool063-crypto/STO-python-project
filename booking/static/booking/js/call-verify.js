(() => {
  const form = document.getElementById('call-verification');
  const checkButton = document.getElementById('check-call');
  if (!form || !checkButton || !window.fetch) return;

  const message = document.getElementById('call-status');
  const restartButton = document.getElementById('restart-call');
  const pollDelay = 9000;
  let timer;
  let checking = false;
  let stopped = false;
  let lastCheck = 0;

  function schedule(delay) {
    clearTimeout(timer);
    if (!stopped && !checking && !document.hidden) timer = setTimeout(check, delay);
  }

  function resume() {
    schedule(Math.max(0, pollDelay - (Date.now() - lastCheck)));
  }

  async function check() {
    clearTimeout(timer);
    if (stopped || checking || document.hidden) return;
    checking = true;
    lastCheck = Date.now();
    checkButton.disabled = restartButton.disabled = true;
    try {
      const data = new FormData(form);
      data.set('action', 'check');
      const response = await fetch(form.getAttribute('action'), {
        method: 'POST', credentials: 'same-origin', headers: {Accept: 'application/json'},
        body: data, cache: 'no-store', redirect: 'error',
      });
      const result = await response.json();
      if (result.redirect_url) {
        const destination = new URL(result.redirect_url, window.location.href);
        if (destination.origin !== window.location.origin || destination.pathname === window.location.pathname) {
          throw new Error('Invalid destination');
        }
        stopped = true;
        window.location.replace(destination.href);
      } else if (result.status === 'expired' || result.status === 'invalid') {
        stopped = true;
        document.getElementById('call-destinations').hidden = true;
        document.getElementById('check-call-action').remove();
        message.textContent = 'Эта проверка завершена. Запросите номер заново.';
      } else if (result.status === 'pending') {
        message.textContent = 'Ожидаем звонок. После звонка страница проверит результат автоматически.';
      } else {
        throw new Error('Status unavailable');
      }
    } catch {
      message.textContent = 'Не удалось получить результат. Проверим ещё раз через несколько секунд.';
    } finally {
      checking = false;
      checkButton.disabled = restartButton.disabled = false;
      schedule(pollDelay);
    }
  }

  form.addEventListener('submit', event => {
    if (event.submitter === restartButton) {
      stopped = true;
      clearTimeout(timer);
      return;
    }
    event.preventDefault();
    check();
  });
  document.addEventListener('visibilitychange', resume);
  window.addEventListener('focus', resume);
  window.addEventListener('pageshow', event => { if (event.persisted) resume(); });
  schedule(pollDelay);
})();
