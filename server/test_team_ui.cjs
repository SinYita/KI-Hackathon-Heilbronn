// Run from the project root. Independent cookie jars, disposable school and accounts.
const {chromium}=require('playwright');
const {randomBytes,createHash}=require('node:crypto');
const {spawn}=require('node:child_process');
const {mkdtempSync,rmSync,mkdirSync}=require('node:fs');
const {tmpdir}=require('node:os');
const {join}=require('node:path');
const assert=require('node:assert/strict');
const work=mkdtempSync(join(tmpdir(),'planbar-team-'));
const evidence=process.env.PLANBAR_TEST_EVIDENCE || work;
mkdirSync(evidence,{recursive:true});
const password=randomBytes(24).toString('hex');
const identities=[{id:'registrar',name:'Test Registrar',role:'admin',sha256:createHash('sha256').update(password).digest('hex')}];
const port=process.env.PLANBAR_TEAM_PORT || '19819';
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
  p.on('pageerror',e=>errors.push(e.message));p.setDefaultTimeout(15000);
  await p.goto(base);
  await p.locator('[data-admin-session]').click();
  await p.locator('#admin-username').fill(username);await p.locator('#admin-password').fill(pass);
  await p.locator('#admin-sign-in-submit').click();await button(p,'Sign out').waitFor();
  await p.waitForFunction(()=>window.DeputatApp?.qualifications()?.t3);
  return p;
}
async function issue(p,id){
  await button(p,'Dashboard').click();
  await p.locator('[data-teacher-open="'+id+'"]').click();
  await p.getByText('Teacher sign-in · '+id,{exact:true}).click();
  p.once('dialog',d=>d.accept());await button(p,'Create teacher login').click();
  const pass=await p.getByLabel('New teacher password').inputValue();
  await button(p,'Done').click();return pass;
}
async function create(p,title,teacher,date){
  await button(p,'Create').click();
  await p.locator('#cf-name').fill(title);
  await p.locator('#cf-start').fill(date);await p.locator('#cf-end').fill(date);
  await p.locator('#cf-teacher').selectOption(teacher);
  await button(p,'Create draft').click();await button(p,'Publish').click();
  await p.getByRole('button',{name:new RegExp(title)}).first().waitFor();
}
const inbox=async p=>{
  page=p;
  await p.locator('[data-nav="incoming"],[data-nav="approvals"]').click();
  await button(p,'Refresh tickets').click();
};
(async()=>{
 try{
  await start();browser=await chromium.launch({channel:'chrome'});
  const admin=await login('registrar',password);
  const a=await issue(admin,'t3'),b=await issue(admin,'t1');
  const guest=await browser.newPage();
  await api(guest,{action:'published_calendar'},401);await api(guest,{action:'ticket_list'},401);await guest.close();
  await create(admin,'German A1 Team','t3','2032-05-03');
  const owner=await login('t3',a),sub=await login('t1',b,390);
  page=owner;
  await button(owner,'Change').click();
  await owner.locator('[data-pick-sub$=":t1"]').first().click();
  await button(owner,'Submit request').click();
  await owner.getByText('Awaiting substitute',{exact:true}).first().waitFor();
  const ticket=(await api(owner,{action:'ticket_list'})).requests[0];
  assert.equal(ticket.items[0].proposedTeacherId,'t1');
  const reply={action:'ticket_reply',id:ticket.id,item_index:0,decision:'accepted'};
  await api(owner,{...reply,actor:{id:'t1',name:'Forged'},actor_role:'admin'},422);
  await api(owner,{action:'ticket_decide',id:ticket.id,decision:'approved',base_version:1},403);
  await api(sub,{action:'school_review',source_year:2020},403);
  await api(sub,{action:'get',id:ticket.items[0].plan},403);
  await api(admin,{action:'ticket_decide',id:ticket.id,decision:'approved',base_version:1},422);
  await inbox(sub);
  await button(sub,'Accept').waitFor();await shot(sub,'team-mobile');
  assert(await sub.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1));
  await button(sub,'Accept').click();await button(sub,'Accept').waitFor({state:'hidden'});
  await api(sub,reply);
  await owner.close();
  await inbox(admin);await button(admin,'Approve').waitFor();await shot(admin,'team-approval');
  await button(admin,'Approve').click();await admin.getByText('Approved',{exact:true}).first().waitFor();
  const record=(await api(admin,{action:'ticket_list'})).requests[0];
  assert.deepEqual(record.history.map(h=>h.actor.id),['t3','t1','registrar']);
  const plan=await api(admin,{action:'get',id:ticket.items[0].plan});
  assert.equal(plan.sessions[0].teacher,'t1');assert.equal(plan.changes.length,1);
  await sub.goto(base+'/#personal?date=2032-05-03&semester=all');await sub.reload();
  await sub.locator('[data-slot]').filter({hasText:'German A1 Team'}).first().waitFor();
  await sub.getByText(/Covering for/).first().waitFor();
  console.log('PASS Separate logins, scoped inbox, authorization, duplicate reply, substitute approval and timetable.');
  await create(admin,'German A1 North','t3','2020-05-04');
  await create(admin,'German A1 South','t3','2020-05-11');
  await create(admin,'German A1 Central','t1','2020-05-18');
  await button(admin,'School year').click();
  const panel=admin.locator('#school-year');
  await panel.getByText('2020 · Open').waitFor();assert.equal(await panel.locator('fieldset').count(),2);
  const rows=panel.locator('fieldset');
  for(let i=0;i<2;i++){
    const row=rows.nth(i);
    const anna=(await row.innerText()).includes('Anna');
    await row.getByText(new RegExp((anna?'8':'4')+' planned UE')).waitFor();
    await row.getByLabel('Effective target (UE)').fill(anna?'7':'4');
    await row.getByLabel('Target source').fill('Test school allocation');
    await row.getByLabel('Signed carryover (UE)').fill(anna?'1':'0');
    await row.getByLabel('Carryover rule and source').fill('Synthetic annual policy');
  }
  admin.once('dialog',d=>d.accept());await button(panel,'Close school year').click();
  await panel.getByText('2020 · Closed').waitFor();await shot(admin,'school-closed');
  const ledger=await api(admin,{action:'school_review',source_year:2020});
  assert.deepEqual([ledger.plan_count,ledger.planned,ledger.actual,ledger.target,ledger.carry],[3,12,12,11,1]);
  const next=await api(admin,{action:'school_review',source_year:2021});
  assert.equal(next.rows.find(r=>r.teacher==='t3').opening,1);
  const cancel={action:'cancel_sessions',id:ledger.sessions[0].plan,session_ids:[ledger.sessions[0].session]};
  await api(admin,cancel,422);
  await browser.close();await new Promise(resolve=>{proc.once('exit',resolve);proc.kill();});
  await start();browser=await chromium.launch({channel:'chrome'});
  const restored=await login('registrar',password,390);
  const returned=await login('t3',a);await inbox(returned);
  await returned.getByText('Approved',{exact:true}).first().waitFor();
  page=restored;
  await button(restored,'School year').click();
  const mobile=restored.locator('#school-year');
  await mobile.getByLabel('Calendar year').fill('2020');await button(mobile,'Load year').click();
  await mobile.getByText('2020 · Closed').waitFor();await shot(restored,'school-mobile');
  assert(await mobile.evaluate(n=>n.scrollWidth<=n.clientWidth+1));
  await mobile.getByLabel('Reason for reopening').fill('Verified late cancellation');
  restored.once('dialog',d=>d.accept());await button(mobile,'Reopen school year').click();
  await mobile.getByText('2020 · Open').waitFor();
  await api(restored,cancel);
  const corrected=await api(restored,{action:'school_review',source_year:2020});
  assert.deepEqual([corrected.planned,corrected.actual,corrected.history.length],[12,8,2]);
  assert.equal(corrected.history[1].reason,'Verified late cancellation');
  console.log('PASS Three plans, two teachers, annual close and carryover, lock, restart, mobile reopen and correction.');
  await button(mobile,'Close').click();
  const reset=await restored.request.post(base+'/api/schedule/staff',{data:{id:'t3',action:'reset'}});
  assert.equal(reset.status(),200);
  const updated=await reset.json();
  await api(returned,{action:'ticket_list'},401);
  assert.equal((await returned.request.post(base+'/api/schedule/login',{data:{username:'t3',password:a}})).status(),401);
  assert.equal((await returned.request.post(base+'/api/schedule/login',{data:{username:'t3',password:updated.password}})).status(),200);
  assert.equal((await restored.request.post(base+'/api/schedule/staff',{data:{id:'t3',action:'disable'}})).status(),200);
  await api(returned,{action:'ticket_list'},401);
  assert.equal((await returned.request.post(base+'/api/schedule/login',{data:{username:'t3',password:updated.password}})).status(),401);
  console.log('PASS Anonymous access blocked, teacher password reset and revocation.');
  assert.deepEqual(errors,[]);
 }catch(error){
   if(page && !page.isClosed()){
     console.error((await page.locator('body').innerText()).slice(-600));
     await shot(page,'team-failure');
   }
   throw error;
 }finally{await browser?.close();proc?.kill();rmSync(work,{force:true,recursive:true});}
})().catch(err=>{console.error(err);process.exitCode=1;});
