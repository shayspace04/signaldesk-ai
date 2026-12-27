/*
 * Offline SignalDesk detection evaluation.
 * Run from repository root: node /path/to/SignalDesk_Eval.mjs .
 * Node >= 24 required for registerHooks. No npm install, tokens, or network.
 * Imports the real source at the target path; the Lemma SDK,
 * notification/refresh callbacks and unused React hooks are isolated test doubles.
 */
import { registerHooks } from 'node:module';
import { pathToFileURL } from 'node:url';
import { resolve } from 'node:path';
import { createHash } from 'node:crypto';
import { readFileSync } from 'node:fs';
const root = resolve(process.argv[2] || '.');
const source = resolve(root, 'src/lib/aiDetectionEngine.js');
const config = resolve(root, 'src/lib/aiDetectionConfig.js');
const sha = p => createHash('sha256').update(readFileSync(p)).digest('hex');
const mock = code => ({url:'data:text/javascript,'+encodeURIComponent(code),shortCircuit:true});
const storage = new Map();
globalThis.localStorage = {getItem:k=>storage.get(k) ?? null,setItem:(k,v)=>storage.set(k,v)};
let active;
const db = table => active.tables[table] ?? (active.tables[table]=[]);
globalThis.__signaldeskMock = {
  records:{
    async get(table,id){const rec=db(table).find(x=>x.id===id);if(!rec)throw Error('mock record not found');return structuredClone(rec);},
    async list(table,opts={}){active.queries.push({table,opts:structuredClone(opts)});let rows=db(table);for(const f of active.ignoreFilters?[]:opts.filters||[])if(f.op==='eq')rows=rows.filter(x=>x[f.field]===f.value);
      return {items:structuredClone(rows.slice(0,opts.limit??200))};},
    async update(table,id,patch){const rec=db(table).find(x=>x.id===id);if(!rec)throw Error('mock record not found');Object.assign(rec,structuredClone(patch)); return structuredClone(rec);},
  },
  functions:{
    async run(name,{input}){active.calls.push({name,input:structuredClone(input)});
      if(name==='create_signal'){
        const id='mock-signal-1';
        if(active.missingSignal) return {status:'failed',id:'mock-job-id',error:'simulated persistence failure'};
        if(active.phantomSignal) return {status:'completed',output_data:{signal_id:'phantom-record'}};
        if(active.wrongWorkspaceSignal) {db('signals').push({id,...structuredClone(input),workspaceId:'team-b'});return {status:'completed',output_data:{signal_id:id}};}
        const signal={id,status:'pending',workflowStage:'new',...structuredClone(input)};
        if(active.legacySignal) {delete signal.workspaceId;delete signal.workspaceName;}
        db('signals').push(signal);
        return {status:'completed',output_data:{signal_id:id}};
      }
      if(name==='link_incident'){
        if(!db('signals').some(x=>x.id===input.signal_id))return {status:'failed',output_data:{},error:'mock: invalid signal id'};
        if(active.failedIncident) return {status:'failed',id:'mock-incident-job',error:'simulated incident failure'};
        if(active.phantomIncident) return {status:'completed',output_data:{incident_id:'phantom-incident'}};
        const id='mock-incident-1'; db('incidents').push({id,...structuredClone(input),workspaceId:input.workspace_id});
        return {status:'completed',output_data:{incident_id:id}};
      }
      if(name==='create_linear_issue')return {output_data:{success:true,linearIssueId:'mock-linear-1'}};
      throw Error('unhandled mock function '+name);
    },
  },
};
registerHooks({resolve(specifier,context,next){
  if(specifier==='@/lib/lemmaClient')return mock('export default globalThis.__signaldeskMock;export const ORG_ID="mock-org";');
  if(specifier==='@/lib/refreshEvents')return mock('export const emitRefresh=()=>{};');
  if(specifier==='@/lib/notifications')return mock('export const createNotification=async()=>{};');
  if(specifier==='@/lib/aiDetectionConfig')return {url:pathToFileURL(config).href,shortCircuit:true};
  if(specifier==='react')return mock('export const useState=()=>{},useCallback=()=>{},useEffect=()=>{};');
  return next(specifier,context);
}});
const {runDetection,computeTicketSimilarity}=await import(pathToFileURL(source).href);
const {getThresholds}=await import(pathToFileURL(config).href);
const fixtureTime=new Date().toISOString();
const t=(id,title,body,category='Payment',workspaceId='team-a',priority='urgent')=>({id,title,body,category,workspaceId,priority,customer_email:id+'@example.invalid',status:'open',created_at:fixtureTime});
const same=(id,ws='team-a')=>t(id,'Payment gateway failure','Checkout payment gateway returns timeout error', 'Payment',ws);
const control=[same('a'),same('b'),same('c')];
const experiments=[
 {id:'C1',label:'True recurring failure (positive control)',tickets:control,expected:{signal:true,incident:true}},
 {id:'C2',label:'Unrelated reports (negative control)',tickets:[t('a','Payment gateway failure','Checkout request times out','Payment'),t('b','Change mailing address','New postal code required','Profile'),t('c','Export PDF report','Download formatted statement','Reports')],expected:{signal:false,incident:false}},
 {id:'F1',label:'Approval required but incident automatic',tickets:control,override:{requireManagerApprovalBeforeIncident:true},expected:{signal:true,incident:false},expectedTools:{create_signal:1,link_incident:0}},
 {id:'F2',label:'Default workspace mixes unrelated tenant records',workspace:'signaldesk',tickets:[same('a','signaldesk'),same('b','team-b'),same('c','team-b')],expected:{signal:false,incident:false}},
 {id:'F3',label:'Signal function returns failed job ID, no persisted signal',tickets:control,missingSignal:true,expected:{signal:false,incident:false},expectedTools:{create_signal:1,link_incident:0}},
 {id:'F4',label:'Negation: two reports explicitly say no failure',tickets:[t('a','Payment gateway failed','Payment gateway failed after checkout'),t('b','Payment gateway not failed','Payment gateway not failed after checkout'),t('c','Payment gateway not failed','Payment gateway not failed after checkout')],expected:{signal:false,incident:false}},
 // Extended regression scenarios; original six retain the same fixtures and outcomes.
 {id:'R1',label:'Backend ignores workspace filter',workspace:'signaldesk',tickets:[same('a','signaldesk'),same('b','team-b'),same('c','team-b')],ignoreFilters:true,expected:{signal:false,incident:false},expectedTools:{create_signal:0,link_incident:0}},
 {id:'R2',label:'Trigger belongs to a different workspace',workspace:'team-a',tickets:[same('a','team-b'),same('b'),same('c')],expected:{signal:false,incident:false},expectedTools:{create_signal:0,link_incident:0}},
 {id:'R3',label:'Missing workspace cannot be treated as default',workspace:'signaldesk',tickets:[{...same('a'),workspaceId:null},same('b','signaldesk'),same('c','signaldesk')],expected:{signal:false,incident:false},expectedTools:{create_signal:0,link_incident:0}},
 {id:'R4',label:'Valid default workspace with unrelated foreign ticket',workspace:'signaldesk',tickets:[same('a','signaldesk'),same('b','signaldesk'),same('c','signaldesk'),same('d','team-b')],ignoreFilters:true,expected:{signal:true,incident:true},expectedEvidence:['a','b','c']},
 {id:'R5',label:'Completed signal response but nonexistent datastore record',tickets:control,phantomSignal:true,expected:{signal:false,incident:false},expectedTools:{create_signal:1,link_incident:0}},
 {id:'R6',label:'Explicit denial in trigger, no corroborated failure',tickets:[t('a','No payment gateway errors','Payment gateway not failing'),same('b'),same('c')],expected:{signal:false,incident:false},expectedTools:{create_signal:0,link_incident:0}},
 {id:'R7',label:'Unrelated negation does not suppress a genuine outage',tickets:[same('a'),same('b'),t('c','Payment gateway failure','Checkout payment gateway returns timeout error. No invoice attached.')],expected:{signal:true,incident:true}},
 {id:'R8',label:'Legacy signal response lacks workspace fields but has exact evidence',tickets:control,legacySignal:true,expected:{signal:true,incident:true}},
 {id:'R9',label:'Returned signal is in a different workspace',tickets:control,wrongWorkspaceSignal:true,expected:{signal:false,incident:false},expectedTools:{create_signal:1,link_incident:0}},
 {id:'R10',label:'Failed incident tool with generic job ID',tickets:control,failedIncident:true,expected:{signal:true,incident:false},expectedTools:{create_signal:1,link_incident:1}},
 {id:'R11',label:'Completed incident response without persisted record',tickets:control,phantomIncident:true,expected:{signal:true,incident:false},expectedTools:{create_signal:1,link_incident:1}},
 {id:'R12',label:'All tickets explicitly deny the fault',tickets:['a','b','c'].map(id=>t(id,'Payment gateway not failed','Payment gateway not failed after checkout')),expected:{signal:false,incident:false},expectedTools:{create_signal:0,link_incident:0}},
 {id:'R13',label:'Cross-workspace historical signal must not be linked or boost risk',tickets:control,ignoreFilters:true,initialSignals:[{id:'foreign-signal',workspaceId:'team-b',category:'Payment',example_ticket_ids:['b'],status:'pending'}],expected:{signal:true,incident:true},expectedEvidence:['a','b','c'],expectedRisk:7.8},
 {id:'R14',label:'Unrelated negation: cannot complete checkout is a genuine fault report',tickets:['a','b','c'].map(id=>t(id,'Cannot complete checkout','Checkout payment gateway returns timeout error')),expected:{signal:true,incident:true}},
 {id:'R15',label:'Negated contraction in customer reports',tickets:[same('a'),t('b',"Payment gateway didn't fail","Payment gateway didn't fail after checkout"),t('c',"Payment gateway hasn't failed","Payment gateway hasn't failed after checkout")],expected:{signal:false,incident:false},expectedTools:{create_signal:0,link_incident:0}},
];
// Interactive sandbox uses the identical detector and mock tool implementation.
const sandboxMode=process.argv.includes('--sandbox');
let cases=experiments;
if(sandboxMode){
  const input=JSON.parse(readFileSync(0,'utf8'));
  const faults={
    failedSignal:{missingSignal:true},phantomSignal:{phantomSignal:true},
    wrongWorkspaceSignal:{wrongWorkspaceSignal:true},failedIncident:{failedIncident:true},
    phantomIncident:{phantomIncident:true},none:{}
  };
  cases=[{
    id:'SANDBOX',label:'Interactive synthetic run',workspace:input.workspace,
    tickets:input.tickets.map((x,i)=>t(String.fromCharCode(97+i),x.title,x.body,x.category,x.workspaceId,x.priority)),
    override:{requireManagerApprovalBeforeIncident:input.requireApproval===true},
    ignoreFilters:input.ignoreFilters===true,
    ...(faults[input.fault]||{}),
    expected:null
  }];
}
const output=[];
for(const e of cases){
  const workspace=e.workspace||'team-a';
  active={...e,calls:[],queries:[],tables:{tickets:structuredClone(e.tickets),signals:structuredClone(e.initialSignals||[]),incidents:[]}};
  storage.clear();
  // External effects remain disabled; incident behavior itself uses source default.
  storage.set('signaldesk-ai-config:'+workspace,JSON.stringify({autoCreateLinearIssue:false,autoSendGmailAlerts:false,...e.override}));
  const originals={log:console.log,warn:console.warn,error:console.error};
  let result;
  try{console.log=console.warn=console.error=()=>{};result=await runDetection('a',workspace,'Synthetic evaluation');}
  finally{Object.assign(console,originals);}
  let actual={signal:!!result.signal_created,incident:!!result.incident_created};
  const toolCounts=Object.fromEntries(['create_signal','link_incident'].map(name=>[name,active.calls.filter(c=>c.name===name).length]));
  const signalTicketIds=active.calls.find(c=>c.name==='create_signal')?.input.example_ticket_ids||[];
  const toolPass=Object.entries(e.expectedTools||{}).every(([name,count])=>toolCounts[name]===count);
  const evidencePass=!e.expectedEvidence || JSON.stringify([...signalTicketIds].sort())===JSON.stringify([...e.expectedEvidence].sort());
  const riskPass=e.expectedRisk===undefined || result.cluster?.risk_score===e.expectedRisk;
  let status=e.expected===null?'EXPLORATORY':actual.signal===e.expected.signal&&actual.incident===e.expected.incident&&toolPass&&evidencePass&&riskPass?'PASS':'FAIL';
  output.push({id:e.id,label:e.label,status,expected:e.expected,actual,
    persisted:{signals:db('signals').length,incidents:db('incidents').length},
    expectedTools:e.expectedTools||null,toolCounts,evidencePass,riskPass,queries:active.queries,
    workspace,config:getThresholds(workspace),fixture:e.tickets.map(({id,title,body,category,workspaceId,priority})=>({id,title,body,category,workspaceId,priority})),
    pairScores:e.tickets.flatMap((a,i)=>e.tickets.slice(i+1).map(b=>({pair:a.id+'-'+b.id,score:+computeTicketSimilarity(a,b).total.toFixed(4)}))),
    signalTicketIds:active.calls.find(c=>c.name==='create_signal')?.input.example_ticket_ids||[],
    incidentToolCalled:active.calls.some(c=>c.name==='link_incident'),
    signalId:result.signal_id,risk:result.cluster?.risk_score??null,
    ...(sandboxMode?{
      toolCalls:active.calls, signals:db('signals'), incidents:db('incidents'),
      confidence:result.cluster?.confidence??null,
      cluster:result.cluster??null,logs:result.logs,
      fullTrace:result.pipeline.map(({timestamp,stack,...rest})=>rest)
    }:{}),
    relevantTrace:result.pipeline.filter(x=>['cluster_accepted','cluster_too_small','similarity_check','create_signal_response','escalation_check','incident_created','detection_complete','detection_fatal_error','escalation_pending_approval','workspace_rejected','evidence_excluded','historical_boost_applied','historical_boost_none'].includes(x.stage)).map(({timestamp,...rest})=>rest)
  });
}
console.log(JSON.stringify({node:process.version,sourceSha256:sha(source),configSha256:sha(config),scope:'offline synthetic evaluation; real calculation and orchestration, mocked datastore/tools',results:output},null,2));

// CI use: report remains in stdout even when an assertion fails.
if (process.argv.includes('--strict') && output.some(r=>r.status==='FAIL')) process.exitCode=1;
