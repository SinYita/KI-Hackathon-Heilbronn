// Run from the repository root with jsdom available. All writes use a disposable school.
const {JSDOM}=require('jsdom');
const {randomBytes,createHash}=require('node:crypto');
const {mkdtempSync,readFileSync,rmSync}=require('node:fs');
const {join}=require('node:path');
const {tmpdir}=require('node:os');
const {Readable}=require('node:stream');
const assert=require('node:assert/strict');
const {test}=require('node:test');
const {setTimeout:delay}=require('node:timers/promises');

test('Teacher settings → dated hours → time off → selected classes → approval',async t=>{
  const dir=mkdtempSync(join(tmpdir(),'planbar-settings-'));
  const keys={admin:randomBytes(24).toString('hex'),t3:randomBytes(24).toString('hex'),t1:randomBytes(24).toString('hex')};
  process.env.PLANBAR_SCHEDULE_DB=join(dir,'school.sqlite');
  process.env.PLANBAR_AI_PROVIDER='disabled';
  process.env.PLANBAR_SCHEDULE_IDENTITIES=JSON.stringify(Object.entries(keys).map(([id,k])=>({
    id,role:id==='admin'?'admin':'teacher',name:id,sha256:createHash('sha256').update(k).digest('hex')})));
  const {handleRequest}=await import('./index.mjs');
  const {window:w}=new JSDOM(readFileSync('index.html','utf8'),{url:'http://localhost/#availability',runScripts:'outside-only'});
  t.after(()=>{w.close();rmSync(dir,{recursive:true,force:true})});
  const d=w.document, find=s=>d.querySelector(s),all=s=>[...d.querySelectorAll(s)];
  const click=s=>{assert.ok(find(s),s);find(s).click()};
  const button=label=>{const b=all('#app button').find(el=>el.textContent===label);assert.ok(b,label);b.click()};
  const fill=(s,value)=>{const f=find(s);f.value=value;for(const event of ['input','change'])f.dispatchEvent(new w.Event(event,{bubbles:true}))};
  const wait=async ready=>{
    for(let i=0;i<450;i++){if(ready())return;await delay(25)}
    throw Error('Timed out: '+find('#app').textContent.slice(-600));
  };
  const enabled=()=>find('#availability fieldset:not([disabled])');
  const save=async label=>{
    button(label);
    await wait(()=>enabled() && /saved|removed/i.test(find('#availability .av-footer [role=status]').textContent.replace('Unsaved','pending')));
  };
  let cookie='';
  w.HTMLElement.prototype.scrollIntoView=()=>{};
  w.scrollTo=()=>{};
  w.confirm=()=>true;
  w.fetch=async (target,{method='GET',body='',user}={})=>{
    const url=new URL(target,w.location.href).pathname;
    const headers=user?{authorization:'Bearer '+keys[user]}:{cookie};
    const req=Object.assign(Readable.from([Buffer.from(body)]),{url,method,headers});
    let response,code;
    await handleRequest(req,{
      setHeader(k,v){if(k==='Set-Cookie')cookie=v.split(';')[0]},
      writeHead(s){code=s},
      end(text){response=new Response(text,{status:code})}
    });
    return response;
  };
  const api=async(user,action,params={})=>{
    const r=await w.fetch('/api/schedule',{method:'POST',body:JSON.stringify({action,...params}),user});
    const result=await r.json();assert.equal(r.status,200,result.error);return result;
  };
  const dates=['2033-01-03','2033-01-10','2033-01-17'];
  const course={title:'German A1',teacher:'t3',time:'09:00-10:30',ue:2,room:'Online',dates};
  const record=await api('admin','describe',{description:'Sample',courses:[course]});
  const draft=await api('admin','schedule_workbook',{id:record.id,base_version:record.version,
    corrections:[{...course,row:1,sheet:'Course request',evidence:'Fixture'}]});
  await api('admin','publish',{id:draft.id,base_version:draft.source.version});
  assert.equal((await w.fetch('/api/schedule/login',{method:'POST',body:JSON.stringify({username:'t3',password:keys.t3})})).status,200);
  for(const script of d.scripts){
    const src=script.getAttribute('src');
    if(src || script.textContent.trim())w.eval(src?'(function(){'+readFileSync('.'+src,'utf8')+'\n})();':script.textContent);
  }
  await wait(()=>enabled() && w.DeputatApp.qualifications().t3 && w.DeputatApp.getState().sessions.length===3);
  assert.equal(w.location.hash,'#settings');
  assert.deepEqual(all('nav button').map(el=>el.textContent.trim()),['Schedule','Change','Ticket']);
  assert.ok(!find('[data-add]'));
  assert.match(find('[data-profile]').textContent,/Anna Schneider.*Username t3/);
  assert.match(find('[data-profile]').textContent,/German.*Up to/);
  assert.match(find('.av-workload').textContent,/Annual hours/);
  fill('.av-workload select','2033');
  assert.match(find('.av-workload').textContent,/Planned6 UEActual0 UE/);
  assert.match(find('[data-current]').textContent,/except during existing classes or time off/);
  button('Plan hours');
  assert.ok(find('[data-effective]').value> (await api('t3','get_availability')).today);
  fill('[data-effective]',dates[2]);
  fill('[data-through]','2033-01-31');
  fill('[data-mode]','limited');click('[data-day="2"] input');
  w.confirm=()=>false;
  button('Schedule');
  assert.equal(find('[data-mode]').value,'limited');
  w.confirm=()=>true;
  button('Review changes');
  await wait(()=>find('[data-preview]').textContent.includes('German A1'));
  assert.equal((await api('t3','get_availability')).version,0);
  assert.ok(find('[data-preview]').textContent.includes(dates[2]));
  assert.match(find('[data-preview]').textContent,/1 published class falls outside the new hours/);
  assert.match(find('[data-preview]').textContent,/From 2033-02-01 · No fixed weekly limits/);
  fill('[data-through]','2033-01-30');
  assert.ok(find('[data-preview]').hidden);
  assert.equal(find('.av-footer button').textContent,'Review changes');
  fill('[data-through]','2033-01-31');
  button('Review changes');
  await wait(()=>find('[data-preview]').textContent.includes('German A1'));
  await save('Save teaching hours');
  assert.match(find('[data-current]').textContent,/No fixed weekly limits/);
  assert.match(find('[data-future]').textContent,/From 2033-02-01 · No fixed weekly limits/);
  assert.match(find('[data-conflicts]').textContent,/teaching hours \(1\)/);
  button('Review in Change');
  await wait(enabled);
  assert.equal(w.location.hash,'#change?tab=time-off');
  assert.ok(!find('[data-effective]'));
  button('Add leave');
  fill('[aria-label="Leave from 1"]',dates[0]);
  click('[aria-label="All day 1"]');
  await save('Save time off');
  assert.equal(all('.av-cover').length,2);
  assert.equal((await api('admin','ticket_list')).requests.length,0);
  button('Review all 2 unresolved classes');
  await wait(()=>find('[data-testid="change-request"]'));
  const chosen=()=>all('[data-toggle-include]').map(e=>e.checked);
  for(const type of ['postpone','cancel','substitute']){
    click('[data-change-type="'+type+'"]');
    assert.deepEqual(chosen(),[true,false,true]);
  }
  button('Submit request');
  await wait(()=>w.location.hash==='#incoming' && find('[data-testid="incoming"]'));
  const ticket=(await api('admin','ticket_list')).requests[0];
  assert.deepEqual(ticket.items.map(i=>i.expectedStart.slice(0,10)),[dates[0],dates[2]]);
  let accepted;
  for(const item_index of [0,1])accepted=await api('t1','ticket_reply',{id:ticket.id,item_index,decision:'accepted'});
  assert.equal((await api('t3','published_calendar')).plans[0].sessions.length,3);
  await api('admin','ticket_decide',{id:ticket.id,decision:'approved',base_version:accepted.version});
  button('Schedule');
  await w.DeputatApp.reloadPublishedPlans();
  assert.ok(!find('[data-nav="time-off"]'));
  assert.ok(!find('[data-testid="personal"] [data-profile]'));
  assert.equal(w.DeputatApp.getState().coverage.length,2);
  assert.equal(w.DeputatApp.getState().sessions.length,1);
  click('[data-nearest-week]');
  assert.match(find('[data-coverage]').textContent,/Covered by Lena Hoffmann/);
  assert.equal(all('[data-slot]').length,0);
  assert.match(find('[data-week-total]').textContent,/0 classes · 0 UE/);
  click('[data-action="week-next"]');
  assert.equal(all('[data-slot]').length,1);
  assert.equal(all('[data-coverage]').length,0);
  assert.match(find('[data-week-total]').textContent,/1 class · 2 UE/);
  click('[data-slot]');
  assert.ok(!find('[data-open-published-plan],[data-teacher-open],[data-cancel-published-session]'));
  click('[data-show-week]');
  assert.ok(find('[data-slot]'));
  button('Change');button('Time off & conflicts');
  await wait(enabled);
  assert.equal(all('.av-cover').length,0);
  assert.equal(find('[aria-label="Leave from 1"]').value,dates[0]);
  button('Profile');await wait(enabled);
  fill('.av-workload select','2033');
  assert.match(find('.av-workload').textContent,/Planned2 UEActual0 UE/);
  click('[aria-label="Remove hours change on '+dates[2]+'"]');
  await wait(()=>enabled() && find('[data-preview]').textContent.includes('Remove change'));
  button('Confirm removal');
  await wait(()=>enabled() && !find('.av-rule'));
  const calendar=(await api('t3','get_availability')).availability;
  assert.equal(calendar.leave.length,1);assert.equal(calendar.changes.length,0);
  await w.DeputatApp.reloadPublishedPlans();
  button('Change');
  click('[data-change-type="postpone"]');
  click('[data-change-select="all"]');
  assert.deepEqual(chosen(),[true]);
  button('Submit request');
  await wait(()=>find('[data-testid="incoming"]')?.textContent.includes('→ 2033-01-17'));
  const proposal=(await api('admin','ticket_list')).requests.at(-1);
  assert.equal(proposal.changeType,'postpone');
  assert.equal(proposal.postponeWeeks,1);
  assert.equal(proposal.items[0].expectedStart.slice(0,10),'2033-01-10');
});
