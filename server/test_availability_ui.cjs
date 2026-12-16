// Run from the project root. Independent cookie jars, disposable school and accounts.
const {chromium}=require('playwright');
const {randomBytes,createHash}=require('node:crypto');
const {spawn,execFileSync}=require('node:child_process');
const {mkdtempSync,rmSync,mkdirSync}=require('node:fs');
const {tmpdir}=require('node:os');
const {join}=require('node:path');
const assert=require('node:assert/strict');
const work=mkdtempSync(join(tmpdir(),'planbar-hours-'));
const evidence=process.env.PLANBAR_TEST_EVIDENCE || work;
mkdirSync(evidence,{recursive:true});
const password=randomBytes(24).toString('hex');
const identities=[{id:'registrar',name:'Test Registrar',role:'admin',sha256:createHash('sha256').update(password).digest('hex')}];
const port=process.env.PLANBAR_HOURS_PORT || '19825';
const base='http://127.0.0.1:'+port;
const env={...process.env,PORT:port,PLANBAR_AI_PROVIDER:'disabled',PLANBAR_SCHEDULE_DB:join(work,'test.sqlite3'),PLANBAR_SCHEDULE_IDENTITIES:JSON.stringify(identities)};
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
  p.on('pageerror',e=>errors.push(e.message));p.setDefaultTimeout(30000);
  await p.goto(base);
  await p.locator('[data-admin-session]').click();
  await p.locator('#admin-username').fill(username);await p.locator('#admin-password').fill(pass);
  await p.locator('#admin-sign-in-submit').click();await button(p,'Sign out').waitFor();
  await p.waitForFunction(()=>window.DeputatApp?.qualifications()?.t3);
  return p;
}
const field=(p,name)=>p.getByLabel(name,{exact:true});
const ready=async p=>p.locator('#availability fieldset:not([disabled])').waitFor();
async function save(p){
  page=p;
  const settings=await p.locator('[data-effective]').count();
  if(settings)await button(p,'Review changes').click();
  await button(p,settings?'Save teaching hours':'Save time off').click();
  await p.locator('#availability [role=status]').filter({hasText:settings?/Teaching hours saved/:/Time off saved/}).first().waitFor();
  await ready(p);
}
async function leave(p,index,day,start,end){
  await button(p,'Add leave').click();
  await field(p,'Leave from '+index).fill(day);
  await field(p,'Leave through '+index).fill(day);
  if(start){
    await field(p,'All day '+index).uncheck();
    await field(p,'Leave start '+index).fill(start);
    await field(p,'Leave end '+index).fill(end);
  }
}
async function configure(admin,i){
  const id='t'+i;
  const response=await admin.request.post(base+'/api/schedule/staff',{data:{action:'issue',id}});
  assert.equal(response.status(),200);
  const p=await login(id,(await response.json()).password,i===3 || i===7?390:1260);
  assert.equal(await button(p,'Availability').count(),0);
  await button(p,'Profile').click();await ready(p);
  assert.equal(await button(p,'Add leave').count(),0);
  assert.equal((await api(p,{action:'get_availability'})).teacher,id);
  await button(p,'Edit current hours').click();
  await p.locator('[data-mode]').selectOption('limited');
  const day=i<=4?'Monday':'Tuesday';
  await field(p,day).check();
  if(i===2){
    await field(p,'Monday start 1').fill('13:00');
    await field(p,'Monday end 1').fill('17:00');
  }
  if(i===5)await button(p,'Add Tuesday period').click();
  await save(p);await p.reload();await ready(p);
  await p.locator('[data-current]').getByText(new RegExp(day.slice(0,3))).waitFor();
  assert(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),'layout overflow');
  if(i===3 || i===5)await shot(p,'hours-'+id);
  await button(p,'Change').click();await button(p,'Time off & conflicts').click();await ready(p);
  assert.equal(await p.locator('[data-mode]').count(),0);
  if(i===1)await leave(p,1,'2033-01-03');
  else if(i===2)await leave(p,1,'2033-01-10','13:15','14:15');
  else if(i===3)await leave(p,1,'2033-01-10','09:45','10:15');
  else await leave(p,1,'2033-01-2'+i);
  await save(p);
  await p.reload();await ready(p);
  const stored=await api(p,{action:'get_availability'});
  assert.equal(stored.version,2);assert.equal(stored.availability.changes[0].weekly.length,i===5?2:1);
  assert.equal(stored.availability.leave.length,1);
  assert.equal(await field(p,'Leave from 1').inputValue(),stored.availability.leave[0].first);
  assert(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),'layout overflow');
  if(i===3 || i===5)await shot(p,'time-off-'+id);
  console.log('PASS',id,day,stored.availability.changes[0].weekly.length,'periods, leave saved and reloaded');
  return p;
}
(async()=>{
 try{
  await start();browser=await chromium.launch({channel:'chrome'});
  const admin=await login('registrar',password);
  const people=[null];
  for(let i=1;i<=7;i++)people.push(await configure(admin,i));
  await api(admin,{action:'save_availability',id:'t2'},403);
  await api(people[1],{action:'get_availability',id:'t2'},403);
  await api(people[1],{action:'save_availability',id:'t2',availability:{weekly:null,leave:[]},base_version:1},403);
  await api(people[1],{action:'save_availability',availability:{weekly:null,leave:[]},base_version:0},422);
  const guest=await browser.newPage();await api(guest,{action:'get_availability'},401);await guest.close();
  page=admin;
  await button(admin,'Assistant').click();
  const say=async text=>{
    await admin.locator('#chat-input').fill(text);await admin.locator('#chat-input').press('Enter');
    await admin.locator('#chat-input:enabled').waitFor();
    return admin.locator('#chat-scroll .msg-bot').last().innerText();
  };
  const proposal=await say('Create German A1 on 2033-01-03 11:00-11:45');
  assert.match(proposal,/Anna Schneider/);assert.match(proposal,/Jonas Becker/);
  assert.doesNotMatch(proposal,/Lena Hoffmann|Markus Weber|Sofia Wagner|Tim Fischer|Clara Meyer/);
  await shot(admin,'available-teachers');
  const index=(await admin.locator('[data-reply]').allInnerTexts()).findIndex(s=>s.includes('Anna Schneider'));
  assert(index>=0);
  assert.match(await say('Publish option '+(index+1)),/Published to Dashboard/);
  // The teacher tab was open before publication. Request change must refresh it.
  await ready(people[3]);
  await leave(people[3],2,'2033-01-03','11:00','12:00');await save(people[3]);
  await people[3].getByText(/Affected published classes/).waitFor();
  await shot(people[3],'published-warning');
  await button(people[3],'Request change').click();
  await people[3].getByText('German A1',{exact:true}).first().waitFor();
  assert.equal((await api(admin,{action:'published_calendar'})).plans.length,1);
  console.log('PASS only available teachers proposed, confirmed course unchanged after new leave, change flow opened.');
  page=admin;
  const fixture=execFileSync('.venv/bin/python',['-c',`
from openpyxl import Workbook
import sys
w=Workbook()
s=w.active
s.title='January availability'
s.append(['Room','Teacher','Course title','Weekday','Period','UE/session','UE 2033'])
s.append(['','','German A1 Morning','Monday','03.01.2033-10.01.2033 (09:00-10:30 Uhr)',2,4])
s.append(['','','German A1 Afternoon','Monday','03.01.2033-10.01.2033 (15:00-16:30 Uhr)',2,4])
w.save(sys.stdout.buffer)
`]);
  await admin.locator('#batch-file').setInputFiles({name:'hours.xlsx',mimeType:'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',buffer:fixture});
  await button(admin,'Import and check').click();
  await admin.getByText('Ready from Excel (2)',{exact:true}).waitFor();
  const draftResponse=admin.waitForResponse(r=>r.url().endsWith('/api/schedule') && r.request().postDataJSON().action==='schedule_workbook');
  await button(admin,'Generate schedule draft').click();
  const draft=await (await draftResponse).json();
  assert.equal(draft.solver?.engine,'CP-SAT',draft.error);
  assert.deepEqual(draft.source.approved.map(r=>r.teacher),['t4','t2']);
  await button(admin,'Publish').waitFor();await shot(admin,'excel-assignments');
  await leave(people[4],2,'2033-01-03');await save(people[4]);page=admin;
  await button(admin,'Publish').click();
  await admin.locator('#batch-status').filter({hasText:'teacher is unavailable'}).waitFor();
  assert.equal((await api(admin,{action:'published_calendar'})).plans.length,1);
  await shot(admin,'stale-draft');
  await button(people[4],'Remove leave 1').click();await save(people[4]);page=admin;
  await button(admin,'Publish').click();
  await admin.getByRole('heading',{name:'Dashboard',exact:true}).waitFor();
  await admin.reload();await admin.locator('[data-slot]').first().waitFor();
  const plans=(await api(admin,{action:'published_calendar'})).plans;
  assert.equal(plans.length,2);
  assert.deepEqual(plans.find(x=>x.id===draft.id).sessions.map(s=>s.teacher_id),['t4','t2','t4','t2']);
  for(const i of [2,4]){
    const own=(await api(people[i],{action:'published_calendar'})).plans.flatMap(x=>x.sessions);
    assert.equal(own.length,2);assert.equal(own.reduce((n,s)=>n+s.ue,0),4);
  }
  await shot(admin,'dashboard');
  console.log('PASS Excel assigned t4/t2, last-minute leave blocked publication, withdrawal restored it, 4 UE each.');
  const owner=people[3], sub=people[4];
  const openTickets=async p=>{
    page=p;
    await p.locator('[data-nav="incoming"],[data-nav="approvals"]').click();
    await button(p,'Refresh tickets').click();
  };
  const totals=async p=>{
    const rows=(await api(p,{action:'published_calendar'})).plans.flatMap(x=>x.sessions);
    return [rows.length,rows.reduce((n,x)=>n+x.ue,0),rows.reduce((n,x)=>n+x.actual_ue,0)];
  };
  page=owner;
  await button(owner,'Time off & conflicts').click();await ready(owner);
  const choices=owner.locator('.av-cover select');
  assert.deepEqual(await choices.locator('option').allTextContents(),['Jonas Becker']);
  assert(await owner.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
  await shot(owner,'cover-mobile');
  await owner.setViewportSize({width:1280,height:950});
  await shot(owner,'cover-desktop');
  await button(owner,'Request cover').click();
  await owner.getByText(/Awaiting substitute/).first().waitFor();
  await owner.reload();await ready(owner);
  await owner.locator('.av-cover').getByText('Awaiting substitute',{exact:true}).waitFor();
  assert.equal(await button(owner,'Request cover').count(),0);
  assert.deepEqual(await totals(owner),[1,1,0]);assert.deepEqual(await totals(sub),[2,4,0]);
  await openTickets(sub);await button(sub,'Accept').waitFor();await shot(sub,'cover-incoming');
  await button(sub,'Accept').click();await button(sub,'Accept').waitFor({state:'hidden'});
  assert.deepEqual(await totals(owner),[1,1,0]);assert.deepEqual(await totals(sub),[2,4,0]);
  await openTickets(admin);await button(admin,'Approve').waitFor();await shot(admin,'cover-approval');
  await button(admin,'Approve').click();await admin.getByText('Approved',{exact:true}).first().waitFor();
  assert.deepEqual(await totals(owner),[0,0,0]);assert.deepEqual(await totals(sub),[3,5,0]);
  const all=(await api(sub,{action:'published_calendar'})).plans.flatMap(x=>x.sessions);
  const moved=all.find(s=>s.course==='German A1');
  assert.deepEqual([moved.original_teacher_id,moved.teacher_id,moved.start,moved.end,moved.ue],
                   ['t3','t4','2033-01-03T11:00:00','2033-01-03T11:45:00',1]);
  const annual=await api(admin,{action:'school_review',source_year:2033});
  assert.deepEqual([annual.planned,annual.actual],[9,0]);
  assert.equal(annual.rows.find(r=>r.teacher==='t4').planned,5);
  assert.equal(annual.rows.find(r=>r.teacher==='t3')?.planned || 0,0);
  await owner.reload();await ready(owner);assert.equal(await owner.locator('.av-cover').count(),0);
  for(const p of [owner,sub]){
    page=p;await button(p,'Schedule').click();await p.reload();
    await p.locator('[data-testid=personal]').waitFor();
    await p.evaluate(()=>window.DeputatApp.reloadPublishedPlans());
  }
  for(const p of [owner,sub]){
    await p.goto(base+'/#personal?date=2033-01-03&semester=all');
    await p.locator('[data-testid=personal]').getByText('German A1',{exact:true}).first().waitFor();
  }
  await owner.locator('[data-coverage]').getByText('Covered by Jonas Becker').waitFor();
  assert.equal(await owner.locator('[data-slot]').count(),0);
  await sub.locator('[data-slot]').getByText('Covering for Anna Schneider').waitFor();
  await shot(sub,'cover-schedule');await shot(owner,'owner-schedule');
  console.log('PASS Leave → same-time cover → accepted → approved. Anna 1 → 0, Jonas 4 → 5 planned UE. School 9 UE, actual 0.');
  assert.deepEqual(errors,[]);
 }catch(e){if(page){console.error((await page.locator('body').innerText()).slice(-900));await shot(page,'failure');}throw e;}
 finally{await browser?.close();proc?.kill();rmSync(work,{recursive:true,force:true});}
})().catch(err=>{console.error(err);process.exitCode=1;});
