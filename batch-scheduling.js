const get = (id) => document.getElementById('batch-' + id);
const {roomLabel, roomId} = window.DeputatApp;
const dialog = get('dialog');
const status = get('status');
const results = get('results');
let active;
let imported;
let reviewFields = [];
let workbookName;
let busy = false;
let latestError = "";
let advising = false;
let aiState;
const courseFilters = [
  ['all', 'All courses'],
  ['review', 'Needs review'],
  ['aim', 'Awaiting aim'],
  ['ready', 'Ready']
];

function element(parent, tag, value = '') {
  const node = document.createElement(tag);
  node.textContent = value;
  if (tag === 'input' && parent.id !== 'batch-file') node.className = 'border border-paper-3 rounded px-2 py-1 my-1 max-w-full';
  if (tag === 'th' || tag === 'td') node.className = 'text-left border-b border-paper-3 px-2 py-1';
  if (tag === 'button') node.className = 'mt-3 px-3 py-1 rounded bg-pine text-white';
  if(tag==='td')node.dataset.label=parent.closest('table').tHead.rows[0].cells[parent.cells.length]?.textContent || '';
  parent.append(node);
  return node;
}

function table(parent, columns) {
  const wrapper = element(parent, 'div');
  wrapper.className = 'overflow-x-auto';
  const grid = element(wrapper, 'table');
  grid.className = 'w-full text-sm';
  const header = element(grid.createTHead(), 'tr');
  for (const column of columns) element(header, 'th', column);
  return grid.createTBody();
}

function teacherName(value){
  const key=value.match(/^(?:t|Teacher\s*|Planung\s*)(\d+)$/i);
  return window.DeputatApp?.qualifications?.()[key?'t'+key[1]:value]?.name || value;
}

function adminView() {
  return window.DeputatApp?.getState()?.role === 'admin';
}
document.getElementById('workflow-mount')?.append(dialog);

function render(plan) {
  history.replaceState(null,'','#batch?record='+encodeURIComponent(plan.id));
  get('publish').hidden = !adminView() || plan.status !== 'draft';
  get('advice').hidden = !['review','draft'].includes(plan.status);
  if(plan.status!=='review' && imported?.id!==plan.source?.id){
    imported=undefined;reviewFields=[];latestError='';get('advice-results').replaceChildren();get('advice-question').value='';
  }
  if (plan.status === 'review') {
    renderReview(plan);
    return;
  }
  active = plan;
  get('plan-id').value = plan.id;
  get('plan').hidden = false;
  const canPublish = plan.status === 'draft' && plan.sessions.length > 0 &&
    !plan.source?.pending.length && !plan.source?.unmapped_sheets?.length;
  get('publish').disabled = !canPublish;
  get('publish').hidden = !adminView() || !canPublish;
  if (plan.sessions.length || plan.status !== 'draft') get('review').hidden = true;
  results.replaceChildren();
  if (plan.status === 'draft' && !plan.sessions.length) {
    get('plan').hidden = true;
    const pending = plan.source?.pending ?? [];
    if (!get('review').hidden && imported?.id === plan.source?.id) return;
    element(results, 'p', pending.length === 1 ? 'One course needs a few details before scheduling.' :
      `${pending.length} courses need details before scheduling.`);
    const open = element(results, 'button', 'Complete course details');
    open.onclick = () => run(async () => {
      await apply({action:'get',id:plan.source.id});
      return '';
    });
    return;
  }
  get('advice').hidden=plan.status!=='draft' || !plan.source?.pending?.length;
  element(results, 'h2', {draft:'Schedule draft',published:'Published schedule',settled:'Finalized schedule'}[plan.status]);
  if(plan.publication) element(results,'p','Published by '+plan.publication.actor.name+' · '+new Date(plan.publication.at).toLocaleString('en-GB'));
  if (plan.status === 'draft' && plan.source?.id) {
    const edit = element(results, 'button', 'Edit course details');
    edit.onclick = () => run(async () => {
      await apply({action:'get',id:plan.source.id});
      return '';
    });
  }
  if (plan.source) {
    const pending = plan.source.pending.length;
    if (pending) {
      const issues = element(results,'details');
      element(issues,'summary',pending+' blocked course row'+(pending===1?'':'s'));
      for (const row of plan.source.pending) {
        element(issues,'p',[row.sheet+'!'+row.row,row.title,...(row.issues || ['Awaiting review'])].join(' · '));
      }
      const back = element(issues,'button','Open source review');
      back.onclick = () => run(() => apply({action:'get',id:plan.source.id}).then(()=>'Source review opened.'));
    }
    if (plan.source.unmapped_sheets?.length) element(results, 'p', 'Unmapped worksheets: ' + plan.source.unmapped_sheets.join(', '));
    if (plan.source.pending.length) element(results, 'p', 'Review the remaining courses and generate a new draft before publishing.');
  }
  const evidence = new Map();
  for (const item of [...(plan.source?.approved || []), ...plan.sessions,...Object.values(plan.actuals || {})]) {
    const record = item.qualification_evidence || item.qualification;
    if (record?.teacher) evidence.set(JSON.stringify(record), record);
  }
  if (evidence.size) {
    const details = element(results,'details');
    element(details,'summary','Teacher qualification evidence');
    for (const record of evidence.values()) element(details,'p',
      [record.teacher, record.language+' through '+record.level, record.source, record.confirmed_by, record.confirmed_at, record.version].filter(Boolean).join(' · '));
  }
  const published=['published','settled'].includes(plan.status);
  const title=element(results,'p',plan.sessions.length+(plan.sessions.length===1?' session · ':' sessions · ')+plan.sessions.reduce((n,x)=>n+x.ue,0)+' planned UE');
  title.className='my-2 text-sm text-ink-soft';
  const sessionList=element(results,'details');
  sessionList.open=!published && plan.sessions.length<=12;
  element(sessionList,'summary','Session dates and rooms');
  const rows=table(sessionList,['Course','Date','Time','Teacher','Room','Planned UE',...(published?['Status']:[])]);
  for (const session of plan.sessions) {
    const row = rows.insertRow();
    const actual=plan.actuals?.[session.id];
    const label=actual?.status==='completed'?'Completed':actual?.status==='cancelled'?'Cancelled':'Scheduled';
    for (const value of [session.course,session.start.slice(0,10),session.start.slice(11,16)+'–'+session.end.slice(11,16),
      teacherName(session.teacher),roomLabel(session.room),session.ue,...(published?[label]:[])]) element(row,'td',value);
  }
  if (plan.status==='published' || plan.status==='settled') {
    const view=element(results,'button','View on Dashboard');
    view.onclick=()=>window.DeputatApp.showPublishedOnDashboard(plan.id).catch(error=>{status.textContent=error.message;});
  }
  if(plan.attendance?.length && !plan.settlement_version){
    const summary=table(results,['Teacher','Year','Planned UE','Actual UE','Scheduled','Completed','Cancelled']);
    for(const item of plan.attendance){const row=summary.insertRow();for(const key of ['teacher','year','planned','actual','scheduled','completed','cancelled'])element(row,'td',key==='teacher'?teacherName(item[key]):item[key]);}
  }
  if (plan.status==='published' && adminView() && !plan.settlement_version && Object.keys(plan.actuals || {}).length===plan.sessions.length) {
    const annual=element(results,'button','Review annual UE');
    annual.id='annual-review';
    annual.onclick=()=>run(async()=>{await apply({action:'settle',id:plan.id,settlement_version:0,attendance_version:plan.attendance_version || 0,actuals:plan.actuals});return 'Review the automatically calculated actual UE and confirm annual targets and carryover.';});
  }
  if (plan.status === 'published' && adminView()) {
    if(!plan.settlement_version && Object.keys(plan.actuals || {}).length<plan.sessions.length)
      element(results,'p','Annual review opens when all sessions in this plan have ended or been cancelled.').className='text-sm text-ink-soft';
    const corrections=element(results,'details');
    corrections.id='attendance-corrections';
    element(corrections,'summary','Correct attendance or record an exception');
    const form = element(corrections, 'form');
    const body = table(form, ['Session','Planned teacher / date','Status','Actual date','Actual teacher','Actual UE']);
    const fields = [];
    const directory = window.DeputatApp?.qualifications?.() || {};
    for (const session of plan.sessions) {
      const prior = plan.actuals?.[session.id];
      const row = body.insertRow();
      element(row,'td',session.course);
      element(row,'td',teacherName(session.teacher)+' · '+session.start.slice(0,10));
      const status = element(row.insertCell(),'select');
      for (const [value,label] of [['','Scheduled'],['completed','Completed'],['cancelled','Cancelled']]) element(status,'option',label).value=value;
      status.value=prior?.status || '';
      status.required=Boolean(prior);
      if(!prior)status.querySelector('option[value="completed"]').disabled=true;
      status.setAttribute('aria-label','Status for '+session.course+' on '+session.start.slice(0,10));
      const day=element(row.insertCell(),'input');
      day.type='date'; day.required=true; day.value=prior?.date || session.start.slice(0,10);
      const teacher=element(row.insertCell(),'select');
      for (const name of new Set([...Object.keys(plan.teachers),...Object.keys(directory),session.teacher,prior?.teacher].filter(Boolean))) {
        element(teacher,'option',directory[name]?.name || name).value=name;
      }
      teacher.value=prior?.teacher || session.teacher;
      const ue=element(row.insertCell(),'input');
      ue.type='number'; ue.min='0'; ue.required=true; ue.value=prior?.ue ?? '';
      const sync=()=>{
        day.disabled=teacher.disabled=ue.disabled=status.value!=='completed';
        if(status.value==='cancelled')ue.value='0';
      };
      sync();
      status.onchange=()=>{ue.value=status.value==='completed'?String(prior?.ue || session.ue):'';sync();};
      fields.push({id:session.id,status,day,teacher,ue});
    }
    const save=element(form,'button','Save corrections');
    save.disabled=true;
    form.onsubmit=event=>{
      event.preventDefault();
      const actuals={};
      for(const field of fields){
        const {id,status,day,teacher,ue}=field;
        if(!status.value)continue;
        const entry={status:status.value,date:day.value,teacher:teacher.value,ue:ue.valueAsNumber};
        const old=plan.actuals[id];
        if(!plan.settlement_version && old && Object.keys(entry).every(key=>entry[key]===old[key]))continue;
        actuals[id]=entry;
      }
      if(!Object.keys(actuals).length)return;
      run(async()=>{
        await apply({action:plan.settlement_version?'settle':'correct_attendance',id:plan.id,
          settlement_version:plan.settlement_version || 0,attendance_version:plan.attendance_version || 0,actuals});
        return 'Corrections saved. Actual UE updated.';
      });
    };
    form.oninput=()=>{
      save.disabled=false;
      for(const id of ['annual-confirm','annual-review']){const confirm=document.getElementById(id);if(confirm)confirm.disabled=true;}
    };
  }
  if (plan.settlement_version) renderAnnual(plan);
  else if (plan.settlement) {
    element(results,'h2','Earlier settlement');
    element(results,'p','Saved figures from the earlier workflow. Target and carryover confirmation evidence is unavailable.');
    const body=table(results,['Teacher','Year','Recorded target','Recorded opening','Planned UE','Actual UE','Recorded balance']);
    for(const item of plan.settlement) {
      const row=body.insertRow();
      for(const value of [item.teacher,item.year,item.target ?? item.base,item.opening,item.planned,item.actual,item.carry]) element(row,'td',value ?? '—');
    }
  }
}

function renderAnnual(plan) {
  element(results,'h2','Annual UE reconciliation');
  element(results,'p','This review covers one plan. Use School year on the Dashboard to consolidate all published schedules.');
  const form=element(results,'form');
  const body=table(form,['Teacher / year','Planned UE','Actual UE','Target UE','Carryover UE','Status']);
  body.closest('table').classList.add('annual-summary');
  const entries=[];
  for (const item of plan.settlement) {
    const row=body.insertRow();
    const label=teacherName(item.teacher)+' · '+item.year;
    for(const value of [label,item.planned,item.actual,item.target ?? '—',item.carry ?? '—',
      item.status==='confirmed'?'Confirmed':'Pending'])element(row,'td',value);
    const section=element(form,'details');
    const editable=plan.status!=='settled' && adminView();
    element(section,'summary',(editable?'Confirm figures for ':'Sources for ')+label);
    if(item.remaining_to_plan!=null)element(section,'p','Remaining to plan · '+item.remaining_to_plan+' UE');
    for(const [name,value] of [['Source target',item.source_target],['Opening balance',item.source_opening],['Source balance',item.source_carry]]){
      if(value!=null)element(section,'p',name+' · '+value+' UE');
    }
    if(!editable){
      element(section,'p',[item.target_source,item.carry_rule].filter(Boolean).join(' · ') || 'No confirmation source recorded.');
      continue;
    }
    if(item.proposed_target!=null) element(section,'p','Previously supplied target (unconfirmed): '+item.proposed_target+' UE');
    const input=(name,type,value)=>{
      const field=element(element(section,'label',name+' '),'input');
      field.type=type; field.value=value ?? ''; element(section,'br');return field;
    };
    const target=input('Effective target (UE)','number',item.target);
    target.min=0;
    const targetSource=input('Target confirmation source','text',item.target_source);
    const carry=input('Approved signed carryover (UE)','number',item.carry);
    const rule=input('Applicable rule and source (direction, limit, validity)','text',item.carry_rule);
    entries.push({item,target,targetSource,carry,rule});
  }
  if(entries.length) {
    element(form,'button','Save annual confirmations').id='annual-confirm';
    form.onsubmit=event=>{
      event.preventDefault();
      const decisions={};
      for(const e of entries) {
        (decisions[e.item.teacher] ||= {})[e.item.year]={
          target:e.target.value===''?null:e.target.valueAsNumber,target_source:e.targetSource.value.trim(),
          carry:e.carry.value===''?null:e.carry.valueAsNumber,carry_rule:e.rule.value.trim()
        };
      }
      run(async()=>{const updated=await apply({action:'settle',id:plan.id,settlement_version:plan.settlement_version,attendance_version:plan.attendance_version || 0,
        actuals:plan.actuals,annual_decisions:decisions});return updated.status==='settled'?'Annual settlement confirmed.':'Unconfirmed figures remain pending.';});
    };
  }
  const detail=element(results,'details');
  element(detail,'summary','Planned and actual sessions');
  const sessions=table(detail,['Source session','Planned teacher / date / UE','Actual teacher / date / UE','Status']);
  for(const s of plan.sessions) {
    const a=plan.actuals[s.id],row=sessions.insertRow();
    for(const val of [s.id,[s.teacher,s.start.slice(0,10),s.ue].join(' · '),[a.teacher,a.date,a.ue].join(' · '),a.status]) element(row,'td',val);
  }
  const checks=plan.workbook_comparison || [];
  for(const year of new Set(checks.map(c=>c.year))) {
    const parts=checks.filter(c=>c.year===year);
    const ist=parts.every(c=>c.ist!=null)?parts.reduce((n,c)=>n+c.ist,0):'Incomplete';
    const section=element(results,'details');
    element(section,'summary',year+' · Workbook total: '+ist+' UE · Course rows: '+parts.reduce((n,c)=>n+c.course_total,0)+' UE');
    for(const c of parts) {
      const sheet=element(section,'details');
      element(sheet,'summary',c.sheet+' · Course rows minus workbook total: '+(c.difference ?? 'Unknown')+' UE');
      if(c.outside_sum.length) element(sheet,'p','Nonzero course rows outside the saved sum: '+c.outside_sum.join(', '));
      for(const s of c.summaries) element(sheet,'p',c.sheet+'!'+s.row+' · '+s.label+' '+(s.value ?? 'Blank')+' · '+(s.formula ?? ''));
      for(const r of c.rows) element(sheet,'p','Row '+r.row+' · '+r.title+' · '+(r.value ?? 'Blank')+' UE');
    }
  }
}

let authenticatedUser = null;
let pendingSignIn;
let signingIn=false;
const signInDialog = document.getElementById('admin-sign-in');
window.PlanbarAuth = {get user() {return authenticatedUser;},staff:[],managed:[],team:false};
async function refreshSession() {
  const response = await fetch('/api/schedule/access');
  if (!response.ok) throw new Error('Could not check administrator sign-in. Restart Planbar and try again.');
  const access = await response.json();
  const previous=authenticatedUser;
  authenticatedUser = access.user || null;
  Object.assign(window.PlanbarAuth,{staff:access.staff,managed:access.managed,team:access.teamEnabled});
  if(previous && previous.id!==authenticatedUser?.id){
    location.replace(location.pathname);
    location.reload();
    return access;
  }
  if(!busy && !dialog.hasAttribute('aria-busy') && !['teacher-form','create','change'].includes(window.DeputatApp.getState().view))window.DeputatApp?.refreshView();
  return access;
}
function signIn() {
  if (pendingSignIn) return pendingSignIn.promise;
  document.getElementById('admin-password').value = '';
  document.getElementById('admin-username').value ||= 'admin';
  document.getElementById('admin-sign-in-error').textContent = '';
  signInDialog.showModal();
  let resolve, reject;
  const promise = new Promise((ok,fail)=>{resolve=ok;reject=fail;});
  pendingSignIn={promise,resolve,reject};
  document.getElementById('admin-username').focus();
  return promise;
}
function cancelSignIn() {
  if(signingIn)return;
  signInDialog.close();
  document.getElementById('admin-password').value='';
  pendingSignIn?.reject(Object.assign(new Error('Sign-in cancelled.'),{code:'ACTION_CANCELLED'}));
  pendingSignIn=null;
}
signInDialog.addEventListener('cancel',event=>{event.preventDefault();cancelSignIn();});
document.getElementById('admin-sign-in-cancel').onclick=cancelSignIn;
document.getElementById('admin-sign-in-form').onsubmit=async event=>{
  event.preventDefault();
  const button=document.getElementById('admin-sign-in-submit');
  if(button.disabled)return;
  signingIn=true;document.getElementById('admin-sign-in-cancel').disabled=true;
  button.disabled=true;button.textContent='Signing in…';
  try {
    const response=await fetch('/api/schedule/login',{method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify({username:document.getElementById('admin-username').value.trim(),password:document.getElementById('admin-password').value,name:document.getElementById('admin-name').value.trim()})});
    const data=await response.json();
    if(!response.ok){
      if(data.needsName){document.getElementById('admin-name-label').hidden=false;document.getElementById('admin-name').required=true;document.getElementById('admin-name').focus();}
      throw new Error(data.error || 'Could not sign in. Try again.');
    }
    authenticatedUser=data.user;
    const access=await refreshSession();
    document.getElementById('admin-password').value='';
    signInDialog.close();
    pendingSignIn?.resolve(data.user);pendingSignIn=null;
    void window.DeputatApp.activate(access).catch(window.DeputatApp.accessError);
  }catch(error){document.getElementById('admin-sign-in-error').textContent=error.message;}
  finally{signingIn=false;document.getElementById('admin-sign-in-cancel').disabled=false;button.disabled=false;button.textContent='Sign in';}
};
document.addEventListener('click',event=>{
  if(!event.target.closest('[data-admin-session]'))return;
  if(authenticatedUser){
    void fetch('/api/schedule/logout',{method:'POST'}).then(response=>{if(!response.ok)throw new Error('Could not sign out.');return refreshSession();}).catch(error=>{status.textContent=error.message;});
  }else void signIn().catch(()=>{});
});
const identityReady=refreshSession().then(access=>window.DeputatApp.activate(access)).catch(()=>{
  window.DeputatApp.accessError();
});
function restorePublishAction() {
  get('publish').disabled = !active || active.status !== 'draft' || !active.sessions.length ||
    Boolean(active.source?.pending?.length || active.source?.unmapped_sheets?.length);
}
async function administratorAccess(action) {
  const access=await refreshSession();
  if(!access.administratorConfigured)throw new Error('Administrator sign-in is not set up. Configure an administrator on this computer, then restart Planbar.');
  if(access.user?.role==='teacher')throw Error('Administrator access required.');
  if(!access.user){
    dialog.removeAttribute('aria-busy');
    status.textContent='Sign in as administrator to continue.';
    get('publish').disabled=true;
    await signIn();
  }
  dialog.setAttribute('aria-busy','true');
  status.textContent=action==='publish'?'Publishing schedule…':'Saving changes…';
}

async function submit(command) {
  const headers = {'Content-Type':'application/json'};
  if (['publish','settle','correct_attendance','save_teacher','change_sessions','cancel_sessions','cancel_published_sessions'].includes(command.action)) {
    if (!adminView()) throw new Error('A scheduling administrator must perform this action.');
    await administratorAccess(command.action);
  }
  let response;
  try {
    response = await fetch('/api/schedule', {method:'POST',headers,body:JSON.stringify(command)});
  } catch {
    throw new Error('Could not connect to Planbar. Check that the local server is running and try again.');
  }
  const result = await response.json().catch(() => ({}));
  if (!response.ok) {
    let message = result.error;
    if (!message || response.status === 404 || /[\p{Script=Han}]/u.test(message)) {
      message = response.status === 404
        ? 'Scheduling is unavailable. Restart the Planbar server and try again.'
        : 'Scheduling failed. Check the Planbar server logs and try again.';
    }
    if (response.status === 409 && result.latest_id) {
      const refresh = get('refresh');
      refresh.hidden = false;
      refresh.onclick = () => run(async () => {
        const record = await apply({action:'get',id:result.latest_id});
        resetDescription();
        get('description').hidden = true;
        refresh.hidden = true;
        return 'Latest '+record.status+' loaded.';
      });
    }
    throw new Error(message);
  }
  return result;
}

async function run(action) {
  if (busy) return;
  busy = true;
  dialog.setAttribute('aria-busy', 'true');
  status.textContent = 'Working…';
  status.className = 'my-3';
  try {
    status.textContent = (await action()) ?? '';
  } catch (error) {
    if (error.code === 'ACTION_CANCELLED') { status.textContent = error.message; return; }
    status.className = 'my-3 text-red-700';
    status.textContent = error.message;
    status.scrollIntoView({block:'nearest'});
    latestError = error.message;
    refreshAdvicePreview();
  } finally {
    busy = false;
    dialog.removeAttribute('aria-busy');
    restorePublishAction();
  }
}

async function apply(command) {
  const result = await submit(command);
  render(result);
  if(!dialog.hidden && result.status!=='review')results.scrollIntoView({block:'start'});
  if(command.action==='publish' && result.status==='published') {
    try{await window.DeputatApp.showPublishedOnDashboard(result.id);}
    catch{throw new Error('Published successfully. Use View on Dashboard to retry loading the calendar.');}
  }
  if(['settle','correct_attendance'].includes(command.action))await window.DeputatApp.reloadPublishedPlans().catch(()=>{throw new Error('Saved. Reload the Dashboard to update the calendar.');});
  return result;
}
window.PlanbarScheduling={
  clearChat:()=>{
    if(busy || advising)return false;
    if(!dialog.hidden && !confirm('Clear this conversation and unsaved edits? Saved plans will remain available.'))return false;
    window.DeputatApp.getState().scheduleChat=null;
    active=imported=workbookName=pendingFollowup=undefined;
    awaitingDetails=false; reviewFields=[];latestError='';
    resetDescription();get('file').value='';get('file-name').textContent='No workbook selected';
    get('rows').replaceChildren();get('advice-results').replaceChildren();get('advice-question').value='';
    get('plan-id').value='';get('publish').hidden=true;get('advice').open=false;
    results.replaceChildren();dialog.hidden=true;
    return true;
  },
  manage:async command=>{
    try{return await submit(command);}
    finally{dialog.removeAttribute('aria-busy');restorePublishAction();status.textContent='';}
  },
  createDraft:async(course,language,level)=>{
    if(busy)throw new Error('Wait for the current schedule to finish.');
    const record=await submit({action:'describe',description:course.title,preview_id:crypto.randomUUID(),courses:[course]});
    const result=await submit({action:'schedule_workbook',id:record.id,base_version:record.version,
      corrections:[{...course,language,level,sheet:'Course request',row:1,evidence:'Manually entered dates, teacher and room.'}]});
    window.DeputatApp.openSchedulingWorkspace();showWorkspace('plan');render(result);
    status.textContent='Draft saved. Check the dates, room and teacher before publishing.';
    get('publish').scrollIntoView({block:'nearest'});
  },
  syncAttendance:plans=>{
    const current=plans.find(p=>p.id===active?.id);
    if(!current || busy || dialog.hidden || get('results').hidden || get('plan').hidden ||
       window.DeputatApp.getState().view!=='assistant' || !['published','settled'].includes(active.status))return;
    if(JSON.stringify(current.attendance)===JSON.stringify(active.attendance))return;
    if(document.getElementById('attendance-corrections')?.open || active.settlement_version){
      status.textContent='Attendance changed. Reopen this plan before saving changes.';return;
    }
    void run(async()=>{await apply({action:'get',id:current.id});return 'Attendance updated.';});
  },
  cancelMany:async(cancellations,changes)=>{
    try{return await submit({action:'cancel_published_sessions',cancellations,changes});}
    finally{dialog.removeAttribute('aria-busy');restorePublishAction();}
  },
  openPlan:id=>run(async()=>{window.DeputatApp.openSchedulingWorkspace();showWorkspace('plan');await apply({action:'get',id});return ''; }),
  cancelSession:async(id,sessionId)=>{
    try{return await submit({action:'cancel_sessions',id,session_ids:[sessionId]});}
    finally{dialog.removeAttribute('aria-busy');restorePublishAction();}
  }
};

function reviewMessage(message) {
  return /\p{Script=Han}/u.test(message)
    ? 'Reopen the workbook to refresh this review in English.'
    : message;
}

function renderReview(record) {
  if (imported?.id !== record.id) {
    latestError = '';
    get('advice-question').value = '';
    get('advice-status').textContent = '';
    get('advice-results').replaceChildren();
  }
  lastReviewSubmission = undefined;
  imported = record;
  active = undefined;
  get('plan').hidden = true;
  get('publish').hidden = true;
  get('plan-id').value = record.id;
  get('publish').disabled = true;
  get('picker').hidden = true;
  results.replaceChildren();
  get('review').hidden = false;
  const parent = get('rows');
  parent.replaceChildren();

  reviewFields = [];
  for (const sheet of record.sheets) {
    const entries = record.review_rows.filter(row => row.sheet === sheet.sheet);
    const section = element(parent, 'section');
    section.dataset.courseSheet = sheet.sheet;
    if (record.review_rows.length > 1 || record.origin !== 'description')
      element(section, 'h3', sheet.sheet).className = 'font-semibold';
    if (sheet.unmapped_sheets?.length) element(section, 'p', 'Unmapped worksheets (publishing blocked): ' + sheet.unmapped_sheets.join(', '));
    for (const warning of sheet.issues) element(section, 'p', reviewMessage(warning));
    const ready = entries.filter(row => !row.issues.length);
    let readyRows;
    for (const row of entries.filter(entry => entry.issues.length)) renderCourseReview(section, row);
    if (ready.length) {
      readyRows = element(section, 'details');
      readyRows.dataset.readyGroup = 'true';
      element(readyRows, 'summary', `Ready from Excel (${ready.length})`);
      for (const row of ready) renderCourseReview(readyRows, row);
    }
  }
  renderCourseFilters();
  if(reviewFields.length>1 && reviewFields.some(f=>f.row.issues.length))applyCourseFilter('review');
  get('review').scrollIntoView({block:'start'});
  refreshAdvicePreview();
}

function matchesFilter(row, filter) {
  if (filter === 'all') return true;
  if (filter === 'aim') return row.aim_pending;
  if (filter === 'ready') return !row.issues.length;
  return row.issues.length > 0;
}

function renderCourseFilters() {
  const controls = get('filters');
  controls.replaceChildren();
  for (const [key, label] of courseFilters) {
    const count = reviewFields.filter(({row}) => matchesFilter(row, key)).length;
    if (!count && key !== 'all') continue;
    const button = element(controls, 'button', `${label} (${count})`);
    button.type = 'button';
    button.dataset.courseFilter = key;
    button.onclick = () => applyCourseFilter(key);
  }
  controls.hidden = reviewFields.length < 2;
  applyCourseFilter('all');
}

function applyCourseFilter(key) {
  for (const button of get('filters').children) {
    const selected = button.dataset.courseFilter === key;
    button.setAttribute('aria-pressed', String(selected));
    button.className = selected
      ? 'rounded-md bg-pine px-3 py-1.5 text-sm text-white'
      : 'rounded-md border border-paper-3 px-3 py-1.5 text-sm';
  }
  for (const {row, panel} of reviewFields) panel.hidden = !matchesFilter(row, key);
  for (const section of get('rows').children) {
    const visible = reviewFields.some(field => field.row.sheet === section.dataset.courseSheet && !field.panel.hidden);
    section.hidden = key !== 'all' && !visible;
    const group = section.querySelector('[data-ready-group]');
    if (group) {
      group.hidden = ['review', 'aim'].includes(key);
      if (key === 'ready') group.open = true;
    }
  }
  const note = get('filter-note');
  note.hidden = key !== 'aim';
  note.textContent = 'These rows need confirmation from aim before publishing.';
}

function shortIssue(issue) {
  const message = reviewMessage(issue);
  if (/^Qualification unknown:.*unassigned teacher/.test(message)) return '';
  if (/^Qualification unknown:.*reference profile/.test(message)) return 'Choose a known teacher';
  if (/^Qualification not evidenced:/.test(message)) return 'Teacher qualification needs confirmation';
  if (/course language or CEFR/.test(message)) return 'Confirm language and level';
  if (message.startsWith('Awaiting aim')) return 'Awaiting aim confirmation';
  if (message.startsWith('Session dates are missing')) return 'Missing session dates';
  if (message.startsWith('Teaching time is missing')) return 'Missing teaching time';
  if (message.startsWith('UE per session is missing')) return 'Missing UE per session';
  if (message.startsWith('Room or online delivery')) return 'Missing room or delivery format';
  if (message.startsWith('Teacher assignment is missing')) return 'Missing teacher';
  if (message.startsWith('Annual UE is missing')) return 'Missing annual UE';
  if (message.startsWith('Session dates and UE')) return 'Annual UE mismatch';
  if (message.includes('date range exceeds')) return 'Check date range';
  if (message.includes('outside the course dates')) return 'UE assigned outside course dates';
  return message;
}

function credentialForm(panel,getTeacher,updated) {
  const verify = element(panel,'details');
  element(verify,'summary','Record a verified teacher credential');
  const credentialField = (labelText,type) => {
    const input = element(element(verify,'label',labelText+' '),'input');
    input.type = type;
    element(verify,'br');
    return input;
  };
  const language = credentialField('Credential language (e.g. German)','text');
  const level = credentialField('Highest verified level (A1–C2)','text');
  const source = credentialField('Credential document URL','url');
  const token = credentialField('Reviewer access token','password');
  token.autocomplete = 'off';
  const save = element(verify,'button','Save credential for assigned teacher');
  save.type = 'button';
  const feedback = element(verify,'p');
  feedback.setAttribute('role','status');
  save.onclick = async () => {
    save.disabled = true;
    try {
    const response = await fetch('/api/schedule',{method:'POST',headers:{'Content-Type':'application/json',Authorization:'Bearer '+token.value},
      body:JSON.stringify({action:'record_credential',credential:{teacher:getTeacher(),language:language.value.trim(),level:level.value.trim().toUpperCase(),source:source.value.trim()}})});
    token.value = '';
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || 'Credential could not be saved.');
    feedback.textContent = 'Credential recorded for '+result.teacher+' by '+result.confirmed_by+'.';
    await window.DeputatApp.reloadQualifications();
    updated();
    } catch (error) { feedback.textContent = error.message; }
    finally { save.disabled = false; token.value = ''; }
  };
}
window.DeputatApp.mountCredentialForm = credentialForm;

function renderCourseReview(parent, row) {
  const panel = element(parent, 'details');
  const summary = element(panel, 'summary');
  summary.className = 'cursor-pointer py-1';
  if(imported.review_rows.length>1)element(summary,'span','Row '+row.row+' · ').className='text-xs text-ink-soft';
  element(summary, 'span', row.title).className = 'font-medium';
  const issues = [...new Set(row.issues.map(shortIssue).filter(Boolean))];
  const important = issues.filter(issue => !issue.startsWith('Confirm the proposed') &&
    !(issue.startsWith('Teacher qualification') && !row.teacher));
  if (important.length) element(summary, 'span', ' · ' + important.slice(0,2).join(' · '))
    .className = 'text-sm text-ink-soft';
  panel.open = imported.review_rows.length === 1 && row.issues.length > 0;
  if (row.baseline_dates?.length) element(panel,'p','Previous plan: '+row.baseline_dates.join(', ')+' → Candidate: '+row.dates.join(', '));
  const saved = imported?.corrections?.find(c=>c.row===row.row && c.sheet===row.sheet);
  const assignedTeacher = saved?.teacher || row.teacher;
  if (assignedTeacher) element(panel, 'p', 'Assigned teacher: ' + assignedTeacher);
  if (!imported.origin && row.ue && (!row.teacher || !row.room))
    element(panel,'p','Planbar will assign '+[!row.teacher && 'a qualified teacher',!row.room && 'an available room'].filter(Boolean).join(' and ')+' at the listed time.');
  element(panel, 'p', row.period + ' · Source UE: ' +
    row.annual_ue.map((value, i) => row.years[i] + ': ' + (value ?? 'blank')).join(' / '));
  const advanced = element(panel, 'details');
  element(advanced, 'summary', 'Course details and source');
  for (const issue of row.issues) element(advanced, 'p', reviewMessage(issue));
  const field = (name, type, value = '', missing = false) => {
    const label = element(missing ? panel : advanced, 'label', name + ' ');
    const input = element(label, 'input');
    input.type = type;
    input.value = value;
    label.className = 'block my-2';
    return input;
  };
  const teacher = field('Teacher', 'text', row.teacher, !row.teacher);
  if (!imported.origin) teacher.placeholder = 'Auto · qualified teacher';
  const courseLanguage = field('Course language','text',row.language || '',!row.language);
  const courseLevel = field('Course level','text',row.level || '',!row.level);
  credentialForm(advanced, () => teacher.value.trim(), () => updateQualification());
  const qualificationHint = element(advanced, 'p');
  const updateQualification = () => {
    const parsed = teacher.value.trim().match(/^(?:t|Teacher\s*|Planung\s*)(\d+)$/i);
    const directory = window.DeputatApp?.qualifications?.() || {};
    const profile = parsed ? directory['t'+parsed[1]] : Object.values(directory).find(p => p.name.toLowerCase() === teacher.value.trim().toLowerCase());
    if (!imported.origin && /^(auto)?$/i.test(teacher.value.trim())) {
      qualificationHint.textContent = 'A qualified teacher will be assigned for all dates at the listed time.';
      return;
    }
    qualificationHint.textContent = profile ? 'Qualification evidence: '+(Object.entries(profile.languages).map(([lang,e]) => lang+' through '+e.level+' ('+e.source+')').join('; ') || 'No explicit language/level evidence.') : 'Qualification unknown. Select a profiled teacher or provide verified evidence.';
  };
  teacher.addEventListener('input',updateQualification);
  updateQualification();
  const room = field('Room or Online', 'text', roomLabel(row.room), !row.room);
  if (!imported.origin) {
    room.placeholder = 'Auto · available room';
    element(advanced,'p','Enter Auto to let Planbar choose a teacher or room. Named assignments stay fixed.').className='text-sm text-ink-soft';
  }
  const dates = field('Session dates (comma-separated)', 'text', row.dates.join(', '), !row.dates.length);
  dates.size = 55;
  const time = field('Teaching time (HH:MM-HH:MM)', 'text', row.time, !row.time);
  const ue = field('UE per session', 'number', row.ue ?? '', row.ue == null);
  const needsSource = row.issues.length>0;
  const evidence = field('Confirmation note', 'text', '', needsSource);
  if (needsSource) evidence.placeholder = 'Who confirmed these dates and teaching details?';
  const approved = field('Use these details', 'checkbox', '', true);
  if (saved) {
    approved.checked=true;
    dates.value=saved.dates.join(', ');
    teacher.value=saved.teacher || row.teacher;
    room.value=roomLabel(saved.room || row.room);
    time.value=saved.time || row.time;
    ue.value=saved.ue;
    courseLanguage.value=saved.language || row.language || '';
    courseLevel.value=saved.level || row.level || '';
    evidence.value=saved.evidence;
    updateQualification();
  }
  reviewFields.push({row, panel, teacher, courseLanguage, courseLevel, room, dates, time, ue, evidence, approved});
}

function showDialog() {
  window.DeputatApp.getState().scheduleChat=null;
  dialog.hidden = false;
  if (get('advice').open) void updateAiStatus();
}

async function updateAiStatus() {
  const label = get('ai-state');
  label.textContent = 'Checking AI…';
  try {
    const response = await fetch('/api/ai/status');
    aiState = response.ok ? await response.json() : undefined;
  } catch {
    aiState = undefined;
  }
  const message = {
    ready: 'Codex is ready. Only the selected review details will be sent.',
    configured: 'Cloud AI is configured. Selected review details are sent to that service.',
    offline: 'The Codex CLI is unavailable on this Mac.',
    sign_in_required: 'Sign in to Codex on this Mac to use AI review.',
    unconfigured: 'AI is not connected on this Planbar server.'
  };
  label.textContent = message[aiState?.status] ?? 'AI status is unavailable.';
}



get('file').onchange = () => {
  if (!get('file').files.length) return;
  showWorkspace('picker');
  get('file-name').textContent = get('file').files[0]?.name ?? 'No workbook selected';
};
const splitDates = (value) => value.trim().split(/[\s,]+/).filter(Boolean);
let lastReviewSubmission;
async function solve() {
  if (!imported) throw new Error('Import an Excel workbook first.');
  if (active?.status === 'draft') {
    active = undefined;
    get('publish').disabled = true;
    results.replaceChildren();
  }
  const corrections = reviewFields.filter(field => field.approved.checked).map(field => ({
    sheet:field.row.sheet, row:field.row.row, dates:splitDates(field.dates.value), ue:field.ue.valueAsNumber,
    language:field.courseLanguage.value.trim()===field.row.language?'':field.courseLanguage.value.trim(),
    level:field.courseLevel.value.trim().toUpperCase()===field.row.level?'':field.courseLevel.value.trim().toUpperCase(), teacher:field.teacher.value.trim(), room:roomId(field.room.value.trim()), time:field.time.value.trim(),
    evidence:field.evidence.value.trim()
  }));
  for (const field of reviewFields.filter(field => field.approved.checked)) {
    const requiredSource = field.evidence.closest('details') === field.panel;
    const required=imported.origin?[field.teacher,field.room,field.time,field.dates,field.ue]:[field.time,field.dates,field.ue];
    const missing=required.find(el=>!el.value.trim());
    if(missing && field.ue.value!=='0'){
      applyCourseFilter('all');field.panel.open=true;missing.closest('details').open=true;missing.focus();
      throw new Error('Complete '+missing.parentElement.firstChild.textContent.trim()+' for '+field.row.title+'.');
    }
    if (requiredSource && field.evidence.value.trim().length<4) {
      applyCourseFilter('all');field.panel.open=true;
      field.evidence.focus();
      throw new Error('Add a confirmation note of at least four characters for ' + field.row.title + '.');
    }
  }
  const command = {action:'schedule_workbook',id:imported.id,base_version:imported.version || 0,corrections};
  if (!imported.origin) command.scheduling_calendar=window.DeputatApp.schedulingCalendar();
  const content = JSON.stringify(command);
  if (lastReviewSubmission?.content !== content) lastReviewSubmission={content,command:{...command,confirmation_id:crypto.randomUUID()}};
  const result = await apply(lastReviewSubmission.command);
  imported.version=result.source.version;
  imported.corrections=corrections;
  const blocked = result.source.pending.length || result.source.unmapped_sheets?.length;
  results.scrollIntoView({block:'nearest'});
  if (!result.sessions.length) {
    await apply({action:'get',id:result.source.id});
    return 'Complete the missing details below, then try scheduling again.';
  }
  return blocked ? 'Partial draft created. Resolve pending rows or unmapped worksheets before publishing.' :
    'Schedule created. Review the draft before publishing.';
}

get('upload').onclick = () => run(async () => {
  const file = get('file').files[0];
  if (!file || !/\.xlsx$/i.test(file.name)) throw new Error('Choose an .xlsx workbook.');
  if (file.size > 700_000) throw new Error('Workbook exceeds 700 KB.');
  const bytes = new Uint8Array(await file.arrayBuffer());
  let binary = '';
  for (let offset = 0; offset < bytes.length; offset += 8192) {
    binary += String.fromCharCode(...bytes.subarray(offset, offset + 8192));
  }
  await apply({action:'import',workbook:btoa(binary),assist_headers:get('ai').checked});
  workbookName = file.name;
  updateSelection();
  return '';
});
get('solve').onclick = () => run(solve);
get('load').onclick = () => run(async () => {
  const result = await apply({action:'get',id:get('plan-id').value.trim()});
  if (result.status !== 'review') get('review').hidden = true;
  get('picker').hidden = true;
  return 'Record loaded.';
});
get('publish').onclick = () => run(async () => {
  if (active) await apply({action:'publish',id:active.id,base_version:active.source?.version || 0});
  return 'Schedule published.';
});

function adviceContext() {
  const scope = get('advice-scope').value;
  const question = get('advice-question').value.trim();
  const issues = [];
  if (latestError) issues.push({ problem: 'Latest Planbar error', detail: latestError.slice(0, 1000) });
  if (scope === 'question' || !imported) return {question, issues};

  for (const sheet of imported.sheets) {
    for (const warning of sheet.issues) {
      issues.push({ sheet: sheet.sheet, problem: reviewMessage(warning).slice(0, 400) });
    }
    for (const name of sheet.unmapped_sheets ?? []) {
      issues.push({ sheet: name, problem: 'Workbook columns could not be mapped.' });
    }
  }
  for (const field of reviewFields) {
    const row = field.row;
    const problems = row.issues.map(reviewMessage);
    const dates = splitDates(field.dates.value);
    const units = field.ue.valueAsNumber;
    const counts = row.years.map(year => dates.filter(day => day.startsWith(year + '-')).length);
    if (Number.isFinite(units) && counts.some((count, i) => row.annual_ue[i] !== null && count * units !== row.annual_ue[i])) {
      problems.push('Proposed annual UE differs from the workbook total.');
    }
    if (!problems.length || (scope === 'pending' && field.approved.checked &&
                            !row.aim_pending && !problems.some(problem => problem.startsWith('Proposed')))) continue;
    issues.push({
      sheet: row.sheet, row: row.row, course: row.title.slice(0, 160), workbookPeriod: row.period.slice(0, 160),
      annualUE: Object.fromEntries(row.years.map((year, i) => [year, row.annual_ue[i]])),
      proposedSessionCounts: Object.fromEntries(row.years.map((year, i) => [year, counts[i]])),
      proposedUEPerSession: Number.isFinite(units) ? units : null,
      comparison: Number.isFinite(units) ? row.years.map((year, i) => ({
        year, candidateUE: counts[i] * units,
        differenceFromWorkbook: row.annual_ue[i] === null ? null : counts[i] * units - row.annual_ue[i]
      })) : undefined,
      problems
    });
  }
  return {question, issues};
}

function refreshAdvicePreview() {
  const {question, issues} = adviceContext();
  const rows = issues.filter(issue => issue.row !== undefined).length;
  const others = issues.length - rows;
  const selections = [
    rows && `${rows} course ${rows === 1 ? 'row' : 'rows'}`,
    others && `${others} other ${others === 1 ? 'issue' : 'issues'}`,
    question && 'your question'
  ].filter(Boolean);
  get('advice-selection').textContent = selections.length
    ? 'Will send: ' + selections.join(', ') + '.'
    : 'No issues or questions selected.';
  const details = get('advice-preview-details');
  details.hidden = !selections.length;
  if (!details.open) return;
  const preview = get('advice-preview');
  preview.replaceChildren();
  if (question) element(preview, 'p', 'Question: ' + question);
  for (const issue of issues) {
    const entry = element(preview, 'div');
    if (issue.course) {
      element(entry, 'p', `${issue.sheet}, row ${issue.row} · ${issue.course}`).className = 'font-medium';
      if (issue.workbookPeriod) element(entry, 'p', issue.workbookPeriod);
      const ue = Object.entries(issue.annualUE).map(([year, value]) => `${year}: ${value ?? 'blank'} UE`);
      const sessions = Object.entries(issue.proposedSessionCounts).map(([year, value]) => `${year}: ${value}`);
      element(entry, 'p', 'Workbook totals: ' + ue.join(', '));
      element(entry, 'p', 'Proposed sessions: ' + sessions.join(', ') +
        ' · UE per session: ' + (issue.proposedUEPerSession ?? 'unknown'));
      for (const comparison of issue.comparison ?? []) {
        const difference = comparison.differenceFromWorkbook;
        if (difference !== null && difference !== 0) element(entry, 'p',
          `${comparison.year} candidate UE: ${comparison.candidateUE}; difference from workbook: ${difference > 0 ? '+' : ''}${difference} UE.`);
      }
      for (const problem of issue.problems) element(entry, 'p', problem);
    } else {
      element(entry, 'p', [issue.sheet, issue.problem].filter(Boolean).join(' · '));
      if (issue.detail) element(entry, 'p', issue.detail);
    }
  }
}

get('advice-scope').onchange = refreshAdvicePreview;
get('advice-question').oninput = refreshAdvicePreview;
get('rows').addEventListener('input', refreshAdvicePreview);
get('advice').addEventListener('toggle', () => {
  refreshAdvicePreview();
  if (get('advice').open) void updateAiStatus();
});
get('advice-preview-details').addEventListener('toggle', refreshAdvicePreview);

get('advice-send').onclick = async () => {
  if (advising) return;
  const {question, issues} = adviceContext();
  const feedback = get('advice-status');
  if (!question && !issues.length) {
    feedback.textContent = 'Enter a question or select issues to send.';
    return;
  }
  const output = get('advice-results');
  output.replaceChildren();
  const size = 8;
  const batches = Math.max(1, Math.ceil(issues.length / size));
  advising = true;
  get('advice-send').disabled = true;
  try {
    for (let batch = 0; batch < batches; batch += 1) {
      feedback.textContent = `Reviewing batch ${batch + 1} of ${batches}…`;
      const response = await fetch('/api/schedule/advice', {
        method: 'POST', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({question, issues: issues.slice(batch * size, (batch + 1) * size)})
      });
      const result = await response.json().catch(() => ({}));
      if (!response.ok || !result.advice) {
        if (response.status === 404) {
          throw new Error('This Planbar server is running an older version. Restart it and reload the page to use AI review.');
        }
        if (response.status === 503) {
          throw new Error(result.error || 'Codex review is temporarily unavailable.');
        }
        throw new Error(result.error || 'AI review could not be completed. Please try again.');
      }
      const entry = element(output, 'section');
      if (batches > 1) element(entry, 'h3', `Batch ${batch + 1} of ${batches}`).className = 'font-semibold';
      element(entry, 'p', result.advice).className = 'whitespace-pre-wrap break-words';
    }
    feedback.textContent = 'AI review complete. Verify the suggestions before approving any rows.';
  } catch (error) {
    feedback.textContent = output.children.length
      ? `Review stopped after ${output.children.length} of ${batches} batches. ${error.message}`
      : error.message;
  } finally {
    advising = false;
    get('advice-send').disabled = false;
  }
};

function reviewCourseTitle(field) {
  let title = field.row.title;
  for (const [control, pattern] of [[field.courseLanguage,/\b(?:English|German|Deutsch|French|Spanish)\b/gi],
      [field.courseLevel,/\b[ABC][12](?:\.\d)?\b/gi]]) {
    const raw = control.value.trim();
    if(raw===(control===field.courseLanguage?field.row.language:field.row.level))continue;
    const value = control === field.courseLevel ? raw.toUpperCase() :
      (raw.toLowerCase() === 'deutsch' ? 'German' : raw.charAt(0).toUpperCase()+raw.slice(1).toLowerCase());
    if (value) title = pattern.test(title) ? title.replace(pattern,value) : value+' '+title;
  }
  return title;
}

function updateSelection() {
  const selection = get('selection');
  if (selection && workbookName) selection.textContent = workbookName;
}

function showWorkspace(section) {
  for (const name of ['annual', 'description', 'picker', 'review', 'plan', 'refresh']) get(name).hidden = name !== section;
  results.replaceChildren();
  status.textContent = '';
  get('advice').open = false;
  get('advice').hidden = section !== 'review';
  showDialog();
}

document.addEventListener('click', event => {
  if (event.target.closest('#recent-plans') && window.DeputatApp.getState().chatBusy) return;
  if (event.target.closest('#recent-plans')) return run(async()=>{
    showWorkspace('plan');
    active=undefined;
    get('publish').hidden=true;
    get('plan-id').value='';
    const {plans}=await submit({action:'recent_plans'});
    if(!plans.length)return 'No saved schedules yet. Create a course or import a workbook to get started.';
    element(results,'h2','Recent plans').className='text-lg font-semibold';
    for(const plan of plans){
      const label=plan.title+(plan.other_titles?' + '+plan.other_titles+' more':'');
      const open=element(results,'button',label);
      open.className='block w-full text-left py-3 border-b border-paper-3 font-semibold break-words';
      const details=[plan.status[0].toUpperCase()+plan.status.slice(1),plan.start,plan.count+' sessions'].filter(Boolean);
      element(open,'span',details.join(' · ')).className='block font-normal text-sm text-ink-soft';
      open.onclick=()=>run(async()=>{await apply({action:'get',id:plan.id});return '';});
    }
    results.scrollIntoView({block:'start'});
    return '';
  });
  if (event.target.closest('#attach-workbook') && !busy && !window.DeputatApp.getState().chatBusy) get('file').click();
});

// The model can propose fields. Only a separate, explicit reply can publish a displayed option.
function scheduleReply(text, extra={}) {
  window.DeputatApp.getState().chat.push({id:crypto.randomUUID(),role:'assistant',text,...extra});
}

function decision(text) {
  const clean=text.normalize('NFKC').trim().toLowerCase().replace(/[.!]+$/,'').trim();
  const confirm=/^(?:please )?(?:confirm(?: and| &) )?publish(?: it)?(?: please)?$/;
  if (confirm.test(clean)) return {publish:true};
  const prefix=clean.match(/^(?:please )?(?:confirm and )?publish (?=option |[123])/);
  const rest=prefix?clean.slice(prefix[0].length):clean;
  const match=/^(?:(?:i(?:'ll| will)? )?(?:choose|pick|take|use) )?(?:the )?(?:option )?(first|second|third|[123])(?: option)?\s*(?:,\s*)?(?:and )?(.*)$/.exec(rest);
  if (!match) return null;
  const [,number,tail]=match;
  const index=({first:1,second:2,third:3}[number]||Number(number))-1;
  if (tail && !confirm.test(tail)) {
    if (!prefix && /^(?:change|move|switch|room|teacher)\b/.test(tail)) return {index,edit:tail};
    return null;
  }
  return {index,publish:Boolean(prefix||tail)};
}
function optionSummary(course) {
  const dates=course.dates;
  const date=dates.length===1 ? dates[0] : dates[0]+' – '+dates.at(-1)+' · '+dates.length+' sessions';
  return [date,course.time,course.teacher,roomLabel(course.room),course.ue+' UE'+(dates.length>1?' each · '+dates.length*course.ue+' UE total':'')].join(' · ');
}

function workloadSummary(load=[]) {
  return load.map(({year,projected,target})=>
    ' · '+year+' load '+projected+'/'+target+' UE'+(projected>target?' (over target)':'')).join('');
}

async function offerSchedules(chat,message,notice='') {
  chat.options=[];
  chat.selected=undefined;
  const calendar=window.DeputatApp.schedulingCalendar();
  // Resolve English labels before checking the request against the school directory.
  const request = message.replace(/\b(?:Media Room|Auditorium|Computer Lab)\b/gi, roomId);
  const data=await requestPreview({conversation:true,message:request,fields:chat.fields,calendar});
  if (window.DeputatApp.getState().scheduleChat!==chat) return;
  if (data.intent==='lookup') {
    window.DeputatApp.getState().scheduleChat=null;
    if(data.text) return scheduleReply(data.text.replace(/ · ([^·\n]+) · (?=[^·\n]+$)/gm,
      (_,id) => ' · '+roomLabel(id)+' · '));
    return data;
  }
  chat.fields=data.fields || chat.fields;
  if (data.question) return scheduleReply([notice,data.question].filter(Boolean).join('\n'));
  if (!data.dashboard_checked) return scheduleReply('I could not check the school calendar. Please try again.');
  chat.options=data.options.filter(o=>!o.blockers.length).map(o=>({
    ...o.courses[0],days:o.days,workload:o.workload,evidence:o.evidence,confirmationId:crypto.randomUUID(),
    choice:{option_id:o.option_id,conditions:data.conditions,calendar}
  }));
  const {language,level,start,end,duration,ue,window:requested}=data.conditions;
  chat.alternatives=start===end && chat.options.some(c=>c.time.slice(0,5)<requested.slice(0,5) || c.time.slice(6)>requested.slice(6));
  const heading='**'+language+' '+level+'** · '+start+(end!==start?' – '+end:'')+' · Berlin time';
  if (!chat.options.length) {
    const reason=data.message || data.options[0]?.blockers[0] || 'No available teachers or rooms.';
    return scheduleReply([notice,heading,reason,'You can change the date, time, teacher or room here.'].filter(Boolean).join('\n'));
  }
  const lines=chat.options.map(c=>(start===end?'':c.days.join('/')+' · ')+c.time+' · '+c.teacher+' · '+roomLabel(c.room)+
    (start===end?'':' · '+c.dates.length+' sessions · '+c.dates.length*c.ue+' UE total')+workloadSummary(c.workload));
  const detail=(chat.alternatives?'Requested '+requested+' unavailable · ':'')+duration+' min · '+ue+' UE'+(start===end?'':' per session');
  scheduleReply([notice,heading,detail,data.message].filter(Boolean).join('\n'),{options:lines});
}

async function publishChoice(chat) {
  const {course,choice,confirmationId}=chat.selected;
  if (!choice.option_id) throw Error('Refresh the available options before publishing.');
  const result=await submit({action:'publish',confirmation_id:confirmationId,assistant_choice:choice});
  if (result.status!=='published') throw Error('Publication could not be verified. Please check Saved plans.');
  window.DeputatApp.getState().scheduleChat=null;
  scheduleReply('**Published to Dashboard** · '+course.title+'\n'+optionSummary(course)+
    (result.publication?.actor?.name?'\nPublished by '+result.publication.actor.name:''),{publishedId:result.id});
  await window.DeputatApp.reloadPublishedPlans().catch(()=>scheduleReply('Published. Refresh Dashboard to load the new timetable.'));
}

async function converse(text,fresh,choice) {
  const state=window.DeputatApp.getState();
  if (busy) return scheduleReply('Please wait for the current schedule to finish.');
  dialog.hidden=true;
  const chat=fresh ? (state.scheduleChat={fields:{},options:[]}) : state.scheduleChat;
  if (!chat) return scheduleReply('There is no course awaiting publication. Describe a new course to begin.');
  if (/^(?:cancel|discard|stop)[.!]?$/i.test(text)) {
    state.scheduleChat=null;
    return scheduleReply('Request cancelled. Nothing was published.');
  }
  try {
    if (choice) {
      if (choice.index!==undefined) {
        const option=chat.options[choice.index];
        if (!option) {
          chat.selected=undefined;
          return scheduleReply('Choose one of the listed options, or describe a new time.');
        }
        const {days,workload,evidence,choice:selection,confirmationId,...course}=option;
        chat.selected={course,days,workload,evidence,confirmationId,choice:selection};
      }
      if (!chat.selected) return scheduleReply(chat.options.length
        ? 'Which option should I publish? Reply with the option number.'
        : 'There is no available option yet. Please complete the course details first.');
      if (choice.publish) return await publishChoice(chat);
      if (choice.edit) text=choice.edit;
      else {
        const {course,days,evidence,workload}=chat.selected;
        const proof=evidence ? (evidence.kind==='workbook'?'Teaching history':'Recorded qualification')+
          ' · '+evidence.language+' '+evidence.level+(evidence.limit?' · Teaching limit '+evidence.limit:'') : '';
        const timing=chat.alternatives?'Alternative to '+chat.fields.window+' · Berlin time':'Berlin time';
        const location=/^(online|remote|virtual)$/i.test(course.room)?'':'Room checked against Planbar bookings. Confirm capacity and equipment.';
        return scheduleReply(['**'+course.title+'** · '+days.join('/')+' · '+timing,optionSummary(course),
          proof,workloadSummary(workload).replace(/^ · /,''),location,'Publish this schedule to Dashboard?'].filter(Boolean).join('\n'), {replies:['Confirm and publish','Cancel'],dates:course.dates});
      }
    }
    if (/^(?:do not|don't|never) publish/i.test(text)) {
      chat.selected=undefined;
      chat.options=[];
      return scheduleReply('Nothing was published. Describe a change to get fresh options.');
    }
    if (chat.selected) {
      const {course,days}=chat.selected;
      // Keep explicit constraints. A previous suggestion must not pin an automatically chosen teacher.
      chat.fields={...chat.fields,window:course.time,
        ...(course.dates.length>1?{weekdays:days.map(d=>['Mon','Tue','Wed','Thu','Fri','Sat','Sun'].indexOf(d)+1)}:{})};
    }
    return await offerSchedules(chat,text);
  } catch(error) {
    if (/conflict|overlap|already booked|no longer available/i.test(error.message) && chat.selected) {
      return offerSchedules(chat,'','That option is no longer available. Nothing was published. Please select again.').catch(()=>scheduleReply(error.message));
    }
    scheduleReply(error.message);
  } finally {
    dialog.removeAttribute('aria-busy');
    status.textContent='';
  }
}

let awaitingDetails = false;
let pendingFollowup;
window.routeScheduleMessage = text => {
  const id = text.match(/\b[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}\b/i)?.[0];
  const review = /\b(?:open|review|load|reopen|renew)\b.*\b(?:schedules?|plans?|imports?|record)\b/i;
  if (id || review.test(text)) return () => run(async () => {
    showWorkspace('plan');
    if (id) {
      const record = await apply({action:'get', id});
      if (record.status === 'review') get('plan').hidden = true;
      return 'Record loaded.';
    }
    if (active) render(active);
    else if (imported) { get('review').hidden = false; get('advice').hidden = false; }
    get('plan').querySelector('details').open = true;
    return 'Paste a plan or import ID to open a saved record.';
  });
  if (/\b(?:import|upload|attach)\b.*\b(?:excel|workbook|xlsx)\b/i.test(text)) return () => {
    showWorkspace('picker');
    status.textContent = 'Choose the Excel workbook to check.';
  };
  const choice=decision(text);
  const current=window.DeputatApp.getState().scheduleChat;
  if (choice && (current || dialog.hidden)) return ()=>converse(text,false,choice);
  if (current?.selected && /^(?:confirm)[.!]?$/i.test(text))
    return ()=>converse(text,false,{publish:true});
  const explicitlyNew = /^(?:start (?:a )?new request|new request|start over)\b/i.test(text);
  if (explicitlyNew) return () => run(async () => {
    resetDescription();
    dialog.hidden=true;
    window.DeputatApp.getState().scheduleChat={fields:{},options:[]};
    scheduleReply('What course would you like to schedule?');
    return '';
  });
  const editing = /\b(?:move|shift|reschedule|change|switch|swtich|instead|keep|remains? the same)\b/i.test(text);
  const revising = /\b(?:language|level|[ABC][12]|teacher|room|UE|time)\b/i.test(text) &&
    !/\b(?:move|shift|reschedule)\b/i.test(text);
  if (!dialog.hidden && !get('review').hidden && imported?.origin === 'description' && editing) return () => run(async () => {
    // Use the visible form, including unsaved edits, rather than a stale chat summary.
    const courses = reviewFields.map(field => ({title:reviewCourseTitle(field),
      teacher:field.teacher.value.trim(), room:roomId(field.room.value.trim()), time:field.time.value.trim(),
      ue:field.ue.valueAsNumber, dates:splitDates(field.dates.value)}));
    previousPreview={courses,description:imported.description || 'Course request'};
    previewId=crypto.randomUUID();
    showWorkspace('description');
    return previewRequest(revising ? 'revise' : 'move', text);
  });
  if (!dialog.hidden && !get('description').hidden && previousPreview && pendingFollowup)
    return () => run(() => previewRequest(pendingFollowup.mode, pendingFollowup.message+'\n'+text));
  if (!dialog.hidden && !get('description').hidden && previousPreview && editing)
    return () => run(() => previewRequest(revising ? 'revise' : 'move', text));
  if (!dialog.hidden && !get('review').hidden && /\b(?:issue|conflict|missing|blocked|error|overlap|qualif)\w*/i.test(text)) return () => {
    get('advice').open = true;
    get('advice-question').value = text;
    refreshAdvicePreview();
    status.textContent = 'Check the selected details, then send your question to AI.';
  };
  const continuing = !dialog.hidden && !get('description').hidden && awaitingDetails;
  if (continuing) return () => run(async () => {
    showWorkspace('description');
    get('request').value += '\n' + text;
    return previewRequest('model');
  });
  // All remaining free text goes through the same intent and preview service.
  // Only an explicit lookup result may enter the read-only assistant.
  return () => converse(text,!current);
};

function openBatchLink() {
  const hash = location.hash.slice(1);
  if (hash !== 'batch' && !hash.startsWith('batch?')) return;
  showDialog();
  get('picker').hidden = false;
  get('plan').hidden = false;
  const record = new URLSearchParams(hash.split('?')[1]).get('record');
  if (!record) return;
  run(async () => {
    await apply({action:'get',id:record});
    get('picker').hidden = true;
    return '';
  });
}

window.addEventListener('hashchange', openBatchLink);
void identityReady.then(()=>{if(!window.PlanbarAuth.team || authenticatedUser?.role==='admin')openBatchLink();});

let annualContext;
const annualPanel=get('annual');
function annualInput(parent,label,value='',type='text') {
  const wrapper=element(parent,'label',label+' ');
  wrapper.className='inline-block my-1 mr-3';
  const control=element(wrapper,'input');
  control.type=type;control.value=value;
  return control;
}
function annualSection(parent,rule,original) {
  const box=element(parent,'fieldset');
  element(box,'legend',original ? original.title+' · '+original.section : 'New section');
  if(original) element(box,'p','Baseline dates: '+original.dates.join(', '));
  const fields={};
  for(const [key,label,type] of [
    ['section','Section ID'],['title','Course'],['start','First date','date'],['end','Last date','date'],
    ['weekdays','ISO weekdays (Monday = 1)'],['interval_weeks','Repeat every (weeks)','number'],
    ['teacher','Teacher'],['room','Room'],['time','Time'],['ue','UE per session','number'],
    ['exclude','Excluded dates'],['include','Confirmed exceptions / make-up dates']
  ]) fields[key]=annualInput(box,label,rule[key] ?? '',type || 'text');
  fields.section.readOnly=!!original;
  const skip=annualInput(box,'Confirmed not offered this year','','checkbox');
  skip.checked=rule.active===false;
  return ()=>{
    const r=Object.fromEntries(Object.entries(fields).map(([k,e])=>[k,e.value.trim()]));
    r.weekdays=splitDates(r.weekdays).map(Number);
    r.interval_weeks=Number(r.interval_weeks);r.ue=Number(r.ue);
    r.exclude=splitDates(r.exclude);r.include=splitDates(r.include);
    r.active=!skip.checked;
    return r;
  };
}

get('renew').onclick=()=>run(async()=>{
  const opened=active?.id===get('plan-id').value.trim()?active:null;
  const id=opened?.source?.baseline_id || get('plan-id').value.trim();
  const year=opened?.source?.source_year || Number(get('source-year').value);
  if(!id || !year) throw new Error('Enter a published baseline plan ID and year.');
  const {sections,calendar,existing}=await submit({action:'renew_sections',id,source_year:year});
  annualPanel.replaceChildren();annualPanel.hidden=false;
  element(annualPanel,'h3','Target-year calendar · '+(year+1));
  const start=annualInput(annualPanel,'Term start',calendar?.start,'date');
  const end=annualInput(annualPanel,'Term end',calendar?.end,'date');
  const source=annualInput(annualPanel,'Calendar source and version',calendar?.source);
  const availability=annualInput(annualPanel,'Resource availability source',calendar?.availability_source);
  const closed=annualInput(annualPanel,'Closure dates',calendar?.closed?.join(', '));
  const rulesBox=element(annualPanel,'div'), readRules=[];
  const originals=new Map(sections.map(s=>[s.section,s]));
  for(const r of calendar?.rules || sections) readRules.push(annualSection(rulesBox,{interval_weeks:1,...r},originals.get(r.section)));
  const matches={};
  for(const item of existing.filter(s=>!originals.has(s.section))) {
    const label=element(annualPanel,'label','Existing session '+item.id+' · '+item.title+' · '+item.day+' ');
    const select=element(label,'select');
    element(select,'option','Select matching section if applicable').value='';
    for(const s of sections) element(select,'option',s.section+' · '+s.title).value=s.section;
    element(select,'option','Separate section').value='(separate)';
    select.value=calendar?.existing_matches?.[item.id] || '';
    matches[item.id]=select;
  }
  const addRule=element(annualPanel,'button','Add new section');
  const eventsBox=element(annualPanel,'div'),events=[];
  function addEvent(e={}) {
    const row=element(eventsBox,'div');
    const kind=element(row,'select');kind.setAttribute('aria-label','Unavailable resource type');
    for(const value of ['teacher','room'])element(kind,'option',value==='teacher'?'Teacher absence':'Room closure').value=value;
    kind.value=e.kind || 'teacher';
    const name=annualInput(row,'Resource',e.name);
    const day=annualInput(row,'Unavailable date',e.day,'date');
    const remove=element(row,'button','Remove');remove.onclick=()=>{row.remove();invalidateAnnual();};
    events.push(()=>row.isConnected?{kind:kind.value,name:name.value.trim(),day:day.value}:null);
  }
  for(const e of calendar?.unavailable || [])addEvent(e);
  const add=element(annualPanel,'button','Add absence or room closure');
  const check=element(annualPanel,'button','Preview annual changes');
  const output=element(annualPanel,'div');
  function invalidateAnnual(){annualContext=null;output.replaceChildren();}
  annualPanel.oninput=invalidateAnnual;
  addRule.onclick=()=>{readRules.push(annualSection(rulesBox,{start:start.value,end:end.value,interval_weeks:1},null));invalidateAnnual();};
  add.onclick=()=>{addEvent();invalidateAnnual();};
  const read=()=>({id,source_year:year,calendar:{start:start.value,end:end.value,source:source.value.trim(),
    existing_matches:Object.fromEntries(Object.entries(matches).filter(([,e])=>e.value).map(([id,e])=>[id,e.value])),
    availability_source:availability.value.trim(),closed:splitDates(closed.value),rules:readRules.map(f=>{
      const rule=f();rule.start ||= start.value;rule.end ||= end.value;return rule;
    }),unavailable:events.map(f=>f()).filter(Boolean)}});
  check.onclick=()=>run(async()=>{
    invalidateAnnual();
    const args=read();
    const data=await submit({action:'renew_preview',...args});
    if(JSON.stringify(read())!==JSON.stringify(args)) return 'Calendar changed. Preview again.';
    annualContext={...args,base_version:data.version,digest:data.digest};
    element(output,'p',data.rows.length+' candidate sessions · '+data.existing.length+' already published in the target year · '+data.changes.length+' affected');
    for(const r of data.rows) element(output,'p',[r.section,r.title,(r.effective?.dates || r.dates).join(', '),(r.effective?.ue ?? r.ue[0])+' UE',r.effective?.teacher || r.teacher,roomLabel(r.effective?.room || r.room),r.effective && !r.effective.issues.length ? 'Reviewed' : r.disposition,...(r.effective?.issues || r.renewal_issues)].join(' · '));
    const describe=v=>v ? [v.dates.join(', '),v.teacher,roomLabel(v.room),v.time,v.ue+' UE',...v.issues].join(' · ') : 'No session';
    for(const c of data.changes) element(output,'p',c.section+' · '+describe(c.before)+' → '+describe(c.after));
    for(const s of data.existing)element(output,'p','Already published · '+s.id+' · '+s.start);
    for(const p of data.pinned_issues)element(output,'p',p.session+' · '+p.issues.join(' · '));
    if(!data.published_id){
      const adopt=element(output,'button','Use calendar for review');
      adopt.onclick=()=>run(async()=>{await apply({action:'renew_adopt',...annualContext});annualPanel.hidden=true;return 'Annual review opened.';});
    }
    if((data.published_id && data.changes.length) || data.pinned_issues.length){
      const request=element(output,'button','Send affected sessions to Change');
      request.onclick=()=>run(async()=>{await submit({action:'renew_change',...annualContext});dialog.hidden=true;location.hash='annual-change';return 'Change request saved.';});
    }
    return 'Review the differences and calendar evidence.';
  });
  return 'Confirm this year’s dates, recurrence and resource evidence for each section.';
});

let candidate;
let previousPreview;
let revision = 0;
let previewId = crypto.randomUUID();
const previewKey = 'planbar:open-preview';
function showCandidate(text) {
  get('preview').textContent=text;
  get('accept').hidden=false;
  sessionStorage.setItem(previewKey,JSON.stringify({candidate,text,original:get('request').value}));
}
function invalidate() {
  revision++;
  sessionStorage.removeItem(previewKey);
  candidate = null;
  get('accept').hidden = true;
  get('options').replaceChildren();
}

function addPattern() {
  const block = element(get('patterns'),'fieldset');
  element(block,'legend','Course details');
  for (const [key,label,type] of [
    ['title','Course title, language and level','text'],['start','First date','date'],['end','Last date','date'],
    ['interval_weeks','Repeat every (weeks)','number'],['time','Time (HH:MM-HH:MM)','text'],['ue','UE per session','number'],
    ['teacher','Teacher (if known)','text'],['room','Room or Online','text']
  ]) {
    const wrapper = element(block,'label',label+' ');
    wrapper.className = 'inline-block mr-3';
    const input = element(wrapper,'input');
    input.name = key; input.type = type;
    if (type === 'number') input.min = '1';
    if (key === 'interval_weeks') input.value = '1';
  }
  const days = element(block,'fieldset');
  element(days,'legend','Teaching days');
  ['Mon','Tue','Wed','Thu','Fri','Sat','Sun'].forEach((label,i) => {
    const control = element(element(days,'label',label+' '),'input');
    control.type='checkbox'; control.name='weekday'; control.value=String(i+1);
  });
  const remove = element(block,'button','Remove course');
  remove.type='button';
  remove.onclick=()=>{block.remove();invalidate();};
  invalidate();
}

function manualPatterns() {
  return [...get('patterns').children].map(block=>{
    const pattern = {};
    for (const input of block.querySelectorAll('input:not([type=checkbox])')) {
      pattern[input.name]=input.type==='number' ? input.valueAsNumber : input.value.trim();
    }
    pattern.weekdays=[...block.querySelectorAll(':checked')].map(box=>Number(box.value));
    return pattern;
  });
}

function resetDescription(clearText=true) {
  invalidate();
  previousPreview=null;
  previewId=crypto.randomUUID();
  if(clearText) get('request').value='';
  awaitingDetails=false;
  pendingFollowup=null;
  get('preview').textContent='';
  get('manual').open=false;
  get('patterns').replaceChildren();
  addPattern();
}

get('patterns').oninput=()=>{invalidate();previousPreview=null;get('preview').textContent='';};
get('add-pattern').onclick=addPattern;
const cachedPreview = sessionStorage.getItem(previewKey);
resetDescription(false);
if (cachedPreview && (location.hash==='#schedule-preview' || performance.getEntriesByType('navigation')[0]?.type==='reload')) {
  const saved = JSON.parse(cachedPreview);
  previousPreview=candidate=saved.candidate;
  previewId=candidate.preview_id;
  get('request').value=saved.original;
  showDialog();
  get('description').hidden=false;
  get('picker').hidden=get('plan').hidden=true;
  showCandidate(saved.text);
}

async function previewRequest(mode, followup) {
  invalidate();
  const ticket=revision;
  const original=get('request').value.trim();
  const moving=mode==='move' || mode==='revise';
  const message=moving ? followup : original;
  if (!message && mode!=='manual') throw new Error('Enter a course request or fill in the course details.');
  const body={message};
  if (moving) body.previous=previousPreview.courses;
  if (mode==='revise') body.revise=true;
  if (mode==='manual') body.patterns=manualPatterns();
  const data=await requestPreview(body);
  if(ticket!==revision) return 'Inputs changed. Preview again.';
  awaitingDetails = Boolean(data.question || data.options);
  pendingFollowup = moving && data.question ? {mode,message} : null;
  if(data.question) {
    get('preview').textContent='';
    return data.question;
  }
  if(data.options) {
    get('preview').textContent='';
    showOptions(data, original);
    return data.message || '';
  }
  const lines=data.courses.map(c=>[c.title,c.dates.length+' sessions',c.ue+' UE per session',c.dates.length*c.ue+' UE total',c.teacher||'Teacher needed',roomLabel(c.room)||'Room needed',c.time||'Time needed',c.dates.join(', ')].join(' · '));
  get('preview').textContent=[data.change,...lines,...data.issues,...(data.blockers ?? []), data.dashboard_checked
    ? 'Checked Dashboard bookings and published plans. Confirm availability in review.'
    : 'Confirm the calendar and availability in review.'].filter(Boolean).join('\n');
  const description=moving ? previousPreview.description+'\n'+message : original || 'Manually entered schedule';
  candidate={action:'describe',preview_id:previewId,base_version:0,confirmation_id:crypto.randomUUID(),description,courses:data.courses};
  previousPreview=candidate;
  if (data.blockers?.length) {
    candidate = null;
    return 'Resolve the booking conflicts before continuing.';
  }
  showCandidate(get('preview').textContent);
  return 'Check the proposed sessions before continuing.';
}
async function requestPreview(body) {
  const calendar = body.calendar ?? window.DeputatApp?.schedulingCalendar?.();
  const response = await fetch('/api/schedule/interpret',{
    method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({...body,calendar})
  });
  const data = await response.json();
  if (!response.ok) {
    if (body.conversation && data.fields && window.DeputatApp.getState().scheduleChat) window.DeputatApp.getState().scheduleChat.fields=data.fields;
    if (!body.conversation) get('manual').open = true;
    throw new Error(data.error || 'Could not preview the course.');
  }
  return data;
}

function showOptions(data, description) {
  const list = get('options');
  const conditions = data.conditions;
  element(list, 'h3', `${conditions.language} ${conditions.level} · Schedule options`).className = 'text-lg font-semibold';
  element(list, 'p', `${conditions.start} to ${conditions.end} · ${conditions.frequency} per week · ${conditions.window}`);
  if (conditions.reference) element(list, 'p',
    `Based on ${conditions.reference}: ${conditions.ue} UE and ${conditions.duration} minutes per session.`)
    .className = 'text-sm text-ink-soft break-words';
  if (data.dashboard_checked) element(list, 'p', 'Checked Dashboard bookings and published plans. Confirm room and teaching availability before publishing.')
    .className = 'text-sm text-ink-soft';
  else element(list, 'p', 'Dashboard bookings were unavailable. Check the calendar before confirming.');
  for (const option of data.options) {
    const course = option.courses[0];
    const section = element(list, 'section');
    section.className = 'space-y-1 rounded border border-paper-3 p-3 break-words';
    element(section, 'h4', `${option.days.join(' / ')} · ${course.time}`).className = 'font-semibold';
    element(section, 'p', `${option.session_count} sessions · ${course.ue} UE per session · ${option.total_ue} UE total`);
    if (course.room) element(section, 'p', 'Room: ' + roomLabel(course.room));
    if (course.teacher) element(section, 'p', 'Teacher: ' + course.teacher);
    for (const blocker of option.blockers) element(section, 'p', blocker).className = 'text-sm font-medium';
    const dates = element(section, 'details');
    element(dates, 'summary', 'View session dates');
    element(dates, 'p', course.dates.join(', ')).className = 'text-sm break-words';
    const review = element(section, 'button', 'Review this option');
    review.type = 'button';
    const selected = {action:'describe',preview_id:previewId,base_version:0,
      confirmation_id:crypto.randomUUID(),description,courses:option.courses};
    review.onclick = () => run(() => savePreviewForReview(selected));
  }
}

async function savePreviewForReview(selected) {
  const checked = await requestPreview({message:'',previous:selected.courses,verify:true});
  if (checked.blockers?.length) throw new Error(checked.blockers[0]);
  await apply(selected);
  resetDescription();
  get('description').hidden = true;
  return 'Review the proposed schedule and confirm the source.';
}

get('manual-preview').onclick=()=>run(()=>previewRequest('manual'));
get('accept').onclick=()=>run(async()=>{
  if (!candidate) return 'Preview the request first.';
  return savePreviewForReview(candidate);
});
