function bindPlateInput(input) {
  const letters = {
    A: 'А', B: 'В', E: 'Е', K: 'К', M: 'М', H: 'Н',
    O: 'О', P: 'Р', C: 'С', T: 'Т', Y: 'У', X: 'Х',
  };

  function normalize(value) {
    return value.toUpperCase()
      .replace(/[A-Z]/g, letter => letters[letter] || '')
      .replace(/[^АВЕКМНОРСТУХ0-9]/g, '')
      .slice(0, 9);
  }

  input.addEventListener('input', () => {
    const value = normalize(input.value);
    if (value === input.value) return;
    const cursor = normalize(input.value.slice(0, input.selectionStart)).length;
    input.value = value;
    input.setSelectionRange(cursor, cursor);
  });

  // Native paste applies maxlength before the input event, counting spaces and dashes.
  input.addEventListener('paste', event => {
    const text = event.clipboardData?.getData('text/plain');
    if (!text) return;
    event.preventDefault();
    const {selectionStart: start, selectionEnd: end} = input;
    const available = 9 - (input.value.length - (end - start));
    const insert = normalize(text).slice(0, Math.max(0, available));
    if (!insert) return;
    input.setRangeText(insert, start, end, 'end');
    input.dispatchEvent(new Event('input', {bubbles: true}));
  });
}
