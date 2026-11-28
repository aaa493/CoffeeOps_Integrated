'use strict';
const $=selector=>document.querySelector(selector);
const weekdays=['周一','周二','周三','周四','周五','周六','周日'];
const stores=['禾岸咖啡','栖桥咖啡'];
function time(n){return [Math.floor(n/60),n%60].map(x=>String(x).padStart(2,'0')).join(':');}
function node(tag,text,cls){const el=document.createElement(tag);if(text!==undefined)el.textContent=text;if(cls)el.className=cls;return el;}
function options(select,pairs){select.replaceChildren(...pairs.map(([v,t])=>new Option(t,String(v))));}
function label(title,control){const field=node('label',title);field.append(control);return field;}
function btn(title,fn,cls){const el=node('button',title,cls);el.type='button';el.onclick=fn;return el;}
function selectBox(pairs){const el=node('select');options(el,pairs);return el;}
function notice(message='',bad=false){$('#notice').textContent=message;$('#notice').classList.toggle('error',bad);}

let busy=false;
async function action(fn){
 if(busy)return;busy=true;
 try{notice();await fn();}catch(e){notice(e.message,true);$('#notice').scrollIntoView({block:'nearest'});}finally{busy=false;}
}
options($('#store'),stores.map(s=>[s,s]));


const calendarMode = location.pathname.startsWith('/calendar/');
const workspacePath = calendarMode ? '/calendar/' : '/studio/';
const context = new URLSearchParams(location.search);
if (stores.includes(context.get('store'))) $('#store').value = context.get('store');
const today = new Intl.DateTimeFormat('sv-SE', {
  timeZone: 'Asia/Shanghai', year: 'numeric', month: '2-digit', day: '2-digit'
}).format(new Date());
const initialDate = context.get('date') || today;

function dayControl(value) {
  if (!calendarMode) {
    const select = selectBox(weekdays.map((name, index) => [index, name]));
    select.value = value;
    return select;
  }
  const input = node('input');
  input.type = 'date';
  input.required = true;
  input.value = value;
  return input;
}

function installDayControl(selector) {
  const old = $(selector);
  const field = dayControl(calendarMode ? initialDate : 0);
  field.id = old.id;
  old.replaceWith(field);
  return field;
}

function dayFields(value) {
  return calendarMode ? {date: value} : {day: Number(value)};
}

function dayValue(row) {
  return calendarMode ? row.date : row.day;
}

function dayText(row) {
  return [row.date, weekdays[row.day]].filter(Boolean).join(' ');
}

function updateCalendarLinks(date, store) {
  if (!calendarMode) return;
  const params = new URLSearchParams({date, store});
  for (const anchor of document.querySelectorAll('header a')) {
    const url = new URL(anchor.href);
    if (url.pathname.startsWith(workspacePath)) {
      url.search = params;
      anchor.href = url;
    }
  }
  const here = new URL(location.href);
  here.search = params;
  history.replaceState(null, '', here);
}
