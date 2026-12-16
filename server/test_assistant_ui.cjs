// Run from the project root. Assistant publication in an isolated school, with the AI provider disabled.
const {chromium}=require('playwright');
const {randomBytes,createHash}=require('node:crypto');
const {spawn,execFileSync}=require('node:child_process');
const {mkdtempSync,rmSync,mkdirSync}=require('node:fs');
const {tmpdir}=require('node:os');
const {join}=require('node:path');
const assert=require('node:assert/strict');
const work=mkdtempSync(join(tmpdir(),'planbar-chat-'));
const evidence=process.env.PLANBAR_TEST_EVIDENCE || work;
mkdirSync(evidence,{recursive:true});
const password=randomBytes(24).toString('hex');
const identities=[{id:'registrar',name:'Test Registrar',role:'admin',sha256:createHash('sha256').update(password).digest('hex')}];
const port=process.env.PLANBAR_CHAT_PORT || '19821';
const base='http://127.0.0.1:'+port;
const reviewer=randomBytes(24).toString('hex');
const env={...process.env,PLANBAR_REVIEWER_TOKEN:reviewer,PLANBAR_REVIEWER_NAME:'Test reviewer',PORT:port,PLANBAR_AI_PROVIDER:'disabled',PLANBAR_SCHEDULE_DB:join(work,'test.sqlite3'),PLANBAR_SCHEDULE_IDENTITIES:JSON.stringify(identities)};
let proc,browser,page;
const errors=[];
async function start(){
  proc=spawn(process.execPath,['server/index.mjs'],{env,stdio:['ignore','pipe','inherit']});
  await new Promise((ok,fail)=>{proc.once('exit',()=>fail(Error('Server failed to start')));proc.stdout.once('data',ok);});
}
const button=(p,name)=>p.getByRole('button',{name,exact:true});
const shot=(p,name)=>p.screenshot({path:join(evidence,name+'.png')});
const api=async(p,data,status=200)=>{
  const response=await p.request.post(base+'/api/schedule',{data});
  const body=await response.json();assert.equal(response.status(),status,body.error);return body;
};
async function login(username,pass,width=1250){
  const p=await browser.newPage({viewport:{width,height:900}});
  page=p;
  p.on('pageerror',e=>errors.push(e.message));p.setDefaultTimeout(15000);
  await p.goto(base);
  await p.locator('[data-admin-session]').click();
  await p.locator('#admin-username').fill(username);await p.locator('#admin-password').fill(pass);
  await p.locator('#admin-sign-in-submit').click();await button(p,'Sign out').waitFor();
  await p.waitForFunction(()=>window.DeputatApp?.qualifications()?.t3);
  return p;
}
(async()=>{
 try {
  await start();
  browser=await chromium.launch({channel:'chrome'});
  const p=await login('registrar',password);
  const calendar=async()=> (await api(p,{action:'published_calendar'})).plans;
  const generic=[];
  p.on('request',r=>{if(r.url().endsWith('/api/assistant')) generic.push(r.url());});
  await button(p,'Assistant').click();
  assert.equal(new URL(p.url()).hash,'#assistant');
  await p.reload();
  await p.locator('[data-testid=assistant]').waitFor();
  const reply=async()=>{
    await p.locator('#chat-input:enabled').waitFor();
    assert.equal(await p.locator('#batch-dialog').isVisible(),false);
    assert(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
    return p.locator('#chat-scroll .msg-bot').last().innerText();
  };
  const say=async text=>{
    await p.locator('#chat-input').fill(text);
    await p.locator('#chat-input').press('Enter');
    return reply();
  };
  const original='Create an A1 English course on 2032-12-16 11:00-12:00';
  assert.match(await say(original),/60 min · 1 UE/);
  assert.equal(await p.locator('[data-reply]').count(),3);
  assert.match(await say('Confirm and publish'),/Which option/);
  await say('Choose the second option');
  assert.match(await say('Do not publish'),/Nothing was published/);
  assert.match(await say('Confirm and publish'),/no available option/);
  assert.equal((await calendar()).length,0);
  await say('Cancel');
  assert.match(await say('Confirm and publish'),/no course/);
  assert.match(await say('Create an English A1 class'),/date/);
  assert.match(await say('2032-12-16 08:30-11:45'),/4 UE/);
  await p.locator('[data-reply="Option 1"]').click();
  assert.match(await reply(),/Publish this schedule/);
  await button(p,'Confirm and publish').click();
  assert.match(await reply(),/Published to Dashboard/);
  assert.match(await say('Confirm and publish'),/no course/);
  assert.equal((await calendar()).length,1);
  const alternatives=await say(original);
  assert.match(alternatives,/Lena Hoffmann is booked until 11:45/);
  assert.match(alternatives,/Requested 11:00-12:00 unavailable/);
  assert.match(alternatives,/2032 load 5\//);
  await shot(p,'chat-options');
  await p.setViewportSize({width:390,height:844});
  assert.match(await say('Choose the second option'),/12:00-13:00/);
  assert.match(await say('Change to 14:00–15:00, room R 2.04'),/14:00-15:00 · Lena Hoffmann · R 2.04/);
  await say('Choose the first option');
  await shot(p,'chat-confirm');
  assert.match(await say('Confirm and publish'),/Published by Test Registrar/);
  await shot(p,'chat-published');
  await p.locator('[data-open-publication]').last().click();
  await p.locator('[data-testid=dashboard]').waitFor();
  await p.reload();
  await p.locator('[data-slot]').first().waitFor();
  const plans=await calendar();
  assert.equal(plans.length,2);
  const session=plans.flatMap(x=>x.sessions).find(s=>s.start.startsWith('2032-12-16T14:00'));
  assert.equal(session.room,'R 2.04');assert.equal(session.teacher_id,'t1');assert.equal(session.ue,1);
  assert.equal(session.course,'English A1');
  console.log('PASS Typed and clickable choices, cancellation, edits, mobile publication, author and Dashboard reload.');

  await button(p,'Assistant').click();
  await say('Create English A1 on 2032-12-17 11:00-12:00');
  await say('Option 1');
  const course={title:'English A1 Concurrent',teacher:'t1',time:'11:00-12:00',room:'Online',ue:1,dates:['2032-12-17']};
  const source=await api(p,{action:'describe',description:course.title,courses:[course]});
  const draft=await api(p,{action:'schedule_workbook',id:source.id,corrections:[{...course,row:1,sheet:'Course request',evidence:'Verified test calendar'}]});
  await api(p,{action:'publish',id:draft.id});
  assert.match(await say('Confirm and publish'),/no longer available/);
  assert.equal((await calendar()).length,3);
  assert.match(await say('Publish option 2'),/Published to Dashboard/);
  assert.equal((await calendar()).length,4);
  await say('Create English C2 on 2032-12-18 10:00-11:00');
  assert.match(await reply(),/No teacher is verified/);
  assert.equal(await p.locator('[data-reply]').count(),0);
  await button(p,'Clear chat').click();
  assert.match(await say('Confirm and publish'),/no course/);
  // Only this disposable school adds a second teacher with English A1 evidence.
  const credential=await p.request.post(base+'/api/schedule',{headers:{Authorization:'Bearer '+reviewer},
    data:{action:'record_credential',credential:{teacher:'t3',language:'English',level:'A1',source:'https://example.org/test/english-a1'}}});
  assert.equal(credential.status(),200);
  const preview=p.waitForResponse(r=>r.url().endsWith('/api/schedule/interpret'));
  const sameTime=await say(original);
  assert.match(sameTime,/11:00-12:00 · Anna Schneider/);
  assert.doesNotMatch(sameTime,/Lena Hoffmann|Other times/);
  assert.deepEqual((await (await preview).json()).solver,{engine:'CP-SAT',status:'OPTIMAL'});
  await shot(p,'original-time');
  assert.match(await say('Publish option 1'),/Published to Dashboard/);
  const assigned=(await calendar()).flatMap(d=>d.sessions).filter(s=>s.start.startsWith('2032-12-16T11:00'));
  assert.deepEqual(assigned.map(s=>s.teacher_id),['t3']);
  console.log('PASS CP-SAT preserves 11:00–12:00 when Anna is eligible and Lena is busy.');

  await p.setViewportSize({width:1250,height:910});
  const fixture=execFileSync('.venv/bin/python',['-c',`
from openpyxl import Workbook
import sys
w=Workbook()
s=w.active
s.title='January groups'
s.append(['Room','Teacher','Course title','Weekday','Period','UE/session','UE 2033'])
s.append(['','','English A1 Parallel','Monday','03.01.2033-10.01.2033 (09:00-10:30 Uhr)',2,4])
s.append(['','','English B1 Restricted','Monday','03.01.2033-10.01.2033 (09:00-10:30 Uhr)',2,4])
s.append(['','','English A1 Later','Tuesday','04.01.2033-11.01.2033 (09:00-10:30 Uhr)',2,4])
w.save(sys.stdout.buffer)
`]);
  await p.locator('#batch-file').setInputFiles({name:'groups.xlsx',mimeType:'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',buffer:fixture});
  await button(p,'Import and check').click();
  await p.getByText('Ready from Excel (3)',{exact:true}).waitFor();
  const response=p.waitForResponse(r=>r.url().endsWith('/api/schedule') && r.request().postDataJSON().action==='schedule_workbook');
  await button(p,'Generate schedule draft').click();
  const batch=await (await response).json();
  assert.deepEqual(batch.solver,{engine:'CP-SAT',status:'OPTIMAL',courses:3},batch.error);
  assert.equal(batch.sessions.length,6);
  assert.deepEqual(batch.source.approved.map(row=>row.teacher),['t3','t1','t1']);
  assert.notEqual(batch.source.approved[0].room,batch.source.approved[1].room);
  assert(batch.sessions.every(s=>s.start.endsWith('T09:00:00') && s.end.endsWith('T10:30:00')));
  await button(p,'Publish').waitFor();
  await shot(p,'excel-solved');
  await button(p,'Publish').click();
  await p.getByRole('heading',{name:'Dashboard',exact:true}).waitFor();
  await p.reload();await p.locator('[data-slot]').first().waitFor();
  const saved=(await calendar()).find(plan=>plan.id===batch.id);
  assert.equal(saved.sessions.length,6);
  assert.deepEqual(['t1','t3'].map(id=>saved.sessions.filter(s=>s.teacher_id===id).reduce((n,s)=>n+s.ue,0)),[8,4]);
  await shot(p,'excel-dashboard');
  console.log('PASS Excel → joint allocation → publication → reload. Six sessions, two parallel groups, 8 and 4 UE.');
  assert.deepEqual(generic,[]);assert.deepEqual(errors,[]);
  console.log('PASS Stale option replaced after concurrent booking, no duplicate publication, qualification gate and chat reset.');
 } catch(e) {
   if(page){console.error((await page.locator('body').innerText()).slice(-800));await shot(page,'failure');}
   throw e;
 } finally {
   await browser?.close();proc?.kill();rmSync(work,{recursive:true,force:true});
 }
})().catch(err=>{console.error(err);process.exitCode=1;});
