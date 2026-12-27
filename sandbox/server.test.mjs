import test from 'node:test';
import assert from 'node:assert/strict';
import { get } from 'node:http';
import { buildServer } from './server.mjs';
const same=(workspaceId='team-a')=>({title:'Payment gateway failure',body:'Checkout payment gateway returns timeout error',category:'Payment',workspaceId,priority:'urgent'});
const defaultInput=()=>({workspace:'team-a',fault:'none',requireApproval:false,ignoreFilters:false,tickets:[same(),same(),same()]});
test('credential-free reviewer sandbox HTTP integration',async t=>{
  const server=buildServer();
  await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve));
  t.after(()=>new Promise(resolve=>server.close(resolve)));
  const origin='http://127.0.0.1:'+server.address().port;
  async function detect(config){
    const res=await fetch(origin+'/api/detect',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(config)});
    assert.equal(res.status,200);return res.json();
  }
  await t.test('only intended static assets are served',async()=>{
    const r=await fetch(origin);assert.equal(r.status,200);assert.match(await r.text(),/Reviewer sandbox/);
    assert.match(r.headers.get('content-security-policy'),/connect-src 'self'/);
    assert.equal((await fetch(origin+'/style.css')).status,200);
    assert.equal((await fetch(origin+'/app.js')).status,200);
    assert.equal((await fetch(origin+'/src/lib/lemmaClient.js')).status,404);
    assert.equal((await fetch(origin+'/.env')).status,404);
  });
  await t.test('same three tickets create a simulated signal and incident',async()=>{
    const r=await detect(defaultInput());assert.deepEqual(r.actual,{signal:true,incident:true});
    assert.deepEqual(r.signalTicketIds,['a','b','c']);assert.equal(r.risk,7.8);assert.equal(r.persisted.signals,1);assert.equal(r.persisted.incidents,1);
    assert.equal(r.toolCounts.create_signal,1);assert.equal(r.toolCounts.link_incident,1);assert.equal(r.toolCalls.length,2);
    assert.ok(r.fullTrace.some(x=>x.stage==='detection_complete'));assert.ok(r.sourceSha256);
  });
  await t.test('approval gate defers incident tool',async()=>{
    const r=await detect({...defaultInput(),requireApproval:true});
    assert.deepEqual(r.actual,{signal:true,incident:false});assert.equal(r.toolCounts.link_incident,0);
    assert.ok(r.fullTrace.some(x=>x.stage==='escalation_pending_approval'));
  });
  await t.test('uncooperative datastore does not leak foreign workspace evidence',async()=>{
    const r=await detect({...defaultInput(),workspace:'signaldesk',ignoreFilters:true,tickets:[same('signaldesk'),same('team-b'),same('team-b')]});
    assert.deepEqual(r.actual,{signal:false,incident:false});assert.equal(r.toolCalls.length,0);
  });
  await t.test('failed tool and phantom persistence do not proceed',async()=>{
    const r=await detect({...defaultInput(),fault:'failedSignal'});assert.deepEqual(r.actual,{signal:false,incident:false});assert.equal(r.toolCounts.link_incident,0);
    const q=await detect({...defaultInput(),fault:'phantomIncident'});assert.deepEqual(q.actual,{signal:true,incident:false});assert.equal(q.persisted.incidents,0);assert.equal(q.toolCounts.link_incident,1);
  });
  await t.test('explicit denial is excluded',async()=>{
    const x=defaultInput();x.tickets[1]={...same(),title:'Payment gateway not failed',body:'Payment gateway not failed after checkout'};x.tickets[2]={...x.tickets[1]};
    const r=await detect(x);assert.deepEqual(r.actual,{signal:false,incident:false});
    assert.ok(r.fullTrace.some(e=>e.stage==='evidence_excluded'));
  });
  await t.test('invalid inputs and cross-origin posts are rejected',async()=>{
    const r=await fetch(origin+'/api/detect',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({...defaultInput(),tickets:[]})});assert.equal(r.status,400);
    const q=await fetch(origin+'/api/detect',{method:'POST',headers:{'Content-Type':'application/json','Origin':'https://example.invalid'},body:JSON.stringify(defaultInput())});assert.equal(q.status,403);
    const hostStatus=await new Promise((resolve,reject)=>{get(origin,{headers:{Host:'example.invalid'}},response=>{response.resume();resolve(response.statusCode);}).on('error',reject);});assert.equal(hostStatus,403);
  });
});
