// Mounted only for the signed-in teacher. All dates and wall times use Europe/Berlin.
const days = ['Monday','Tuesday','Wednesday','Thursday','Friday','Saturday','Sunday'];
const openHoursHint='You can be assigned a class on any day, except during existing classes or time off.';
let editor;
const text = (parent,tag,value,cls='')=>{
  const el=document.createElement(tag);
  el.textContent=value;
  el.className=cls;
  parent.append(el);
  return el;
};

// Keep the two editors independent. A render may replace the page while an edit is in progress.
window.allowCalendarNavigation = view=>{
  if(!editor?.form.isConnected || editor.view===view)return true;
  if(editor.saving || editor.sending)return false;
  if(editor.dirty && !confirm('Discard your unsaved changes?'))return false;
  editor=null;
  return true;
};
window.addEventListener('beforeunload',event=>{
  if(editor?.form.isConnected && (editor.dirty || editor.saving || editor.sending)){
    event.preventDefault();
    event.returnValue='';
  }
});

window.mountAvailability = (root,api,view,openChange,showConflicts)=>{
  if (!root || window.PlanbarAuth?.user?.role!=='teacher') return;
  const teacher=window.PlanbarAuth.user;
  const settings=view==='settings';
  if(editor?.teacher===teacher.id && editor.view===view && (editor.dirty || editor.saving || editor.sending)){
    root.append(editor.form);
    return;
  }
  const form=document.createElement('form');
  root.append(form);
  const local=editor={teacher:teacher.id,view,form,dirty:false,saving:false,sending:false};
  form.className=settings?'profile-form':'';
  form.innerHTML=`
    <div class="av-heading"><div>${settings?'<h1 class="serif text-3xl">Profile</h1>':'<p class="av-owner"></p>'}</div>
      <button type="button" class="av-secondary" data-reload>Reload</button></div>
    ${settings?'<aside data-profile></aside>':''}
    <div class="av-main">
      <fieldset disabled>
        ${settings?`<section class="av-overview">
          <div class="av-heading"><h2>Teaching availability</h2><button class="av-primary" type="button" data-plan>Plan hours</button></div>
          <p>Choose when you can teach new classes or cover for others. Times are in Berlin time. Published classes stay on your timetable.</p>
          <div data-current></div><div data-future></div>
          <p>For individual dates or sick leave, go to <button class="av-link" type="button" data-time-off>Change → Time off</button>.</p>
        </section>
        <section hidden data-edit-hours>
          <div class="av-heading"><h2 data-edit-title>Plan teaching hours</h2><button class="av-link" type="button" data-discard>Cancel</button></div>
          <div class="av-dates"><label>Effective from<input type="date" data-effective required></label>
            <label>Through (optional)<input type="date" data-through max="9999-12-31"></label></div>
          <p data-until></p>
          <label class="av-mode">Weekly availability
            <select data-mode><option value="open">No weekly limits</option><option value="limited">Selected hours only</option><option value="closed">Unavailable every day</option></select>
          </label>
          <p data-hint></p><div data-week></div>
        </section>`:
        `<section><div class="av-heading"><h2>Time off</h2><button type="button" data-add class="av-secondary">Add leave</button></div>
          <p>Save time off to block new classes and cover requests. Review any affected classes below and submit a change request.</p>
          <div data-leave></div>
        </section>`}
      </fieldset>
      <section hidden data-preview></section>
      <div class="av-footer"><span role="status" aria-live="polite">Loading…</span>
        <button class="av-primary" type="submit" disabled>${settings?'Review changes':'Save time off'}</button></div>
      <div data-conflicts aria-live="polite"></div>
    </div>`;
  const el=selector=>form.querySelector(selector);
  if(!settings)el('.av-owner').textContent=teacher.name+' · Berlin time · All semesters';
  const save=el('[type=submit]'), status=el('[role=status]'), mode=el('[data-mode]');
  const week=el('[data-week]'), leave=el('[data-leave]'), conflicts=el('[data-conflicts]');
  const effective=el('[data-effective]'), through=el('[data-through]'), reload=el('[data-reload]'), fields=el('fieldset');
  const preview=el('[data-preview]'), editBox=el('[data-edit-hours]');
  let version, periods=[], absences=[], calendar, today, refreshId=0, review=null;
  function dropPreview(){
    preview.hidden=true;
    preview.replaceChildren();
    review=null;
    if(settings)save.textContent='Review changes';
  }
  if(settings)save.hidden=true;
  function dirty(){
    dropPreview();
    local.dirty=true;
    save.disabled=false;
    status.textContent='Unsaved changes';
    if(settings)el('.av-overview').querySelectorAll('button').forEach(button=>button.disabled=true);
    conflicts.querySelectorAll('button,select').forEach(control=>control.disabled=true);
    status.className='';
  }
  function report(error){
    status.textContent=error.message;
    status.className='av-error';
    save.disabled=!local.dirty;
  }
  function action(parent,label,handler,aria){
    const button=text(parent,'button',label,'av-link');
    button.type='button';
    if(aria)button.setAttribute('aria-label',aria);
    button.onclick=handler;
    return button;
  }
  function control(parent,title,type,record,key,aria){
    const label=text(parent,'label',title);
    const input=document.createElement('input');
    input.type=type;
    input.setAttribute('aria-label',aria);
    input.value=record[key] || '';
    input.required=true;
    input.oninput=()=>{record[key]=input.value;dirty();};
    label.append(input);
    return input;
  }
  function drawWeek(){
    week.replaceChildren();
    el('[data-hint]').textContent={
      limited:'Choose at least one teaching period. Unchecked days are unavailable.',
      open:openHoursHint,
      closed:'No new classes or cover requests during this period. Published classes remain assigned.'
    }[mode.value];
    if(mode.value!=='limited')return;
    days.forEach((name,index)=>{
      const day=index+1;
      const row=text(week,'div','','av-day');
      const list=periods.filter(slot=>slot.day===day);
      const label=text(row,'label','','av-day-name');
      const toggle=document.createElement('input');
      toggle.type='checkbox';toggle.checked=Boolean(list.length);
      label.append(toggle,' '+name);
      const group=text(row,'div','','av-times');
      function addPeriod(){
        const last=list.at(-1);
        const start=last ? (last.end<'13:00'?'13:00':last.end) : '09:00';
        periods.push({day,start,end:!last?'12:00':start<'17:00'?'17:00':'23:59'});
        dirty();drawWeek();
        week.querySelectorAll('[data-day="'+day+'"] input[type=time]')[list.length*2]?.focus();
      }
      toggle.onchange=()=>{
        if(toggle.checked) return addPeriod();
        periods=periods.filter(slot=>slot.day!==day);
        dirty();drawWeek();week.querySelectorAll('input[type=checkbox]')[index].focus();
      };
      row.dataset.day=day;
      if(!list.length) text(group,'span','Unavailable','av-muted');
      list.forEach((slot,i)=>{
        const range=text(group,'div','','av-range');
        control(range,'','time',slot,'start',name+' start '+(i+1));
        text(range,'span','–');
        control(range,'','time',slot,'end',name+' end '+(i+1));
        action(range,'Remove',()=>{
          periods=periods.filter(item=>item!==slot);
          dirty();drawWeek();week.querySelectorAll('input[type=checkbox]')[index].focus();
        },'Remove '+name+' period '+(i+1));
      });
      if(list.length)action(group,'+ Add period',addPeriod,'Add '+name+' period');
    });
  }
  function describe(slots){
    if(slots===null)return 'No fixed weekly limits';
    if(!slots.length)return 'Unavailable every day';
    return slots.map(s=>days[s.day-1].slice(0,3)+' '+s.start+'–'+s.end).join(' · ');
  }
  function ruleOn(day,source=calendar){
    return source.changes.filter(r=>r.effective<=day && (!r.through || day<=r.through)).at(-1) || source;
  }
  function dayAfter(date){
    const d=new Date(date+'T00:00:00Z');
    d.setUTCDate(d.getUTCDate()+1);
    return d.toISOString().slice(0,10);
  }
  function showReturn(parent,rule,source=calendar){
    if(!rule.through || rule.through==='9999-12-31')return;
    const day=dayAfter(rule.through);
    text(parent,'p','From '+day+' · '+describe(ruleOn(day,source).weekly));
  }
  function drawProfile(data){
    const panel=el('[data-profile]');
    const selected=Number(panel.querySelector('select')?.value || today.slice(0,4));
    panel.replaceChildren();
    const card=text(panel,'section','','av-person');
    text(card,'div',data.name.split(/ +/).map(x=>x[0]).slice(0,2).join('').toUpperCase(),'av-initials');
    text(card,'h2',data.name);
    text(card,'p','Teacher · Username '+teacher.id);
    text(card,'h3','Teaching levels');
    const entries=Object.entries(data.levels);
    if(!entries.length)text(card,'p','No verified teaching levels on file.');
    for(const [language,level] of entries){
      const line=text(card,'div','','av-heading');
      text(line,'span',language);
      text(line,'strong',level?'Up to '+level:'Not enabled');
    }
    text(card,'p','Contact your administrator to correct your name or teaching levels.');
    const workload=text(panel,'section','','av-workload');
    const heading=text(workload,'div','','av-heading');
    text(heading,'h2','Annual hours');
    const years=text(heading,'select','');
    years.setAttribute('aria-label','Workload year');
    for(const y of data.years)text(years,'option',String(y.year)).value=String(y.year);
    years.value=String(data.years.some(y=>y.year===selected)?selected:today.slice(0,4));
    const numbers=text(workload,'div','');
    years.onchange=()=>{
      const y=data.years.find(item=>item.year===Number(years.value));
      numbers.replaceChildren();
      for(const [key,caption] of [['target','Target'],['planned','Planned'],['actual','Actual']]){
        const line=text(numbers,'div','','av-heading');
        text(line,'span',caption);
        text(line,'strong',y[key]+' UE');
      }
    };
    years.onchange();
    text(workload,'p','All semesters · 1 UE = 45 minutes');
  }
  function explainDate(){
    through.min=effective.value;
    const next=calendar.changes.find(r=>r.effective>effective.value);
    const last=through.value;
    el('[data-until]').textContent=last?'Includes the end date. The previous hours then resume unless another rule applies.':
      next?'The next saved hours start on '+next.effective+(next.through?' and end on '+next.through:'')+'.':'Leave the end date blank to continue across semesters.';
  }
  function editDate(day){
    const rule=ruleOn(day);
    effective.value=day;
    through.value=rule.through || '';
    mode.value=rule.weekly===null?'open':rule.weekly.length?'limited':'closed';
    periods=(rule.weekly || []).map(s=>({...s}));
    drawWeek();
    explainDate();
  }
  function beginEdit(day,existing){
    editBox.hidden=false;effective.required=true;
    editBox.querySelectorAll('input,select').forEach(input=>input.disabled=false);
    save.hidden=false;
    effective.disabled=existing;
    el('[data-edit-title]').textContent=existing?'Edit scheduled hours':'Plan teaching hours';
    editDate(day);
    status.textContent='';
    editBox.scrollIntoView({block:'center'});
    (existing?mode:effective).focus({preventScroll:true});
  }
  function drawRules(){
    effective.min=today;effective.max='9999-12-31';
    editBox.hidden=true;
    editBox.querySelectorAll('input,select').forEach(input=>input.disabled=true);
    effective.required=false;
    save.hidden=true;
    const current=el('[data-current]'),future=el('[data-future]');
    current.replaceChildren();future.replaceChildren();
    const active=ruleOn(today);
    const label=text(current,'div','','av-heading');
    text(label,'h3','Current hours');
    action(label,'Edit',()=>beginEdit(today,false),'Edit current hours');
    text(current,'div',describe(active.weekly),'av-summary');
    if(active.weekly===null)text(current,'p',openHoursHint);
    if(active.through){
      text(current,'p','Through '+active.through);
      showReturn(current,active);
    }
    const upcoming=calendar.changes.filter(r=>r.effective>today);
    text(future,'h3','Upcoming changes');
    if(!upcoming.length && !active.through)text(future,'p','No future changes scheduled.');
    if(!upcoming.length && active.through)text(future,'p','No other changes scheduled.');
    for(const rule of upcoming){
      const row=text(future,'div','','av-rule');
      const heading=text(row,'div','','av-heading');
      text(heading,'strong',rule.effective+(rule.through?' – '+rule.through:''));
      const buttons=text(heading,'div','');
      action(buttons,'Edit',()=>beginEdit(rule.effective,true),'Edit hours from '+rule.effective);
      action(buttons,'Remove',()=>{
        editBox.hidden=true;
        dirty();
        void checkEdit({remove:rule.effective});
      },'Remove hours change on '+rule.effective);
      text(row,'div',describe(rule.weekly));
      showReturn(row,rule);
    }
    el('.av-overview').querySelectorAll('button').forEach(button=>button.disabled=false);
  }
  function cancelEdit(){
    dropPreview();
    local.dirty=false;
    save.disabled=true;
    status.textContent='';
    drawRules();
    conflicts.querySelectorAll('button').forEach(b=>b.disabled=false);
  }
  async function checkEdit(edit){
    if(local.saving || local.sending)return;
    ++refreshId;
    local.saving=true;fields.disabled=true;save.disabled=true;reload.disabled=true;
    status.textContent='Checking published classes…';
    try{
      const data=await api({action:'get_availability',id:teacher.id,base_version:version,availability:edit});
      if(!data.hours_review)throw Error('Reload Planbar to review these hours.');
      const changed=data.conflicts.filter(c=>c.new_conflict);
      preview.replaceChildren();
      preview.hidden=false;
      text(preview,'h2',edit.remove?'Remove change on '+edit.remove:'Review teaching hours');
      const rule=ruleOn(edit.effective || edit.remove,data.availability);
      text(preview,'p','From '+(edit.effective || edit.remove)+(rule.through?' through '+rule.through:'')+' · '+describe(rule.weekly));
      showReturn(preview,rule,data.availability);
      if(edit.weekly!==undefined && !effective.disabled && calendar.changes.some(r=>r.effective===edit.effective))
        text(preview,'p','This replaces the rule starting on '+edit.effective+'.');
      text(preview,'strong',changed.length?changed.length+(changed.length===1?' published class falls':' published classes fall')+' outside the new hours':'No new conflicts with published classes');
      for(const c of changed)text(preview,'p',c.start.slice(0,10)+' · '+c.start.slice(11,16)+'–'+c.end.slice(11,16)+' · '+c.course+' · '+window.DeputatApp.roomLabel(c.room));
      text(preview,'p','Saving affects new assignments only. Use Change to resolve existing classes.');
      if(edit.remove)action(preview,'Keep scheduled hours',cancelEdit);
      review={edit,key:data.hours_review};
      save.hidden=false;save.disabled=false;
      save.textContent=edit.remove?'Confirm removal':'Save teaching hours';
      status.textContent='Review before saving.';
      status.className='';
      preview.scrollIntoView({block:'center'});
    }catch(error){
      if(edit.remove)cancelEdit();
      report(error);
    }finally{local.saving=false;fields.disabled=false;reload.disabled=false;}
  }
  function drawLeave(){
    leave.replaceChildren();
    if(!absences.length)text(leave,'p','No leave recorded.','av-empty');
    absences.forEach((item,i)=>{
      const id=i+1;
      const row=text(leave,'div','','av-absence');
      const header=text(row,'div','','av-heading');
      const label=text(header,'label','','av-mode');
      const all=document.createElement('input');
      all.type='checkbox';all.checked=item.start==null;
      all.setAttribute('aria-label','All day '+id);
      label.append(all,' All day');
      action(header,'Remove',()=>{
        absences.splice(i,1);dirty();drawLeave();el('[data-add]').focus();
      },'Remove leave '+id);
      const dates=text(row,'div','','av-dates');
      const first=control(dates,'From','date',item,'first','Leave from '+id);
      const last=control(dates,'Through','date',item,'last','Leave through '+id);
      first.addEventListener('change',()=>{
        if(!item.last || item.last<item.first) last.value=item.last=item.first;
      });
      if(!all.checked){
        control(dates,'Start time','time',item,'start','Leave start '+id);
        control(dates,'End time','time',item,'end','Leave end '+id);
      }
      all.onchange=()=>{
        item.start=all.checked?null:'09:00';item.end=all.checked?null:'12:00';
        dirty();drawLeave();leave.querySelectorAll('input[type=checkbox]')[i].focus();
      };
    });
  }
  function drawConflicts(items){
    conflicts.replaceChildren();
    if(settings)items=items.filter(item=>item.reasons.includes('hours'));
    if(!items.length){
      if(!settings)text(conflicts,'p','No published classes conflict with your saved hours or time off.');
      return;
    }
    const box=text(conflicts,'section','','av-warning');
    text(box,'h2',(settings?'Published classes outside your teaching hours':'Affected published classes')+' ('+items.length+')');
    text(box,'p','Your timetable stays unchanged until an administrator approves a request. Cover also requires the substitute to accept.');
    if(settings){
      action(box,'Review in Change',showConflicts).className='av-secondary';
      return;
    }
    const ready=items.filter(i=>!i.pending);
    const review=async selected=>{
      if(local.sending || local.saving || local.dirty)return;
      try{await openChange(selected);}
      catch(error){report(error);}
    };
    if(ready.length>1)action(box,'Review all '+ready.length+' unresolved classes',()=>review(ready)).className='av-secondary';
    for(const item of items){
      const row=text(box,'div','','av-cover');
      const when=item.start.slice(0,10)+' · '+item.start.slice(11,16)+'–'+item.end.slice(11,16);
      text(row,'strong',item.course);
      text(row,'p',item.reasons.map(reason=>reason==='leave'?'Time off':'Outside weekly hours').join(' · '));
      text(row,'div',when+' · '+window.DeputatApp.roomLabel(item.room)+' · '+item.ue+' UE');
      if(item.pending){
        text(row,'p',item.pending==='pending_substitute'?'Awaiting substitute':'Awaiting administrator approval');
        continue;
      }
      const controls=text(row,'div','','av-cover-controls');
      if(item.substitutes.length){
        const select=text(controls,'select','');
        select.setAttribute('aria-label','Available substitute for '+item.course+' on '+when);
        for(const candidate of item.substitutes)text(select,'option',candidate.name).value=candidate.id;
        const keys=new Map();
        const send=action(controls,'Request cover',async()=>{
          if(local.sending || local.saving || local.dirty)return;
          local.sending=true;
          fields.disabled=true;
          reload.disabled=true;
          const id=select.value;
          if(!keys.has(id))keys.set(id,crypto.randomUUID());
          conflicts.querySelectorAll('button,select').forEach(c=>c.disabled=true);
          feedback.textContent='Sending request…';
          try{
            const reply=await api({action:'ticket_create',ticket:{key:keys.get(id),kind:'substitute',
              reason:'Schedule conflict',sessions:[{plan:item.plan,session:item.session,
              expected_start:item.start,expected_teacher:teacher.id,teacher:id}]}});
            item.pending=reply.status;
            controls.remove();
            feedback.className='';
            feedback.textContent='Request sent to '+select.selectedOptions[0].textContent+'. Awaiting substitute.';
          }catch(error){
            feedback.textContent=error.message;
            feedback.className='av-error';
            send.disabled=false;select.disabled=false;
          }finally{
            local.sending=false;
            fields.disabled=false;
            reload.disabled=false;
            conflicts.querySelectorAll('button,select').forEach(c=>c.disabled=false);
            if(item.pending)void window.refreshCover();
          }
        });
        send.className='av-primary';
        const feedback=text(row,'div','');
        feedback.setAttribute('role','status');
      }else{
        text(controls,'span','No qualified substitute is available at this time.','av-muted-cover');
      }
      action(controls,'Request change',()=>review([item]));
    }
  }
  window.refreshCover=async()=>{
    if(editor!==local || !form.isConnected || local.dirty || local.saving || local.sending || version===undefined)return;
    const seq=++refreshId;
    try{
      const data=await api({action:'get_availability',id:teacher.id});
      if(seq!==refreshId || editor!==local || local.dirty || local.saving || local.sending)return;
      if(data.version!==version || data.today!==today)display(data);
      else {if(settings)drawProfile(data.profile);drawConflicts(data.conflicts);}
    }catch(error){if(editor===local)report(error);}
  };
  function display(data,saved){
    ++refreshId;
    if(editor!==local || teacher.id!==data.teacher)return;
    version=data.version;
    today=data.today;
    calendar=data.availability;
    dropPreview();
    if(settings){drawProfile(data.profile);drawRules();}
    else{
      absences=calendar.leave.map(a=>({...a}));
      drawLeave();
    }
    drawConflicts(data.conflicts);
    fields.disabled=false;
    local.dirty=false;save.disabled=true;
    status.className='';
    status.textContent=!saved?'':settings?(saved.remove?'Scheduled change removed.':'Teaching hours saved from '+saved.effective+'.'):
      'Time off saved. Published classes have not changed.';
  }
  async function load(){
    if(local.sending || local.saving || (local.dirty && !confirm('Discard unsaved changes?')))return;
    ++refreshId;
    reload.disabled=true;
    fields.disabled=true;save.disabled=true;
    conflicts.replaceChildren();
    try{display(await api({action:'get_availability',id:teacher.id}));}
    catch(error){report(error);fields.disabled=version===undefined;}
    finally{reload.disabled=false;}
  }
  if(settings){
    el('[data-plan]').onclick=()=>{
      const current=ruleOn(today);
      beginEdit(dayAfter(current.through && current.through<'9999-12-31'?current.through:today),false);
    };
    el('[data-discard]').onclick=cancelEdit;
    el('[data-time-off]').onclick=showConflicts;
    mode.onchange=()=>{dirty();drawWeek();};
    through.oninput=()=>{dirty();explainDate();};
    effective.oninput=()=>{
      if(!local.dirty && effective.value)editDate(effective.value);
      dirty();
      explainDate();
    };
  }else{
    el('[data-add]').onclick=()=>{
      absences.push({first:'',last:'',start:null,end:null});
      dirty();drawLeave();leave.querySelectorAll('input[type=date]')[2*(absences.length-1)].focus();
    };
  }
  reload.onclick=load;
  async function persist(edit){
    if(local.saving || local.sending)return;
    ++refreshId;
    local.saving=true;save.disabled=true;fields.disabled=true;reload.disabled=true;
    status.textContent='Saving…';
    try{
      const data=await api({action:'save_availability',id:teacher.id,base_version:version,availability:edit,
        ...(review?{hours_review:review.key}:{})});
      display(data,edit);
      if(form.isConnected && conflicts.querySelector('section'))conflicts.scrollIntoView({block:'center'});
    }catch(error){
      if(settings){if(edit.remove)cancelEdit();else dropPreview();}
      report(error);
    }
    finally{local.saving=false;fields.disabled=false;reload.disabled=false;}
  }
  form.onsubmit=event=>{
    event.preventDefault();
    if(!local.dirty)return;
    if(!settings)return void persist({scope:'leave',leave:absences});
    if(review)return void persist(review.edit);
    if(mode.value==='limited' && periods.some(p=>p.start>=p.end))return report(Error('Each period must end after it starts.'));
    if(mode.value==='limited' && !periods.length)return report(Error('Select a weekday and at least one time period.'));
    const weekly=mode.value==='limited'?periods:mode.value==='closed'?[]:null;
    void checkEdit({effective:effective.value,through:through.value || null,weekly});
  };
  void load();
};
