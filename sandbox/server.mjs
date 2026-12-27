import { createServer } from 'node:http';
import { spawn } from 'node:child_process';
import { readFile } from 'node:fs/promises';
import { fileURLToPath } from 'node:url';
import { dirname, join, resolve } from 'node:path';
import { performance } from 'node:perf_hooks';

const here = dirname(fileURLToPath(import.meta.url));
const root = resolve(here, '..');
const publicFiles = new Map([
  ['/', ['index.html', 'text/html; charset=utf-8']],
  ['/app.js', ['app.js', 'text/javascript; charset=utf-8']],
  ['/style.css', ['style.css', 'text/css; charset=utf-8']],
]);
const MAX_BODY = 24_000;
const allowedWorkspace = new Set(['team-a','team-b','signaldesk']);
const allowedPriority = new Set(['urgent','high','normal','low']);
const allowedFault = new Set(['none','failedSignal','phantomSignal','wrongWorkspaceSignal','failedIncident','phantomIncident']);
const headers = {
  'Cache-Control': 'no-store',
  'X-Content-Type-Options': 'nosniff',
  'Referrer-Policy': 'no-referrer',
  'Content-Security-Policy': "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'",
};
function json(res, code, value) {
  res.writeHead(code, {...headers, 'Content-Type':'application/json; charset=utf-8'});
  res.end(JSON.stringify(value));
}
function string(value, max, label) {
  if (typeof value !== 'string' || !value.trim() || value.length > max) throw new Error(label+' must contain 1–'+max+' characters.');
  return value.trim();
}
export function validateInput(x) {
  if (!x || typeof x !== 'object' || Array.isArray(x)) throw new Error('Expected a JSON object.');
  if (!allowedWorkspace.has(x.workspace)) throw new Error('Select a valid active workspace.');
  if (!allowedFault.has(x.fault)) throw new Error('Select a valid simulated tool response.');
  if (typeof x.requireApproval !== 'boolean' || typeof x.ignoreFilters !== 'boolean') throw new Error('Invalid guardrail settings.');
  if (!Array.isArray(x.tickets) || x.tickets.length < 1 || x.tickets.length > 8) throw new Error('Use 1–8 synthetic tickets.');
  return {
    workspace:x.workspace, fault:x.fault, requireApproval:x.requireApproval, ignoreFilters:x.ignoreFilters,
    tickets:x.tickets.map((t,i)=>{
      if (!t || !allowedWorkspace.has(t.workspaceId) || !allowedPriority.has(t.priority)) throw new Error('Invalid workspace or priority for ticket '+(i+1)+'.');
      return {title:string(t.title,120,'Title'),body:string(t.body,600,'Description'),category:string(t.category,40,'Category'),workspaceId:t.workspaceId,priority:t.priority};
    }),
  };
}
async function body(req) {
  let size=0, chunks=[];
  for await(const chunk of req) {
    size+=chunk.length;
    if(size>MAX_BODY) throw new Error('Request too large; shorten the tickets.');
    chunks.push(chunk);
  }
  try{return JSON.parse(Buffer.concat(chunks).toString('utf8'));}
  catch{throw new Error('Invalid JSON request.');}
}
// Fresh child process per run: imports the actual detector via the existing eval
// hooks. No parent environment credentials or real SDK modules are inherited.
export function execute(input) {
  const start=performance.now();
  return new Promise((ok,fail)=>{
    const child=spawn(process.execPath,[join(root,'eval','SignalDesk_Eval.mjs'),root,'--sandbox'],{
      cwd:root,env:{NODE_ENV:'test'},stdio:['pipe','pipe','pipe'],windowsHide:true
    });
    let output='',done=false;
    const finish=(fn,v)=>{if(done)return;done=true;clearTimeout(timer);fn(v);};
    const timer=setTimeout(()=>{child.kill();finish(fail,new Error('The local detector timed out.'));},10_000);
    child.on('error',()=>finish(fail,new Error('Unable to start the detector.')));
    child.stdin.on('error',()=>{});
    child.stdout.on('data',chunk=>{
      output+=chunk; if(output.length>1_000_000){child.kill();finish(fail,new Error('Trace exceeded the sandbox limit.'));}
    });
    child.stderr.resume();
    child.on('close',code=>{
      if(done)return;
      if(code!==0){finish(fail,new Error('Detector execution failed. Check Node.js 24+ and the cloned repository.'));return;}
      try{
        const parsed=JSON.parse(output); const run=parsed.results[0];
        if(!run)throw new Error('Missing run result');
        finish(ok,{...run,sourceSha256:parsed.sourceSha256,configSha256:parsed.configSha256,elapsedMs:Math.round(performance.now()-start),scope:'Offline synthetic data and simulated tools. No network or external connectors.'});
      }catch{finish(fail,new Error('Could not interpret the detector output.'));}
    });
    child.stdin.end(JSON.stringify(input));
  });
}
export function buildServer() {
  let inFlight=0;
  return createServer(async (req,res)=>{
    if(!/^(?:127\.0\.0\.1|localhost)(?::[0-9]{1,5})?$/.test(req.headers.host||''))return json(res,403,{error:'Use the local loopback address.'});
    const url=req.url?.split('?')[0];
    if(req.method==='GET' && publicFiles.has(url)){
      const [name,type]=publicFiles.get(url);
      try{const data=await readFile(join(here,name));res.writeHead(200,{...headers,'Content-Type':type});res.end(data);}
      catch{json(res,500,{error:'Sandbox asset unavailable.'});}
      return;
    }
    if(url==='/api/detect' && req.method==='POST'){
      // Only same-origin browser requests (or a local CLI test) can run detection.
      if(req.headers.origin && req.headers.origin!==`http://${req.headers.host}`) return json(res,403,{error:'Cross-origin requests are not accepted.'});
      if(!req.headers['content-type']?.startsWith('application/json'))return json(res,415,{error:'Expected application/json.'});
      let input;
      try{input=validateInput(await body(req));}catch(e){return json(res,400,{error:e.message});}
      if(inFlight>=3)return json(res,429,{error:'Sandbox busy; retry in a moment.'});
      inFlight++;
      try{json(res,200,await execute(input));}
      catch(e){json(res,500,{error:e.message});}
      finally{inFlight--;}
      return;
    }
    json(res,404,{error:'Not found.'});
  });
}
if(process.argv[1] && resolve(process.argv[1])===fileURLToPath(import.meta.url)){
  const port=Number(process.env.PORT||4174);
  if(!Number.isInteger(port)||port<1||port>65535)throw new Error('PORT must be an integer between 1 and 65535.');
  const server=buildServer();
  server.listen(port,'127.0.0.1',()=>console.log(`SignalDesk reviewer sandbox: http://127.0.0.1:${port}\nSynthetic data only. No Lemma account, API key, or npm install needed.\nPress Ctrl+C to stop.`));
}
