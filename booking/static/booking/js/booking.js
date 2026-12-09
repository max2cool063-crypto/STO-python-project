(function () {
  'use strict';

  const dateField = document.getElementById('date');
  const carField = document.getElementById('car-select');
  const mode = document.getElementById('car-mode');
  const existingFields = document.getElementById('existing-car-fields');
  const newFields = document.getElementById('new-car-fields');
  const typeField = document.getElementById('new-type');
  const plate = document.getElementById('new-plate');
  const brand = document.getElementById('new-brand');
  const model = document.getElementById('new-model');
  const modelStatus = document.getElementById('model-status');
  const retryModels = document.getElementById('retry-models');
  const matches = document.getElementById('garage-matches');
  const matchList = document.getElementById('garage-match-list');
  const slotsContainer = document.getElementById('slots');
  const slotsCount = document.getElementById('slots-count');
  const confirmation = document.getElementById('confirmation-card');
  const startField = document.getElementById('start');
  const endField = document.getElementById('end');
  const submitButton = document.getElementById('submit-btn');
  const slotDisplay = document.getElementById('slot-display');
  const dateStep = document.getElementById('step-date');
  const confirmStep = document.getElementById('step-confirm');

  let latestRequest = 0;
  let latestModelRequest = 0;
  let preferredStart = '';

  function vehicleType() {
    if (mode.value === 'new') return typeField.value;
    return carField.options[carField.selectedIndex]?.dataset.vehicleType || '';
  }

  function showMatches() {
    const number = plate.value.trim().toUpperCase();
    matchList.replaceChildren();
    for (const option of carField.options) {
      if (!number || option.dataset.plate?.toUpperCase() !== number) continue;
      const button = document.createElement('button');
      button.type = 'button';
      button.className = 'btn btn-secondary btn-sm';
      button.textContent = option.textContent;
      button.addEventListener('click', () => {
        carField.value = option.value;
        mode.value = 'existing';
        changeMode();
        carField.focus();
      });
      matchList.appendChild(button);
    }
    matches.hidden = !matchList.childElementCount;
  }

  function changeMode() {
    const creating = mode.value === 'new';
    existingFields.hidden = carField.disabled = creating;
    newFields.hidden = newFields.disabled = !creating;
    if (creating) showMatches();
    loadSlots();
  }

  async function loadModels() {
    const request = ++latestModelRequest;
    model.replaceChildren(new Option('Выберите модель', ''));
    retryModels.hidden = true;
    modelStatus.textContent = '';
    if (!brand.value) return;
    modelStatus.textContent = 'Загрузка моделей…';
    try {
      const response = await fetch('/api/models/' + encodeURIComponent(brand.value) + '/');
      if (!response.ok) throw new Error('Model request failed');
      const models = await response.json();
      if (request !== latestModelRequest) return;
      for (const item of models) model.add(new Option(item.name, item.id));
      modelStatus.textContent = models.length ? '' : 'Для этой марки пока нет моделей.';
    } catch {
      if (request !== latestModelRequest) return;
      modelStatus.textContent = 'Не удалось загрузить модели.';
      retryModels.hidden = false;
    }
  }

  function showSelection(slot) {
    startField.value = slot ? slot.start : '';
    endField.value = slot ? slot.end : '';
    confirmation.hidden = !slot;
    submitButton.disabled = !slot;
    dateStep.classList.toggle('is-active', Boolean(vehicleType()));
    confirmStep.classList.toggle('is-active', !submitButton.disabled);

    if (slot) {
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
    const type = vehicleType();
    document.getElementById('truck-warning').style.display = type === 'TRUCK' ? 'flex' : 'none';
    showSelection(null);
    slotsCount.textContent = '';
    if (!day) {
      slotsContainer.innerHTML = '<span class="booking-empty-slots">Выберите дату визита.</span>';
      return;
    }
    if (!type) {
      slotsContainer.innerHTML = '<span class="booking-empty-slots">Выберите автомобиль или тип ТС.</span>';
      return;
    }

    slotsContainer.innerHTML = '<span class="booking-loading">Загрузка доступных слотов…</span>';
    const params = new URLSearchParams({date: day});
    if (mode.value === 'new') {
      params.set('car_mode', 'new');
      params.set('vehicle_type', type);
    } else {
      params.set('car', carField.value);
    }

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
        confirmation.scrollIntoView({behavior: 'smooth', block: 'nearest'});
      });
      slotsContainer.appendChild(button);
    }
  }

  dateField.addEventListener('change', () => {
    preferredStart = '';
    loadSlots();
  });
  carField.addEventListener('change', loadSlots);
  typeField.addEventListener('change', loadSlots);
  mode.addEventListener('change', changeMode);
  bindPlateInput(plate);
  plate.addEventListener('input', showMatches);
  brand.addEventListener('change', loadModels);
  retryModels.addEventListener('click', loadModels);
  changeMode();
})();
