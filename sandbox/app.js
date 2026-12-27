const $ = id => document.getElementById(id);
const clone = x => structuredClone(x);
const makeTicket = (title,body,category='Payment',workspaceId='team-a',priority='urgent')=>({title,body,category,workspaceId,priority});
const same = (ws='team-a')=>makeTicket('Payment gateway failure','Checkout payment gateway returns timeout error','Payment',ws);
const control=()=>[same(),same(),same()];
const presets={
  outage:{workspace:'team-a',fault:'none',requireApproval:false,ignoreFilters:false,tickets:control(),help:'Three matching urgent payment reports should corroborate a signal and a simulated incident.'},
  unrelated:{workspace:'team-a',fault:'none',requireApproval:false,ignoreFilters:false,tickets:[makeTicket('Payment gateway failure','Checkout request times out'),makeTicket('Change mailing address','New postal code required','Profile','team-a','normal'),makeTicket('Export PDF report','Download formatted statement','Reports','team-a','normal')],help:'Independent reports should not be turned into a recurring incident.'},
  approval:{workspace:'team-a',fault:'none',requireApproval:true,ignoreFilters:false,tickets:control(),help:'The risk score may cross the threshold, but escalation must wait for human approval.'},
  workspace:{workspace:'signaldesk',fault:'none',requireApproval:false,ignoreFilters:true,tickets:[same('signaldesk'),same('team-b'),same('team-b')],help:'Even when the simulated datastore ignores its filter, foreign tickets must not become evidence.'},
  denial:{workspace:'team-a',fault:'none',requireApproval:false,ignoreFilters:false,tickets:[makeTicket('Payment gateway failed','Payment gateway failed after checkout'),makeTicket('Payment gateway not failed','Payment gateway not failed after checkout'),makeTicket('Payment gateway not failed','Payment gateway not failed after checkout')],help:'Two reports explicitly deny the fault. They must not corroborate the trigger.'},
  failedSignal:{workspace:'team-a',fault:'failedSignal',requireApproval:false,ignoreFilters:false,tickets:control(),help:'The signal tool returns a failed workflow job ID instead of a confirmed record.'},
  phantomIncident:{workspace:'team-a',fault:'phantomIncident',requireApproval:false,ignoreFilters:false,tickets:control(),help:'The incident tool reports completion but the record does not exist. Escalation should not be reported as successful.'},
};
let last=null,showAll=false,busy=false;
const ticketInputs={title:'.ticket-title',body:'.ticket-body',category:'.ticket-category',workspaceId:'.ticket-workspace',priority:'.ticket-priority'};
function el(tag,text,className){const x=document.createElement(tag);if(text!==undefined)x.textContent=text;if(className)x.className=className;return x;}
function refreshTickets(){
  const children=[...$('tickets').children];$('ticket-count').textContent='('+children.length+')';
  children.forEach((node,i)=>{
    node.querySelector('.ticket-label').textContent='Ticket '+String.fromCharCode(65+i);
    node.querySelector('.trigger').textContent=i===0?'Trigger':'';
    node.querySelector('.remove').disabled=children.length===1||busy;
  });
  $('add-ticket').disabled=children.length>=8||busy;
}
function addTicket(ticket) {
  const node=$('ticket-template').content.firstElementChild.cloneNode(true);
  for(const [key,q] of Object.entries(ticketInputs))node.querySelector(q).value=ticket[key]||'';
  node.querySelector('.remove').addEventListener('click',()=>{node.remove();refreshTickets();markDirty();});
  $('tickets').append(node);refreshTickets();
}
function markDirty(){if(last && !busy)$('run-status').textContent='Inputs changed · run again to update the results';}
function loadPreset(){
  const v=clone(presets[$('preset').value]);
  $('workspace').value=v.workspace;
  $('fault').value=v.fault;$('approval').checked=v.requireApproval;$('ignore').checked=v.ignoreFilters;
  $('scenario-help').textContent=v.help;
  $('tickets').replaceChildren();
  v.tickets.forEach(addTicket);refreshTickets();markDirty();$('error').hidden=true;
}
function input(){
  const tickets=[...$('tickets').children].map(node=>Object.fromEntries(Object.entries(ticketInputs).map(([key,q])=>[key,node.querySelector(q).value])));
  return {workspace:$('workspace').value,fault:$('fault').value,requireApproval:$('approval').checked,ignoreFilters:$('ignore').checked,tickets};
}
function setBusy(value){
  busy=value;$('run').disabled=value;$('run').textContent=value?'Running detector…':'Run detection →';
  for(const node of document.querySelectorAll('.inputs input,.inputs textarea,.inputs select,#load-preset'))node.disabled=value;
  refreshTickets();
}
function number(value,unit=''){return value===null||value===undefined?'—':String(value)+unit;}
const highlight=new Set(['load_ticket','load_candidates','evidence_excluded','workspace_rejected','insufficient_candidates','cluster_too_small','similarity_check','cluster_accepted','create_signal_invoked','create_signal_response','escalation_check','escalation_pending_approval','incident_created','detection_complete','detection_fatal_error','escalation_skipped']);
function renderTrace(){
  const target=$('trace');target.replaceChildren();
  if(!last)return;
  const trace=showAll?last.fullTrace:last.fullTrace.filter(e=>highlight.has(e.stage));
  const events=trace.length?trace:last.fullTrace;
  for(const step of events){
    const li=el('li',undefined,step.level==='error'||step.stage==='detection_fatal_error'?'error-event':/pending|rejected|excluded|small|insufficient/.test(step.stage)?'warn-event':'');
    const detail=el('details'),summary=el('summary',step.stage);detail.append(summary,el('pre',JSON.stringify(step,null,2)));li.append(detail);target.append(li);
  }
  $('toggle-trace').textContent=showAll?'Show key events':'Show all events';
  $('toggle-trace').setAttribute('aria-pressed',String(showAll));
}
function render(result){
  last=result;showAll=false;
  $('empty').hidden=true;$('result-content').hidden=false;$('export').disabled=false;
  $('run-status').textContent='Completed · '+result.elapsedMs+' ms local process time · '+result.fullTrace.length+' trace events';
  $('signal-stat').textContent=result.actual.signal?'Created':'Not created';
  $('incident-stat').textContent=result.actual.incident?'Created':'Not created';
  $('risk-stat').textContent=result.risk==null?'—':number(result.risk,'/10');
  $('confidence-stat').textContent=number(result.confidence,'%');
  const fatal=result.fullTrace.find(e=>e.stage==='detection_fatal_error');
  const approval=result.fullTrace.some(e=>e.stage==='escalation_pending_approval');
  const decision=document.querySelector('.decision');
  decision.className='decision'+(fatal?' failure':approval||!result.actual.incident?' warn':'');
  if(fatal){$('decision-title').textContent='Tool or persistence failure';$('decision-summary').textContent=fatal.error||'The detector reported an error; inspect the trace.';}
  else if(approval){$('decision-title').textContent='Escalation deferred';$('decision-summary').textContent='A signal was created in memory. Incident escalation is waiting for manager approval; no incident tool was invoked.';}
  else if(result.actual.incident){$('decision-title').textContent='Recurring issue escalated';$('decision-summary').textContent=result.cluster?.root_cause_summary||'Signal and incident were confirmed in the simulated datastore.';}
  else if(result.actual.signal){$('decision-title').textContent='Signal without incident';$('decision-summary').textContent=result.logs.at(-2)||'Review the evidence and escalation check in the trace.';}
  else{$('decision-title').textContent='No corroborated incident';$('decision-summary').textContent=result.logs.at(-1)||'Insufficient evidence for escalation.';}
  $('evidence').textContent='Signal evidence: '+(result.signalTicketIds.length?result.signalTicketIds.map(x=>x.toUpperCase()).join(' · '):'none requested');
  const pairs=$('pairs');pairs.replaceChildren();
  for(const item of result.pairScores){
    const row=el('div',undefined,'pair'),bar=el('progress',undefined,'meter');bar.max=1;bar.value=item.score;bar.setAttribute('aria-label',item.pair+' similarity');
    row.append(el('span',item.pair.toUpperCase()),bar,el('strong',Math.round(item.score*100)+'%'));pairs.append(row);
  }
  if(!pairs.children.length)pairs.append(el('p','At least two input tickets are required for pairwise similarity.','muted'));
  const toolList=$('tools');toolList.replaceChildren();
  for(const call of result.toolCalls){
    const details=el('details',undefined,'tool');details.append(el('summary',call.name+'() · simulated request'),el('pre',JSON.stringify(call.input,null,2)));toolList.append(details);
  }
  if(!toolList.children.length)toolList.append(el('p','No datastore mutation tools invoked.','muted'));
  $('raw').textContent=JSON.stringify({actual:result.actual,simulatedRecords:{signals:result.signals,incidents:result.incidents},toolCounts:result.toolCounts,queries:result.queries,thresholds:result.config,sourceSha256:result.sourceSha256,configSha256:result.configSha256,scope:result.scope},null,2);
  renderTrace();
}
$('preset').addEventListener('change',loadPreset);$('load-preset').addEventListener('click',loadPreset);
$('add-ticket').addEventListener('click',()=>{addTicket(makeTicket('','','Payment',$('workspace').value,'normal'));markDirty();});
document.querySelector('.inputs').addEventListener('input',markDirty);
$('toggle-trace').addEventListener('click',()=>{showAll=!showAll;renderTrace();});
$('export').addEventListener('click',()=>{
  if(!last)return;
  const blob=new Blob([JSON.stringify(last,null,2)],{type:'application/json'});
  const url=URL.createObjectURL(blob),a=el('a');a.href=url;a.download='signaldesk-sandbox-trace.json';a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);
});
$('run').addEventListener('click',async ()=>{
  $('error').hidden=true;
  const invalid=[...$('tickets').querySelectorAll('input,textarea')].find(x=>!x.value.trim());
  if(invalid){$('error').textContent='Every ticket needs a title, description and category.';$('error').hidden=false;invalid.focus();return;}
  const payload=input();setBusy(true);$('run-status').textContent='Running local detector…';
  try{
    const response=await fetch('/api/detect',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)});
    const result=await response.json();
    if(!response.ok)throw new Error(result.error||'Local sandbox request failed.');
    render(result);
  }catch(e){$('error').textContent=e.message;$('error').hidden=false;$('run-status').textContent='Run failed. Previous results, if any, remain below.';}
  finally{setBusy(false);}
});
loadPreset();
