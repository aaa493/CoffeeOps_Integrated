const $ = (selector) => document.querySelector(selector);
const message = $('#message');
const result = $('#result');
const notice = $('#notice');

const days = ['周一', '周二', '周三', '周四', '周五', '周六', '周日'];
let selectedDay = 0;
let selectedStore = '南山店';
let snapshot;
let conversation = [];
let analyses = [];
const currentPage = {'/coverage/employees': 'employees', '/coverage/records': 'records', '/coverage/rules': 'rules'}[location.pathname] || 'work';
if (location.pathname === '/coverage/' && location.hash === '#records') location.replace('/coverage/records');
document.querySelector('#' + currentPage + '-page').hidden = false;
for (const link of document.querySelectorAll('nav a')) {
  if (link.pathname === location.pathname) {
    link.classList.add('active');
    link.setAttribute('aria-current', 'page');
  }
}

function assignee(shift, includeRequest = true) {
  const cell = element('span', undefined, 'assignee');
  if (!shift) {
    cell.append(element('small', '未排班', 'shift-status'));
    return cell;
  }
  cell.append(element('span', shift.name));
  const request = includeRequest && snapshot.requests.find(item => item.shift_id === shift.id && item.version === shift.version);
  if (request || shift.version) {
    cell.append(element('small', request?.status || '已调班', request ? 'shift-status pending' : 'shift-status'));
  }
  return cell;
}

function renderPreviousRoster(shifts) {
  // Existing anonymous demos keep their earlier roster until their server is restarted.
  const service = shifts.filter(shift => shift.role !== '店长');
  $('#schedule .shift-table thead tr').replaceChildren(...['班次','时段','岗位','排班'].map(label => element('th', label)));
  $('#duty-note').hidden = true;
  const starts = [...new Set(service.map(s => s.start))];
  $('#shift-list').replaceChildren(...service.map(shift => {
    const row = tableRow([['早班','中班','晚班'][starts.indexOf(shift.start)],
      time(shift.start) + '–' + time(shift.end), shift.role]);
    const cell = element('td');
    cell.append(assignee(shift));
    row.append(cell);
    return row;
  }));
}

function renderSchedule() {
  const stores = snapshot.stores || [...new Set(snapshot.shifts.map(shift => shift.store))];
  if (!stores.includes(selectedStore)) selectedStore = stores[0];
  storeSwitch('#schedule-stores', stores, selectedStore, store => {
    selectedStore = store;
    renderSchedule();
  });
  $('#week').replaceChildren(...days.map((day, index) => {
    const button = element('button', day, 'day');
    button.setAttribute('aria-pressed', String(index === selectedDay));
    button.addEventListener('click', () => {
      selectedDay = index;
      renderSchedule();
      $('#week').children[index].focus();
    });
    return button;
  }));
  const shifts = snapshot.shifts.filter(shift => shift.day === selectedDay && shift.store === selectedStore);
  if (snapshot.timeline) renderServiceShifts(shifts);
  else renderPreviousRoster(shifts);
  const visits = shifts.filter(shift => shift.role === '店长');
  $('#manager-visit').replaceChildren(element('strong','店长巡店'), ...visits.map(visit => {
    const line = element('span', undefined, 'visit-line');
    line.append(assignee(visit), element('span', time(visit.start) + '–' + time(visit.end)));
    return line;
  }));
}

function dutyCell(ids, shiftsById, required) {
  const cell = element('td');
  if (ids.length) {
    for (const id of ids) cell.append(assignee(shiftsById.get(id), false));
  } else {
    cell.append(element('span', required ? '缺岗' : '—', required ? 'duty-gap' : 'empty-seat'));
  }
  return cell;
}

function renderServiceShifts(shifts) {
  const shiftsById = new Map(shifts.map(shift => [shift.id, shift]));
  const periods = snapshot.timeline.filter(period => period.store === selectedStore && period.day === selectedDay);
  const headers = document.querySelectorAll('#schedule .shift-table th');
  const hasTeam = periods.some(p => p.senior_team);
  headers[3].textContent = hasTeam ? '支援 1' : '兼职 1';
  headers[4].textContent = hasTeam ? '支援 2' : '兼职 2';
  $('#shift-list').replaceChildren(...periods.map(period => {
    const row = element('tr', undefined, period.peak ? 'peak-row' : 'offpeak-row');
    const type = element('td');
    type.append(element('span', period.peak || '平峰', 'period-label'));
    const hours = element('td', time(period.start) + '–' + time(period.end), 'duty-time');
    // Keep the same short-shift seat when one of the two partners takes partial leave.
    const scheduled = shifts.filter(s => s.role === '兼职咖啡师' && s.start <= period.start && period.start < s.end);
    const first = scheduled.length === 2
      ? period.partners.filter(id => id === scheduled[0].id)
      : period.partners.slice(0, 1);
    const lead = period.lead_senior ?? period.seniors.at(-1);
    row.append(type, hours, dutyCell(lead == null ? [] : [lead], shiftsById, true));
    if (period.senior_team && !(period.seniors.length && period.partners.length >= 2)) {
      type.append(element('small', '三资深', 'shift-status'));
      const support = period.seniors.filter(id => id !== lead);
      row.append(dutyCell(support.slice(0, 1), shiftsById, true), dutyCell(support.slice(1), shiftsById, true));
      if (period.partners.length) hours.append(element('small',
        '另有兼职 ' + period.partners.map(id => shiftsById.get(id).name).join('、'), 'shift-status'));
    } else {
      row.append(dutyCell(first, shiftsById, period.peak),
        dutyCell(period.partners.filter(id => !first.includes(id)), shiftsById, period.peak));
    }
    return row;
  }));
}

function formatWorkTime(minutes) {
  const hours = Math.floor(minutes / 60);
  const remainder = minutes % 60;
  return remainder ? hours + ' 小时 ' + remainder + ' 分' : hours + ' 小时';
}

function renderEmployees() {
  const stores = snapshot.stores || [...new Set(snapshot.staff.map(person => person.store))];
  if (!stores.includes(selectedStore)) selectedStore = stores[0];
  storeSwitch('#employee-stores', stores, selectedStore, store => {
    selectedStore = store;
    renderEmployees();
  });
  const roles = ['店长','资深咖啡师','兼职咖啡师'];
  const team = snapshot.staff.filter(person => person.store === selectedStore);
  team.sort((a,b) => roles.indexOf(a.position) - roles.indexOf(b.position));
  $('#staff-list').replaceChildren(...team.map(person =>
    tableRow([person.name, person.position, formatWorkTime(person.weekly_minutes ?? snapshot.shifts.filter(s => s.staff_id === person.id)
        .reduce((total, s) => total + s.end - s.start, 0)),
      person.hourly_cents ? '¥' + (person.hourly_cents / 100).toFixed(2) : '—',
      (person.position === '资深咖啡师' ? (person.certified ? '已核验持证 · ' : '待核验证书 · ') : '') + person.skills.split(',').join('、')])));
}

let refreshSequence = 0;
async function refresh() {
  const sequence = ++refreshSequence;
  const latest = await api('dashboard');
  if (sequence !== refreshSequence) return;
  snapshot = latest;
  document.querySelector('nav [href="/coverage/rules"]').hidden = !snapshot.timeline;
  $('#load-error').hidden = true;
  if (currentPage === 'work') {
    $('#parser-mode').textContent = snapshot.model ? '云端解析 · ' + snapshot.model : '本地规则解析';
    if (snapshot.public_demo) $('#parser-mode').textContent += ' · 独立演示班表，请使用虚构请假消息';
    if ($('#team-example')) $('#team-example').hidden = !snapshot.triage;
    if (!snapshot.peaks) {
      const previous = ['周一早班林可请假。', '周一早班宋雨请假。', '周一早班林可和许晴请假。',
        '周一陈晓中班请假；周一叶舟晚班请假。', '周一唐悦上午请假。', '周一陆遥晚班请假。',
        '周六唐悦全天请假。', '周一林可晚班请假。', '周二早班有人请假。', '林可周一想请假。'];
      message.placeholder = previous[0];
      document.querySelectorAll('[data-message]').forEach((sample, i) => {
        sample.dataset.message = previous[i];
        if (i === 5) sample.textContent = '晚班缺岗';
      });
    }
    renderSchedule();
  }
  if (currentPage === 'employees') renderEmployees();
  if (currentPage === 'records') {
    const records = snapshot.requests.map(request => {
      const row = element('details', undefined, 'record');
      row.append(element('summary', [request.name + '请假', days[request.day], request.tier, request.status, request.manager_action, request.archived ? '历史班表' : ''].filter(Boolean).join(' · ')));
      row.append(element('p', [request.store, request.role, time(request.start) + '–' + time(request.end),
        request.replacement_name ? '替班 ' + request.replacement_name : ''].filter(Boolean).join(' · ')));
      row.append(element('p', request.note, 'muted'));
      if (request.decision) row.append(decisionTrace(request.decision));
      for (const entry of snapshot.audit.filter(item => item.request_id === request.id).reverse()) {
        row.append(element('p', entry.created + ' UTC · ' + entry.detail, 'muted'));
      }
      if (!request.archived && request.tier === '极端情况' && request.status === '待人工处理') row.append(approvalPanel(request));
      row.id = 'record-' + request.id;
      if (location.hash === '#' + row.id) row.open = true;
      return row;
    });
    $('#record-list').replaceChildren(...(records.length ? records : [element('p', '暂无处理记录。', 'muted')]));
    if (location.hash.startsWith('#record-')) document.getElementById(location.hash.slice(1))?.scrollIntoView();
  }
}

function approvalPanel(request) {
  const panel = element('section', undefined, 'approval-panel');
  const saved = snapshot?.requests.find(r => r.id === request.id && r.manager_action);
  if (saved) {
    panel.append(element('strong', '店长决定 · ' + saved.manager_action), element('p', saved.manager_note));
    return panel;
  }
  const form = element('form');
  const select = element('select');
  select.setAttribute('aria-label', '模拟店长审批决定');
  for (const action of ['批准限制接单', '批准调整营业或巡店安排', '退回继续协调']) {
    select.append(element('option', action));
  }
  const note = element('textarea');
  note.required = true;
  note.maxLength = 300;
  note.placeholder = '说明涉及门店、时段和处理安排';
  note.setAttribute('aria-label', '审批说明');
  const submit = element('button', '提交店长决定');
  const status = element('p');
  status.setAttribute('role', 'status');
  form.append(select, note, submit, status);
  form.addEventListener('submit', async event => {
    event.preventDefault();
    submit.disabled = true;
    try {
      const response = await api('manager-review', {request_id: request.id, action: select.value, note: note.value});
      await refresh();
      if (currentPage === 'work') showAnalysis();
      else {
        const record = document.getElementById('record-' + request.id);
        if (record) record.open = true;
      }
      status.textContent = response.message;
    } catch (error) {
      status.textContent = error.message;
    } finally {
      submit.disabled = false;
    }
  });
  panel.append(element('strong', '模拟店长审批'), element('p', '审批记录运营安排，缺岗会持续显示。'), form);
  return panel;
}

function decisionTrace(data) {
  const block = element('div', undefined, 'decision-trace');
  block.append(element('strong', data.tier, 'tier-label'));
  const list = element('ol');
  for (const step of data.steps) {
    const item = element('li');
    item.append(element('strong', step.title), element('p', step.detail));
    list.append(item);
  }
  block.append(list);
  if (data.exclusions.length) {
    const counts = element('details');
    counts.append(element('summary', '硬性条件拦截统计'));
    for (const [reason, total] of data.exclusions) counts.append(element('p', reason + ' · ' + total + ' 人'));
    block.append(counts);
  }
  return block;
}

function teamPanel(data) {
  const panel = element('section', undefined, 'team-panel');
  const team = data.team;
  panel.append(element('strong', '三名持证资深覆盖高峰'));
  for (const period of team.coverage) {
    panel.append(element('p', time(period.start) + '–' + time(period.end) + '　' + period.names.join('、')));
  }
  for (const person of team.additions) {
    panel.append(element('p', person.name + ' · ' + person.store + ' · 本周 ' +
      formatWorkTime(person.week_before) + ' → ' + formatWorkTime(person.week_after)));
  }
  if (data.preview) return panel;
  const button = element('button', '确认三资深组合');
  button.addEventListener('click', async () => {
    button.disabled = true;
    try {
      const response = await api('confirm-team', {request_id: data.request.id, token: team.token});
      const updates = new Map(response.updates.map(item => [item.request.id, item]));
      analyses = analyses.map(item => response.resolved.includes(item.request.id)
        ? {...item, applied: '已启用三资深'} : updates.get(item.request.id) || item);
      scheduleChanges?.postMessage('confirmed');
      feedback(response.message, true);
      await refresh();
      showAnalysis();
    } catch (error) {
      feedback(error.message);
    } finally {
      button.disabled = false;
    }
  });
  panel.append(button);
  return panel;
}

$('#team-example')?.addEventListener('click', async event => {
  const button = event.currentTarget;
  const box = $('#example-result');
  if (box.childElementCount) {
    box.replaceChildren();
    button.textContent = '查看三资深试算';
    return;
  }
  button.disabled = true;
  try {
    const example = await api('team-example');
    box.replaceChildren(element('p', '独立试算 · 南山店周一午高峰两名兼职请假，其他门店及本店的兼职均无法额外顶班。'),
      decisionTrace(example));
    if (example.team) box.append(teamPanel({...example, preview: true}));
    button.textContent = '收起试算';
  } catch (error) {
    box.textContent = error.message;
  } finally {
    button.disabled = false;
  }
});

function showAnalysis() {
  result.replaceChildren(element('h2', '替班分析'));
  for (const data of analyses) {
    const {request, shift, candidates, applied} = data;
    const section = element('section', undefined, 'case');
    section.append(element('div', [shift.name, days[shift.day], shift.store, shift.role,
      time(shift.start) + '–' + time(shift.end), applied || request.status].join(' · '), 'summary'));
    if (data.steps) section.append(decisionTrace(data));
    if (!applied && data.team) section.append(teamPanel(data));
    const excluded = element('details', undefined, 'excluded');
    const excludedCount = candidates.filter(person => !person.eligible).length;
    excluded.append(element('summary', '查看 ' + excludedCount + ' 名未入选员工及原因'));
    for (const candidate of applied ? [] : candidates) {
      const row = element('div', undefined, 'candidate');
      const description = element('div');
      description.append(element('strong', candidate.name + ' · ' + candidate.store),
        element('small', candidate.reasons.join('、')));
      row.append(description);
      if (candidate.eligible) {
        if (candidate.week_after !== undefined) description.append(element('small', '替班人本周 ' + formatWorkTime(candidate.week_before) + ' → ' +
          formatWorkTime(candidate.week_after) + '，原员工 ' + formatWorkTime(candidate.original_before) + ' → ' +
          formatWorkTime(candidate.original_after)),
          element('small', '班次参考成本 ¥' + (candidate.cost_before / 100).toFixed(2) +
            ' → ¥' + (candidate.cost_after / 100).toFixed(2)));
        const shared = analyses.some(other => other !== data && !other.applied &&
          other.shift.day === shift.day && other.shift.start < shift.end && other.shift.end > shift.start &&
          other.candidates.some(person => person.id === candidate.id && person.eligible));
        if (shared) description.append(element('small', '同时符合另一缺岗条件，只能确认其中一个班次。'));
        const button = element('button', '确认替班');
        button.addEventListener('click', async () => {
          const buttons = result.querySelectorAll('button');
          buttons.forEach(choice => { choice.disabled = true; });
          try {
            const quote = data.tier ? {tier: data.tier, week_after: candidate.week_after,
              cost_before: candidate.cost_before, cost_after: candidate.cost_after} : undefined;
            const response = await api('confirm', {request_id: request.id, replacement: candidate.id, quote});
            scheduleChanges?.postMessage('confirmed');
            data.applied = '已调整为' + candidate.name;
            const updates = new Map(response.updates.map(item => [item.request.id, item]));
            analyses = analyses.map(item => updates.get(item.request.id) || item);
            selectedDay = shift.day;
            selectedStore = shift.store;
            showAnalysis();
            feedback(response.message, true);
            await refresh();
          } catch (error) {
            feedback(error.message);
          } finally {
            buttons.forEach(choice => { choice.disabled = false; });
          }
        });
        row.append(button);
      }
      (candidate.eligible ? section : excluded).append(row);
    }
    if (!applied && data.tier === '极端情况') {
      section.append(approvalPanel(request));
    } else if (!applied && !data.team && !candidates.some(person => person.eligible)) {
      section.append(element('p', '请店长协调其他持证或兼职人选。高峰配置未恢复时，需调整接单或营业安排。', 'muted'));
    }
    if (!applied && excludedCount) section.append(excluded);
    result.append(section);
  }
}

function resetConversation() {
  conversation = [];
  message.value = '';
  message.placeholder = '例如：周六早班林可发烧需要请假。';
  $('#restart').hidden = true;
  $('#analyze').textContent = '分析替班方案';
}

$('#restart').addEventListener('click', () => {
  resetConversation();
  feedback('');
  message.focus();
});

document.querySelectorAll('[data-message]').forEach(button => {
  button.addEventListener('click', () => {
    resetConversation();
    feedback('');
    message.value = button.dataset.message;
    message.focus();
  });
});

$('#intake').addEventListener('submit', async event => {
  event.preventDefault();
  const input = message.value.trim();
  if (!input) return;
  feedback('');
  $('#analyze').disabled = true;
  try {
    const messages = [...conversation, input];
    const data = await api('analyze', {messages});
    if (data.question) {
      if (data.restart || messages.length >= 8) {
        resetConversation();
      } else {
        conversation = messages;
        message.value = '';
        message.placeholder = '输入补充信息';
        $('#analyze').textContent = '提交补充信息';
        $('#restart').hidden = false;
      }
      feedback(data.question, true);
      message.focus();
      return;
    }
    resetConversation();
    analyses = data.results;
    selectedDay = analyses[0].shift.day;
    selectedStore = analyses[0].shift.store;
    showAnalysis();
    feedback(data.mode + '完成，共识别 ' + analyses.length + ' 个受影响班次。', true);
    await refresh();
  } catch (error) {
    feedback(error.message);
  } finally {
    $('#analyze').disabled = false;
  }
});


const scheduleChanges = typeof BroadcastChannel === 'function' ? new BroadcastChannel('coffeeops-coverage') : null;
if (currentPage === 'employees') {
  const refreshVisible = () => {
    if (!document.hidden) reloadDashboard();
  };
  scheduleChanges?.addEventListener('message', refreshVisible);
  document.addEventListener('visibilitychange', refreshVisible);
  window.addEventListener('pageshow', event => {
    if (event.persisted) refreshVisible();
  });
  // Changes from another local server port do not share a BroadcastChannel.
  window.setInterval(refreshVisible, 15000);
}
if (currentPage !== 'rules') openRequestFromLink().catch(error => feedback(error.message));
else document.title = '排班与成本规则 · 禾岸咖啡';
