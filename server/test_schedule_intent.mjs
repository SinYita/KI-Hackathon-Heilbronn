import {test} from 'node:test';
import assert from 'node:assert/strict';
import {applyCourseEdit,explicitCourseEdit,completionConditions} from './schedule_intent.js';
const original={title:'German C2 conversation',teacher:'t3',room:'Online',ue:4,time:'09:00-12:15',dates:['2027-12-20','2028-01-03']};
test('language and level edits preserve all schedule fields and the source',()=>{
 const source=structuredClone(original);
 const a=applyCourseEdit([original],explicitCourseEdit('then change it to C1 course'));
 assert.deepEqual(a,[{...source,title:'German C1 conversation'}]);
 const b=applyCourseEdit(a,explicitCourseEdit('the other info remains the same, just swtich the language to english c1'));
 assert.deepEqual(b,[{...source,title:'English C1 conversation'}]);
 assert.deepEqual(original,source);
});
test('unsupported date changes and ambiguous indices cannot modify a course',()=>{
 assert.throws(()=>applyCourseEdit([original],{index:0,changes:{dates:['2028-01-04']}}));
 assert.throws(()=>applyCourseEdit([original],{index:1,changes:{level:'C1'}}));
 assert.equal(explicitCourseEdit('change to C1 and 2 UE per session'),null);
 assert.equal(explicitCourseEdit('change the teacher to Anna'),null);
 assert.equal(explicitCourseEdit('change to English C1 and start on Oct 1'),null);
 assert.equal(explicitCourseEdit('switch to English instead of German'),null);
});
test('the latest language and level replace earlier clarification context',()=>{
 const c=completionConditions('English C2, change language to German C1',[]);
 assert.equal(c.language,'German');assert.equal(c.level,'C1');
});

import {chatConditions} from './schedule_intent.js';
const parse=(text,interpret,prior={})=>chatConditions(text,prior,['Aula','R 1.01'],'2026-12-16',interpret);
const offline=async()=>{throw Error('offline')};
const sampleRequest='Create an A1 English course on 12.16 11:00-12:00';
test('a complete English request reaches scheduling even during a classifier outage or misclassification',async()=>{
 for(const classify of [offline,async()=>({intent:'lookup'}),async()=>({intent:'clarify'}),async()=>({intent:'new',changes:{teacher:'Invented',level:'C2'}})]){
  let called=0;
  const {conditions}=await parse(sampleRequest,async(...args)=>{called++;return classify(...args)});
  assert.equal(called,1);
  assert.deepEqual(conditions,{language:'English',level:'A1',start:'2026-12-16',end:'2026-12-16',frequency:1,
    window:'11:00-12:00',duration:60,ue:1,interactive:true});
 }
});
test('English requests and shorthand work without AI',async()=>{
 for(const text of ['Create English A1 today 11:00—12:00','A1 English 12/16 11:00 to 12:00',
    'Create English A1 on 2026-12-16 11:00-12:00','Please schedule English A1 on 2026-12-16 from 11:00 to 12:00']){
  assert.deepEqual(await parse(text,offline),await parse(sampleRequest,offline),text);
 }
});
test('the model can recognize an unseen paraphrase, without carrying forward a previous teacher, room or date',async()=>{
 const prior={language:'German',teacher:'Anna Schneider',room:'Aula',start:'2026-12-19',end:'2026-12-19'};
 const res=await parse('Could we squeeze in a beginner English A1 group before lunch?',async()=>({intent:'new',changes:{language:'English',level:'A1'}}),prior);
 assert.deepEqual(res.fields,{language:'English',level:'A1'});
 assert.match(res.question,/date.*time/);
 const follow=await parse('Tomorrow 11:00-12:00',offline,res.fields);
 assert.equal(follow.conditions.start,'2026-12-17');
 assert.equal(follow.conditions.level,'A1');
 const other=await parse(sampleRequest,offline,prior);
 assert.equal(other.conditions.teacher,undefined);
 assert.equal(other.conditions.room,undefined);
});
test('clarification, invalid output and lookups cannot authorize writes',async()=>{
 for(const bad of [{intent:'publish'},{intent:'new',changes:{action:'publish'}},{intent:'edit',changes:{window:123}},{intent:'clarify',question:'Already published.'}]){
   const response=await parse('Do something with this',async()=>bad);
   assert.ok(response.question);
   assert.doesNotMatch(response.question,/Already published/);
   assert.equal(response.conditions,undefined);
 }
 assert.deepEqual(await parse('Show quotas',offline),{intent:'lookup',topic:'workload',filters:{}});
 assert.ok((await parse('Fit English A1 in around 11:00 today',async()=>({intent:'lookup'}))).question);
 assert.ok((await parse('English A1 today 12:00-11:00',offline)).question);
 assert.ok((await parse('English A1 today 11:00-12:00 2 UE',offline)).question);
});
test('structured AI output never replaces literal constraints or sends authority to the solver',async()=>{
 const model=changes=>async (_rules,_data,_timeout,schema)=>{
   assert.equal(schema.additionalProperties,false);
   assert.equal(schema.properties.changes.additionalProperties,false);
   return {intent:'new',topic:'other',changes};
 };
 const values={language:'English',level:'A1',start:'2032-12-16',end:'2032-12-16',window:'11:00-12:00',teacher:null,room:'Aula'};
 const text='Could we fit the English A1 beginners into Aula on 2032-12-16 11:00-12:00?';
 assert.equal((await parse(text,model(values))).conditions.room,'Aula');
 for(const bad of [{teacher:'Invented'},{room:null},{window:'10:00-11:00'},{ue:1},{start:'2033-12-16',end:'2033-12-16'},{weekdays:[8]},{publish:true}]){
   const answer=await parse(text,model({...values,...bad}));
   assert.ok(answer.question,JSON.stringify(bad));
   assert.equal(answer.conditions,undefined);
 }
});
test('date corrections, day-first notation and queries use Berlin dates',async()=>{
 const de=await parse('Plan an English A1 course on 16.12.2032 from 11:00 to 12:00',offline);
 assert.equal(de.conditions.start,'2032-12-16');
 assert.ok((await parse('English A1 2027-02-29 10:00-11:00',offline)).question);
 assert.deepEqual((await parse('Show next week timetable',offline)).filters,{start:'2026-12-21',end:'2026-12-27'});
 assert.deepEqual((await parse('2032 workload',offline)).filters,{start:'2032-01-01',end:'2032-12-31'});
 assert.equal((await parse('What classes are on tomorrow',offline)).topic,'timetable');
 const res=await parse('Create a German class',offline,{teacher:'Lena',room:'Aula',level:'A1',start:'2030-01-01'});
 assert.deepEqual(res.fields,{language:'German'});
});
