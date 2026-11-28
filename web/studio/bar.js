'use strict';
let desk,seq=0;
const store=$('#store'),clockDay=installDayControl('#clock-day'),person=$('#person');
const initialStore=decodeURIComponent(location.hash.slice(1));if(stores.includes(initialStore))store.value=initialStore;
options($('#rest'),[[-1,'无'],...weekdays.map((d,i)=>[i,d])]);
function prefs(){const p=desk.preferences.find(x=>x.id===Number(person.value));if(!p)return;
 $('#rest').value=p.rest;$('#cross').checked=p.cross_ok;$('#night').checked=p.night_ok;
 $('#stats').textContent='近 28 天已发送 '+p.contacts+(calendarMode ? ' 次联络。' : ' 次邀请。同等条件下，优先联系被邀请次数较少的人。');
}
async function change(payload,message){
 await api('bar',{...payload,store:store.value});await refresh();notice(message||'已保存。');
}
function clockAt(b,when){
 return change({action:'clock',...dayFields(dayValue(b)),minute:b[when]},'演示时钟已更新。');
}
function renderOrder(b){
 const card=node('article',undefined,'order');
 const head=node('div',undefined,'item-title');head.append(node('h3',b.name+' · '+b.status),node('span','¥'+b.price,'price'));
 card.append(head,node('p',dayText(b)+' '+time(b.start)+'–'+time(b.end)+' · '+(b.chef||'专席待落实')+' · '+b.ticket));
 if(b.issue)card.append(node('p',b.issue+(b.status==='制作中'?'。':'。请恢复制作条件或与顾客改约。'),'problem'));
 const actions=node('div',undefined,'actions');
 const click=(title,fn,cls)=>btn(title,()=>action(fn),cls);
 if(['待核单','已核单'].includes(b.status)){
   const link=node('a','查看或改约');link.href=workspacePath+'menu'+(calendarMode?'?'+new URLSearchParams({date:b.date,store:b.store}):'')+'#'+new URLSearchParams({ticket:b.ticket,store:b.store});actions.append(link);
 }
 if(b.status==='待核单'&&!b.issue){
   if(desk.local_clerk)actions.append(click('本店核单',()=>change({action:'check',ticket:b.ticket},'本店已核单。')));
   else actions.append(node('small','当前本店收银缺岗。','note'),click('演示到预约时间',()=>clockAt(b,'start')));
   if(desk.remote_team.length){
     const staff=selectBox(desk.remote_team.map(p=>[p.id,p.store+' · '+p.name]));
     actions.append(label('跨店远程支援',staff),click('同意远程核单',()=>change({action:'remote',ticket:b.ticket,staff_id:Number(staff.value)},'已登记 15 分钟远程支援。')));
   }else actions.append(node('small','当前没有可远程支援的员工。','note'));
 }
 if(b.status==='已核单'||b.status==='制作中'){
   const making=b.status==='制作中';
   const maker=selectBox(desk.chefs.map(p=>[p.id,p.name]));
   const actual=desk.chefs.find(p=>p.name===b.chef);if(actual)maker.value=actual.id;
   const when=making?'end':'start';
   actions.append(click(making?'演示到结束时间':'演示到预约时间',()=>clockAt(b,when)),
     label('实际制作人',maker),click(making?'登记出品':'凭预约开工',()=>change({
       action:making?'finish':'start',ticket:b.ticket,staff_id:Number(maker.value)},making?'已完成并登记出品。':'已开始制作。'),'primary'));
 }
 if(b.support_cents)card.append(node('p','远程核单奖励 ¥'+(b.support_cents/100).toFixed(2),'note'));
 const log=node('details');const list=node('ul');b.history.forEach(h=>list.append(node('li',h)));log.append(node('summary','流转记录'),list);
 card.append(actions,log);return card;
}
async function refresh(){
 const version=++seq;
 const data=await api('bar',{action:'desk',store:store.value,...(calendarMode ? {date:$('#queue-date').value} : {})});if(version!==seq)return;desk=data;
 const {equipment,clock}=desk;clockDay.value=dayValue(clock);$('#clock-time').value=time(clock.minute);
 if (calendarMode) updateCalendarLinks($('#queue-date').value,store.value);
 else document.querySelector('nav a[href="menu"], nav a[href*="/studio/menu"]').href='/studio/menu#'+new URLSearchParams({store:store.value});
 const open=desk.bookings.filter(b=>['待核单','已核单','制作中'].includes(b.status));
 $('#overview').textContent=store.value+' · '+dayText(clock)+' '+time(clock.minute)+' · 进行中 '+open.length+' 单 · 需处理 '+open.filter(b=>b.issue).length+' 单';
 $('#equipment').textContent=(equipment.machine_ok?'意式机可用':'意式机停机')+' · '+(equipment.quick?'已批准快取':equipment.machine_ok?'常规菜单':'快取待批准');
 $('#machine').textContent=equipment.machine_ok?'模拟意式机停机':'确认设备恢复';
 $('#supply').textContent=equipment.quick?'恢复完整菜单':'批准快取菜单';
 $('#supply').disabled=Boolean(equipment.quick&&!equipment.machine_ok);
 const active=person.value;options(person,desk.preferences.map(p=>[p.id,p.store+' · '+p.name]));if(active)person.value=active;prefs();
 $('#queue').replaceChildren(...(desk.bookings.length?desk.bookings.map(renderOrder):[node('p','本店尚无预约。顾客提交限定咖啡预约后，会在这里出现。','note')]));
}
store.onchange=()=>{if (!calendarMode) history.replaceState(null,'','#'+encodeURIComponent(store.value));refresh().catch(e=>notice(e.message,true));};
$('#refresh').onclick=()=>action(refresh);person.onchange=prefs;
$('#machine').onclick=()=>action(()=>change({action:desk.equipment.machine_ok?'fault':'restore'},'已重新评估设备、菜单与预约。'));
$('#supply').onclick=()=>action(()=>change({action:desk.equipment.quick?'full':'quick'},'顾客菜单已更新。'));
$('#clock-form').onsubmit=e=>{e.preventDefault();const [h,m]=$('#clock-time').value.split(':').map(Number);
 action(()=>change({action:'clock',...dayFields(clockDay.value),minute:h*60+m},'联络时钟已更新。'));};
$('#prefs').onsubmit=e=>{e.preventDefault();action(()=>change({action:'preferences',staff_id:Number(person.value),rest:Number($('#rest').value),
 cross_ok:$('#cross').checked,night_ok:$('#night').checked},'员工意愿已保存。'));};
if (calendarMode) {
 $('#queue-filter').hidden=false;
 $('#queue-date').value=initialDate;
 $('#queue-date').onchange=()=>refresh().catch(e=>notice(e.message,true));
}
refresh().catch(e=>notice(e.message,true));

