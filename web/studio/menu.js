'use strict';
installDayControl('#day');
const ticketKey = calendarMode ? 'calendar-coffee-tickets' : 'coffee-tickets';
let catalog, family='全部', receipt, loadSeq=0, initial=true;
const query=new URLSearchParams(location.hash.slice(1));
if(stores.includes(query.get('store')))$('#store').value=query.get('store');
function saved(){try{return JSON.parse(localStorage.getItem(ticketKey)||'[]');}catch{return [];}}
function remember(ticket){
 const known=[ticket,...saved().filter(t=>t!==ticket)].slice(0,12);
 localStorage.setItem(ticketKey,JSON.stringify(known));
 $('#saved').replaceChildren(...known.map(t=>btn(t,()=>action(()=>openTicket(t)),'ticket')));
}
function productHead(p){const head=node('div',undefined,'item-title');head.append(node('h3',p.name),node('span','¥'+p.price,'price'));return head;}
function renderRegular(){
 const list=catalog.products.filter(p=>!p.minutes);
 const families=['全部',...new Set(list.map(p=>p.family))];
 $('#filters').replaceChildren(...families.map(name=>{
   const b=btn(name,()=>{family=name;renderRegular();});b.setAttribute('aria-pressed',name===family);return b;
 }));
 $('#regular').replaceChildren(...list.filter(p=>family==='全部'||family===p.family).map(p=>{
   const article=node('article',undefined,'drink');
   article.append(productHead(p),node('p',p.notes),node('small',p.family+' · '+p.status));return article;
 }));
}
function renderSpecials(){
 const special=catalog.products.filter(p=>p.minutes);
 $('#specials').replaceChildren(...special.map(p=>{
   const card=node('article',undefined,'special');
   card.append(productHead(p),node('p',p.notes),node('p','每份 '+p.minutes+' 分钟 · 仅限预约','note'));
   if(!p.slots.length){card.append(node('strong','当日暂无可约时段，请换一天或切换门店。'));return card;}
   const picker=selectBox(p.slots.map(s=>[s.start,time(s.start)+'–'+time(s.end)+' · '+s.chef]));
   const form=node('form');const submit=node('button','预约一份','primary');
   form.append(label(p.name+'制作时段',picker),submit);
   form.onsubmit=event=>{event.preventDefault();action(async()=>{
     const order={store:catalog.store,...dayFields(dayValue(catalog)),coffee:p.code,start:Number(picker.value)};
     const key='coffee-pending-'+JSON.stringify(order);
     const nonce=localStorage.getItem(key)||crypto.randomUUID();localStorage.setItem(key,nonce);
     try{
       const res=await api('menu',{action:'book',...order,nonce});
       localStorage.removeItem(key);showReceipt(res.booking);notice('预约已受理，请保存预约码 '+res.booking.ticket+'。');
       $('#receipts').scrollIntoView({block:'center'});await loadMenu();
     }catch(error){await loadMenu();throw error;}
   });};
   card.append(form);return card;
 }));
}
async function loadMenu(){
 const seq=++loadSeq;
 let data=await api('menu',{action:'menu',store:$('#store').value,...dayFields($('#day').value)});
 if(seq!==loadSeq)return;
 if(initial && !calendarMode){
   const first=data.clock.day;
   for(let day=first;day<weekdays.length;day++){
     if(data.day!==day)data=await api('menu',{action:'menu',store:data.store,day});
     if(seq!==loadSeq)return;
     if(data.products.some(p=>p.slots?.length)||day===weekdays.length-1)break;
   }
   $('#day').value=data.day;
 }
 initial=false;catalog=data;
 if (calendarMode) updateCalendarLinks(data.date, data.store);
 else document.querySelector('nav a[href="bar"], nav a[href*="/studio/bar"]').href='/studio/bar#'+encodeURIComponent(data.store);
 $('#service').textContent=data.store+' · '+(calendarMode ? data.date : weekdays[data.clock.day])+' '+time(data.clock.minute)+'（演示时刻供应） · '+data.mode;
 $('#resident').textContent='本店专席咖啡师 '+data.resident+'。每个时段为一份限定咖啡预留完整制作时间。';
 renderSpecials();renderRegular();
}
async function openTicket(ticket){const data=await api('menu',{action:'lookup',ticket:ticket.trim().toUpperCase()});showReceipt(data.booking);}
function showReceipt(b){
 receipt=b;$('#ticket').value=b.ticket;remember(b.ticket);
 const article=node('article');
 article.append(node('h3',b.name+' · '+b.status),node('p',b.store+' · '+dayText(b)+' '+time(b.start)+'–'+time(b.end)+' · ¥'+b.price+
   (b.chef?' · '+b.chef:'')));
 if(b.issue)article.append(node('p',b.issue+(['待核单','已核单'].includes(b.status)?'，可改约其他时段或取消。':'。'),'problem'));
 const history=node('details');const list=node('ul');b.history.forEach(h=>list.append(node('li',h)));
 history.append(node('summary','预约记录'),list);article.append(history);
 if(['待核单','已核单'].includes(b.status)){
   const actions=node('div',undefined,'actions');
   const move=node('div');
   actions.append(btn('选择改约时段',()=>action(async()=>{
     const day=dayControl(dayValue(b));
     const slot=selectBox([]);const submit=node('button','确认改约');let version=0;
     async function fill(){
       const seq=++version;submit.disabled=true;options(slot,[]);
       const data=await api('menu',{action:'menu',store:b.store,...dayFields(day.value),ticket:b.ticket});
       if(seq!==version)return;const choices=data.products.find(p=>p.code===b.coffee).slots.filter(s=>day.value!==String(dayValue(b))||s.start!==b.start);
       options(slot,choices.length?choices.map(s=>[s.start,time(s.start)+'–'+time(s.end)]):[['','暂无可约时段']]);
       submit.disabled=!choices.length;
     }
     day.onchange=()=>fill().catch(e=>notice(e.message,true));
     const form=node('form');form.append(label('改约日期',day),label('新时段',slot),submit);
     form.onsubmit=e=>{e.preventDefault();action(async()=>{
       const res=await api('menu',{action:'move',ticket:b.ticket,...dayFields(day.value),start:Number(slot.value)});
       showReceipt(res.booking);notice('预约时间已更新。');await loadMenu();
     });};move.replaceChildren(form);await fill();
   })),btn('取消预约',()=>action(async()=>{
     if(!confirm('确定取消这份预约并释放时段吗？'))return;
     const res=await api('menu',{action:'cancel',ticket:b.ticket});showReceipt(res.booking);notice('预约已取消。');await loadMenu();
   })));
   article.append(actions,move);
 }
 $('#receipt').replaceChildren(article);
}
$('#lookup').onsubmit=e=>{e.preventDefault();action(()=>openTicket($('#ticket').value));};
$('#store').onchange=()=>{initial=true;loadMenu().catch(e=>notice(e.message,true));};
$('#day').onchange=()=>{initial=false;loadMenu().catch(e=>notice(e.message,true));};
async function refreshView(){await loadMenu();if(receipt)await openTicket(receipt.ticket);}
window.addEventListener('focus',()=>{if(!busy)refreshView().catch(e=>notice(e.message,true));});
(async()=>{
 await loadMenu();
 const incoming=new URLSearchParams(location.hash.slice(1)).get('ticket');
 if(incoming||saved()[0])await openTicket(incoming||saved()[0]);
 if(incoming)$('#receipts').scrollIntoView({block:'start'});
})().catch(e=>notice(e.message,true));

