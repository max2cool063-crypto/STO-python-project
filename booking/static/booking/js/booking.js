(function () {
  'use strict';

  const dateField = document.getElementById('date');
  const carField = document.getElementById('car-select');
  const slotsContainer = document.getElementById('slots');
  const slotsCount = document.getElementById('slots-count');
  const form = document.getElementById('booking-form');
  const startField = document.getElementById('start');
  const endField = document.getElementById('end');
  const submitButton = document.getElementById('submit-btn');
  const selectedInfo = document.getElementById('selected-slot-info');
  const slotDisplay = document.getElementById('slot-display');
  const carStep = document.getElementById('step-car');
  const confirmStep = document.getElementById('step-confirm');

  let latestRequest = 0;
  let preferredStart = '';

  function showSelection(slot) {
    startField.value = slot ? slot.start : '';
    endField.value = slot ? slot.end : '';
    selectedInfo.style.display = slot ? 'flex' : 'none';
    submitButton.disabled = !(slot && carField.value);
    carStep.classList.toggle('is-active', Boolean(slot));
    confirmStep.classList.toggle('is-active', !submitButton.disabled);

    if (slot) {
      form.style.display = 'block';
      // The API returns station-local times. Keep that calendar day in every browser timezone.
      const day = new Date(slot.start.slice(0, 10) + 'T00:00:00Z').toLocaleDateString('ru-RU', {
        weekday: 'long', day: 'numeric', month: 'long', timeZone: 'UTC',
      });
      slotDisplay.textContent = day + ', ' + slot.start.slice(11, 16) + ' – ' + slot.end.slice(11, 16);
    }
  }

  async function loadSlots() {
    const request = ++latestRequest;
    const day = dateField.value;
    showSelection(null);
    slotsCount.textContent = '';
    if (!day) {
      slotsContainer.innerHTML = '<span class="booking-empty-slots">Выберите дату визита.</span>';
      return;
    }

    slotsContainer.innerHTML = '<span class="booking-loading">Загрузка доступных слотов…</span>';
    const params = new URLSearchParams({date: day});
    if (carField.value) params.set('car', carField.value);

    let slots;
    try {
      const response = await fetch('/api/station/' + STATION_ID + '/slots/?' + params);
      if (!response.ok) throw new Error('Slot request failed');
      const data = await response.json();
      if (!Array.isArray(data.slots)) throw new Error('Invalid slot response');
      slots = data.slots;
    } catch {
      if (request === latestRequest) {
        slotsContainer.innerHTML = '<span class="booking-empty-slots">Не удалось загрузить слоты. Попробуйте ещё раз.</span>';
      }
      return;
    }
    if (request !== latestRequest) return;

    slotsContainer.innerHTML = '';
    if (!slots.length) {
      preferredStart = '';
      slotsContainer.innerHTML = '<span class="booking-empty-slots">На эту дату нет свободных слотов</span>';
      return;
    }
    slotsCount.textContent = 'Доступно: ' + slots.length;
    const retainedSlot = slots.find((slot) => slot.start === preferredStart);
    preferredStart = retainedSlot ? retainedSlot.start : '';
    if (retainedSlot) showSelection(retainedSlot);

    for (const slot of slots) {
      const button = document.createElement('button');
      button.type = 'button';
      button.className = 'slot';
      button.textContent = slot.start.slice(11, 16);
      button.classList.toggle('slot-selected', slot === retainedSlot);
      button.addEventListener('click', () => {
        document.querySelectorAll('.slot-selected').forEach((element) => element.classList.remove('slot-selected'));
        button.classList.add('slot-selected');
        preferredStart = slot.start;
        showSelection(slot);
        form.scrollIntoView({behavior: 'smooth', block: 'start'});
      });
      slotsContainer.appendChild(button);
    }
  }

  dateField.addEventListener('change', () => {
    preferredStart = '';
    form.style.display = 'none';
    loadSlots();
  });
  carField.addEventListener('change', () => {
    const option = carField.options[carField.selectedIndex];
    document.getElementById('truck-warning').style.display = option?.dataset.vehicleType === 'TRUCK' ? 'flex' : 'none';
    loadSlots();
  });
  loadSlots();
})();
