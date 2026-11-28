const $ = (selector) => document.querySelector(selector);
const message = $('#message');
const result = $('#result');
const notice = $('#notice');

const days = ['周一', '周二', '周三', '周四', '周五', '周六', '周日'];
let selectedDay = 0;
let selectedStore = '禾岸咖啡';
let snapshot;
let conversation = [];
let analyses = [];
const currentPage = {'/studio/employees': 'employees', '/studio/records': 'records'}[location.pathname] || 'work';
if (location.pathname === '/studio/' && location.hash === '#records') location.replace('/studio/records');
document.querySelector('#' + currentPage + '-page').hidden = false;
for (const link of document.querySelectorAll('nav a')) {
  if (link.pathname === location.pathname) {
    link.classList.add('active');
    link.setAttribute('aria-current', 'page');
  }
}

function assignee(shift) {
  const cell = element('span', undefined, 'assignee');
  if (!shift) {
    cell.append(element('small', '未排班', 'shift-status'));
    return cell;
  }
  cell.append(element('span', shift.name));
  const request = snapshot.requests.find(item => item.shift_id === shift.id && item.version === shift.version);
  if (request || shift.version) {
    cell.append(element('small', request?.status || '已调班', request ? 'shift-status pending' : 'shift-status'));
  }
  return cell;
}

function renderSchedule() {
  const stores = [...new Set(snapshot.shifts.map(shift => shift.store))];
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
  const service = shifts.filter(s => ['咖啡师','收银'].includes(s.role));
  const boundaries = [...new Set(service.flatMap(s => [s.start,s.end]))].sort((a,b) => a-b);
  $('#shift-list').replaceChildren(...boundaries.slice(0,-1).map((start,index) => {
    const end = boundaries[index+1];
    const row = tableRow([start<780 ? '早班' : start<1080 ? '中班' : '晚班', time(start)+'–'+time(end)]);
    for (const role of ['咖啡师','收银']) {
      const cell = element('td');
      cell.append(assignee(service.find(s => s.role===role && s.start<=start && s.end>=end)));
      row.append(cell);
    }
    return row;
  }));
  const visits = shifts.filter(shift => shift.role === '店长');
  const counter = shifts.filter(s=>['专席咖啡师','远程核单'].includes(s.role));
  $('#special-duty').replaceChildren(element('strong','专席与支援'),...counter.map(s=>{
    const line=element('span',s.role+' '+time(s.start)+'–'+time(s.end)+' ','visit-line');
    line.append(assignee(s));return line;
  }));
  if (!counter.length) $('#special-duty').append(element('span','当日无专席班次'));
  $('#manager-visit').replaceChildren(element('strong','店长巡店'), ...visits.map(visit => {
    const line = element('span', undefined, 'visit-line');
    line.append(assignee(visit), element('span', time(visit.start) + '–' + time(visit.end)));
    return line;
  }));
}

function formatWorkTime(minutes) {
  const hours = Math.floor(minutes / 60);
  const remainder = minutes % 60;
  return remainder ? hours + ' 小时 ' + remainder + ' 分' : hours + ' 小时';
}

function renderEmployees() {
  const minutesByEmployee = new Map();
  for (const shift of snapshot.shifts) {
    const prior = minutesByEmployee.get(shift.staff_id) || 0;
    minutesByEmployee.set(shift.staff_id, prior + shift.end - shift.start);
  }
  const stores = [...new Set(snapshot.staff.map(person => person.store))];
  if (!stores.includes(selectedStore)) selectedStore = stores[0];
  storeSwitch('#employee-stores', stores, selectedStore, store => {
    selectedStore = store;
    renderEmployees();
  });
  const roles = ['店长','专席咖啡师','咖啡师','收银','机动伙伴'];
  const team = snapshot.staff.filter(person => person.store === selectedStore);
  team.sort((a,b) => roles.indexOf(a.position) - roles.indexOf(b.position));
  $('#staff-list').replaceChildren(...team.map(person =>
    tableRow([person.name, person.position, formatWorkTime(minutesByEmployee.get(person.id) || 0), person.skills.split(',').join('、')])));
}

let refreshSequence = 0;
async function refresh() {
  const sequence = ++refreshSequence;
  const latest = await api('dashboard');
  if (sequence !== refreshSequence) return;
  snapshot = latest;
  $('#load-error').hidden = true;
  if (currentPage === 'work') {
    $('#parser-mode').textContent = snapshot.model ? '云端解析 · ' + snapshot.model : '本地规则解析';
    renderSchedule();
    const example = snapshot.shifts.find(s => s.store === '禾岸咖啡' && s.role === '收银' &&
      s.start === 1080 && s.end === 1320 && !snapshot.requests.some(r =>
        r.shift_id === s.id && r.version === s.version && r.status === '店长已接管'));
    if (example) $('#relay-example').dataset.message = example.name + days[example.day] + '晚班请假。';
  }
  if (currentPage === 'employees') renderEmployees();
  if (currentPage === 'records') {
    const records = snapshot.requests.map(request => {
      const row = element('details', undefined, 'record');
      row.append(element('summary', [request.name + '请假', days[request.day], request.status, request.archived ? '历史班表' : ''].filter(Boolean).join(' · ')));
      row.append(element('p', [request.store, request.role, time(request.start) + '–' + time(request.end),
        request.replacement_name ? '替班 ' + request.replacement_name : ''].filter(Boolean).join(' · ')));
      row.append(element('p', request.note, 'muted'));
      if (request.reward_yuan > 0) {
        row.append(element('p', (request.replacement_name || '接力合计') + ' · 已登记现金奖励 ' + request.reward_yuan + ' 元'));
      }
      for (const part of snapshot.segments.filter(p => p.request_id===request.id)) {
        row.append(element('p',part.name+' · '+time(part.start)+'–'+time(part.end)+' · '+
          (part.booked ? '已登记 ¥'+(part.cents/100).toFixed(2) : '暂定意向')));
      }
      if (!request.archived && ['待确认', '待人工处理', '待店长审核','待白天联系'].includes(request.status)) {
        const link = element('a', request.status === '待店长审核' ? '打开店长审核' : '继续处理替班');
        link.href = '/studio/#request-' + request.id;
        row.append(link);
      }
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

async function submitReply(path, data, payload) {
  const buttons = result.querySelectorAll('button');
  buttons.forEach(button => { button.disabled = true; });
  try {
    const response = await api(path, {request_id: data.request.id, expected:data.offer, ...payload});
    const updates = new Map((response.updates || []).map(item => [item.request.id, item]));
    updates.set(data.request.id, response.case);
    analyses = analyses.map(item => updates.get(item.request.id) || item);
    selectedDay = data.shift.day;
    selectedStore = data.shift.store;
    if (response.case.request.status === '已调整') scheduleChanges?.postMessage('confirmed');
    showAnalysis();
    feedback(response.message, true);
    await refresh();
  } catch (error) {
    feedback(error.message);
    // A second tab may have answered the invitation first.
    await restoreNegotiations().catch(() => {});
  } finally {
    buttons.forEach(button => { button.disabled = false; });
  }
}

function noteForm(label, action, onSubmit) {
  const form = element('form', undefined, 'reply-form');
  const field = element('label', label);
  const input = element('textarea');
  input.required = true;
  input.maxLength = 200;
  input.rows = 2;
  field.append(input);
  form.append(field, element('button', action));
  form.addEventListener('submit', event => {
    event.preventDefault();
    if (!input.value.trim()) {
      input.setCustomValidity('请填写' + label);
      input.reportValidity();
      return;
    }
    onSubmit(input.value.trim());
  });
  input.addEventListener('input', () => input.setCustomValidity(''));
  return form;
}

function showAnalysis() {
  result.replaceChildren(element('h2', '替班分析'));
  for (const data of analyses) {
    const {request, shift, candidates, declines} = data;
    const section = element('section', undefined, 'case');
    section.append(element('div', [shift.name, days[shift.day], shift.store, shift.role,
      time(shift.start) + '–' + time(shift.end), request.status].join(' · '), 'summary'));
    for (const part of data.segments) {
      section.append(element('p', (part.booked ? '已落班 · ' : '暂定意向 · ') + part.name+' · '+
        time(part.start)+'–'+time(part.end)+(part.booked ? ' · ¥'+(part.cents/100).toFixed(2) : ''),'relay-line'));
    }
    if (data.gaps.length && !['已调整','已撤销'].includes(request.status)) {
      section.append(element('p','尚待覆盖 · '+data.gaps.map(([a,b])=>time(a)+'–'+time(b)).join('、'),'reply-note'));
    }
    for (const reply of declines) {
      section.append(element('p', reply.name + ' 已拒绝 · ' + reply.reason, 'reply-note'));
    }
    if (data.protected_cups) {
      const link=element('a','查看 '+data.protected_cups+' 杯预约 · 交接时间须避开制作过程');
      link.href='/studio/bar#'+encodeURIComponent(shift.store);section.append(link);
    }
    if (request.status === '已调整') {
      section.append(element('p', (request.replacement_name || '接力员工') + ' 已接班' +
        (request.reward_yuan ? ' · 已登记现金奖励 ' + request.reward_yuan + ' 元' : '')));
    } else if (['待店长审核','待白天联系'].includes(request.status)) {
      section.append(element('p', request.status==='待白天联系'?'夜间静默中。可在预约制作台切换至白天继续联络，或由店长接管。':'合规候补已用尽。请由' + shift.store + '店长审核并安排后续处理。'),
        noteForm('店长处理意见', '确认审核并接管缺岗', note => submitReply('review', data, {note})));
    } else if (request.status === '店长已接管') {
      section.append(element('p', '缺岗由店长跟进 · ' + request.manager_note));
    }
    const excluded = element('details', undefined, 'excluded');
    const remaining = candidates.filter(person => !declines.some(reply => reply.staff_id === person.id) && !data.segments.some(part=>part.staff_id===person.id));
    const invited = remaining.find(person => person.id === request.invited_staff);
    const ordered = invited ? [invited, ...remaining.filter(person => person !== invited)] : remaining;
    const excludedCount = remaining.filter(person => !person.eligible).length;
    excluded.append(element('summary', '查看 ' + excludedCount + ' 名未入选员工及原因'));
    let queuePosition = 0;
    for (const candidate of ordered) {
      const row = element('div', undefined, 'candidate');
      const description = element('div');
      description.append(element('strong', candidate.name + ' · ' + candidate.store),
        element('small', candidate.reasons.join('、')+(candidate.offer?' · '+candidate.offer.map(time).join('–'):'')));
      row.append(description);
      if (candidate.eligible) {
        const shared = analyses.some(other => other !== data && other.request.status === '待确认' &&
          other.shift.day === shift.day && other.shift.start < shift.end && other.shift.end > shift.start &&
          other.candidates.some(person => person.id === candidate.id && person.eligible) &&
          !other.declines.some(reply => reply.staff_id === candidate.id));
        if (shared) description.append(element('small', '也是另一缺岗的候补，接班后将复核可用时段。'));
        if (candidate.id === request.invited_staff) {
          row.classList.add('invitation');
          description.prepend(element('small', '已邀请 · 模拟员工回复'));
          description.append(element('strong', '每小时 ' + data.hourly_yuan + ' 元 · 此段预计 ' + data.offer_yuan + ' 元'));
          const accept = element('button', '同意替班', 'primary');
          accept.addEventListener('click', () => submitReply('confirm', data, {replacement: candidate.id}));
          const decline = element('details', undefined, 'decline');
          decline.append(element('summary', '拒绝替班'), noteForm('拒绝原因', '提交拒绝',
            reason => submitReply('decline', data, {replacement: candidate.id, reason})));
          const counter = element('details',undefined,'decline');
          counter.append(element('summary','只能接部分时段'),noteForm('能接的时间（如“只能上到20:00”）','提交接力时段',
            time_reply=>submitReply('counter',data,{replacement:candidate.id,time_reply})));
          row.append(accept, counter, decline);
        } else {
          description.append(element('small', '待顺延 · 第 ' + (++queuePosition) + ' 位'));
        }
      }
      (candidate.eligible ? section : excluded).append(row);
    }
    if (excludedCount) section.append(excluded);
    result.append(section);
  }
}

function resetConversation() {
  conversation = [];
  message.value = '';
  message.placeholder = '例如：周一早班林可和许晴都临时请假。';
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
    history.replaceState(null, '', '#request-' + analyses.map(item => item.request.id).join(','));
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


const scheduleChanges = typeof BroadcastChannel === 'function' ? new BroadcastChannel('coffeeops-studio') : null;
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
async function restoreNegotiations() {
  const match = /^#request-(\d+(?:,\d+)*)$/.exec(location.hash);
  if (currentPage !== 'work' || !match) return;
  const restored = await Promise.all(match[1].split(',').map(id => api('resume', {request_id: Number(id)})));
  analyses = restored;
  selectedDay = restored[0].shift.day;
  selectedStore = restored[0].shift.store;
  showAnalysis();
  await refresh();
}

if (currentPage === 'work' && /^#request-\d/.test(location.hash)) {
  restoreNegotiations().catch(error => { feedback(error.message); reloadDashboard(); });
} else {
  reloadDashboard();
}
