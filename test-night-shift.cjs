// Real Electron IPC + authenticated fixture; never calls a model or a live bridge.
const {_electron:electron}=require('playwright');
const test=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),http=require('node:http');
test('Night Shift: saved opt-in drafts, readbacks, safety and lifecycle', {timeout:120000},async()=>{
 const scratch=process.env.WOOF_TEST_SCRATCH||path.join(require('node:os').homedir(),'.hermes/profiles/raiph/cache/scratch');fs.mkdirSync(scratch,{recursive:true});
 const dir=fs.mkdtempSync(path.join(scratch,'woof-night-test-')),calls=[],errors=[],token='night-fixture-token-01234567890123456789';let app,missing=false,mismatch=false,failRun=false,holdSave=null;
 const night={settings:{enabled:false,start_time:'02:00',timezone:'UTC',priorities:'',max_minutes:5,max_output_tokens:2000},running:null,reports:[]};
 const state={todos:[],notifications:[],proactive:[],ideas:[],jobs:[],requests:[],status:{profile:'night-fixture',hermes_available:true,health:{busy:false,issues_count:0}}};
 const server=http.createServer(async(req,res)=>{res.setHeader('Content-Type','application/json');const reply=x=>res.end(JSON.stringify(x));if(req.headers.authorization!=='Bearer '+token){res.writeHead(401);return reply({error:'Unauthorized'});}let data;if(req.method==='POST'){let body='';for await(const c of req)body+=c;data=JSON.parse(body);}calls.push({path:req.url,method:req.method,data});switch(req.url){
 case '/api/info':return reply({kind:'hermes-nudge',protocol_version:1,profile:'night-fixture'});
 case '/api/state':return reply(state);
 case '/api/coaching-settings':return reply({interval_minutes:120,timezone:'UTC'});
 case '/api/night-shift':if(missing){res.writeHead(404);return reply({error:'Not found: update bridge'});}return reply(night);
 case '/api/night-shift-settings':if(holdSave)await holdSave; if(!mismatch)night.settings={...data};return reply(night);
 case '/api/night-shift-run':if(failRun){res.writeHead(503);return reply({error:'Provider unavailable'});}night.running={id:'run-1',status:'running'};return reply(night.running);
 case '/api/night-shift-stop':assert.equal(data.id,night.running.id);night.running.status='cancelling';setTimeout(()=>{night.reports.unshift({...night.running,status:'cancelled',started_at:'2026-10-30T08:00:00Z',finished_at:'2026-10-30T08:01:00Z',body:'<img src=x onerror="window.nightXSS=1">\nDraft: review pending priorities. https://example.com',error:'<script>window.nightXSS=2</script>'});night.running=null;},150);return reply(night);
 default:res.writeHead(404);return reply({error:'Not found'});
 }});await new Promise(r=>server.listen(0,'127.0.0.1',r));
 try{
 app=await electron.launch({executablePath:process.env.NUDGE_TEST_APP||require('electron'),args:process.env.NUDGE_TEST_APP?[]:[__dirname],env:{...process.env,HERMES_NUDGE_DATA_DIR:dir},timeout:60000});let page;
 for(let i=0;i<100;i++){page=app.windows().find(w=>w.url().endsWith('/web/index.html'));if(page)break;await new Promise(r=>setTimeout(r,100));}assert(page);page.on('pageerror',e=>errors.push(e.message));
 await page.waitForSelector('#settings[open]');await page.fill('#server-url',`http://127.0.0.1:${server.address().port}/`);await page.fill('#server-token',token);await page.click('#connect-server');await page.waitForFunction(()=>!document.querySelector('#settings').open);await page.click('#view-tools');
 const waitStatus=async text=>page.waitForFunction(text=>document.querySelector('#night-status').textContent.includes(text),text);
 const count=route=>calls.filter(c=>c.path==='/api/'+route).length;
 const open=async()=>{await page.click('#proactive-night-shift');await waitStatus('Settings loaded');};
 const save=async()=>{await page.click('#night-save');await waitStatus('Saved and verified');};
 await open();assert.equal(await page.isChecked('#night-enabled'),false);assert.equal(await page.isDisabled('#night-run'),true);assert.equal(await page.inputValue('#night-timezone'),'UTC');await page.fill('#night-timezone','America/New_York');
 await page.fill('#night-max_minutes','11');await page.click('#night-save');assert.equal(count('night-shift-settings'),0);await page.fill('#night-max_minutes','1');await page.fill('#night-max_output_tokens','255');await page.click('#night-save');assert.equal(count('night-shift-settings'),0);await page.fill('#night-max_output_tokens','256');await page.fill('#night-start_time','03:15');await page.fill('#night-priorities','Draft a plan from my recent authorized context');
 mismatch=true;await page.click('#night-save');await waitStatus('not confirmed');assert(await page.isDisabled('#night-run'));mismatch=false;await save();assert.deepEqual(Object.keys(night.settings).sort(),['enabled','start_time','timezone','priorities','max_minutes','max_output_tokens'].sort());assert.equal(night.settings.enabled,false);
 const saveIndex=calls.findLastIndex(c=>c.path==='/api/night-shift-settings');assert.equal(calls[saveIndex+1].path,'/api/night-shift');
 await page.click('#night-run');assert.equal(count('night-shift-run'),0);assert((await page.locator('#night-shift').textContent()).includes('no guaranteed dollar spend cap'));await page.click('#night-cancel-run');assert.equal(count('night-shift-run'),0);
 await page.click('#night-run');await page.locator('#night-confirm').evaluate(el=>{el.click();el.click();});await waitStatus('Run run-1 verified');assert.equal(count('night-shift-run'),1);assert.deepEqual(calls.find(c=>c.path==='/api/night-shift-run').data,{});assert(await page.isDisabled('#night-run'));await page.click('#night-stop');await waitStatus('Stop requested');assert.equal(count('night-shift-stop'),1);await page.waitForTimeout(200);await page.click('#night-refresh');await page.waitForFunction(()=>document.querySelector('#night-reports').textContent.includes('<img src=x'));assert((await page.locator('#night-reports').textContent()).includes('<img src=x'));assert((await page.locator('#night-reports').textContent()).includes('<script>'));assert.equal(await page.locator('#night-reports img, #night-reports script, #night-reports a').count(),0);assert.equal(await page.evaluate(()=>window.nightXSS),undefined);
 await page.fill('#night-priorities','Edited priorities');assert(await page.isDisabled('#night-run'));await save();failRun=true;await page.click('#night-run');await page.click('#night-confirm');await waitStatus('Provider unavailable');assert(await page.isDisabled('#night-run'));failRun=false;
 // Saved scheduling opt-in is independent of the manual button.
 await page.check('#night-enabled');await page.fill('#night-max_minutes','10');await page.fill('#night-max_output_tokens','8000');await save();assert.equal(night.settings.enabled,true);
 await page.setViewportSize({width:620,height:900});await page.locator('#night-shift').evaluate(el=>el.scrollTop=0);await page.screenshot({path:path.join(scratch,'woof-night-shift-desktop.png')});
 await page.setViewportSize({width:390,height:844});await page.screenshot({path:path.join(scratch,'woof-night-shift-narrow.png')});assert(await page.locator('#night-shift').evaluate(el=>el.scrollWidth<=el.clientWidth+1));
 await page.locator('#night-shift').evaluate(el=>el.scrollTop=el.scrollHeight);await page.screenshot({path:path.join(scratch,'woof-night-shift-reports.png')});
 await page.click('#night-shift-close');const closedCount=count('night-shift');await page.waitForTimeout(3300);assert.equal(count('night-shift'),closedCount);
 await page.setViewportSize({width:620,height:900});await page.click('#settings-button');await page.click('#manage-night-shift');await waitStatus('Settings loaded');assert.equal(await page.locator('#settings').evaluate(el=>el.open),false);assert(await page.isDisabled('#night-run'));await page.keyboard.press('Escape');await page.waitForSelector('#settings[open]');await page.click('#settings-close');
 missing=true;await page.click('#proactive-night-shift');await waitStatus('unavailable');assert(await page.isDisabled('#night-save'));assert(await page.isDisabled('#night-run'));await page.click('#night-shift-close');missing=false;
 // Closing during a POST must not apply the late response or allow duplicate work.
 await open();let release;holdSave=new Promise(r=>release=r);await page.fill('#night-priorities','Late save');await page.click('#night-save');await page.waitForTimeout(100);await page.click('#night-shift-close');release();holdSave=null;await page.waitForTimeout(300);await open();assert(await page.isDisabled('#night-run'));assert((await page.locator('#night-status').textContent()).includes('Settings loaded'));
 // A connection identity change invalidates in-flight responses even if the dialog stays open.
 let release2;holdSave=new Promise(r=>release2=r);await page.click('#night-save');await page.waitForTimeout(100);await page.evaluate(()=>{savedConnection={...savedConnection};});release2();holdSave=null;await page.waitForTimeout(300);assert(!(await page.locator('#night-status').textContent()).includes('Saved and verified'));await page.click('#night-shift-close');
 assert.deepEqual(errors,[]);assert(!calls.some(c=>['/api/request','/api/refresh','/api/optimize'].includes(c.path)));
 console.log(JSON.stringify({defaults:true,validation:true,exact_save_get_readback:true,explicit_confirmation:true,duplicate_protection:true,manual_while_disabled:true,stop_by_id:true,text_only_reports:true,errors:true,settings_return:true,poll_cleanup:true,stale_response_guard:true,page_errors:errors,screenshots:[path.join(scratch,'woof-night-shift-desktop.png'),path.join(scratch,'woof-night-shift-narrow.png')]}));
 }finally{await app?.close();await new Promise(r=>server.close(r));fs.rmSync(dir,{recursive:true,force:true});}
});
