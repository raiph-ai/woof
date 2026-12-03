// Real Electron + isolated HTTP fixture: no live bridge, profile, or agent calls.
const {_electron:electron}=require('playwright');
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),http=require('node:http');
(async()=>{
  let app;
  const dir=fs.mkdtempSync(path.join(require('node:os').tmpdir(),'hermes-verify-todo-quick-add-'));
  const token='fixture-quick-add-token-01234567890123456789',calls=[],errors=[],todos=[];
  let confirmRead=true;
  const state={todos,notifications:[],proactive:[],ideas:[],jobs:[],requests:[],status:{profile:'quick-add-fixture',hermes_available:true,analysis_busy:false,health:{busy:false,issues_count:0}}};
  const server=http.createServer(async(req,res)=>{
    res.setHeader('Content-Type','application/json');
    const reply=x=>res.end(JSON.stringify(x));
    if(req.headers.authorization!=='Bearer '+token){res.writeHead(401);return reply({error:'Unauthorized'});}
    let data;
    if(req.method==='POST'){let body='';for await(const c of req)body+=c;data=JSON.parse(body);}
    calls.push({path:req.url,method:req.method,data});
    switch(req.url){
      case '/api/info':return reply({kind:'hermes-nudge',protocol_version:1,profile:'quick-add-fixture'});
      case '/api/state':return reply(state);
      case '/api/todos':return reply({todos:confirmRead?todos:[]});
      case '/api/todo-save':{
        if(!data.title?.trim()||!data.due_date){res.writeHead(400);return reply({error:'Title and due date required'});}
        const todo={...data,id:'quick-'+(todos.length+1),status:'pending'};todos.push(todo);return reply({todo});
      }
      case '/api/coaching-settings':return reply({interval_minutes:120,timezone:'UTC'});
      default:res.writeHead(404);return reply({error:'Not found'});
    }
  });
  await new Promise(r=>server.listen(0,'127.0.0.1',r));
  try{
    const executable=process.env.NUDGE_TEST_APP||process.env.WOOF_EXECUTABLE;
    app=await electron.launch({executablePath:executable||require('electron'),args:executable?[]:[__dirname],env:{...process.env,HERMES_NUDGE_DATA_DIR:dir},timeout:60000});
    let page;
    for(let i=0;i<100;i++){page=app.windows().find(w=>w.url().endsWith('/web/index.html'));if(page)break;await new Promise(r=>setTimeout(r,100));}
    assert(page);page.on('pageerror',e=>errors.push(e.message));
    await page.waitForSelector('#settings[open]');
    await page.fill('#server-url',`http://127.0.0.1:${server.address().port}/`);await page.fill('#server-token',token);await page.click('#connect-server');
    await page.waitForFunction(()=>!document.querySelector('#settings').open&&document.querySelector('#connection').textContent.includes('Hermes connected'));
    await page.click('#view-tools');
    const panel=page.locator('[data-panel=todos]'),plus=page.getByRole('button',{name:'Add to-do',exact:true});
    const collapsed=async()=>assert.equal(await panel.evaluate(el=>el.open),false);
    const saves=()=>calls.filter(c=>c.path==='/api/todo-save').length;
    await panel.locator(':scope > summary').click();await collapsed();
    // The existing Add item action must retain notification drafts across quick-add.
    await page.click('#add');await page.fill('#notification-fields input[name=title]','Notification draft');await page.fill('#notification-fields textarea','Keep these instructions');await page.click('#cancel-bottom');
    await plus.click();await page.waitForSelector('#create[open]');await collapsed();
    assert.equal(await page.inputValue('#item-kind'),'todo');assert.equal(await page.locator('#new-todo-title').evaluate(el=>el===document.activeElement),true);
    assert.equal(await page.locator('#settings').evaluate(el=>el.open),false);
    const today=await page.evaluate(()=>{const d=new Date();return new Date(d.getTime()-d.getTimezoneOffset()*60000).toISOString().slice(0,10);});
    assert.equal(await page.inputValue('#new-todo-due'),today);
    await page.selectOption('#item-kind','notification');assert.equal(await page.inputValue('#notification-fields input[name=title]'),'Notification draft');assert.equal(await page.inputValue('#notification-fields textarea'),'Keep these instructions');await page.selectOption('#item-kind','todo');
    await page.click('#save');assert.equal(saves(),0);assert(await page.locator('#create').evaluate(el=>el.open));
    await page.fill('#new-todo-title','   ');await page.click('#save');await page.waitForFunction(()=>document.querySelector('#create-status').textContent.includes('title'));assert.equal(saves(),0);
    await page.fill('#new-todo-title','Quick title-only task');await page.click('#save');await page.waitForFunction(()=>!document.querySelector('#create').open);
    assert.equal(saves(),1);assert.equal(todos[0].due_date,today);assert.equal(todos[0].details,'');assert.equal(todos[0].reminder_at,null);
    const saveIndex=calls.findIndex(c=>c.path==='/api/todo-save');assert.equal(calls[saveIndex+1].path,'/api/todos');
    await collapsed();await page.reload();await page.waitForFunction(()=>document.querySelector('#todo-count').textContent==='1');await collapsed();
    assert((await page.locator('#todos').textContent()).includes('Quick title-only task'));
    await plus.focus();await plus.press('Enter');await page.waitForSelector('#create[open]');await collapsed();
    await page.fill('#new-todo-title','Editable draft');await page.fill('#new-todo-details','Keep my details');await page.fill('#new-todo-due','2027-02-03');await page.fill('#new-todo-reminder','2027-02-03T09:15');await page.click('#cancel-bottom');assert.equal(saves(),1);
    await plus.focus();await plus.press('Space');await page.waitForSelector('#create[open]');await collapsed();
    assert.equal(await page.inputValue('#new-todo-title'),'Editable draft');assert.equal(await page.inputValue('#new-todo-details'),'Keep my details');assert.equal(await page.inputValue('#new-todo-due'),'2027-02-03');assert.equal(await page.inputValue('#new-todo-reminder'),'2027-02-03T09:15');
    await page.click('#cancel');await page.click('#add');assert.equal(await page.inputValue('#new-todo-title'),'Editable draft');await page.selectOption('#item-kind','notification');await page.fill('#notification-fields input[name=title]','Retained notification');await page.click('#cancel');await plus.click();
    assert.equal(await page.inputValue('#item-kind'),'todo');assert.equal(await page.inputValue('#new-todo-title'),'Editable draft');await page.selectOption('#item-kind','notification');assert.equal(await page.inputValue('#notification-fields input[name=title]'),'Retained notification');await page.selectOption('#item-kind','todo');
    // A successful POST alone must not dismiss the form without server readback.
    confirmRead=false;await page.click('#save');await page.waitForFunction(()=>document.querySelector('#create-status').textContent.includes('not confirmed'));assert(await page.locator('#create').evaluate(el=>el.open));assert.equal(await page.inputValue('#new-todo-title'),'Editable draft');assert.equal(saves(),2);confirmRead=true;
    assert.equal(todos[1].due_date,'2027-02-03');assert.equal(todos[1].reminder_at,await page.evaluate(()=>new Date('2027-02-03T09:15').toISOString()));
    await page.keyboard.press('Escape');await page.waitForFunction(()=>!document.querySelector('#create').open);await collapsed();
    await panel.locator(':scope > summary').click();assert(await panel.evaluate(el=>el.open));await plus.click();assert(await panel.evaluate(el=>el.open));await page.click('#cancel-bottom');
    assert(!calls.some(c=>['/api/request','/api/refresh','/api/optimize','/api/schedule','/api/health-check'].includes(c.path)));assert.deepEqual(errors,[]);
    console.log(JSON.stringify({header_plus:true,collapsed_and_expanded_unchanged:true,keyboard_enter_space:true,title_focus:true,today_default_editable:true,title_only_save_readback_reload:true,blank_validation:true,cancel_and_drafts_preserved:true,unconfirmed_readback_keeps_dialog:true,no_agent_calls:true,page_errors:errors}));
  }finally{await app?.close();await new Promise(r=>server.close(r));fs.rmSync(dir,{recursive:true,force:true});}
})().catch(e=>{console.error(e);process.exitCode=1;});
