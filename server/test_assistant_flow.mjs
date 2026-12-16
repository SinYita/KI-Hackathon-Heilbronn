// Exercise the real Planbar handler, SQLite and CP-SAT without a listening socket.
import {test} from 'node:test';
import assert from 'node:assert/strict';
import {createHash,randomBytes,randomUUID} from 'node:crypto';
import {mkdtempSync,rmSync} from 'node:fs';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {Readable} from 'node:stream';

test('Assistant preview → conflict → alternative → admin-only publication in a disposable school',async t=>{
  const dir=mkdtempSync(join(tmpdir(),'planbar-flow-'));
  t.after(()=>rmSync(dir,{recursive:true,force:true}));
  const admin=randomBytes(24).toString('hex'),teacher=randomBytes(24).toString('hex');
  process.env.PLANBAR_AI_PROVIDER='disabled';
  process.env.PLANBAR_SCHEDULE_DB=join(dir,'school.sqlite');
  process.env.PLANBAR_SCHEDULE_IDENTITIES=JSON.stringify([['admin','admin',admin],['t1','teacher',teacher]]
    .map(([id,role,key])=>({id,role,name:id,sha256:createHash('sha256').update(key).digest('hex')})));
  const {handleRequest}=await import('./index.mjs');
  async function post(url,body,key=admin,expected=200){
    const req=Object.assign(Readable.from([Buffer.from(JSON.stringify(body))]),{method:'POST',url,
      headers:key ? {authorization:'Bearer '+key} : {}});
    let status,result;
    await handleRequest(req,{setHeader(){},writeHead(s){status=s},end(raw){result=JSON.parse(raw)}});
    assert.equal(status,expected,JSON.stringify(result));
    return result;
  }
  const calendar={rooms:['Aula','R 1.01'],closures:[],bookings:[]};
  const action=(body,...args)=>post('/api/schedule',body,...args);
  const interpret=body=>post('/api/schedule/interpret',{calendar,...body});
  const say=message=>interpret({conversation:true,message});
  const verify=course=>interpret({previous:[course],message:'',verify:true,verifyChoice:true});
  const plans=async()=> (await action({action:'published_calendar'})).plans;
  async function draft(course){
    const record=await action({action:'describe',description:course.title,courses:[course]});
    return action({action:'schedule_workbook',id:record.id,base_version:record.version,
      corrections:[{...course,row:1,sheet:'Course request',evidence:'Tested with a synthetic calendar'}]});
  }
  const holiday=await say('Schedule German A1 on 2028-12-25 09:00-10:30');
  assert.match(holiday.message,/closed/);
  assert.deepEqual(holiday.options,[]);
  const first=await say('Create English B2 on 2032-12-16 08:30-11:45');
  const course=first.options[0].courses[0];
  assert.deepEqual((await verify(course)).blockers,[]);
  assert.match((await verify({...course,dates:['2028-12-25']})).blockers.join(' '),/blocked calendar date/);
  assert.ok((await verify({...course,room:'Ghost'})).blockers.length);
  assert.ok((await verify({...course,title:'English C2'})).blockers.length);
  assert.ok((await verify({...course,ue:9})).blockers.length);
  assert.deepEqual(await plans(),[]);
  const initial=await draft(course);
  const publish={action:'publish',id:initial.id,base_version:initial.source.version};
  await action(publish,'',401);
  await action(publish,teacher,403);
  assert.equal((await action(publish)).status,'published');
  assert.ok((await verify(course)).blockers.length);
  const options=await say('Create an A1 English course on 2032-12-16 11:00-12:00');
  assert.equal(options.solver.engine,'CP-SAT');
  assert.match(options.message,/Lena Hoffmann is booked until 11:45/);
  assert.deepEqual(options.options.map(o=>o.courses[0].time),['11:45-12:45','12:00-13:00','12:15-13:15']);
  assert.equal(options.options[0].workload[0].projected,5);
  assert.equal((await plans()).length,1);
  assert.match((await say('Show quotas')).text,/Published workload/);
  const lookup=await say('Show the timetable for 2032-12-16');
  assert.match(lookup.text,/08:30–11:45 · English B2/);
  assert.doesNotMatch(lookup.text,/English A1/);
  assert.match((await say('Who can teach English A1?')).text,/Lena Hoffmann/);
  const selected=options.options[0].courses[0];
  assert.deepEqual((await verify(selected)).blockers,[]);
  const confirm=(response,index=0)=>({action:'publish',confirmation_id:randomUUID(),
    assistant_choice:{calendar,conditions:response.conditions,option_id:response.options[index].option_id}});
  const choice=confirm(options);
  await action(choice,'',401);
  await action(choice,teacher,403);
  const mismatch=structuredClone(choice);
  mismatch.assistant_choice.option_id='a'.repeat(64);
  assert.match((await action(mismatch,admin,422)).error,/no longer available/);
  assert.equal((await plans()).length,1);
  const published=await action(choice);
  assert.equal((await action(choice)).id,published.id);
  await action({...choice,confirmation_id:randomUUID()},admin,422);
  await action({...confirm(options,1),confirmation_id:choice.confirmation_id},admin,409);
  assert.equal(published.sessions[0].start,'2032-12-16T11:45:00');
  assert.equal(published.publication.actor.id,'admin');
  assert.equal((await plans()).length,2);
});
