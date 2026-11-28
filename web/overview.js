'use strict';
const descriptions = {
  calendar: '按日期排班、预约限定饮品，联动替班、制作与歇店审批。',
  studio: '协商分段替班，管理专席预约与出品。',
  coverage: '核对高峰覆盖、班中休息与三资深增援方案。'
};
const labels = {};
let records = [];
const statusLine = document.querySelector('#status');
const filter = document.querySelector('#filter');

function node(tag, text) {
  const el = document.createElement(tag);
  el.textContent = text;
  return el;
}

function link(text, href) {
  const el = node('a', text);
  el.href = href;
  return el;
}

function renderRecords() {
  const tbody = document.querySelector('#records');
  tbody.replaceChildren();
  const search = filter.value.trim();
  const matches = records.filter(r => [r.name, r.store, labels[r.workspace], r.status].some(v => v.includes(search)));
  for (const record of matches) {
    const tr = document.createElement('tr');
    for (const value of [record.name, record.store, labels[record.workspace], record.status]) {
      tr.append(node('td', value));
    }
    const cell = document.createElement('td');
    const date = record.week_start ? '?date=' + encodeURIComponent(record.week_start) : '';
    cell.append(link('#' + record.id, '/' + record.workspace + '/records' + date + '#record-' + record.id));
    if (!record.archived && record.version === record.shift_version &&
        ['待确认', '待人工处理', '待店长审核', '待白天联系'].includes(record.status)) {
      cell.append(' · ', link('办理', '/' + record.workspace + '/' + date + '#request-' + record.id));
    }
    tr.append(cell);
    tbody.append(tr);
  }
  if (!matches.length) {
    const cell = node('td', search ? '没有匹配的请假记录。' : '暂无请假记录。');
    cell.colSpan = 5;
    const row = document.createElement('tr');
    row.append(cell);
    tbody.append(row);
  }
}

async function load() {
  const response = await fetch('/api/overview');
  if (!response.ok) throw Error('读取失败，请刷新重试。');
  const overview = await response.json();
  const desks = document.querySelector('#desks');
  desks.replaceChildren();
  for (const desk of overview.workspaces) {
    labels[desk.key] = desk.label;
    const choices = document.querySelector('#workspace');
    if (![...choices.options].some(option => option.value === desk.key)) {
      choices.add(new Option(desk.label, desk.key));
    }
    const card = document.createElement('article');
    const title = document.createElement('h2');
    title.append(link(desk.label, '/' + desk.key + '/'));
    card.append(title, node('p', descriptions[desk.key]),
      node('small', desk.period + ' · ' + desk.staff + ' 名员工 · ' + desk.shifts + ' 个班次'));
    if (desk.key === 'calendar') {
      const nav = node('nav', '');
      nav.append(link('周排班', '/calendar/'), ' · ', link('咖啡菜单', '/calendar/menu'),
                 ' · ', link('制作台', '/calendar/bar'));
      card.append(nav);
    }
    desks.append(card);
  }
  records = overview.requests;
  renderRecords();
  statusLine.textContent = '';
}

filter.addEventListener('input', renderRecords);
load().catch(error => { statusLine.textContent = error.message; });


const intake = document.querySelector('#intake');
const desk = document.querySelector('#workspace');
const message = document.querySelector('#message');
const reply = document.querySelector('#reply');
const restart = document.querySelector('#restart');
let conversation = [];

function clearIntake() {
  conversation = [];
  message.value = '';
  reply.replaceChildren();
  restart.hidden = true;
}
desk.addEventListener('change', clearIntake);
restart.addEventListener('click', clearIntake);
intake.addEventListener('submit', async event => {
  event.preventDefault();
  const text = message.value.trim();
  if (!text || !desk.value) return;
  const messages = [...conversation, text];
  const key = desk.value;
  const submit = document.querySelector('#submit');
  submit.disabled = desk.disabled = message.disabled = restart.disabled = true;
  try {
    const data = await workspaceRequest(key, 'analyze', {messages});
    clearIntake();
    if (data.question) {
      reply.textContent = data.question;
      if (!data.restart && messages.length < 8) {
        conversation = messages;
        restart.hidden = false;
      }
    } else {
      reply.textContent = data.results.length ? '已受理。' : '该班次已有处理记录。';
      for (const item of data.results) {
        const date = item.shift.date ? '?date=' + item.shift.date : '';
        reply.append(' ', link('办理 ' + item.shift.name + ' #' + item.request.id,
          '/' + key + '/' + date + '#request-' + item.request.id));
      }
      await load();
    }
  } catch (error) {
    reply.textContent = error.message;
  } finally {
    submit.disabled = desk.disabled = message.disabled = restart.disabled = false;
  }
});
