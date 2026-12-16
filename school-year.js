// The school year is independent of the dashboard's semester and selected plan.
const panel=document.getElementById('school-year');
const year=panel.querySelector('input');
const content=panel.querySelector('section');
const feedback=panel.querySelector('[role=status]');
let busy=false;
function el(parent,tag,text='',cls=''){
  const node=document.createElement(tag);
  node.textContent=text;node.className=cls;parent.append(node);
  return node;
}
function field(parent,name,type,value){
  const label=el(parent,'label',name,'text-sm');
  const input=el(label,'input','','w-full block rounded border px-3 py-2 mt-1');
  input.required=true;input.type=type;input.value=value ?? '';
  if(type==='text'){input.maxLength=500;input.pattern='.*\\S.*';}
  return input;
}
function render(data){
  content.replaceChildren();
  const closed=data.status==='closed';
  el(content,'h3',data.year+' · '+(closed?'Closed':'Open'),'serif text-2xl');
  const totals=el(content,'div','','school-totals');
  for(const [label,value] of [['Published plans',data.plan_count],['Planned UE',data.planned],['Actual UE',data.actual],
    ...(closed?[['Target UE',data.target],['Carryover UE',data.carry]]:[['Scheduled sessions',data.pending],['Open requests',data.tickets]])]){
    const cell=el(totals,'div');el(cell,'div',label,'text-xs');el(cell,'strong',String(value),'text-xl');
  }
  if(!data.rows.length)el(content,'p','No published sessions, targets or opening balances in this year.');
  if(data.pending || data.tickets)el(content,'p','Finish scheduled sessions and resolve outstanding requests before closing this year.','text-sm');
  const canClose=!closed && data.rows.length && !data.pending && !data.tickets;
  if(canClose)el(content,'p','Enter one effective target per teacher, including any approved opening balance. Confirm the signed carryover separately.','text-sm');
  const form=el(content,'form');
  const readers=[];
  for(const row of data.rows){
    const block=el(form,'fieldset','','school-row');
    el(block,'legend',row.name,'font-semibold');
    const stats=el(block,'div','','text-sm');
    stats.textContent=[row.planned+' planned UE',row.actual+' actual UE',row.completed+' completed',row.cancelled+' cancelled',
      'Opening balance '+(row.opening==null?'unconfirmed':row.opening+' UE')].join(' · ');
    if(row.target_hints.length && !closed)el(block,'p',(row.target_hints.length>1?'Different source targets · ':'Source target · ')+row.target_hints.join(' / ')+' UE','text-sm');
    if(closed){
      el(block,'p',row.target+' target UE · '+row.variance+' UE vs target · '+row.carry+' carryover UE','font-semibold');
      const proof=el(block,'details');el(proof,'summary','Confirmation sources');
      el(proof,'p',row.target_source);el(proof,'p',row.carry_rule);
    }else if(canClose){
      const previous=data.previous?.find(item=>item.teacher===row.teacher);
      if(previous)el(block,'p','Previously closed · '+previous.target+' target UE · '+previous.actual+' actual UE · '+previous.carry+' carryover UE. Reconfirm after changes.','my-2 text-sm');
      const grid=el(block,'div','','school-grid');
      const target=field(grid,'Effective target (UE)','number');target.min=0;
      const source=field(grid,'Target source','text');
      const carry=field(grid,'Signed carryover (UE)','number');
      const rule=field(grid,'Carryover rule and source','text');
      readers.push(()=>[row.teacher,{[data.year]:{target:target.valueAsNumber,carry:carry.valueAsNumber,
        target_source:source.value.trim(),carry_rule:rule.value.trim()}}]);
    }
  }
  if(data.sessions.length){
    const detail=el(content,'details');
    el(detail,'summary','Session breakdown ('+data.sessions.length+')');
    const names=window.DeputatApp.qualifications();
    const name=key=>names[key]?.name || key;
    for(const entry of data.sessions){
      const line=el(detail,'div','','border-b py-2 text-sm');
      el(line,'strong',entry.course+' · '+entry.start.slice(0,10)+' '+entry.start.slice(11,16));
      el(line,'p',name(entry.teacher)+' · '+entry.planned+' planned UE · '+entry.status+
        (entry.status==='completed'?' · '+entry.actual_date+' · '+name(entry.actual_teacher)+' · '+entry.actual+' actual UE in '+data.year:''));
    }
  }
  if(data.history.length){
    const audit=el(content,'details');el(audit,'summary','Closing history');
    for(const event of data.history.slice().reverse()){
      el(audit,'p',[event.action==='school_close'?'Closed':'Reopened',event.actor.name,
        new Date(event.at).toLocaleString('en-GB'),event.reason].filter(Boolean).join(' · '));
      if(event.previous)el(audit,'p','Previous totals · '+event.previous.planned+' planned UE · '+event.previous.actual+' actual UE · '+event.previous.carry+' carryover UE','text-sm');
    }
  }
  if(canClose || closed){
    const actions=el(content,'form','','school-actions');
    const reason=closed?field(actions,'Reason for reopening','text'):null;
    const save=el(actions,'button',closed?'Reopen school year':'Close school year','rounded bg-pine text-white px-4 py-2');
    actions.onsubmit=event=>{
      event.preventDefault();
      if(!closed && !form.reportValidity())return;
      if(String(data.year)!==year.value){feedback.textContent='Load the selected year first.';return;}
      if(!confirm((closed?'Reopen ':'Lock all published schedules for ')+data.year+'?'))return;
      save.disabled=true;
      void load(closed?'school_reopen':'school_close',{settlement_version:data.version,digest:data.digest,
        annual_decisions:Object.fromEntries(readers.map(read=>read())),reason:reason?.value.trim() || ''})
        .finally(()=>{save.disabled=false;});
    };
  }
  panel.scrollTop=0;
}
async function load(action='school_review',fields={}){
  if(busy || !year.reportValidity())return;
  busy=true;feedback.textContent='Loading…';year.disabled=true;
  if(action==='school_review')content.replaceChildren();
  try{
    const response=await fetch('/api/schedule',{method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify({action,source_year:Number(year.value),...fields})});
    const result=await response.json();
    if(!response.ok)throw Error(result.error || 'Could not load this year.');
    render(result);
    feedback.textContent=action==='school_review'?'':action==='school_close'?'School year closed.':'School year reopened.';
  }catch(error){feedback.textContent=error.message;panel.scrollTop=0;}
  finally{busy=false;year.disabled=false;}
}
document.addEventListener('click',event=>{
  const button=event.target.closest('[data-school-year]');
  if(!button || busy)return;
  year.value=button.dataset.schoolYear;
  panel.showModal();void load();
});
panel.querySelector('[data-close]').onclick=()=>panel.close();
panel.querySelector('[data-load]').onclick=()=>void load();

window.mountStaffAccount=container=>{
  if(!container || window.PlanbarAuth?.user?.role!=='admin')return;
  const id=container.dataset.staffAccount;
  const managed=window.PlanbarAuth.managed.includes(id);
  const title=el(container,'details');
  el(title,'summary','Teacher sign-in · '+id,'cursor-pointer font-semibold');
  if(!managed && window.PlanbarAuth.staff.includes(id)){
    el(title,'p','This login is managed in the server configuration.');
    return;
  }
  el(title,'p','Creating a teacher login requires everyone to sign in on this server. Share passwords privately.','my-2 text-sm');
  for(const action of managed?['reset','disable']:['issue']){
    const label={issue:'Create teacher login',reset:'Reset teacher password',disable:'Disable teacher login'}[action];
    const button=el(title,'button',label,'rounded px-3 py-2 border mr-2');
    button.onclick=async()=>{
      if(!confirm(label+' for '+id+'?'))return;
      button.disabled=true;
      try{
        const res=await fetch('/api/schedule/staff',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({id,action})});
        const data=await res.json();
        if(!res.ok)throw Error(data.error);
        window.PlanbarAuth.staff=data.staff;
        window.PlanbarAuth.team=true;
        window.PlanbarAuth.managed=window.PlanbarAuth.managed.filter(key=>key!==id);
        if(data.password)window.PlanbarAuth.managed.push(id);
        const box=el(document.body,'dialog','','p-5 rounded bg-white text-ink');
        el(box,'h2',data.password?'Teacher login created':'Teacher login disabled','serif text-2xl');
        el(box,'p','Username · '+id,'my-2');
        if(data.password){
          el(box,'p','Save this password now. It cannot be shown again.','my-2');
          const output=el(box,'input','','w-full border rounded px-2 py-2');
          output.readOnly=true;output.value=data.password;output.setAttribute('aria-label','New teacher password');
        }
        el(box,'button','Done','mt-3 rounded px-3 py-2 bg-pine text-white').onclick=()=>box.close();
        box.onclose=()=>{box.remove();window.DeputatApp.refreshView();};
        box.showModal();
      }catch(error){el(title,'p',error.message,'text-red-700');}
      finally{button.disabled=false;}
    };
  }
};
