(() => {
  function formatMobile(value) {
    const raw = value.trim();
    if (!/^\+?[0-9()\s-]+$/.test(raw)) return '';
    const digits = raw.replace(/\D/g, '');
    if (raw.startsWith('+') && !/^79\d{9}$/.test(digits)) return '';
    const parts = digits.match(/^(?:[78])?(9\d{2})(\d{3})(\d{2})(\d{2})$/);
    return parts ? `+7 ${parts[1]} ${parts[2]}-${parts[3]}-${parts[4]}` : '';
  }

  document.querySelectorAll('[data-auth-phone]').forEach(input => {
    input.addEventListener('blur', () => {
      const phone = formatMobile(input.value);
      if (phone) input.value = phone;
    });
  });

  // A staff username can consist entirely of digits. Preserve exactly what was entered.
  const preview = document.getElementById('login-phone-preview');
  if (preview) {
    const login = document.getElementById(preview.getAttribute('for'));
    login.addEventListener('blur', () => {
      const phone = formatMobile(login.value);
      preview.textContent = phone ? `Номер для входа ${phone}` : '';
    });
    login.addEventListener('input', () => { preview.textContent = ''; });
  }
})();
