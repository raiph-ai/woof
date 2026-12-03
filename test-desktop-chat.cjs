// Real Electron/IPC/authenticated HTTP. All replies and profiles are disposable fixtures; no provider calls.
const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs'),path=require('node:path'),http=require('node:http');
const {_electron:electron}=require('playwright');
const scratch=process.env.WOOF_TEST_SCRATCH||path.join(require('node:os').homedir(),'.hermes/profiles/raiph/cache/scratch');
fs.mkdirSync(scratch,{recursive:true});
const sleep=ms=>new Promise(resolve=>setTimeout(resolve,ms));
const profileButton=id=>`#chat-roster button[data-profile="${id}"]`;
const treatButton=id=>`#chat-treat-list button[data-treat="${id}"]`;

async function launch(dir,port,token,errors=[]){
 const executable=process.env.NUDGE_TEST_APP;
 const app=await electron.launch({executablePath:executable||require('electron'),args:executable?[]:[__dirname],env:{...process.env,HERMES_NUDGE_DATA_DIR:dir},timeout:60000});
 try{
  let page;
  for(let i=0;i<100;i++){page=app.windows().find(w=>w.url().endsWith('/web/index.html'));if(page)break;await sleep(100);}
  assert(page,'The real panel window must open');
  page.on('pageerror',error=>errors.push(error.message));
  await page.waitForSelector('#settings[open]');
  await page.fill('#server-url',`http://127.0.0.1:${port}/`);
  await page.fill('#server-token',token);await page.click('#connect-server');
  await page.waitForFunction(()=>!document.querySelector('#settings').open);
  await page.waitForSelector('#chat-home:visible');await page.waitForSelector('#chat-roster button[data-profile]');
  return {app,page};
 }catch(error){await app.close();throw error;}
}
async function roster(page){await page.click('#view-chat');await page.waitForSelector('#chat-home:visible');}
async function selectProfile(page,id){
 await roster(page);await page.click(profileButton(id));await page.waitForSelector('#chat-profile-pane:visible');
}
async function openTreat(page,id){
 await page.click(treatButton(id));await page.waitForSelector('#chat-conversation:visible');
 await page.waitForFunction(()=>!document.querySelector('#chat-input').disabled);
}
async function createTreat(page,title){
 await page.click('#chat-new');await page.waitForSelector('#treat-create[open]');
 await page.fill('#treat-title',title);await page.click('#treat-save');
 await page.waitForFunction(()=>!document.querySelector('#treat-create').open);
 await page.waitForSelector('#chat-conversation:visible');
 await page.waitForFunction(()=>!document.querySelector('#chat-input').disabled);
}
async function ready(page){await page.waitForFunction(()=>document.querySelector('#chat-status').textContent.includes('Ready'));}
async function messagesContain(page,text){await page.waitForFunction(text=>document.querySelector('#chat-messages').textContent.includes(text),text);}
async function statusContains(page,text){await page.waitForFunction(text=>document.querySelector('#chat-status').textContent.includes(text),text);}
async function independentRead(fixture,route,data){
 const response=await fetch(`http://127.0.0.1:${fixture.port}/api/${route}`,{method:data?'POST':'GET',headers:{Authorization:'Bearer '+fixture.token,'Content-Type':'application/json'},...(data?{body:JSON.stringify(data)}:{})});
 assert.equal(response.status,200,`${route} readback`);return response.json();
}

async function syntheticBridge(){
 const token='desktop-chat-fixture-012345678901234567890',calls=[];
 const profiles=[{id:'raiph',label:'rAIph',avatar:{kind:'initials',value:'RA'}},{id:'azze',label:'Azze',avatar:{kind:'initials',value:'AZ'}}];
 const threads=new Map(),current={},creates=new Map();let sequence=0;
 const flags={missing:false,sendMismatch:false,avatarMismatch:false,holdOpen:null,holdProfiles:false};
 let releaseRead;
 const add=(profile,title)=>{
  const id=`fixture-${profile}-${++sequence}`;
  const state={profile,conversation_id:id,title,messages:[],busy:false,status:'idle',last_error:null,resumable:true,updated_at:sequence};
  threads.set(id,state);current[profile]=id;return state;
 };
 const first=add('raiph','Saved first Treat'),other=add('azze','Azze saved Treat');
 const base={notifications:[],proactive:[],ideas:[],todos:[],jobs:[],requests:[],status:{profile:'raiph',hermes_available:true}};
 const server=http.createServer(async(req,res)=>{
  res.setHeader('Content-Type','application/json');
  const reply=data=>res.end(JSON.stringify(data));
  try{
   if(req.headers.authorization!=='Bearer '+token){res.writeHead(401);return reply({error:'Unauthorized'});}
   let data={};if(req.method==='POST'){let body='';for await(const chunk of req)body+=chunk;data=JSON.parse(body);}
   calls.push({path:req.url,data:structuredClone(data),method:req.method});
   if(req.url==='/api/info')return reply({kind:'hermes-nudge',protocol_version:1,profile:'raiph'});
   if(req.url==='/api/state')return reply(base);
   if(req.url==='/api/coaching-settings')return reply({interval_minutes:120,timezone:'UTC'});
   if(flags.missing){res.writeHead(404);return reply({error:'Update bridge'});}
   if(req.url==='/api/chat-profiles'){if(flags.holdProfiles){flags.holdProfiles=false;await new Promise(resolve=>releaseRead=resolve);}return reply({profiles,default_profile:'raiph'});}
   if(!profiles.some(p=>p.id===data.profile)){res.writeHead(400);return reply({error:'Unknown fixture profile'});}
   if(req.url==='/api/chat-treats')return reply({profile:data.profile,current_conversation_id:current[data.profile],treats:[...threads.values()].filter(t=>t.profile===data.profile).map(t=>({id:t.conversation_id,title:t.title,status:t.status,updated_at:t.updated_at,resumable:true}))});
   if(req.url==='/api/chat-treat-create'){
    assert.equal(typeof data.request_id,'string');assert(data.title.trim()&&data.title.length<=120);
    const key=data.profile+'|'+data.request_id;
    if(!creates.has(key))creates.set(key,add(data.profile,data.title).conversation_id);
    return reply(threads.get(creates.get(key)));
   }
   if(req.url==='/api/chat-profile-save'){
    const profile=profiles.find(p=>p.id===data.profile);
    if(!flags.avatarMismatch)profile.avatar=structuredClone(data.avatar);
    return reply({profile:data.profile,...profile,avatar:data.avatar});
   }
   const state=threads.get(data.conversation_id||current[data.profile]);
   if(!state||state.profile!==data.profile){res.writeHead(400);return reply({error:'Wrong fixture Treat'});}
   if(req.url==='/api/chat-state'||req.url==='/api/chat-treat-open'){
    if(req.url==='/api/chat-treat-open')current[data.profile]=state.conversation_id;
    const snapshot=structuredClone(state);
    if(req.url==='/api/chat-treat-open'&&flags.holdOpen===state.conversation_id){flags.holdOpen=null;await new Promise(resolve=>releaseRead=resolve);}
    return reply(snapshot);
   }
   if(req.url==='/api/chat-send'){
    assert.equal(data.conversation_id,state.conversation_id,'Every send must explicitly identify its Treat');
    if(!flags.sendMismatch&&!state.messages.some(m=>m.request_id===data.request_id)){
     state.messages.push({id:data.request_id,request_id:data.request_id,role:'user',content:data.message,status:'running'});
     state.busy=true;state.status='running';
    }
    return reply(state);
   }
   res.writeHead(404);reply({error:'Not found'});
  }catch(error){res.writeHead(500);reply({error:error.message});}
 });
 await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve));
 return {port:server.address().port,token,calls,profiles,threads,flags,first,other,
  release:()=>{releaseRead?.();releaseRead=null;},
  finish:(id,text)=>{const state=threads.get(id);state.busy=false;state.status='idle';for(const message of state.messages)message.status='completed';state.messages.push({id:'reply-'+sequence+'-'+state.messages.length,role:'assistant',content:text,status:'completed'});},
  close:async()=>{releaseRead?.();server.closeAllConnections();await new Promise(resolve=>server.close(resolve));}};
}

test('roster, named Treats, exact receipts, isolated drafts, photos and native renderer lifecycle',{timeout:180000},async()=>{
 const dir=fs.mkdtempSync(path.join(scratch,'woof-chat-')),errors=[];
 const fixture=await syntheticBridge();let app,page;
 const lastCall=route=>fixture.calls.filter(call=>call.path==='/api/'+route).at(-1);
 const nativePin=()=>app.evaluate(({BrowserWindow})=>BrowserWindow.getAllWindows().find(w=>w.webContents.getURL().endsWith('/web/index.html')).isAlwaysOnTop());
 try{
  ({app,page}=await launch(dir,fixture.port,fixture.token,errors));
  // Clicking Chat while discovery is pending must not invalidate its only response.
  fixture.flags.holdProfiles=true;await page.reload();
  for(let i=0;fixture.flags.holdProfiles&&i<100;i++)await sleep(25);
  assert.equal(fixture.flags.holdProfiles,false);await page.click('#view-chat');fixture.release();await page.waitForSelector('#chat-roster button[data-profile]');
  assert.equal(await page.locator('#chat-roster button[data-profile]').count(),2);
  assert(await page.isVisible('#chat-home'));assert(!(await page.isVisible('#chat-conversation')));
  await page.locator(profileButton('raiph')).focus();await page.keyboard.press('Enter');
  await page.waitForSelector('#chat-profile-pane:visible');assert.equal(await page.textContent('#chat-profile-name'),'rAIph');
  assert.equal(await page.locator(treatButton(fixture.first.conversation_id)).count(),1);
  // The name is required, bounded, and cancellation must not create a session.
  await page.click('#chat-new');await page.waitForSelector('#treat-create[open]');
  assert.equal(await page.getAttribute('#treat-title','maxlength'),'120');assert(await page.locator('#treat-title').evaluate(input=>input.required));
  await page.locator('#treat-create-form').evaluate(form=>form.requestSubmit());await sleep(100);
  assert.equal(fixture.calls.filter(call=>call.path==='/api/chat-treat-create').length,0);
  await page.click('#treat-cancel');assert(!(await page.locator('#treat-create').evaluate(dialog=>dialog.open)));
  await createTreat(page,'Project <img src=x onerror="window.treatXSS=1">');
  const second=lastCall('chat-treat-create').data;
  const secondId=[...fixture.threads.values()].find(t=>t.title===second.title).conversation_id;
  assert.notEqual(secondId,fixture.first.conversation_id);
  await page.fill('#chat-input','   ');assert(await page.isDisabled('#chat-send'));
  await page.fill('#chat-input','First line');await page.press('#chat-input','Shift+Enter');await page.type('#chat-input','Second line');
  assert.equal(await page.inputValue('#chat-input'),'First line\nSecond line');
  await page.locator('#chat-form').evaluate(form=>{form.requestSubmit();form.requestSubmit();});await statusContains(page,'Working');
  assert.equal(fixture.calls.filter(call=>call.path==='/api/chat-send').length,1);
  const sent=lastCall('chat-send');assert.equal(sent.data.conversation_id,secondId);
  assert(fixture.calls.slice(fixture.calls.indexOf(sent)+1).some(call=>call.path==='/api/chat-state'&&call.data.conversation_id===secondId),'Confirm exact Treat receipt with an independent read');
  assert.equal(await page.inputValue('#chat-input'),'');assert(await page.isDisabled('#chat-send'));
  // Busy navigation remains available and cannot contaminate another Treat/profile.
  await page.click('#chat-back-treats');await openTreat(page,fixture.first.conversation_id);
  assert(!(await page.textContent('#chat-messages')).includes('First line'));await page.fill('#chat-input','Earlier Treat draft');
  // Failed local persistence must keep the only draft in the visible conversation.
  await page.evaluate(()=>{window.originalStorageSet=Storage.prototype.setItem;Storage.prototype.setItem=function(k,v){if(k.startsWith('woof-chat-draft:'))throw Error('Synthetic quota failure');return window.originalStorageSet.call(this,k,v);};});
  await page.fill('#chat-input','Draft while storage fails');await page.click('#chat-back-treats');
  assert(await page.isVisible('#chat-conversation'));assert.equal(await page.inputValue('#chat-input'),'Draft while storage fails');await statusContains(page,'Cannot save');
  await page.evaluate(()=>{Storage.prototype.setItem=window.originalStorageSet;delete window.originalStorageSet;});await page.fill('#chat-input','Earlier Treat draft');
  await selectProfile(page,'azze');await openTreat(page,fixture.other.conversation_id);await page.fill('#chat-input','Azze draft');
  await selectProfile(page,'raiph');await openTreat(page,secondId);await statusContains(page,'Working');
  assert((await page.textContent('#chat-messages')).includes('First line'));assert.equal(await page.inputValue('#chat-input'),'');
  fixture.finish(secondId,'Synthetic fixture reply. <img src=x onerror="window.chatXSS=1">\nReview before execution.');
  await ready(page);await messagesContain(page,'Synthetic fixture reply.');
  assert.equal(await page.locator('#chat-messages article img,#chat-messages script').count(),0);
  assert.equal(await page.evaluate(()=>window.chatXSS||window.treatXSS),undefined);
  await page.click('#chat-back-treats');assert.equal(await page.locator('#chat-treat-list img[src="x"]').count(),0);
  assert.equal(await page.locator(treatButton(fixture.first.conversation_id)).count(),1,'Creating a Treat retains the old saved conversation');
  await openTreat(page,fixture.first.conversation_id);assert.equal(await page.inputValue('#chat-input'),'Earlier Treat draft');
  // Ambiguous receipts survive switches/reload, without inventing a new retry ID.
  fixture.flags.sendMismatch=true;await page.press('#chat-input','Enter');await statusContains(page,'not confirmed');
  const attempted=lastCall('chat-send').data.request_id;
  assert.equal(await page.inputValue('#chat-input'),'Earlier Treat draft');
  await page.click('#chat-back-treats');await openTreat(page,secondId);assert.equal(await page.inputValue('#chat-input'),'');
  await selectProfile(page,'azze');await openTreat(page,fixture.other.conversation_id);assert.equal(await page.inputValue('#chat-input'),'Azze draft');
  await page.reload();await page.waitForSelector('#chat-home:visible');
  await selectProfile(page,'raiph');await openTreat(page,fixture.first.conversation_id);
  assert.equal(await page.inputValue('#chat-input'),'Earlier Treat draft');fixture.flags.sendMismatch=false;
  await page.press('#chat-input','Enter');await statusContains(page,'Working');assert.equal(lastCall('chat-send').data.request_id,attempted);
  fixture.finish(fixture.first.conversation_id,'Earlier Treat response.');await ready(page);
  // A delayed open must never replace a profile selected after the request began.
  await page.click('#chat-back-treats');fixture.flags.holdOpen=secondId;await page.click(treatButton(secondId));
  for(let i=0;fixture.flags.holdOpen&&i<100;i++)await sleep(25);
  assert.equal(fixture.flags.holdOpen,null,'The stale-open fixture must actually intercept an in-flight request');
  assert(await page.isDisabled('#chat-new'));const beforeCreate=fixture.calls.filter(call=>call.path==='/api/chat-treat-create').length;
  await page.locator('#treat-create-form').evaluate(form=>form.requestSubmit());await sleep(100);assert.equal(fixture.calls.filter(call=>call.path==='/api/chat-treat-create').length,beforeCreate);
  await selectProfile(page,'azze');await openTreat(page,fixture.other.conversation_id);
  fixture.release();await sleep(150);assert(!(await page.textContent('#chat-messages')).includes('Synthetic fixture reply.'));
  assert.equal(await page.inputValue('#chat-input'),'Azze draft');
  // Existing Lookout and the Chat tab have distinct navigation contracts.
  await page.click('#view-tools');assert(await page.isVisible('#tools-workspace'));
  await roster(page);assert(!(await page.isVisible('#chat-conversation')));await page.click(profileButton('raiph'));await page.waitForSelector('#chat-profile-pane:visible');
  // Built-in and local JPEG/PNG uploads must be persisted and independently read back.
  await page.click('#chat-photo');await page.waitForSelector('#profile-photo-dialog[open]');
  const accept=await page.getAttribute('#profile-photo-file','accept');assert(/png/i.test(accept)&&/jpe?g/i.test(accept)&&/webp/i.test(accept));assert(!/svg/i.test(accept));
  await page.click('#profile-photo-wolf');await page.click('#profile-photo-save');
  await page.waitForFunction(()=>document.querySelector('#profile-photo-status').textContent.includes('Saved and verified'));await page.click('#profile-photo-close');
  const assertPhotoReadback=()=>{const saveIndex=fixture.calls.indexOf(lastCall('chat-profile-save'));assert(fixture.calls.slice(saveIndex+1).some(call=>call.path==='/api/chat-profiles'),'The renderer must independently read saved profile metadata before confirming');};
  assertPhotoReadback();
  let rosterRead=await independentRead(fixture,'chat-profiles');assert.deepEqual(rosterRead.profiles.find(p=>p.id==='raiph').avatar,{kind:'builtin',value:'wolf'});
  const approved=['Gold','Forest','Blue','Rose Flower','Lavender Bow','Ember'],savedPresets=new Set();
  await page.click('#chat-photo');await page.waitForSelector('#profile-photo-dialog[open]');
  assert.equal(await page.locator('#profile-photo-defaults [data-preset]').count(),approved.length);
  await page.waitForFunction(()=>[...document.querySelectorAll('#profile-photo-defaults [data-preset] img')].every(img=>img.complete&&img.naturalWidth===512&&img.naturalHeight===512));
  for(const label of approved){
   await page.locator('#profile-photo-defaults').getByRole('button',{name:label,exact:true}).click();
   await page.waitForFunction(()=>document.querySelector('#profile-photo-status').textContent.includes('Preview only')&&!document.querySelector('#profile-photo-save').disabled);
   assert.equal(await page.locator('#profile-photo-defaults').getByRole('button',{name:label,exact:true}).getAttribute('aria-pressed'),'true');
   await page.click('#profile-photo-save');await page.waitForFunction(()=>document.querySelector('#profile-photo-status').textContent.includes('Saved and verified'));assertPhotoReadback();
   const read=await independentRead(fixture,'chat-profiles'),avatar=read.profiles.find(p=>p.id==='raiph').avatar;
   assert.equal(avatar.kind,'photo');assert.match(avatar.value,/^data:image\/jpeg;base64,/);savedPresets.add(avatar.value);
  }
  assert.equal(savedPresets.size,approved.length,'Every supplied portrait must save a different image');
  for(const [width,height,name] of [[440,750,'desktop'],[320,560,'compact']]){
   await page.setViewportSize({width,height});await page.locator('#profile-photo-dialog').evaluate(d=>d.scrollTop=0);
   assert(await page.locator('#profile-photo-dialog').evaluate(d=>d.scrollWidth<=d.clientWidth+1));await page.screenshot({path:path.join(scratch,'woof-default-avatars-'+name+'.png')});
   await page.locator('#profile-photo-save').scrollIntoViewIfNeeded();assert(await page.locator('#profile-photo-save').isVisible());
   assert(await page.locator('#profile-photo-save').evaluate(button=>{const r=button.getBoundingClientRect(),d=button.closest('dialog').getBoundingClientRect();return r.left>=d.left&&r.right<=d.right&&r.bottom<=d.bottom&&r.top>=d.top;}));
   await page.screenshot({path:path.join(scratch,'woof-default-avatars-'+name+'-save.png')});
  }
  await page.setViewportSize({width:440,height:750});await page.click('#profile-photo-close');
  await page.reload();await page.waitForSelector('#chat-roster button[data-profile]');assert(savedPresets.has(await page.locator(`${profileButton('raiph')} img`).getAttribute('src')));
  await selectProfile(page,'raiph');
  for(const type of ['image/png','image/jpeg']){
   await page.click('#chat-photo');await page.waitForSelector('#profile-photo-dialog[open]');
   const previousPreview=await page.locator('#profile-photo-preview').evaluate(node=>(node.tagName==='IMG'?node:node.querySelector('img'))?.getAttribute('src')||'');
   const data=await page.evaluate(type=>{const canvas=document.createElement('canvas');canvas.width=8;canvas.height=8;const ctx=canvas.getContext('2d');ctx.fillStyle=type==='image/png'?'#21775b':'#80542b';ctx.fillRect(0,0,8,8);return canvas.toDataURL(type).split(',')[1];},type);
   await page.setInputFiles('#profile-photo-file',{name:type==='image/png'?'fixture.png':'fixture.jpg',mimeType:type,buffer:Buffer.from(data,'base64')});
   await page.waitForFunction(previous=>{const node=document.querySelector('#profile-photo-preview'),image=node.tagName==='IMG'?node:node.querySelector('img');return image?.getAttribute('src')?.startsWith('data:image/jpeg;base64,')&&image.getAttribute('src')!==previous&&!document.querySelector('#profile-photo-save').disabled;},previousPreview);
   await page.click('#profile-photo-save');await page.waitForFunction(()=>document.querySelector('#profile-photo-status').textContent.includes('Saved and verified'));await page.click('#profile-photo-close');assertPhotoReadback();
   rosterRead=await independentRead(fixture,'chat-profiles');const avatar=rosterRead.profiles.find(p=>p.id==='raiph').avatar;
   assert.equal(avatar.kind,'photo');assert.match(avatar.value,/^data:image\/jpeg;base64,/,'Uploads are bounded JPEG thumbnails, not arbitrary markup');
   await page.reload();await page.waitForSelector('#chat-home:visible');
   assert.equal(await page.locator(`${profileButton('raiph')} img`).getAttribute('src'),avatar.value);
   await page.click(profileButton('raiph'));await page.waitForSelector('#chat-profile-pane:visible');
  }
  await page.click('#chat-photo');await page.waitForSelector('#profile-photo-dialog[open]');
  const beforeSaves=fixture.calls.filter(call=>call.path==='/api/chat-profile-save').length;
  await page.setInputFiles('#profile-photo-file',{name:'unsafe.svg',mimeType:'image/svg+xml',buffer:Buffer.from('<svg xmlns="http://www.w3.org/2000/svg" onload="window.photoXSS=1"/>')});
  await page.waitForFunction(()=>/png|jpeg|webp|unsupported|invalid/i.test(document.querySelector('#profile-photo-status').textContent));
  assert.equal(fixture.calls.filter(call=>call.path==='/api/chat-profile-save').length,beforeSaves);assert.equal(await page.evaluate(()=>window.photoXSS),undefined);
  await page.click('#profile-photo-close');
  fixture.flags.avatarMismatch=true;await page.click('#chat-photo');await page.click('#profile-photo-initials');await page.click('#profile-photo-save');
  await page.waitForFunction(()=>/not confirmed|could not|mismatch/i.test(document.querySelector('#profile-photo-status').textContent));
  assert(await page.locator('#profile-photo-dialog').evaluate(dialog=>dialog.open),'A mutation response cannot falsely confirm mismatched saved metadata');
  fixture.flags.avatarMismatch=false;await page.click('#profile-photo-save');await page.waitForFunction(()=>document.querySelector('#profile-photo-status').textContent.includes('Saved and verified'));await page.click('#profile-photo-close');
  rosterRead=await independentRead(fixture,'chat-profiles');assert.equal(rosterRead.profiles.find(p=>p.id==='raiph').avatar.kind,'initials');assert.equal(rosterRead.profiles.find(p=>p.id==='azze').avatar.kind,'initials');
  await openTreat(page,secondId);
  for(const [width,height,name] of [[440,750,'desktop'],[390,844,'narrow'],[320,560,'compact']]){
   await page.setViewportSize({width,height});assert(await page.evaluate(()=>document.body.scrollWidth<=innerWidth&&document.querySelector('#chat-input').getBoundingClientRect().bottom<=innerHeight));
   await page.screenshot({path:path.join(scratch,'woof-chat-'+name+'.png')});
  }
  await page.setViewportSize({width:440,height:750});
  assert.equal(await nativePin(),true);await page.click('#pin-panel');assert.equal(await nativePin(),false);
  assert.equal(JSON.parse(fs.readFileSync(path.join(dir,'panel-preferences.json'))).pinned,false);assert.equal(await page.getAttribute('#pin-panel','aria-pressed'),'false');
  await page.fill('#chat-input','Unsent draft survives the full hidden renderer release');
  const hiddenAt=Date.now(),closed=page.waitForEvent('close',{timeout:45000});await page.click('#hide');await closed;
  assert(Date.now()-hiddenAt>=29000,'Exercise the production 30-second renderer destruction, not a reload shortcut');
  const reopened=app.waitForEvent('window');await app.windows().find(w=>w.url().endsWith('/web/mascot.html')).click('#pet');page=await reopened;
  page.on('pageerror',error=>errors.push(error.message));await page.waitForSelector('#chat-home:visible');
  await selectProfile(page,'raiph');await openTreat(page,secondId);
  assert.equal(await page.inputValue('#chat-input'),'Unsent draft survives the full hidden renderer release');assert.equal(await nativePin(),false);
  await app.close();app=null;({app,page}=await launch(dir,fixture.port,fixture.token,errors));assert.equal(await nativePin(),false);
  await selectProfile(page,'raiph');await openTreat(page,secondId);await messagesContain(page,'Synthetic fixture reply.');
  assert.equal(await page.inputValue('#chat-input'),'Unsent draft survives the full hidden renderer release');
  fixture.flags.missing=true;await page.reload();await statusContains(page,'Chat unavailable');
  await page.click('#view-tools');assert(await page.isVisible('#add'));fixture.flags.missing=false;
  await roster(page);await page.click('#chat-retry');await page.waitForSelector('#chat-roster button[data-profile]');
  await page.click('#settings-button');await page.click('#forget-server');await page.waitForFunction(()=>!document.querySelector('#chat-messages').children.length);
  assert(await page.isDisabled('#chat-input'));assert.deepEqual(errors,[]);
  console.log('Verified roster/Treat navigation, isolated receipts/drafts, safe persisted avatars, native pin/restart, full 30-second renderer release, Lookout and old-bridge fallback. Synthetic fixture only.');
 }finally{fixture.release();await app?.close();await fixture.close();fs.rmSync(dir,{recursive:true,force:true});}
});

test('real Python HTTP and fake CLI: named Treat create/reopen resumes the exact earlier session',{timeout:90000},async()=>{
 const dir=fs.mkdtempSync(path.join(scratch,'woof-chat-real-')),errors=[];let fixture,app;
 try{
  fixture=await require('./test-chat-fixture.cjs')(dir);
  const launched=await launch(path.join(dir,'client'),fixture.port,fixture.token,errors);app=launched.app;const page=launched.page;
  await selectProfile(page,'test');
  // The real backend normalizes initials, so fixture-only avatar checks are insufficient.
  for(const [button,expected] of [['#profile-photo-wolf',{kind:'builtin',value:'wolf'}],['#profile-photo-initials',{kind:'initials',value:'TE'}]]){
   await page.click('#chat-photo');await page.click(button);await page.click('#profile-photo-save');
   await page.waitForFunction(()=>document.querySelector('#profile-photo-status').textContent.includes('Saved and verified'));
   const saved=await independentRead(fixture,'chat-profiles');assert.deepEqual(saved.profiles.find(p=>p.id==='test').avatar,expected);await page.click('#profile-photo-close');
  }
  await createTreat(page,'First topic');
  let list=await independentRead(fixture,'chat-treats',{profile:'test'});const first=list.treats.find(t=>t.title==='First topic').id;
  const send=async(text,expected)=>{await ready(page);await page.fill('#chat-input',text);await page.press('#chat-input','Enter');await messagesContain(page,expected);await ready(page);};
  await send('Roundtrip one','Fixture profile=test; resumed=False; message=Roundtrip one');
  await send('Roundtrip two','Fixture profile=test; resumed=True; message=Roundtrip two');
  let firstRead=await independentRead(fixture,'chat-state',{profile:'test',conversation_id:first});assert.equal(firstRead.messages.length,4);
  await page.click('#chat-back-treats');await createTreat(page,'Second topic');
  list=await independentRead(fixture,'chat-treats',{profile:'test'});const second=list.treats.find(t=>t.title==='Second topic').id;assert.notEqual(first,second);
  await send('Separate topic','Fixture profile=test; resumed=False; message=Separate topic');
  await page.click('#chat-back-treats');await openTreat(page,first);await messagesContain(page,'Roundtrip two');
  assert(!(await page.textContent('#chat-messages')).includes('Separate topic'));
  await send('Earlier topic resumed','Fixture profile=test; resumed=True; message=Earlier topic resumed');
  await selectProfile(page,'other');await createTreat(page,'Other profile topic');
  assert(!(await page.textContent('#chat-messages')).includes('Roundtrip one'));
  await send('Independent profile','Fixture profile=other; resumed=False; message=Independent profile');
  firstRead=await independentRead(fixture,'chat-state',{profile:'test',conversation_id:first});assert.equal(firstRead.messages.length,6);assert.equal(firstRead.busy,false);
  const secondRead=await independentRead(fixture,'chat-state',{profile:'test',conversation_id:second});assert.equal(secondRead.messages.length,2);
  // Actual subprocess arguments prove session identity, not just a renderer's reused transcript.
  const cliCalls=fixture.calls();assert.equal(cliCalls.length,5);
  assert.equal(cliCalls[0].resume,null);assert.equal(cliCalls[1].resume,cliCalls[0].session);
  assert.equal(cliCalls[2].resume,null);assert.notEqual(cliCalls[2].session,cliCalls[0].session);
  assert.equal(cliCalls[3].resume,cliCalls[0].session);assert.equal(cliCalls[4].resume,null);assert.equal(cliCalls[4].profile,'other');
  await selectProfile(page,'test');await openTreat(page,first);await messagesContain(page,'Earlier topic resumed');
  assert.deepEqual(errors,[]);console.log('Verified authenticated real Python HTTP → Electron IPC → isolated fake CLI: two named Treats, second-turn resume, exact earlier-session reopen and other-profile fresh session. No model calls.');
 }finally{await app?.close();await fixture?.close();fs.rmSync(dir,{recursive:true,force:true});}
});
