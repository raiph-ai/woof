// Real Electron -> IPC -> authenticated loopback HTTP; no live bridge or model calls.
const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs'),path=require('node:path'),http=require('node:http');
const {_electron:electron}=require('playwright');
const scratch=process.env.WOOF_TEST_SCRATCH||path.join(require('node:os').homedir(),'.hermes/profiles/raiph/cache/scratch');
const sleep=ms=>new Promise(resolve=>setTimeout(resolve,ms));
const stamp='2026-12-02T12:00:00Z';
const xss='<img src=x onerror="window.barksXSS=1">';
const source='Provider account usage endpoint (fixture)';
const windowUsage=(label,used,remaining,duration_seconds)=>({label,duration_seconds,used_percent:used,remaining_percent:remaining,resets_at:'2026-12-03T12:00:00Z',source});
const account=(id,fields={})=>({id,label:id,provider:'openai-codex',profiles:['raiph'],models:['fixture-model'],status:'available',source,checked_at:stamp,reason:null,windows:[],metrics:[],...fields});
const snapshot=(revision,accounts=[],refreshing=false)=>({revision,accounts,refreshing,checked_at:stamp});
const shared=()=>account('shared-codex',{label:'Shared Codex subscription',profiles:['raiph','azze','ledger'],windows:[windowUsage('5-hour',37,63,18000),windowUsage('7-day',61,39,604800)]});
const examples=()=>[
 shared(),
 account('openrouter',{label:'OpenRouter API',provider:'openrouter',windows:[],metrics:[{label:'Usage',value:0.123,unit:'USD',period:'day',source},{label:'Usage',value:3.5,unit:'USD',period:'month',source}]}),
 account('anthropic',{label:'Anthropic API',provider:'anthropic',status:'unavailable',reason:'Organization usage requires admin access; an ordinary API key does not expose account limits.'}),
];

async function bridge(){
 const token='barks-test-fixture-only-01234567890123456789',calls=[],failures=[];
 const control={state:{revision:0,accounts:[],refreshing:false,checked_at:null},postError:null,getError:null,postGate:null,getGate:null,autoComplete:false};
 const base={todos:[],notifications:[],proactive:[],ideas:[],jobs:[],requests:[],status:{profile:'raiph',hermes_available:true,health:{busy:false,issues_count:0}}};
 const server=http.createServer(async(req,res)=>{
  res.setHeader('Content-Type','application/json');
  const reply=value=>res.end(JSON.stringify(value));
  try{
   if(req.headers.authorization!=='Bearer '+token){res.writeHead(401);return reply({error:'Unauthorized fixture request'});}
   let data={};if(req.method==='POST'){let body='';for await(const chunk of req)body+=chunk;data=JSON.parse(body||'{}');}
   calls.push({path:req.url,method:req.method,data});
   switch(req.url){
    case '/api/info':return reply({kind:'hermes-nudge',protocol_version:1,profile:'raiph'});
    case '/api/state':return reply(base);
    case '/api/coaching-settings':return reply({interval_minutes:120,timezone:'UTC'});
    case '/api/chat-profiles':return reply({profiles:[{id:'raiph',label:'rAIph',avatar:{kind:'initials',value:'RA'}}],default_profile:'raiph'});
    case '/api/barks':{
     assert.equal(req.method,'GET');const captured=structuredClone(control.state),gate=control.getGate;control.getGate=null;
     if(gate)await gate;
     if(control.getError){res.writeHead(503);return reply({error:control.getError});}
     return reply(captured);
    }
    case '/api/barks-refresh':{
     assert.equal(req.method,'POST');assert.deepEqual(data,{});
     if(control.postError){res.writeHead(503);return reply({error:control.postError});}
     if(control.cooldown)return reply(control.state);
     control.state={...control.state,refreshing:true};if(control.postGate)await control.postGate;
     if(control.autoComplete)control.state={...control.state,revision:control.state.revision+1,refreshing:false};
     // The mutation's attractive but false result must never become verified UI data.
     return reply(snapshot(control.state.revision+1000,[account('mutation-only',{label:'MUTATION RESPONSE IS NOT READBACK'})]));
    }
    default:res.writeHead(404);return reply({error:'Unknown fixture route'});
   }
  }catch(error){failures.push(error.message);if(!res.headersSent)res.writeHead(500);reply({error:error.message});}
 });
 await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve));
 return {token,port:server.address().port,calls,control,failures,close:async()=>{server.closeAllConnections();await new Promise(resolve=>server.close(resolve));}};
}

async function launch(dir,fixture,errors){
 const packaged=process.env.NUDGE_TEST_APP;
 const app=await electron.launch({executablePath:packaged||require('electron'),args:packaged?[]:[__dirname],env:{...process.env,HERMES_NUDGE_DATA_DIR:dir},timeout:60000});
 try{
  let page;for(let i=0;i<100;i++){page=app.windows().find(w=>w.url().endsWith('/web/index.html'));if(page)break;await sleep(100);}
  assert(page,'Real Electron panel opened');page.on('pageerror',error=>errors.push(error.message));
  await page.waitForSelector('#settings[open]');await page.fill('#server-url',`http://127.0.0.1:${fixture.port}/`);await page.fill('#server-token',fixture.token);await page.click('#connect-server');
  await page.waitForFunction(()=>!document.querySelector('#settings').open);
  return {app,page};
 }catch(error){await app.close();throw error;}
}

async function contains(page,selector,text){await page.waitForFunction(({selector,text})=>document.querySelector(selector)?.textContent.includes(text),{selector,text},{timeout:20000});}
async function noClipping(page){
 const overflow=await page.locator('#barks-workspace').evaluate(root=>{
  const visible=el=>{const r=el.getBoundingClientRect();return r.width>0&&r.height>0;};
  return [root,...root.querySelectorAll('article[data-account],.barks-window,.barks-metrics')].filter(visible).filter(el=>{
   const r=el.getBoundingClientRect();return el.scrollWidth>el.clientWidth+1||r.left< -1||r.right>innerWidth+1;
  }).map(el=>({tag:el.tagName,id:el.id,class:el.className,width:el.clientWidth,scroll:el.scrollWidth}));
 });assert.deepEqual(overflow,[],'Workspace, cards, native windows and metric rows must not clip horizontally');
}

test('Barks: truthful native usage, authenticated readback, lifecycle, safety and responsive layout',{timeout:240000},async()=>{
 fs.mkdirSync(scratch,{recursive:true});const dir=fs.mkdtempSync(path.join(scratch,'woof-barks-'));
 const fixture=await bridge(),{control,calls}=fixture,errors=[],screenshots=[];let app,page,releasePost,releaseGet;
 const count=route=>calls.filter(call=>call.path==='/api/'+route).length;
 const card=id=>page.locator(`#barks-accounts article[data-account="${id}"]`);
 const waitCall=async(route,before)=>{for(let i=0;i<400&&count(route)<=before;i++)await sleep(25);assert(count(route)>before,`${route} reached authenticated fixture`);};
 const refresh=async(accounts)=>{
  control.state=snapshot(control.state.revision,accounts);control.autoComplete=true;
  const before=count('barks-refresh'),reads=count('barks');await page.click('#barks-refresh');await waitCall('barks-refresh',before);await waitCall('barks',reads);
  await page.waitForFunction(()=>!document.querySelector('#barks-refresh').disabled);
 };
 try{
  ({app,page}=await launch(dir,fixture,errors));
  // First activation reads the empty cache before starting provider work.
  control.postGate=new Promise(resolve=>releasePost=resolve);
  await page.click('#view-barks');await page.waitForSelector('#barks-workspace:visible');
  assert.equal(await page.getAttribute('#barks-status','role'),'status');await waitCall('barks-refresh',0);
  const firstGet=calls.findIndex(c=>c.path==='/api/barks'),firstPost=calls.findIndex(c=>c.path==='/api/barks-refresh');
  assert(firstGet>=0&&firstGet<firstPost,'Read initial cache before first-activation refresh');
  assert.match(await page.textContent('#barks-workspace'),/unavailable|not (?:yet )?(?:checked|available)|no (?:cached|usage)|checking|loading/i);
  assert.equal(await page.locator('.barks-percent').count(),0,'No invented percentage for empty first state');
  await page.locator('#barks-refresh').evaluate(el=>{el.click();el.click();});assert.equal(count('barks-refresh'),1,'Coalesce duplicate refresh clicks');
  releasePost();releasePost=null;control.postGate=null;
  await waitCall('barks',1);
  await sleep(150);assert(!(await page.textContent('#barks-accounts')).includes('MUTATION RESPONSE IS NOT READBACK'));
  assert.match(await page.textContent('#barks-status'),/refresh|checking|updat|verif|pending/i);
  // Same revision is not completion. Only a later independent GET can verify it.
  control.state=snapshot(1,examples());
  await contains(page,'#barks-accounts','Shared Codex subscription');
  await page.waitForFunction(()=>!document.querySelector('#barks-refresh').disabled);
  assert.equal(await card('shared-codex').count(),1,'One shared-account card, not one card per profile');
  const sharedText=await card('shared-codex').textContent();for(const profile of ['raiph','azze','ledger'])assert(sharedText.includes(profile));
  assert.equal(await card('shared-codex').locator('.barks-window').count(),2);
  assert(sharedText.includes('5-hour')&&sharedText.includes('7-day'));assert(!/hourly|daily|monthly/i.test(sharedText),'Keep native provider windows');
  const windows=card('shared-codex').locator('.barks-window');
  for(const [index,used,remaining] of [[0,37,63],[1,61,39]]){
   const donut=windows.nth(index).locator('.barks-donut');assert.equal(await donut.getAttribute('role'),'img');
   const label=await donut.getAttribute('aria-label');assert(label&&/used|remaining/i.test(label),'Accessible chart identifies the percentage meaning');
   assert.match(await windows.nth(index).locator('.barks-percent').textContent(),new RegExp(`(?:${used}|${remaining})%`));
  }
  assert(sharedText.includes(source),'Disclose provider source');assert((await page.textContent('#barks-updated')).trim(),'Disclose snapshot timestamp');
  const router=await card('openrouter').textContent();assert(router.includes('0.123')&&router.includes('3.5')&&router.includes('USD'));
  assert(/day/i.test(router)&&/month/i.test(router));assert.equal(await card('openrouter').locator('.barks-percent').count(),0,'Dollar usage with unknown limits is not a percentage');
  assert((await card('anthropic').locator('.barks-reason').textContent()).includes('ordinary API key'));
  assert(!/paste|enter.*(?:key|token)|credential/i.test(await card('anthropic').textContent()),'Unavailable provider data does not solicit credentials');

  // Both endpoints and every invalid scalar pair: never coerce strings/nulls or clamp into a fake chart.
  const invalid=[[null,null],[-1,101],[101,-1],['37',63],['nonnumeric',null],[37,39],[null,100],[0,null]];
  const scalars=[account('zero',{windows:[windowUsage('Zero native window',0,100,18000)]}),account('full',{windows:[windowUsage('Full native window',100,0,18000)]}),
   ...invalid.map(([used,remaining],index)=>account('invalid-'+index,{windows:[windowUsage('Unknown native window '+index,used,remaining,18000)]}))];
  await refresh(scalars);await contains(page,'#barks-accounts','Zero native window');
  for(const id of ['zero','full'])assert.match(await card(id).locator('.barks-percent').textContent(),/^(?:0|100)%$/);
  for(let i=0;i<invalid.length;i++){
   const c=card('invalid-'+i);assert(!/\d+(?:\.\d+)?%/.test(await c.textContent()),`Invalid pair ${JSON.stringify(invalid[i])} must not claim a percent`);
   assert.equal(await c.locator('.barks-donut[role="img"]').count(),0,'Unknown usage has no quantitative donut');
  }
  // The real bridge throttles refreshes. A confirmed cooldown is cached data, not a new lookup or endless revision polling.
  control.cooldown=true;control.autoComplete=false;control.state={...snapshot(control.state.revision,scalars),next_refresh_at:new Date(Date.now()+60000).toISOString()};
  const cachedBefore=count('barks');await page.click('#barks-refresh');await waitCall('barks',cachedBefore);
  await contains(page,'#barks-status','cached');await page.waitForFunction(()=>!document.querySelector('#barks-refresh').disabled);
  const cachedReads=count('barks');await sleep(1300);assert.equal(count('barks'),cachedReads,'A confirmed cached check must not poll for a new revision');control.autoComplete=true;control.cooldown=false;
  const unsafe=account('unsafe',{label:xss,profiles:[xss],models:[xss],source:xss,status:'stale',reason:xss,windows:[{...windowUsage(xss,37,63,18000),source:xss}],metrics:[{label:xss,value:0.123,unit:xss,period:xss,source:xss}]});
  await refresh([unsafe]);await contains(page,'#barks-accounts',xss);
  assert.equal(await page.locator('#barks-accounts img,#barks-accounts script,#barks-accounts iframe').count(),0);assert.equal(await page.evaluate(()=>window.barksXSS),undefined);
  assert.match(await card('unsafe').textContent(),/stale|cached|previous/i);assert((await card('unsafe').locator('.barks-reason').textContent()).includes(xss),'Retained stale data carries its reason');

  // Provider refresh and read failures must not turn a mutation response into success.
  control.postError='Fixture provider temporarily unavailable';const before=count('barks-refresh');await page.click('#barks-refresh');await waitCall('barks-refresh',before);await contains(page,'#barks-status',control.postError);
  assert(!/success|verified|up.to.date/i.test(await page.textContent('#barks-status')));assert(await card('unsafe').count(),'Keep retained data after an error');control.postError=null;
  control.getError='Fixture usage read failed';const failedRead=count('barks');await page.click('#barks-refresh');await waitCall('barks',failedRead);await contains(page,'#barks-status',control.getError);control.getError=null;
  await page.waitForFunction(()=>!document.querySelector('#barks-refresh').disabled);

  // Chat roster and Lookout remain navigable, and inactive Barks does not poll.
  await page.click('#view-chat');await page.waitForSelector('#chat-roster button[data-profile="raiph"]');
  await sleep(200);const inactive=count('barks');await sleep(3500);assert.equal(count('barks'),inactive,'No Barks reads while Chat is active');
  await page.click('#view-tools');await page.waitForSelector('#tools-workspace:visible');
  control.state=snapshot(control.state.revision,examples());control.autoComplete=true;await page.click('#view-barks');await contains(page,'#barks-accounts','Shared Codex subscription');

  // Renderer visibility uses the same real IPC callback the installed panel receives.
  await app.evaluate(({BrowserWindow})=>{const w=BrowserWindow.getAllWindows().find(w=>w.webContents.getURL().endsWith('/web/index.html'));w.webContents.send('panel-visibility',false);w.hide();});
  await sleep(200);const hidden=count('barks');await sleep(3500);assert.equal(count('barks'),hidden,'No hidden-panel usage polling');
  await app.evaluate(({BrowserWindow})=>{const w=BrowserWindow.getAllWindows().find(w=>w.webContents.getURL().endsWith('/web/index.html'));w.show();w.webContents.send('panel-visibility',true);});

  // A disconnected/replaced settings identity must discard a late authenticated snapshot.
  control.state=snapshot(99,[account('late-server',{label:'LATE OLD SERVER SNAPSHOT'})]);control.getGate=new Promise(resolve=>releaseGet=resolve);
  const delayed=count('barks');await page.click('#barks-refresh');await waitCall('barks',delayed);
  await page.evaluate(()=>{savedConnection={configured:false};window.nudgeConnected=false;window.dispatchEvent(new Event('woof-connection-changed'));});
  releaseGet();releaseGet=null;await sleep(400);assert(!(await page.textContent('#barks-accounts')).includes('LATE OLD SERVER SNAPSHOT'),'Ignore late results after connection changes');
  await page.click('#settings-button');await page.waitForSelector('#settings[open]');await page.fill('#server-url',`http://127.0.0.1:${fixture.port}/`);await page.fill('#server-token',fixture.token);await page.click('#connect-server');await page.waitForFunction(()=>!document.querySelector('#settings').open);
  control.state=snapshot(100,examples());await page.click('#view-chat');await page.click('#view-barks');await contains(page,'#barks-accounts','Shared Codex subscription');

  for(const [name,width,height,dark] of [['desktop',440,750,false],['narrow',320,560,false],['dark',440,750,true]]){
   await page.setViewportSize({width,height});await page.emulateMedia({colorScheme:dark?'dark':'light'});await noClipping(page);
   await page.locator('#barks-workspace').evaluate(el=>el.scrollTop=0);
   const file=path.join(scratch,`woof-barks-${name}.png`);await page.screenshot({path:file});screenshots.push(file);
   await card('anthropic').scrollIntoViewIfNeeded();await noClipping(page);
   const bottom=path.join(scratch,`woof-barks-${name}-scrolled.png`);await page.screenshot({path:bottom});screenshots.push(bottom);
  }
  assert.deepEqual(fixture.failures,[]);assert.deepEqual(errors,[]);
  assert(!calls.some(call=>['/api/request','/api/refresh','/api/chat-send','/api/optimize'].includes(call.path)),'Usage views must not invoke a model');
  console.log(JSON.stringify({authenticated_http:true,real_electron_ipc:true,native_windows:true,shared_account:true,unknown_limits:true,scalar_validation:true,readback_revision:true,errors:true,stale:true,text_only:true,navigation:true,visibility:true,connection_invalidation:true,screenshots}));
 }finally{
  releasePost?.();releaseGet?.();await app?.close();await fixture.close();fs.rmSync(dir,{recursive:true,force:true});
 }
});
