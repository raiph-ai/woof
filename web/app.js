const $=id=>document.getElementById(id);let rendering='',busy=false,loading=false;const itemOpen=new Set();try{for(const key of JSON.parse(localStorage.getItem('nudge-open-items')||'[]').slice(-100))if(typeof key==='string')itemOpen.add(key);}catch{}let noticeLimit=5;
function node(tag,text,cls){const e=document.createElement(tag);if(text!==undefined)e.textContent=text;if(cls)e.className=cls;return e;}
let dismissedError='',toastTimer;
function notify(text,error=false,kind='action'){const el=$(error?'error':'toast');if(error&&dismissedError===text)return;$(error?'error-message':'toast-message').textContent=text;el.dataset.kind=kind;el.hidden=false;if(!error){clearTimeout(toastTimer);toastTimer=setTimeout(()=>el.hidden=true,6000);}}
function dismissError(){dismissedError=$('error-message').textContent;$('error').hidden=true;}
$('dismiss-error').addEventListener('click',dismissError);$('dismiss-toast').addEventListener('click',()=>$('toast').hidden=true);document.addEventListener('keydown',e=>{if(e.key==='Escape'&&!document.querySelector('dialog[open]'))dismissError();});
async function api(path,data){if(window.nudge?.api){const json=await window.nudge.api(path,data);if(json.error)throw Error(json.error);return json;}const res=await fetch(`/api/${path}`,{method:data!==undefined?'POST':'GET',headers:data!==undefined?{'Content-Type':'application/json'}:{},body:data!==undefined?JSON.stringify(data):undefined});const json=await res.json();if(!res.ok||json.error)throw Error(json.error||`Bridge returned ${res.status}`);return json;}
function textBody(value){if(value==null)return '';return typeof value==='string'?value:JSON.stringify(value,null,2);}
function expandable(item,kind){const d=node('details',undefined,'item'+(!item.read&&kind==='notification'?' unread':''));const key=kind+':'+item.id;d.dataset.itemKey=key;d.open=itemOpen.has(key);d.addEventListener('toggle',()=>{d.open?itemOpen.add(key):itemOpen.delete(key);if(itemOpen.size>100)itemOpen.delete(itemOpen.values().next().value);localStorage.setItem('nudge-open-items',JSON.stringify([...itemOpen]));});const s=node('summary');s.append(node('span',item.title||item.name||'Hermes update'));addDismissControl(s,item,kind);d.append(s);return d;}
function sourceText(s){if(!s)return '';if(typeof s==='string')return s;return s.title||s.session_id||s.id||JSON.stringify(s);}
function suggestion(item,kind){if(item.source==='agent-health')return healthSuggestion(item,kind);const d=expandable(item,kind);d.append(node('div',item.body||'A possible next step from your recent conversations.','body'));const preview=node('details',undefined,'request-preview');preview.append(node('summary','Request preview'));preview.append(node('div',item.prompt,'body'));d.append(preview);if(item.source)d.append(node('div','From: '+sourceText(item.source),'meta'));const a=node('a','Ask Hermes to help ↗','action');a.href='#';a.addEventListener('click',async e=>{e.preventDefault();if(a.dataset.busy)return;a.dataset.busy='1';a.textContent='Sending to Hermes…';try{await api('request',{prompt:item.prompt,title:item.title});notify('Sent to Hermes. The reply will appear in Notifications.');await load();}catch(err){notify(err.message,true);}finally{delete a.dataset.busy;a.textContent='Ask Hermes to help ↗';}});d.append(a);return d;}
function fill(id,items,fn,empty){
 const target=$(id);
 if(id!=='notifications'){target.replaceChildren();if(!items?.length){if(empty)target.append(node('p',empty,'empty'));return;}items.forEach(i=>target.append(fn(i)));return;}
 // Keep unchanged result DOM (including nested body scroll, selection, and details) across polls.
 const existing=new Map([...target.children].filter(el=>el.dataset.itemKey).map(el=>[el.dataset.itemKey,el]));
 const keep=new Set();let previous=null;
 for(const item of items||[]){const key='notification:'+item.id,signature=JSON.stringify(item),old=existing.get(key);let el=old;
  if(!el||el.resultSignature!==signature){el=fn(item);el.resultSignature=signature;if(old)el.open=old.open;}
  const next=previous?previous.nextSibling:target.firstChild;if(next!==el)target.insertBefore(el,next);keep.add(el);previous=el;
  if(old&&old!==el)el.querySelector('.body').scrollTop=old.querySelector('.body')?.scrollTop||0;
 }
 for(const el of [...target.children])if(!keep.has(el))el.remove();
 if(!items?.length&&empty)target.append(node('p',empty,'empty'));
}
let pendingNotificationOpen=null;
function openPendingNotifications(){
 const event=pendingNotificationOpen;if(!event)return;
 if(!event.reveal&&$('tools-workspace').hidden){pendingNotificationOpen=null;return;}
 if(document.querySelector('dialog[open]')||(!event.reveal&&document.querySelector('#notifications .item[open]'))){pendingNotificationOpen=null;return;}
 const cards=[...$('notifications').querySelectorAll('.item')].filter(el=>event.ids.includes(el.dataset.itemKey.slice('notification:'.length)));
 if(!cards.length)return; // Retry after a failed refresh instead of losing the arrival.
 pendingNotificationOpen=null;
 document.querySelector('[data-panel="notifications"]').open=true;
 window.showWoofWorkspace?.('tools');
 for(const card of cards){card.open=true;itemOpen.add(card.dataset.itemKey);}
 localStorage.setItem('nudge-open-items',JSON.stringify([...itemOpen].slice(-100)));
 cards[0].scrollIntoView({block:'nearest'});
}
window.nudge?.onOpenNotifications?.(event=>{pendingNotificationOpen=event;if(!loading){rendering='';load();}});
async function load(){if(loading||(window.nudge&&!window.nudgeConnected))return;loading=true;try{const state=await api('state');setDismissScope(state);currentState=state;dismissedError='';if($('error').dataset.kind==='connection')$('error').hidden=true;$('connection').textContent=`${state.status?.hermes_available?'Hermes connected':'Hermes unavailable'} · ${state.status?.profile||'unknown'}`;$('profile-label').textContent='CONNECTED PROFILE · '+(state.status?.profile||'unknown');$('refresh').disabled=!!state.status?.analysis_busy;$('refresh').textContent=state.status?.analysis_busy?'Reading recent context…':'Check recent context ↻';const sig=JSON.stringify(state);if(sig===rendering)return;rendering=sig;
 const scroller=document.querySelector('main'),scrollTop=scroller.scrollTop;
 const reading=[...$('notifications').querySelectorAll('.item[open]')].find(el=>el.getBoundingClientRect().bottom>scroller.getBoundingClientRect().top);
 const readingTop=reading?.getBoundingClientRect().top;
 const notices=visibleItems('notifications',state.notifications);
 for(let i=0;i<notices.length;i++)if(itemOpen.has('notification:'+notices[i].id)||pendingNotificationOpen?.ids.includes(notices[i].id))noticeLimit=Math.max(noticeLimit,i+1);
 renderHealth(state.status?.health);renderCoaching(state.status?.coaching);renderTodos(state.todos||[]);const unread=(state.notifications||[]).filter(n=>!n.read).length;$('notification-count').textContent=unread;$('nav-unread').textContent=unread||'';window.nudge?.badge(unread);
 fill('notifications',visibleItems('notifications',state.notifications).slice(0,noticeLimit),i=>{const d=expandable(i,'notification');d.append(readableBody(i.body));d.append(node('div',i.created_at?new Date(i.created_at).toLocaleString():'Hermes update','meta'));if(!i.read){const b=node('button','Mark read','read-action');b.addEventListener('click',async()=>{try{await api('notification',{id:i.id,read:true});await load();}catch(e){notify(e.message,true);}});d.append(b);}return d;},'All quiet. New Hermes replies and task results will appear here.');
 if(visibleItems('notifications',state.notifications).length>noticeLimit){const older=node('button','Show older notifications','read-action');older.addEventListener('click',()=>{noticeLimit+=10;rendering='';load();});$('notifications').append(older);}
 $('proactive-count').textContent=visibleItems('proactive',state.proactive).length;fill('proactive',visibleItems('proactive',state.proactive),i=>suggestion(i,'proactive'),'');
 $('ideas-count').textContent=visibleItems('ideas',state.ideas).length;fill('ideas',visibleItems('ideas',state.ideas),i=>suggestion(i,'idea'),'Creative, speculative possibilities inspired by your conversations and projects. Nothing runs until you choose it.');
 scroller.scrollTop=scrollTop;
 const updatedReading=reading&&[...$('notifications').children].find(el=>el.dataset.itemKey===reading.dataset.itemKey);
 if(updatedReading)scroller.scrollTop+=updatedReading.getBoundingClientRect().top-readingTop;
 }catch(e){$('connection').textContent='Bridge unavailable';notify(e.message,true,'connection');}finally{loading=false;openPendingNotifications();}}
for(const d of document.querySelectorAll('[data-panel]')){const key='nudge-panel-'+d.dataset.panel;const saved=localStorage.getItem(key);if(saved!==null)d.open=saved==='true';d.addEventListener('toggle',()=>localStorage.setItem(key,String(d.open)));}
$('hide').addEventListener('click',()=>window.nudge?window.nudge.hide():window.close());
$('refresh').addEventListener('click',async()=>{const b=$('refresh');dismissedError='';$('error').hidden=true;b.disabled=true;b.textContent='Starting coach…';try{await api('refresh',{});notify('Reading recent conversations. Results will appear in Proactive and Ideas for you.');b.textContent='Reading recent context…';await load();}catch(e){notify(e.message,true);b.disabled=false;b.textContent='Check recent context ↻';}});
$('add').addEventListener('click',()=>$('create').showModal());for(const id of ['cancel','cancel-bottom'])$(id).addEventListener('click',()=>$('create').close());
$('mode').addEventListener('change',()=>{$('schedule-hint').textContent=$('mode').value==='heartbeat'?'Heartbeat-style uses the Hermes scheduler for recurring check-ins (for example, every 30m). It does not modify a native heartbeat file.':'Use “in 30m” for once, “every 2h” to repeat, or “0 9 * * *” for daily at 9am.';});

let pollTimer,panelVisible=!document.hidden;
function schedulePolling(){clearTimeout(pollTimer);if(!panelVisible)return;pollTimer=setTimeout(async()=>{await load();schedulePolling();},5000);}
function setPanelVisible(visible){panelVisible=visible;if(visible)load();schedulePolling();}
if(window.nudge?.onVisibility)window.nudge.onVisibility(setPanelVisible);else document.addEventListener('visibilitychange',()=>setPanelVisible(!document.hidden));
window.nudgeReady.then(async ready=>{if(document.readyState==='loading')await new Promise(resolve=>document.addEventListener('DOMContentLoaded',resolve,{once:true}));if(ready&&panelVisible)load();schedulePolling();});
