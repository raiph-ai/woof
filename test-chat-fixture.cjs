// Shared helper uses the real Python bridge and a disposable fake Hermes executable.
const {spawn}=require('node:child_process'),readline=require('node:readline'),fs=require('node:fs'),path=require('node:path');
module.exports=async function chatFixture(scratch){
 const callLog=path.join(scratch,'fake-cli-calls.jsonl');
 const fakeCli=`import json,os,sys,uuid
from pathlib import Path
a=sys.argv
p=sys.stdin.read()
resume=a[a.index('--resume')+1] if '--resume' in a else None
sid=resume or 'fixture-'+uuid.uuid4().hex
with Path(${JSON.stringify(callLog)}).open('a') as log:
 log.write(json.dumps({'profile':os.environ['HERMES_PROFILE'],'resume':resume,'session':sid,'message':p})+'\\n')
print(json.dumps({'type':'result','session_id':sid,'exit_code':0,'text':'Fixture profile='+os.environ['HERMES_PROFILE']+'; resumed='+str(resume is not None)+'; message='+p}))
`;
 const code=[
  'from test_desktop_chat import DesktopChatTests',
  'from backend import Server',
  'import json,sys,threading',
  't=DesktopChatTests(); t.setUp()',
  `t.fake_cli(${JSON.stringify(fakeCli)})`,
  's=Server(t.c,port=0)',
  'thread=threading.Thread(target=s.serve_forever,daemon=True); thread.start()',
  "print(json.dumps({'port':s.server_port,'token':t.c.token}),flush=True)",
  'try: sys.stdin.readline()',
  'finally: s.shutdown();s.server_close();t.tearDown()'
 ].join('\n');
 let stderr='';const child=spawn(process.env.PYTHON||'python3',['-u','-c',code],{cwd:__dirname,env:{...process.env,HERMES_HOME:scratch,TMPDIR:scratch},stdio:['pipe','pipe','pipe']});child.stderr.on('data',b=>stderr+=b);const lines=readline.createInterface({input:child.stdout});
 try{
  const info=await new Promise((resolve,reject)=>{const timer=setTimeout(()=>reject(Error('Chat fixture startup timeout: '+stderr)),15000);lines.once('line',line=>{clearTimeout(timer);try{resolve(JSON.parse(line));}catch(e){reject(e);}});child.once('exit',code=>{clearTimeout(timer);if(code)reject(Error('Chat fixture exit: '+stderr));});});
  return {...info,calls:()=>fs.existsSync(callLog)?fs.readFileSync(callLog,'utf8').trim().split('\n').filter(Boolean).map(line=>JSON.parse(line)):[],close:async()=>{child.stdin.end('\n');await new Promise(resolve=>{if(child.exitCode!==null)return resolve();const timer=setTimeout(()=>{child.kill();resolve();},5000);child.once('exit',()=>{clearTimeout(timer);resolve();});});lines.close();}};
 }catch(e){child.kill();lines.close();throw e;}
};
