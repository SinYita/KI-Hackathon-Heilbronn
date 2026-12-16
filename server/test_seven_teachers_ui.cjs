// From the repo root: node server/test_seven_teachers_ui.cjs seed|verify|serve /absolute/private/demo-dir
// Seed requires a new, empty 0700 directory. Credentials never go into the repository.
const assert=require('node:assert/strict');
const fs=require('node:fs');
const {join,resolve,relative,isAbsolute}=require('node:path');
const {randomBytes,createHash}=require('node:crypto');
const {spawn}=require('node:child_process');
const {once}=require('node:events');
const [mode,folder]=process.argv.slice(2);
assert(['seed','verify','serve'].includes(mode) && folder && isAbsolute(folder),'Specify seed, verify or serve and a private directory.');
const root=resolve(__dirname,'..'),dir=fs.realpathSync(folder);
assert(relative(root,dir).startsWith('../') && (fs.statSync(dir).mode & 0o077)===0,'Use a private directory outside the project.');
process.umask(0o077);
const file=join(dir,'test-logins.tsv'),db=join(dir,'school.sqlite3');
const port='8788',base='http://localhost:'+port;
const fixtures=[
  ['t1','Lena Hoffmann', 'English B2 Conversation',3,'08:30-11:45','R 1.01',4],
  ['t2','Markus Weber',  'German A2 Pronunciation',3,'09:00-11:15','R 1.12',3],
  ['t3','Anna Schneider','German B1 Writing',3,'13:15-16:30','R 2.04',4],
  ['t4','Jonas Becker',  'German C1 Reading',4,'15:15-16:45','R 2.14',2],
  ['t5','Sofia Wagner',  'German B2 Grammar',5,'10:00-13:15','R 3.08',4],
  ['t6','Tim Fischer',   'German B1 Listening',4,'09:00-11:15','Medienraum',3],
  ['t7','Clara Meyer',   'German C1 Presentation',5,'14:00-17:15','Aula',4],
].map(([id,name,title,day,time,room,units])=>({
  id,name,title,day,time,room,units,dates:[0,7,14].map(offset=>'2026-12-'+String(day-1+offset).padStart(2,'0'))
}));
const admin={id:'admin',name:'Test Registrar'};
if(mode==='seed'){
  assert.deepEqual(fs.readdirSync(dir),[],'Seed needs an empty directory.');
  fs.writeFileSync(file,'Username\tName\tPassword\n'+admin.id+'\t'+admin.name+'\t'+randomBytes(24).toString('base64url')+'\n',{flag:'wx',mode:0o600});
}else{
  for(const path of [db,db+'.staff.json',file])assert(fs.lstatSync(path).isFile());
}
const accounts=()=>new Map(fs.readFileSync(file,'utf8').trim().split('\n').slice(1).map(row=>{
  const [id,,password]=row.split('\t');return [id,password];
}));
const identities=[{...admin,role:'admin',sha256:createHash('sha256').update(accounts().get(admin.id)).digest('hex')}];
const env={...process.env,PORT:port,PLANBAR_AI_PROVIDER:'disabled',PLANBAR_SCHEDULE_DB:db,
  PLANBAR_SCHEDULE_IDENTITIES:JSON.stringify(identities),PLANBAR_REVIEWER_TOKEN:'',PLANBAR_REVIEWER_NAME:''};
let server,browser;
async function start(){
  server=spawn(process.execPath,['server/index.mjs'],{cwd:root,env,stdio:['ignore','pipe','inherit']});
  await Promise.race([once(server.stdout,'data'),once(server,'exit').then(()=>{throw Error('Demo server exited before listening.');})]);
  console.log('Test school ready at '+base);
}
async function stop(){
  if(server && server.exitCode===null && !server.signalCode){
    const ended=once(server,'exit');server.kill('SIGTERM');await ended;
  }
}
process.on('SIGINT',()=>void stop());process.on('SIGTERM',()=>void stop());
const errors=[];
const button=(p,name)=>p.getByRole('button',{name,exact:true});
const shot=(p,name)=>p.screenshot({path:join(dir,name+'.png'),fullPage:true});
const calendar=async p=>{
  const response=await p.request.post(base+'/api/schedule',{data:{action:'published_calendar'}});
  assert.equal(response.status(),200);
  return (await response.json()).plans;
};
async function login(account,width=1280){
  const p=await browser.newPage({viewport:{width,height:960}});
  p.setDefaultTimeout(16000);
  p.on('pageerror',e=>errors.push(e.message));
  await p.goto(base);
  await p.locator('[data-admin-session]').click();
  await p.locator('#admin-username').fill(account.id);
  await p.locator('#admin-password').fill(accounts().get(account.id));
  await p.locator('#admin-sign-in-submit').click();
  await button(p,'Sign out').waitFor();
  await p.waitForFunction(()=>window.DeputatApp?.qualifications()?.t7);
  const auth=await (await p.request.get(base+'/api/schedule/access')).json();
  assert.deepEqual(auth.user,{id:account.id,name:account.name,role:account.id==='admin'?'admin':'teacher'});
  return p;
}
async function seed(){
  const p=await login(admin);
  assert.equal((await calendar(p)).length,0);
  for(const f of fixtures){
    await button(p,'Dashboard').click();
    await p.locator('[data-teacher-open="'+f.id+'"]').click();
    await p.getByText('Teacher sign-in · '+f.id,{exact:true}).click();
    p.once('dialog',d=>d.accept());
    await button(p,'Create teacher login').click();
    const password=await p.getByLabel('New teacher password').inputValue();
    if(!password || password.length<20)throw Error('Missing generated password');
    fs.appendFileSync(file,[f.id,f.name,password].join('\t')+'\n');
    await button(p,'Done').click();
    console.log('Created',f.id);
  }
  for(const f of fixtures){
    await button(p,'Create').click();
    const [language,level]=f.title.split(' ');
    const field=key=>p.locator('#cf-'+key);
    await field('name').fill(f.title);
    for(const [key,val] of Object.entries({language,level,weekday:String(f.day),time:f.time,room:f.room})){
      await field(key).selectOption(val);
    }
    await field('start').fill(f.dates[0]);await field('end').fill(f.dates[2]);
    await field('units').fill(String(f.units));await field('units').press('Tab');
    await field('teacher').selectOption(f.id);
    await p.getByText('3 sessions · '+(3*f.units)+' planned UE',{exact:true}).waitFor();
    await button(p,'Create draft').click();
    await button(p,'Publish').click();
    await p.locator('[data-testid=dashboard]').waitFor();
    await p.locator('[data-slot]').filter({hasText:f.title}).first().waitFor();
    console.log('Published',f.id,f.title,3*f.units,'UE');
  }
  await p.close();
}
function completed(f){
  const clock=new Intl.DateTimeFormat('sv-SE',{timeZone:'Europe/Berlin',year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit'}).format(new Date()).replace(' ','T');
  return f.dates.filter(date=>date+'T'+f.time.slice(-5)<=clock).length;
}
async function verify(){
  const creds=accounts();
  assert.equal(creds.size,8);assert.equal(new Set(creds.values()).size,8);
  const guest=await browser.newPage();
  assert.equal((await guest.request.post(base+'/api/schedule',{data:{action:'published_calendar'}})).status(),401);
  await guest.close();
  const p=await login(admin);
  const all=await calendar(p);
  assert.equal(all.length,7);
  assert(all.every(plan=>plan.status==='published' && plan.publication.actor.id==='admin'));
  const scheduled=all.flatMap(plan=>plan.sessions);
  assert.equal(scheduled.length,21);
  const actual=fixtures.reduce((sum,f)=>sum+completed(f)*f.units,0);
  assert.equal(scheduled.reduce((n,s)=>n+s.ue,0),72);
  assert.equal(scheduled.reduce((n,s)=>n+s.actual_ue,0),actual);
  await p.goto(base+'/#dashboard?date=2026-12-14&semester=all');
  await p.locator('[data-slot]').first().waitFor();
  assert.equal(await p.locator('[data-slot]').count(),7);
  for(const f of fixtures){
    const text=await p.locator('[data-teacher-open="'+f.id+'"]').innerText();
    assert(text.includes(completed(f)*f.units+' actual / '+3*f.units+' planned UE'),f.id+' totals on dashboard');
  }
  await shot(p,'dashboard');
  await p.close();
  console.log('PASS admin: 7 published schedules, 21 sessions, 72 planned UE, '+actual+' actual UE.');
  const report=['# Sign-in and workload checks for seven teachers','','[Local test site]('+base+') · [Administrator timetable](dashboard.png)','','7 published plans and 21 sessions. Planned workload was 72 UE. Actual workload at verification was '+actual+' UE. Dates use Berlin time. Each teacher signed in separately. We checked current and completed classes, teacher, room, time and workload before and after reload.','','| Username | Teacher | Course | Dates in December 2026 | Time | Room | UE per session | Planned UE | Actual UE | Screenshot |','|---|---|---|---|---|---|---:|---:|---:|---|'];
  for(const f of fixtures){
    console.log('Checking',f.id);
    const page=await login(f,f.id==='t7'?390:1280);
    const plans=await calendar(page);
    assert.equal(plans.length,1);const rows=plans[0].sessions;
    assert.equal(rows.length,3);
    const done=completed(f);
    for(const [i,s] of rows.entries()){
      assert.equal(s.teacher_id,f.id);assert.equal(s.course,f.title);assert.equal(s.room,f.room);
      assert.equal(s.start.slice(0,16),f.dates[i]+'T'+f.time.slice(0,5));
      assert.equal(s.end.slice(0,16),f.dates[i]+'T'+f.time.slice(-5));
      assert.equal(s.ue,f.units);assert.equal(s.actual_ue,i<done?f.units:0);
      assert.equal(s.status,i<done?'completed':'scheduled');
    }
    const other=all.find(x=>x.id!==plans[0].id);
    assert.equal((await page.request.post(base+'/api/schedule',{data:{action:'get',id:other.id}})).status(),403);
    const view=page.locator('[data-testid=personal]');
    async function checkSummary(){
      await button(page,'Profile').click();
      const profile=page.locator('[data-profile]');
      await profile.getByRole('heading',{name:f.name,exact:true}).waitFor();
      await profile.getByRole('combobox',{name:'Workload year'}).selectOption('2026');
      for(const [key,expected] of [['Actual',done*f.units],['Planned',3*f.units]]){
        const value=profile.locator('.av-workload .av-heading').filter({hasText:key}).locator('strong');
        assert.equal(await value.innerText(),expected+' UE');
      }
      await page.goto(base+'/#personal?date=2026-12-14&semester=all');
      await view.getByText(f.title,{exact:true}).first().waitFor();
      const text=await view.innerText();
      for(const peer of fixtures)if(peer!==f)assert(!text.includes(peer.title));
      assert.equal(await page.locator('[data-nav=dashboard],[data-nav=create],[data-nav=history]').count(),0);
      assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1),'Page overflow for '+f.id);
    }
    await checkSummary();
    await page.reload();await checkSummary();
    const slot=page.locator('[data-slot]').filter({hasText:f.title});
    if(!await slot.count())await page.locator('[data-nearest-week]').click();
    await slot.first().waitFor();
    assert.equal(await slot.count(),1);
    await slot.first().scrollIntoViewIfNeeded();
    await page.evaluate(()=>window.scrollTo(0,0));
    await shot(page,f.id);
    await button(page,'Previous week').click();
    await slot.filter({hasText:'Completed'}).first().waitFor();
    await slot.first().click();
    const detail=page.locator('[data-testid=course-detail]');
    await detail.getByRole('heading',{name:f.title,exact:true}).waitFor();
    await detail.getByText(3*f.units+' UE',{exact:true}).first().waitFor();
    assert.equal(await detail.locator('[data-cancel-published-session]').count(),0);
    await button(page,'Sign out').click();
    await button(page,'Sign in').waitFor();
    assert.equal((await page.request.post(base+'/api/schedule',{data:{action:'published_calendar'}})).status(),401);
    await page.close();
    report.push('| '+[f.id,f.name,f.title,f.dates.map(s=>s.slice(-2)).join(', '),f.time,f.room,f.units,3*f.units,done*f.units,'[Passed]('+f.id+'.png)'].join(' | ')+' |');
    console.log('PASS',f.id,f.name,'planned',3*f.units,'actual',done*f.units,'private schedule, reload, course detail, sign-out.');
  }
  assert.deepEqual(errors,[]);
  report.push('','Past classes count toward actual UE at their scheduled end time. Signed-out requests were rejected. Teachers could not read other teachers’ plans. The checks used test accounts and an isolated database.');
  fs.writeFileSync(join(dir,'RESULTS.md'),report.join('\n')+'\n');
}
(async()=>{
  try{
    await start();
    if(mode==='serve'){await once(server,'exit');return;}
    browser=await require('playwright').chromium.launch({channel:'chrome'});
    if(mode==='seed'){
      await seed();await stop();console.log('Restarting the isolated service.');await start();
    }
    await verify();
  }finally{await browser?.close();await stop();}
})().catch(err=>{console.error(err.message.replace(/(fill\().*?(\))/g,'$1[redacted]$2'));process.exitCode=1;});
