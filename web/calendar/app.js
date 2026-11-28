const $ = (selector) => document.querySelector(selector);
const message = $('#message');
const result = $('#result');
const notice = $('#notice');

function timeRange([start, end]) {
  return time(start) + '–' + time(end);
}

const days = ['周一', '周二', '周三', '周四', '周五', '周六', '周日'];
const employeeCategories = ['持证资深咖啡师', '兼职'];
let selectedDay = 0;
let selectedDate = new URLSearchParams(location.search).get('date');
let selectedStore = new URLSearchParams(location.search).get('store') || '禾岸咖啡';
let snapshot;
let conversation = [];
let analyses = [];
const currentPage = {'/calendar/employees': 'employees', '/calendar/rules': 'rules', '/calendar/records': 'records'}[location.pathname] || 'work';
if (location.pathname === '/calendar/' && location.hash === '#records') location.replace('/calendar/records');
if (location.hash === '#cost-priority-demo') location.replace('#leave-scenarios');
document.querySelector('#' + currentPage + '-page').hidden = false;
for (const link of document.querySelectorAll('nav a')) {
  if (link.pathname === location.pathname) {
    link.classList.add('active');
    link.setAttribute('aria-current', 'page');
  }
}

function dateLabel(date, day) {
  return date ? date + ' ' + days[day] : '日期未登记 · ' + days[day];
}

function dateOffset(date, offset) {
  const day = new Date(date + 'T00:00:00Z');
  day.setUTCDate(day.getUTCDate() + offset);
  return day.toISOString().slice(0, 10);
}

function weekLabel() {
  return snapshot.dates[0] + ' 至 ' + snapshot.dates[6];
}

function setDateContext() {
  const url = new URL(location.href);
  url.searchParams.set('date', selectedDate);
  url.searchParams.set('store', selectedStore);
  history.replaceState(null, '', url);
  for (const link of document.querySelectorAll('nav a, #scenario-link, #menu-link, #bar-link')) {
    const destination = new URL(link.href);
    if (!destination.pathname.startsWith('/calendar/')) continue;
    destination.searchParams.set('store', selectedStore);
    destination.searchParams.set('date', selectedDate);
    link.href = destination;
  }
}

function selectDate(date) {
  if (snapshot.dates.includes(date)) {
    selectedDate = date;
    selectedDay = snapshot.dates.indexOf(date);
    setDateContext();
    renderSchedule();
    return;
  }
  selectedDate = date;
  resetConversation();
  analyses = [];
  showAnalysis();
  scheduleFeedback('');
  reloadDashboard();
}

function pendingShift(shift) {
  return snapshot.requests.find(item => item.shift_id === shift.id && item.pending);
}

function assignee(shift) {
  const cell = element('span', undefined, 'assignee');
  if (!shift) {
    cell.append(element('small', '缺岗', 'shift-status pending'));
    return cell;
  }
  cell.append(element('span', shift.name));
  const request = pendingShift(shift);
  const substitution = snapshot.requests.find(item => item.shift_id === shift.id &&
    item.status === '已调整' && item.replacement === shift.staff_id);
  if (request) cell.append(element('small', '请假 · ' + request.status, 'shift-status pending'));
  else if (substitution) cell.append(element('small', '已调班', 'shift-status'));
  return cell;
}

function renderSchedule() {
  const stores = [...new Set(snapshot.shifts.map(shift => shift.store))];
  if (!stores.includes(selectedStore)) selectedStore = stores[0];
  storeSwitch('#schedule-stores', stores, selectedStore, store => {
    selectedStore = store;
    setDateContext();
    renderSchedule();
  });
  $('#week-range').textContent = weekLabel();
  $('#calendar-date').value = selectedDate;
  $('#selected-date').textContent = dateLabel(selectedDate, selectedDay) + ' · ' + selectedStore;
  for (const id of ['previous-week', 'next-week', 'current-week', 'reset-week']) {
    $('#' + id).disabled = false;
  }
  $('#week').replaceChildren(...snapshot.dates.map((date, index) => {
    const day = days[index];
    const button = element('button', day, 'day');
    button.append(element('small', date.slice(5).replace('-', '/')));
    button.setAttribute('aria-label', dateLabel(date, index) + (date === snapshot.today ? ' · 今天' : ''));
    button.setAttribute('aria-pressed', String(index === selectedDay));
    button.addEventListener('click', () => {
      selectDate(date);
      $('#week').children[index].focus();
    });
    return button;
  }));
  const shifts = snapshot.shifts.filter(shift => shift.day === selectedDay && shift.store === selectedStore);
  setDateContext();
  const specialists = shifts.filter(shift => shift.role === '专席咖啡师');
  $('#special-duty').textContent = specialists.map(s => s.name + ' · ' + timeRange([s.start,s.end]) +
    (pendingShift(s) ? ' · 请假待处理' : '')).join('，') || '当日无专席班次';
  const bookings = snapshot.bookings.filter(b => b.store === selectedStore && b.day === selectedDay);
  $('#daily-bookings').replaceChildren(...(bookings.length ? bookings.map(b => element('li',
    timeRange([b.start,b.end]) + ' · ' + b.name + ' · ' + b.status)) : [element('li','当日暂无预约')]));
  const service = shifts.filter(shift => employeeCategories.includes(shift.role));
  const rules = snapshot.rules;
  const operations = snapshot.operations.filter(item => item.store === selectedStore && item.day === selectedDay);
  const peakBlocks = rules.peak_days.includes(selectedDay) ? rules.peak_blocks : [];
  const boundaries = [...new Set([
    ...rules.staff_hours, ...rules.open_hours, ...peakBlocks.flat(),
    ...operations.flatMap(item => item.windows.flat()),
    ...service.flatMap(shift => [shift.start, shift.end]),
  ])].sort((a, b) => a - b);
  $('#schedule-hours').textContent = '营业 ' + timeRange(rules.open_hours) + ' · 资深咖啡师基础班 ' +
    rules.core_blocks.map(timeRange).join('、');
  $('#shift-list').replaceChildren(...boundaries.slice(0, -1).map((start, index) => {
    const end = boundaries[index + 1];
    const block = service.filter(shift => shift.start < end && shift.end > start);
    const peak = peakBlocks.findIndex(([from, to]) => start < to && end > from);
    const affected = operations.filter(item => item.windows.some(([from, to]) => start < to && end > from));
    const closed = affected.some(item => item.kind === '临时歇店');
    const degraded = affected.some(item => item.kind === '暂停复杂饮品与餐食');
    let name = '平峰';
    if (peak >= 0) name = ['早高峰', '午高峰'][peak];
    else if (end <= rules.open_hours[0]) name = '开店准备';
    else if (start >= rules.open_hours[1]) name = '闭店整理';
    if (closed) name = '临时歇店';
    else if (degraded) name = '降级运营';
    const row = tableRow([name, timeRange([start, end])]);
    if (closed || degraded) row.classList.add('emergency-row');
    else if (peak >= 0) row.classList.add('peak-row');
    for (const role of employeeCategories) {
      const cell = element('td');
      const assignments = closed ? [] : block.filter(shift => shift.role === role);
      const outsideOpening = end <= rules.open_hours[0] || start >= rules.open_hours[1];
      let minimum = role === '兼职' ? (outsideOpening ? 0 : peak >= 0 ? rules.part_time_minimum : 1) : rules.senior_minimum;
      if (closed) minimum = 0;
      else if (degraded) minimum = role === '兼职' ? rules.degraded_part_time_minimum : 0;
      if (assignments.length || minimum) {
        const people = element('div', undefined, 'shift-people');
        people.append(...assignments.map(assignee));
        const covered = assignments.filter(shift => !pendingShift(shift)).length;
        for (let index = covered; index < minimum; index += 1) people.append(assignee());
        cell.append(people);
      } else {
        cell.textContent = '—';
      }
      row.append(cell);
    }
    return row;
  }));
  const visits = shifts.filter(shift => shift.role === '店长');
  $('#manager-visit').replaceChildren(element('strong','店长巡店'), ...visits.map(visit => {
    const line = element('span', undefined, 'visit-line');
    line.append(assignee(visit), element('span', time(visit.start) + '–' + time(visit.end)));
    return line;
  }));
  renderWeekRequests();
  if (!conversation.length) message.placeholder = '例如 ' + selectedDate + '，叶舟午高峰请假。';
  $('#intake-date-hint').textContent = '请输入员工姓名、日期和时段。只填“周几”时，使用 ' + weekLabel() + '。';
}

function scheduleFeedback(text, success = false) {
  const alert = $('#schedule-notice');
  alert.textContent = text;
  alert.hidden = !text;
  alert.classList.toggle('success', success);
}

function confirmScheduleAction(title, detail, action, endpoint, payload) {
  if ($('#analyze').disabled || scheduleMutation) {
    scheduleFeedback('请等待当前操作结束。');
    return;
  }
  const dialog = $('#schedule-dialog');
  $('#schedule-dialog-title').textContent = title;
  $('#schedule-dialog-detail').textContent = detail;
  $('#schedule-dialog-confirm').textContent = action;
  dialog.returnValue = 'back';
  dialog.addEventListener('close', () => {
    if (dialog.returnValue === 'confirm') changeSchedule(endpoint, payload);
  }, {once: true});
  dialog.showModal();
}

let scheduleMutation = false;
async function changeSchedule(endpoint, payload) {
  scheduleMutation = true;
  try {
    const response = await api(endpoint, payload);
    if (endpoint === 'reset-week') {
      resetConversation();
      analyses = [];
      feedback('');
    } else {
      analyses = analyses.filter(item => item.request.id !== payload.request_id);
      mergeCaseUpdates(response.updates);
    }
    await refresh();
    showAnalysis();
    scheduleChanges?.postMessage('schedule-updated');
    scheduleFeedback(response.message, true);
  } catch (error) {
    scheduleFeedback(error.message);
  } finally {
    scheduleMutation = false;
  }
}

function renderWeekRequests() {
  const requests = snapshot.requests.filter(request => request.store === selectedStore && request.can_cancel);
  requests.sort((a, b) => a.day - b.day || a.start - b.start || a.id - b.id);
  $('#week-requests').replaceChildren(...(requests.length ? requests.map(request => {
    const row = element('li', undefined, 'week-request');
    const title = element('strong', request.name + ' · ' + request.status);
    const detail = [
      dateLabel(request.date, request.day),
      timeRange([request.leave_start ?? request.start, request.leave_end ?? request.end]),
      request.role,
      request.replacement_name ? '替班 ' + request.replacement_name : '',
    ].filter(Boolean).join(' · ');
    const summary = element('div');
    summary.append(title, element('p', detail, 'muted'));
    const actions = element('div', undefined, 'request-actions');
    if (request.pending) {
      const view = element('button', '查看分析');
      view.addEventListener('click', async () => {
        view.disabled = true;
        try {
          const data = await api('pending-case?id=' + request.id);
          selectDate(request.date);
          analyses = [...analyses.filter(item => item.request.id !== request.id), data];
          showAnalysis();
          result.scrollIntoView({block: 'start'});
        } catch (error) {
          scheduleFeedback(error.message);
        } finally {
          view.disabled = false;
        }
      });
      actions.append(view);
    }
    const cancel = element('button', '取消请假');
    cancel.setAttribute('aria-label', '取消请假 · ' + request.name + ' · ' + request.date);
    cancel.addEventListener('click', () => confirmScheduleAction(
      '取消' + request.name + '的请假申请',
      detail + '。系统将检查能否恢复原班，并保留处理记录。',
      '确认取消', 'cancel', {request_id: request.id},
    ));
    actions.append(cancel);
    row.append(summary, actions);
    return row;
  }) : [element('li', '当前门店本周暂无有效请假申请。', 'muted')]));
}

function formatWorkTime(minutes) {
  if (minutes == null) return '—';
  const hours = Math.floor(minutes / 60);
  const remainder = minutes % 60;
  return remainder ? hours + ' 小时 ' + remainder + ' 分' : hours + ' 小时';
}

function money(cents) {
  return cents == null ? '—' : '¥' + (cents / 100).toFixed(2);
}

function payBreakdown(pay) {
  if (!pay) return '成本待补充';
  return '常规 ' + formatWorkTime(pay.normal_minutes) + ' × ' + money(pay.hourly_cents) +
    '/小时 = ' + money(pay.normal_cost_cents) + ' · 加班 ' + formatWorkTime(pay.overtime_minutes) + ' × ' +
    money(pay.overtime_hourly_cents) + '/小时 = ' + money(pay.overtime_cost_cents);
}

function renderRules() {
  const rules = snapshot.rules;
  const sections = {
    'base-rules': [
      ['班表日期与营业时段', '班表按北京时间的实际日期展示，工时按周一至周日核算。每日营业 ' +
        timeRange(rules.open_hours) + '。资深基础班为 ' + rules.core_blocks.map(timeRange).join('、') + '，兼职短班接力。'],
      ['最低人员配置', '包含周末的每日 ' + rules.peak_blocks.map(timeRange).join('、') +
        '，每店至少安排 ' + rules.senior_minimum + ' 名持证资深咖啡师和 ' + rules.part_time_minimum +
        ' 名兼职。营业平峰至少有 1 名持证资深咖啡师和 1 名兼职。'],
      ['工时红线', '资深每日最多 ' + formatWorkTime(rules.max_daily_minutes) + '，每周最多 ' +
        formatWorkTime(rules.max_weekly_minutes) + '。兼职每周最多 ' + formatWorkTime(rules.part_time_weekly_minutes) +
        '，按实际排班日算日均最多 ' + formatWorkTime(rules.part_time_daily_average_minutes) + '。跨店工时合并计算。'],
    ],
    'adjust-rules': [
      ['优先级', rules.priority.join(' ＞ ') + '。先定位日期和缺岗，核对候补资格、空闲时段和已有班次，再检查工时。费用只参与正常情况的候补排序。'],
    ],
    'normal-rules': [
      ['同店替班', '同店有可到岗、合规的候补时，按班次总成本从低到高排序。同价时优先加班溢价较低的人选，员工同意后更新班表并生成排班变更单。'],
      ['预算计费', '跨过周预算起点的新增工时按加班时薪分段计费。工时红线单独校验。'],
    ],
    'abnormal-rules': [
      ['启用全门店候补', '同店同日多人请假，或同店无法合规补位时，按照替班后的周工时余量排序。候补必须能到岗并符合工时红线，衔接跨店班次至少留 ' +
        rules.travel_minutes + ' 分钟。员工同意后自动排班并备案。'],
    ],
    'extreme-rules': [
      ['提报并等待店长审核', '全门店仍无法合规补位时，优先争取高峰覆盖。能安排 ' +
        rules.degraded_part_time_minimum + ' 名合规兼职的时段提报简化服务，暂停复杂饮品与餐食。其余受影响时段提报临时歇店。审核通过后更新班表。'],
    ],
  };
  for (const [id, entries] of Object.entries(sections)) {
    $('#' + id).replaceChildren(...entries.map(([title, description]) => {
      const item = element('div');
      item.append(element('dt', title), element('dd', description));
      return item;
    }));
  }
  $('#pay-rules').replaceChildren(...employeeCategories.flatMap(category => {
    const policy = rules.pay_policies[category];
    const wageExamples = new Map(snapshot.staff.filter(person => person.employee_category === category && person.hourly_cents != null)
      .map(person => [person.hourly_cents, person.overtime_hourly_cents]));
    return [...wageExamples].sort((a, b) => a[0] - b[0]).map(([base, overtime]) =>
      tableRow([category, money(base) + ' / 小时', money(overtime) + ' / 小时（' + policy.multiplier + ' 倍）',
        formatWorkTime(policy.threshold_minutes)]));
  }));
}

function renderEmployees() {
  $('#employee-week').textContent = weekLabel() + ' · 工时包含跨店支援。空闲时段已扣除班次和请假。';
  const managedStaff = snapshot.staff.filter(person => person.employee_category || person.position === '专席咖啡师');
  const stores = [...new Set(managedStaff.map(person => person.store))];
  if (!stores.includes(selectedStore)) selectedStore = stores[0];
  storeSwitch('#employee-stores', stores, selectedStore, store => {
    selectedStore = store;
    setDateContext();
    renderEmployees();
  });
  const team = managedStaff.filter(person => person.store === selectedStore);
  team.sort((a, b) => employeeCategories.indexOf(a.employee_category) - employeeCategories.indexOf(b.employee_category));
  const expanded = new Set([...$('#staff-list').querySelectorAll('tr:has(details[open])')]
    .map(row => row.dataset.personId));
  $('#staff-list').replaceChildren(...team.map(person => {
    const row = tableRow([
      person.name, person.position, money(person.hourly_cents) + ' / 小时',
      money(person.overtime_hourly_cents) + ' / 小时',
      formatWorkTime(person.weekly_minutes) + ' / ' + formatWorkTime(person.employee_category === '兼职'
        ? snapshot.rules.part_time_weekly_minutes : snapshot.rules.max_weekly_minutes),
      person.skills.split(',').join('、'),
    ]);
    row.dataset.personId = person.id;
    const availability = element('td');
    if (person.free_windows.length) {
      const details = element('details', undefined, 'availability');
      details.open = expanded.has(String(person.id));
      details.append(element('summary', '查看可用时段'));
      const windows = element('ul');
      for (const window of person.free_windows) {
        windows.append(element('li', dateLabel(snapshot.dates[window.day], window.day) + ' ' + timeRange([window.start, window.end])));
      }
      details.append(windows);
      availability.append(details);
    } else {
      availability.textContent = '无可用时段';
    }
    row.append(availability);
    return row;
  }));
}

function changeSlip(change) {
  const section = element('div', undefined, 'change-slip');
  const costChange = change.cost_delta_cents == null ? '待补充' :
    (change.cost_delta_cents > 0 ? '+' : change.cost_delta_cents < 0 ? '−' : '') + money(Math.abs(change.cost_delta_cents));
  section.append(
    element('strong', '排班变更单'),
    element('p', change.original_name + ' 的本周工时由 ' + formatWorkTime(change.original_before_minutes) +
      ' 调整为 ' + formatWorkTime(change.original_after_minutes)),
    element('p', change.replacement_name + ' 的本周工时由 ' + formatWorkTime(change.replacement_before_minutes) +
      ' 调整为 ' + formatWorkTime(change.replacement_after_minutes)),
    element('p', (change.classification === '异常请假' ? '事后成本记录 ' : '班次成本 ') +
      money(change.before_cost_cents) + ' → ' + money(change.after_cost_cents) + '（差额 ' + costChange + '）'),
    element('p', '计入加班时长 ' + formatWorkTime(change.before_overtime_minutes) + ' → ' +
      formatWorkTime(change.after_overtime_minutes)),
    element('p', '候补顺位第 ' + change.rank + ' 名。' + change.reasons.join('、') + '。'),
  );
  if (change.before_pay) section.append(element('p', '原班 ' + payBreakdown(change.before_pay), 'muted'));
  if (change.after_pay) section.append(element('p', '替班 ' + payBreakdown(change.after_pay), 'muted'));
  return section;
}

function analysisBanner(analysis, candidates = []) {
  const card = element('div', undefined, 'analysis-banner');
  if (!analysis) return card;
  card.append(element('strong', analysis.classification), element('p', analysis.reason));
  const normal = analysis.classification === '正常请假';
  const priority = normal ? '人员配置 ＞ 工时合规 ＞ 成本' :
    analysis.classification === '异常请假' ? '全门店候补 · 按工时余量排序' : '提交店长审核 · 工时红线继续生效';
  card.append(element('p', priority, 'muted'));
  if (normal && candidates.length) {
    const staffed = candidates.filter(p => !p.staffing_issues.length && !p.cross_store);
    const legal = staffed.filter(p => !p.hour_issues.length);
    card.append(element('p', staffed.length + ' 人可补齐岗位 → ' + legal.length + ' 人通过工时核验 → ' +
      candidates.filter(p => p.eligible).length + ' 人进入成本排序', 'muted'));
  }
  return card;
}

let scenarioWeek;
function renderScenarios() {
  if (scenarioWeek === snapshot.week_start) return;
  scenarioWeek = snapshot.week_start;
  const [mon, , wed, thu] = snapshot.dates;
  const scenarios = [
    ['正常情况', dateLabel(wed, 2) + ' · 禾岸咖啡',
      '叶舟午高峰请假。比较同店候补的费用，确认一人后查看午高峰班表。',
      wed + '（周三）禾岸咖啡叶舟 12:00–14:00 请假。'],
    ['异常情况', dateLabel(mon, 0) + ' · 禾岸咖啡',
      '两名资深同日请假。先确认早班，再给晚班确认跨店候补并查看备案。',
      mon + '（周一）禾岸咖啡林可 06:30–14:00 请假；' +
      mon + '（周一）禾岸咖啡陈晓 13:30–21:00 请假。'],
    ['极端情况', dateLabel(thu, 3) + ' · 栖桥咖啡',
      '宋雨请假且全门店无法合规补位。模拟店长审核后，看周排班何时临时歇店。',
      thu + '（周四）栖桥咖啡宋雨 07:00–11:00 请假。'],
  ];
  $('#scenario-list').replaceChildren(...scenarios.map(([title, date, description, sample]) => {
    const card = element('article', undefined, 'scenario');
    const button = element('button', '填入' + title);
    button.addEventListener('click', () => {
      resetConversation();
      feedback('');
      message.value = sample;
      message.focus();
    });
    card.append(element('h3', title), element('p', date, 'muted'), element('p', description), button);
    return card;
  }));
}

function reviewCard(review, request) {
  const {plan} = review;
  const card = element('div', undefined, 'review-card');
  card.append(element('strong', plan.kind + ' · ' + review.status),
    element('p', plan.reason),
    element('p', '受影响时段 ' + plan.windows.map(timeRange).join('、')));
  if (plan.staff_id) {
    card.append(element('p', '候补来自 ' + plan.from_store + '，员工 ' + plan.name));
  }
  if (plan.coverage) {
    for (const part of plan.coverage) {
      card.append(element('p', timeRange([part.start, part.end]) + ' ' + part.names.join('、')));
    }
    if (plan.closed_windows?.length) {
      card.append(element('p', '临时歇店时段 ' + plan.closed_windows.map(timeRange).join('、')));
    }
  }
  if (review.note) card.append(element('p', '审核备注 ' + review.note));
  if (review.status === '待店长审核') {
    const note = element('input');
    note.placeholder = '审核备注（选填）';
    note.setAttribute('aria-label', '审核备注');
    note.maxLength = 300;
    const tools = element('div', undefined, 'review-actions');
    tools.append(note);
    for (const approve of [true, false]) {
      const button = element('button', approve ? '模拟店长通过' : '模拟店长驳回');
      button.addEventListener('click', () => runReviewAction(button, 'review', {
        request_id: request.id, approve, plan, note: note.value.trim(),
      }));
      tools.append(button);
    }
    card.append(tools);
  }
  return card;
}

async function runReviewAction(button, endpoint, payload) {
  const buttons = button.closest('.review-card').querySelectorAll('button');
  buttons.forEach(item => { item.disabled = true; });
  const showMessage = currentPage === 'work' ? feedback : (text) => {
    const alert = $('#record-notice');
    alert.textContent = text;
    alert.hidden = false;
  };
  try {
    const response = await api(endpoint, payload);
    await refresh();
    mergeCaseUpdates(response.updates, payload.request_id);
    if (currentPage === 'work') showAnalysis();
    scheduleChanges?.postMessage('schedule-updated');
    showMessage(response.message, true);
  } catch (error) {
    showMessage(error.message);
  } finally {
    buttons.forEach(item => { item.disabled = false; });
  }
}

function mergeCaseUpdates(updates, changedId) {
  const byId = new Map(updates.map(item => [item.request.id, item]));
  analyses = analyses.map(item => {
    if (byId.has(item.request.id)) return byId.get(item.request.id);
    const saved = changedId === item.request.id && snapshot.requests.find(entry => entry.id === changedId);
    return saved ? {...item, request: saved, review: saved.review, analysis: saved.analysis_details,
      applied: saved.status, change: saved.change_details} : item;
  });
}

let refreshSequence = 0;
async function refresh() {
  const sequence = ++refreshSequence;
  const query = new URLSearchParams();
  if (selectedDate) query.set('date', selectedDate);
  if (currentPage === 'records') query.set('history', '1');
  const latest = await api('dashboard?' + query);
  if (sequence !== refreshSequence) return;
  snapshot = latest;
  if (!snapshot.dates.includes(selectedDate)) selectedDate = snapshot.dates.includes(snapshot.today) ? snapshot.today : snapshot.dates[0];
  selectedDay = snapshot.dates.indexOf(selectedDate);
  setDateContext();
  $('#load-error').hidden = true;
  if (currentPage === 'work') {
    $('#parser-mode').textContent = snapshot.model ? '云端解析 · ' + snapshot.model : '本地规则解析';
    renderSchedule();
    renderScenarios();
    if (sequence === 1 && location.hash === '#leave-scenarios') $('#leave-scenarios').scrollIntoView({block: 'start'});
  }
  if (currentPage === 'employees') renderEmployees();
  if (currentPage === 'rules') renderRules();
  if (currentPage === 'records') {
    const records = snapshot.requests.map(request => {
      const row = element('details', undefined, 'record');
      row.open = request.review?.status === '待店长审核';
      row.append(element('summary', [request.name + '请假', dateLabel(request.date, request.day), request.status].join(' · ')));
      row.append(element('p', [request.store, request.role, timeRange([request.leave_start ?? request.start, request.leave_end ?? request.end]),
        request.replacement_name ? '替班 ' + request.replacement_name : ''].filter(Boolean).join(' · ')));
      row.append(element('p', request.note, 'muted'));
      for (const part of request.relay_parts) {
        row.append(element('p', part.name + ' · ' + timeRange([part.start,part.end]) +
          (request.status === '已接力' ? ' · 已登记奖励 ' + money(part.reward_cents) : ' · ' + request.status)));
      }
      if (request.analysis_details) row.append(analysisBanner(request.analysis_details));
      if (request.change_details) row.append(changeSlip(request.change_details));
      if (request.review) row.append(reviewCard(request.review, request));
      for (const entry of snapshot.audit.filter(item => item.request_id === request.id).reverse()) {
        row.append(element('p', entry.created + ' UTC · ' + entry.detail, 'muted'));
      }
      row.id = 'record-' + request.id;
      if (location.hash === '#' + row.id) row.open = true;
      return row;
    });
    $('#record-list').replaceChildren(...(records.length ? records : [element('p', '暂无处理记录。', 'muted')]));
    if (location.hash.startsWith('#record-')) document.getElementById(location.hash.slice(1))?.scrollIntoView();
  }
}

function relayPanel(data) {
  const panel = element('details', undefined, 'record');
  panel.append(element('summary', '员工回复与分段接力'));
  const held = data.relay.parts;
  panel.open = held.length > 0;
  for (const part of held) panel.append(element('p', part.name + ' 已承诺 ' + timeRange([part.start, part.end])));
  for (const refusal of data.relay.declines) panel.append(element('p', refusal.name + ' 已拒绝：' + refusal.reason));
  panel.append(element('p', '待覆盖 ' + data.relay.gaps.map(timeRange).join('、') + '。整班覆盖后按每小时 20 元登记分段奖励。'));
  const people = element('select');
  people.setAttribute('aria-label', '回复员工');
  for (const p of data.candidates.filter(p => p.category === data.shift.role)) {
    people.add(new Option(p.name + ' · ' + p.store, p.id));
  }
  const text = element('input');
  text.setAttribute('aria-label', '可接时段或拒绝原因');
  text.placeholder = '可接时段，如 09:00 到 11:00，或拒绝原因';
  text.maxLength = 200;
  panel.append(people, text);
  for (const [action, title] of [['counter', '确认可接时段'], ['decline', '记录拒绝'], ['release', '释放暂定时段']]) {
    if (action === 'release' && !held.length) continue;
    const button = element('button', title);
    button.onclick = async () => {
      const payload = {request_id: data.request.id, replacement: Number(people.value)};
      if (action === 'decline') payload.reason = text.value;
      if (action === 'counter') payload.time_reply = text.value;
      const buttons = [...panel.querySelectorAll('button')];
      buttons.forEach(b => { b.disabled = true; });
      try {
        const response = await api(action, payload);
        await refresh();
        mergeCaseUpdates(response.updates, data.request.id);
        showAnalysis();
        feedback(response.message, true);
      } catch (error) {
        feedback(error.message);
      } finally {
        buttons.forEach(b => { b.disabled = false; });
      }
    };
    panel.append(button);
  }
  return panel;
}

function showAnalysis() {
  result.replaceChildren(element('h2', '替班分析'));
  if (!analyses.length) {
    result.append(element('div', '提交请假消息后，这里会显示缺岗和候选人的判定依据。', 'empty'));
  }
  for (const data of analyses) {
    const {request, shift, candidates, applied} = data;
    const section = element('section', undefined, 'case');
    section.append(element('div', [shift.name, dateLabel(shift.date, shift.day), shift.store, shift.role,
      time(shift.start) + '–' + time(shift.end), applied || request.status].join(' · '), 'summary'));
    const scheduleLink = element('button', '查看该日班表', 'schedule-jump');
    scheduleLink.addEventListener('click', () => {
      selectedStore = shift.store;
      selectDate(shift.date);
      $('#schedule').scrollIntoView({block: 'start'});
    });
    section.append(scheduleLink);
    if (!applied && data.relay) section.append(relayPanel(data));
    section.append(analysisBanner(data.analysis, candidates));
    if (data.review) section.append(reviewCard(data.review, request));
    const excluded = element('details', undefined, 'excluded');
    const excludedCount = candidates.filter(person => !person.eligible).length;
    const first = candidates.find(person => person.eligible);
    if (!applied && first) {
      data.invited = request.invited_staff;
      const invited = candidates.find(person => person.id === data.invited && person.eligible);
      if (invited) section.append(element('p', '已模拟通知 ' + invited.name + '，等待回复。', 'hint'));
    }
    excluded.append(element('summary', '查看 ' + excludedCount + ' 名未入选员工及原因'));
    let rank = 0;
    for (const candidate of applied ? [] : candidates) {
      const row = element('div', undefined, 'candidate');
      const description = element('div');
      description.append(element('strong', candidate.name + ' · ' + candidate.store),
        element('small', candidate.reasons.join('、')));
      row.append(description);
      if (candidate.eligible) {
        rank += 1;
        description.append(element('small', '周工时 ' + formatWorkTime(candidate.weekly_minutes) + ' → ' +
          formatWorkTime(candidate.projected_minutes) + ' · 顺位 ' + rank));
        if (data.analysis.classification === '正常请假') {
          description.append(element('small', payBreakdown(candidate.pay)),
            element('small', '本班合计 ' + money(candidate.cost_cents)));
        } else {
          const left = candidate.weekly_limit_minutes - candidate.projected_minutes;
          description.append(element('small', '替班后周工时余量 ' + formatWorkTime(left) +
            (candidate.cross_store ? ' · 确认后自动备案' : '')));
        }
        const shared = analyses.some(other => other !== data && !other.applied &&
          other.shift.date === shift.date && other.shift.start < shift.end && other.shift.end > shift.start &&
          other.candidates.some(person => person.id === candidate.id && person.eligible));
        if (shared) description.append(element('small', '同时符合另一缺岗条件，只能确认其中一个班次。'));
        const button = element('button', data.invited === candidate.id ? '模拟同意并确认' : '模拟通知');
        button.disabled = Boolean(data.relay?.parts.length);
        button.addEventListener('click', async () => {
          const buttons = result.querySelectorAll('button');
          buttons.forEach(choice => { choice.disabled = true; });
          try {
            const endpoint = data.invited === candidate.id ? 'confirm' : 'invite';
            const response = await api(endpoint, {request_id: request.id, replacement: candidate.id});
            selectedDate = shift.date;
            selectedStore = shift.store;
            await refresh();
            mergeCaseUpdates(response.updates, request.id);
            showAnalysis();
            scheduleChanges?.postMessage('schedule-updated');
            feedback(response.message, true);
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
    if (!applied && excludedCount) section.append(excluded);
    if (data.change) section.append(changeSlip(data.change));
    result.append(section);
  }
}

function resetConversation() {
  conversation = [];
  message.value = '';
  message.placeholder = selectedDate ? '例如 ' + selectedDate + '，叶舟午高峰请假。' : '请输入员工姓名、日期和时段';
  $('#restart').hidden = true;
  $('#analyze').textContent = '分析替班方案';
}

$('#restart').addEventListener('click', () => {
  resetConversation();
  feedback('');
  message.focus();
});

$('#previous-week').addEventListener('click', () => selectDate(dateOffset(selectedDate, -7)));
$('#next-week').addEventListener('click', () => selectDate(dateOffset(selectedDate, 7)));
$('#current-week').addEventListener('click', () => selectDate(snapshot.today));
$('#calendar-date').addEventListener('change', event => {
  if (event.target.value) selectDate(event.target.value);
});
$('#reset-week').addEventListener('click', () => confirmScheduleAction(
  '恢复本周初始班表', weekLabel() + ' 的两家门店将恢复基础班表。该周的请假、调班和应急方案会撤销，处理记录会保留。',
  '确认恢复', 'reset-week', {date: snapshot.week_start},
));

$('#intake').addEventListener('submit', async event => {
  event.preventDefault();
  const input = message.value.trim();
  if (!input || scheduleMutation) return;
  feedback('');
  $('#analyze').disabled = true;
  try {
    const messages = [...conversation, input];
    const data = await api('analyze', {messages, date: selectedDate});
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
    selectedDate = analyses[0].shift.date;
    selectedStore = analyses[0].shift.store;
    showAnalysis();
    feedback(data.mode + '完成，共识别 ' + analyses.length + ' 个受影响班次。', true);
    await refresh();
    scheduleChanges?.postMessage('schedule-updated');
  } catch (error) {
    feedback(error.message);
  } finally {
    $('#analyze').disabled = false;
  }
});


const scheduleChanges = typeof BroadcastChannel === 'function' ? new BroadcastChannel('coffeeops-calendar') : null;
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
openRequestFromLink(item => { selectedDate = item.shift.date; }).catch(error => feedback(error.message));

if (currentPage === 'work') window.addEventListener('focus', reloadDashboard);
