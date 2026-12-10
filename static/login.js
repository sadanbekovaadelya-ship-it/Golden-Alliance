const $ = (id) => document.getElementById(id);

function setBusy(busy) {
  $('submit').disabled = busy;
  $('submit').classList.toggle('spin', busy);
  $('submit').querySelector('.ico').hidden = !busy;
  $('btntext').textContent = busy ? 'Входим…' : 'Войти';
}

function showError(text) {
  $('error').textContent = text;
  $('error').hidden = !text;
}

$('form').addEventListener('submit', async (e) => {
  e.preventDefault();
  const login = $('login').value.trim(), password = $('password').value;
  if (!login || !password) { showError('Введите логин и пароль'); return; }
  showError('');
  setBusy(true);
  try {
    const r = await fetch('/api/login', {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ login, password }),
    });
    const j = await r.json().catch(() => ({}));
    if (r.ok) { location.replace('/'); return; }
    showError(j.error || 'Не удалось войти');
    $('password').value = ''; $('password').focus();
  } catch {
    showError('Нет связи с сервером. Попробуйте ещё раз.');
  }
  setBusy(false);
});
