// Logical DOM integration, no network listener. Run at project root with jsdom available.
const {JSDOM}=require('jsdom');
const {randomBytes,createHash}=require('node:crypto');
const {mkdtempSync,readFileSync,rmSync}=require('node:fs');
const {join}=require('node:path');
const {tmpdir}=require('node:os');
const {Readable}=require('node:stream');
const assert=require('node:assert/strict');
const {test}=require('node:test');
const {setTimeout:delay}=require('node:timers/promises');

test('Assistant DOM with the real handler, solver and temporary database',async t=>{
  const dir=mkdtempSync(join(tmpdir(),'planbar-dom-'));
  const password=randomBytes(32).toString('hex');
  process.env.PLANBAR_SCHEDULE_DB=join(dir,'temp.sqlite3');
  process.env.PLANBAR_AI_PROVIDER='disabled';
  process.env.PLANBAR_SCHEDULE_IDENTITIES=JSON.stringify([{id:'admin',role:'admin',name:'Registrar',
    sha256:createHash('sha256').update(password).digest('hex')}]);
  const {handleRequest}=await import('./index.mjs');
  const html=readFileSync('index.html','utf8');
  const {window:w}=new JSDOM(html,{url:'http://localhost/#assistant',runScripts:'outside-only'});
  t.after(()=>{w.close();rmSync(dir,{recursive:true,force:true})});
  const requests=[];
  let cookie='';
  w.HTMLElement.prototype.scrollIntoView=()=>{};
  w.scrollTo=()=>{};
  w.confirm=()=>true;
  w.fetch=async (target,{method='GET',body=''}={})=>{
    const url=new URL(target,w.location.href).pathname;
    requests.push(url);
    const req=Object.assign(Readable.from([Buffer.from(body)]),{url,method,headers:{cookie}});
    let response,code;
    await handleRequest(req,{
      setHeader(k,v){if(k==='Set-Cookie')cookie=v.split(';')[0]},
      writeHead(s){code=s},
      end(text){response=new Response(text,{status:code})}
    });
    return response;
  };
  const signed=await w.fetch('/api/schedule/login',{method:'POST',body:JSON.stringify({username:'admin',password})});
  assert.equal(signed.status,200);
  assert.ok(cookie);
  for(const script of w.document.scripts){
    const src=script.getAttribute('src');
    if(src || script.textContent.trim())w.eval(src?'(function(){'+readFileSync('.'+src,'utf8')+'\n})();':script.textContent);
  }
  const state=()=>w.DeputatApp.getState();
  const wait=async ready=>{
    for(let i=0;i<800;i++){if(ready())return;await delay(25)}
    throw Error('Timed out: '+w.document.querySelector('#app')?.textContent.slice(-350));
  };
  await wait(()=>w.DeputatApp.qualifications().t1 && w.document.querySelector('#chat-input'));
  for (const label of ['Media Room','Auditorium','Computer Lab','R 1.01']) {
    const id=w.DeputatApp.roomId(label);
    assert.ok(w.DeputatApp.schedulingCalendar().rooms.includes(id));
    assert.equal(w.DeputatApp.roomLabel(id),label);
  }
  const say=async text=>{
    const input=w.document.querySelector('#chat-input');
    input.value=text;
    input.dispatchEvent(new w.Event('input'));
    input.dispatchEvent(new w.KeyboardEvent('keydown',{key:'Enter',bubbles:true}));
    await wait(()=>!state().chatBusy);
    return [...w.document.querySelectorAll('#chat-scroll .msg-bot')].at(-1).textContent;
  };
  const buttons=()=>w.document.querySelectorAll('[data-reply]');
  assert.match(await say('Create an English A1 class on 2032-12-16 11:00-12:00 in the Auditorium'),/Auditorium/);
  await say('Cancel');
  assert.match(await say('Create an A1 English course on 2032-12-16 11:00-12:00'),/60 min · 1 UE/);
  assert.equal(buttons().length,3);
  assert.match(await say('Confirm and publish'),/Which option/);
  assert.match(await say('Choose the second option'),/Publish this schedule/);
  assert.match(await say('Do not publish'),/Nothing was published/);
  assert.match(await say('Confirm and publish'),/no available option/);
  await say('Cancel');
  assert.match(await say('Create an English A1 class'),/date/);
  assert.match(await say('2032-12-16 08:30-11:45'),/4 UE/);
  buttons()[0].click();
  await wait(()=>!state().chatBusy);
  assert.equal(buttons()[0].textContent,'Confirm and publish');
  assert.equal(state().sessions.filter(s=>s.publishedPlanId).length,0);
  buttons()[0].click();
  await wait(()=>!state().chatBusy);
  assert.match(state().chat.at(-1).text,/Published by Registrar/);
  assert.equal(state().sessions.filter(s=>s.publishedPlanId).length,1);
  assert.match(await say('Confirm and publish'),/no course/);
  assert.match(await say('Create an A1 English course on 2032-12-16 11:00-12:00'),/booked until 11:45/);
  assert.match(await say('Choose the second option'),/12:00-13:00/);
  assert.match(await say('Change to 14:00–15:00, room R 2.04'),/14:00-15:00 · Lena Hoffmann · R 2.04/);
  assert.match(await say('Show the timetable for 2032-12-16'),/08:30–11:45/);
  assert.match(await say('Confirm and publish'),/no course/);
  assert.ok(!requests.includes('/api/assistant'));
  assert.equal(state().sessions.filter(s=>s.publishedPlanId).length,1);
  await w.fetch('/api/schedule/logout',{method:'POST',body:'{}'});
  assert.equal((await w.fetch('/api/schedule',{method:'POST',body:JSON.stringify({action:'publish'})})).status,401);
});
