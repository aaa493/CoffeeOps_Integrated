function element(tag, text, className) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (className) node.className = className;
  return node;
}

function time(minutes) {
  return [Math.floor(minutes / 60), minutes % 60].map(value => String(value).padStart(2, '0')).join(':');
}

function feedback(text, success = false) {
  notice.textContent = text;
  notice.hidden = !text;
  notice.classList.toggle('success', success);
}

function tableRow(values) {
  const row = element('tr');
  for (const value of values) row.append(element('td', value));
  return row;
}

function storeSwitch(selector, stores, selected, onSelect) {
  const container = $(selector);
  container.replaceChildren(...stores.map(store => {
    const button = element('button', store, 'store-button');
    button.setAttribute('aria-pressed', String(store === selected));
    button.addEventListener('click', () => {
      onSelect(store);
      container.querySelector('[aria-pressed="true"]').focus();
    });
    return button;
  }));
}

function reloadDashboard() {
  refresh().catch(error => {
    $('#load-error').textContent = error.message;
    $('#load-error').hidden = false;
  });
}

async function openRequestFromLink(selectDate) {
  const match = /^#request-(\d+)$/.exec(location.hash);
  if (!match || currentPage !== 'work') return reloadDashboard();
  await refresh();
  const data = await api('pending-case?id=' + match[1]);
  analyses = [data];
  if (selectDate) selectDate(data);
  selectedDay = data.shift.day;
  selectedStore = data.shift.store;
  renderSchedule();
  showAnalysis();
  result.scrollIntoView({block: 'start'});
}
