import http from 'http';
import { createHash, randomBytes } from 'node:crypto';
import { promisify } from 'node:util';
import { askCodex } from './codex-ai.js';
import { execFile } from 'node:child_process';
import fs from 'fs';
import path from 'path';
import { fileURLToPath, pathToFileURL } from 'url';
import { aiStatus, reviewSchedulingIssues, runAssistant } from './assistant.js';
import { loadGraph, reloadGraph } from './knowledge.js';
import { chatConditions, applyCourseEdit, explicitCourseEdit, canUseLocalConditions, completionConditions, explicitBounds, flexibleRequest, missingConditions } from './schedule_intent.js';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const root = path.join(__dirname, '..');

function loadEnv() {
  const envPath = path.join(root, '.env');
  if (!fs.existsSync(envPath)) return;
  const lines = fs.readFileSync(envPath, 'utf8').split(/\r?\n/);
  for (const line of lines) {
    const s = line.trim();
    if (!s || s.startsWith('#')) continue;
    const i = s.indexOf('=');
    if (i < 0) continue;
    const k = s.slice(0, i).trim();
    let v = s.slice(i + 1).trim();
    if ((v.startsWith('"') && v.endsWith('"')) || (v.startsWith("'") && v.endsWith("'"))) v = v.slice(1, -1);
    if (!(k in process.env)) process.env[k] = v;
  }
}

loadEnv();

function readScheduleIdentities(config) {
  try {
    const entries = JSON.parse(config || '[]');
    if (!Array.isArray(entries)) return null;
    const roles = new Map();
    const ids = new Set();
    for (const entry of entries) {
      if (!entry || typeof entry.id !== 'string' || !entry.id.trim() ||
          !['admin', 'teacher'].includes(entry.role) || typeof entry.sha256 !== 'string' ||
          !/^[a-f0-9]{64}$/.test(entry.sha256) || roles.has(entry.sha256) || ids.has(entry.id.trim())) return null;
      ids.add(entry.id.trim());
      if (entry.name !== undefined && (typeof entry.name !== 'string' || !entry.name.trim() || entry.name.length > 120)) return null;
      roles.set(entry.sha256, {id:entry.id.trim(),role:entry.role,name:entry.name?.trim() || ''});
    }
    return entries.some(entry => entry.role === 'admin') ? roles : null;
  } catch {
    return null;
  }
}
const scheduleRoles = readScheduleIdentities(process.env.PLANBAR_SCHEDULE_IDENTITIES);
// Generated staff passwords have 192 bits of entropy. Only their digests are retained.
const staffFile=(process.env.PLANBAR_SCHEDULE_DB || path.join(root,'.planbar-schedule.sqlite3'))+'.staff.json';
const staff=new Map(fs.existsSync(staffFile)?JSON.parse(fs.readFileSync(staffFile,'utf8')):[]);
const staffIds=()=>[...new Set([...staff.keys(),...[...(scheduleRoles?.values() || [])].filter(u=>u.role==='teacher').map(u=>u.id)])];
function requestIdentity(req){
  const match=/^Bearer ([^\s]+)$/i.exec(req.headers.authorization || '');
  return req.headers.authorization ? match && scheduleRoles?.get(sessionKey(match[1])) : sessionUser(req);
}
const adminSessions = new Map();
const sessionLifetime = 8*60*60*1000;
const sessionKey = token => createHash('sha256').update(token).digest('hex');
function sessionUser(req) {
  const token = (req.headers.cookie || '').split(';').map(part=>part.trim()).find(part=>part.startsWith('planbar_admin='))?.slice(14);
  if (!token || token.length > 100) return null;
  const key = sessionKey(token), session = adminSessions.get(key);
  if (!session) return null;
  if (session.expires <= Date.now()) {adminSessions.delete(key);return null;}
  return session.user;
}
function sessionCookie(value, maxAge) {
  return `planbar_admin=${value}; HttpOnly; SameSite=Strict; Path=/api/; Max-Age=${maxAge}`;
}


const projectPython = path.join(root, '.venv', 'bin', 'python');
const python = process.env.PLANBAR_PYTHON || (fs.existsSync(projectPython) ? projectPython : 'python3');

async function workbookProfiles() {
  const {stdout} = await promisify(execFile)(python,[path.join(__dirname,'qualifications.py')],{timeout:10000,maxBuffer:1000000});
  return JSON.parse(stdout);
}

async function modelIntent(instructions, data, timeoutMs, schema) {
  if (process.env.PLANBAR_AI_PROVIDER !== 'codex') throw new Error('Codex unavailable');
  return JSON.parse(await askCodex(instructions,data,schema,timeoutMs));
}

function exactDateMove(message, courses) {
  const token = '(\\d{4}-\\d{2}-\\d{2}|\\d{1,2} [a-z]+(?: \\d{4})?)';
  const match = new RegExp('^move (?:only )?(?:the )?'+token+'(?: session)? to '+token+'[.!]?$','i').exec(message.trim());
  if (!match) return null;
  const months = 'january february march april may june july august september october november december'.split(' ');
  const parse = text => {
    if (text.includes('-')) return text;
    const [day,month,year] = text.toLowerCase().split(' ');
    const index = months.indexOf(month);
    return index < 0 ? null : (year || '')+'-'+String(index+1).padStart(2,'0')+'-'+day.padStart(2,'0');
  };
  const from = parse(match[1]), to = parse(match[2]);
  if (!from || !to) return null;
  const matches = courses.flatMap((course,index) => (course.dates || []).filter(day => day.endsWith(from)).map(day => ({index,day})));
  if (matches.length !== 1) return {question:'Which course and session date (including year) should move?'};
  const {index,day} = matches[0];
  return {index,from:day,to:to.startsWith('-') ? day.slice(0,4)+to : to};
}

function workerFailure(error, stderr) {
  if (error.code === 'ENOENT' || /ModuleNotFoundError|ImportError/.test(stderr)) {
    return 'Planbar could not start its Python worker. Check the project environment and install the server requirements.';
  }
  if (error.killed) return 'The operation timed out. Try a smaller workbook or fewer scheduling options.';
  if (/sqlite3\.OperationalError/.test(stderr)) {
    return 'Planbar could not open or update the local plan database. Check the database path and permissions.';
  }
  return 'The scheduling worker stopped unexpectedly. Check the Planbar server logs before retrying.';
}

const PORT = Number(process.env.PORT || 8787);
const MIME = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.png': 'image/png',
  '.jpg': 'image/jpeg',
  '.svg': 'image/svg+xml',
  '.ico': 'image/x-icon'
};

function sendJson(res, status, obj) {
  const body = JSON.stringify(obj);
  res.writeHead(status, {
    'Content-Type': 'application/json; charset=utf-8',
    'Cache-Control': 'no-store',
    'Access-Control-Allow-Headers': 'Content-Type',
    'Access-Control-Allow-Methods': 'GET,POST,OPTIONS'
  });
  res.end(body);
}

function readBody(req) {
  return new Promise((resolve, reject) => {
    const chunks = [];
    let size = 0;
    req.on('data', (c) => {
      size += c.length;
      if (size > 1e6) {
        reject(new Error('body too large'));
        chunks.length = 0;
        return;
      }
      chunks.push(c);
    });
    req.on('end', () => resolve(Buffer.concat(chunks).toString('utf8')));
    req.on('error', reject);
  });
}

function serveStatic(req, res, urlPath) {
  let rel = decodeURIComponent(urlPath.split('?')[0]);
  if (rel === '/') rel = '/index.html';
  const filePath = path.normalize(path.join(root, rel));
  const relative = path.relative(root, filePath);
  const segments = relative.split(path.sep);
  if (relative.startsWith('..') || path.isAbsolute(relative) ||
      segments.some(segment => segment.startsWith('.')) || segments[0] === 'server') {
    res.writeHead(403);
    return res.end('Forbidden');
  }
  if (path.basename(filePath).includes('sqlite3')) {
    res.writeHead(404);
    return res.end('Not found');
  }
  if (!['index.html','batch-scheduling.js','availability.js','school-year.js','planbar.css'].includes(relative)) {res.writeHead(404);return res.end('Not found');}
  if (!fs.existsSync(filePath) || fs.statSync(filePath).isDirectory()) {
    res.writeHead(404);
    return res.end('Not found');
  }
  const ext = path.extname(filePath).toLowerCase();
  res.writeHead(200, { 'Content-Type': MIME[ext] || 'application/octet-stream' });
  fs.createReadStream(filePath).pipe(res);
}

export async function handleRequest(req, res) {
  const url = new URL(req.url || '/', `http://${req.headers.host || '127.0.0.1'}`);
  const p = url.pathname;
  if (p.startsWith('/api/') && req.headers.origin && req.headers.origin !== url.origin)
    return sendJson(res,403,{error:'Open Planbar in this browser to continue.'});
  if (['/api/schedule/access','/api/schedule/login','/api/schedule/logout'].includes(p)) res.setHeader('Cache-Control','no-store');

  if ((req.method === 'GET' || req.method === 'HEAD') &&
      (p === '/schedule-workflow.html' || p === '/deputat-preview.html')) {
    const params = new URLSearchParams();
    const record = url.searchParams.get('import') || url.searchParams.get('plan');
    if (record) params.set('record', record);
    res.writeHead(302, { Location: '/#batch' + (params.size ? '?' + params : ''), 'Cache-Control': 'no-store' });
    return res.end();
  }

  if (req.method === 'OPTIONS') {
    res.writeHead(204, {
      'Cache-Control': 'no-store',
      'Access-Control-Allow-Headers': 'Content-Type',
      'Access-Control-Allow-Methods': 'GET,POST,OPTIONS'
    });
    return res.end();
  }

  try {
    const viewer=requestIdentity(req);
    const teamEnabled=staffIds().length>0 || fs.existsSync(staffFile);
    const sessionRoute=['/api/schedule/access','/api/schedule/login','/api/schedule/logout'].includes(p);
    if(teamEnabled && p.startsWith('/api/') && !sessionRoute && p!=='/api/schedule'){
      if(!viewer) return sendJson(res,401,{error:'Sign in to Planbar.'});
      if(viewer.role==='teacher' && p!=='/api/qualifications')return sendJson(res,403,{error:'Administrator access required.'});
    }
    if(p==='/api/schedule/staff' && req.method==='POST'){
      if(viewer?.role!=='admin')return sendJson(res,403,{error:'Administrator access required.'});
      let body;
      try{body=JSON.parse(await readBody(req));}catch{return sendJson(res,400,{error:'Invalid account request.'});}
      const {id,action}=body || {};
      const directory=await workbookProfiles();
      if(typeof id!=='string' || !Object.hasOwn(directory,id) || !['issue','reset','disable'].includes(action))
        return sendJson(res,400,{error:'Choose a teacher and an account action.'});
      if([...scheduleRoles.values()].some(entry=>entry.id===id))
        return sendJson(res,409,{error:'This login is managed in the server configuration.'});
      if((action==='issue')===staff.has(id))return sendJson(res,409,{error:'Account changed. Reopen this profile.'});
      const password=action==='disable'?null:randomBytes(24).toString('base64url');
      const next=new Map(staff);
      if(password)next.set(id,sessionKey(password));else next.delete(id);
      const tmp=staffFile+'.'+randomBytes(8).toString('hex');
      fs.writeFileSync(tmp,JSON.stringify([...next]),{mode:0o600,flag:'wx'});
      fs.renameSync(tmp,staffFile);
      if(password)staff.set(id,sessionKey(password));else staff.delete(id);
      for(const [key,session] of adminSessions)if(session.user.id===id)adminSessions.delete(key);
      return sendJson(res,200,{id,password,staff:staffIds()});
    }
    if (p === '/api/qualifications' && req.method === 'GET') {
      if(viewer?.role==='teacher'){
        const directory=await workbookProfiles();
        for(const [id,profile] of Object.entries(directory)){
          delete profile.records;
          if(id!==viewer.id && profile.details){
            const {firstName,lastName,color}=profile.details;
            profile.details={firstName,lastName,color,preferredDays:[],languages:Object.keys(profile.languages)};
          }
          for(const [language,proof] of Object.entries(profile.languages))profile.languages[language]={level:proof.level,source:'Teacher directory'};
        }
        return sendJson(res,200,{profiles:directory});
      }
      return sendJson(res,200,{profiles:await workbookProfiles()});
    }
    if (p === '/api/ai/status' && req.method === 'GET') {
      return sendJson(res, 200, await aiStatus());
    }

    if (p === '/api/schedule/interpret' && req.method === 'POST') {
      if (req.headers.origin && req.headers.origin !== url.origin) return sendJson(res,403,{error:'Use the Planbar page.'});
      let input;
      try { input = JSON.parse(await readBody(req)); } catch { return sendJson(res,400,{error:'Invalid preview request.'}); }
      if (!input || typeof input.message !== 'string' || input.message.length > 10000)
        return sendJson(res,400,{error:'Enter up to 10,000 characters.'});
      const {message, previous, patterns, calendar} = input;
      let request;
      try {
        if (input.conversation === true) {
          const today = new Intl.DateTimeFormat('sv-SE',{timeZone:'Europe/Berlin'}).format(new Date());
          const result = await chatConditions(message,input.fields || {},calendar?.rooms || [],today,modelIntent);
          if (result.question || result.topic==='other') return sendJson(res,200,result);
          request = result.intent==='lookup' ? {lookup:{...result,message}}
            : {conditions:result.conditions,calendar,fields:result.fields};
        } else if (patterns) {
          request = {patterns, calendar};
        } else if (previous) {
          if (!Array.isArray(previous) || previous.length > 100 || JSON.stringify(previous).length > 200000)
            return sendJson(res,400,{error:'Invalid previous preview.'});
          if (input.verify === true) {
            request = {previous, calendar, verifyChoice:input.verifyChoice===true};
          } else if (input.revise === true) {
            const answer = (previous.length === 1 && explicitCourseEdit(message)) || await modelIntent([
              'Edit the supplied course. Return {"index":0,"changes":{"language":"English","level":"C1"}}.',
              'Allowed changes: language, level, teacher, room, time, ue. Include only fields explicitly changed by the latest request. Keep every other field unchanged. Never guess a teacher or room. Indices start at zero.',
              'Return {"question":"English clarification"} if the course or change is ambiguous, unsupported, or requires different dates. Do not return complete courses.'
            ],{message,courses:previous});
            if (answer.question) return sendJson(res,200,{question:answer.question,courses:[]});
            try { request = {previous:applyCourseEdit(previous,answer),calendar}; }
            catch (error) { return sendJson(res,422,{error:error.message}); }
          } else {
            const answer = exactDateMove(message, previous) ?? await modelIntent([
              'Resolve one session move against the supplied courses. Indices start at zero.',
              'Return {"index":0,"from":"YYYY-MM-DD","to":"YYYY-MM-DD"} or {"question":"English clarification"} for ambiguous or unsupported edits.'
            ],{message,courses:previous});
            if (answer.question) return sendJson(res,200,{question:answer.question,courses:[]});
            request = {previous,move:answer,calendar};
          }
        } else {
          const flexible = flexibleRequest(message);
          const references = loadGraph().courses;
          const local = completionConditions(message, references);
          if (flexible && !missingConditions(local).length && canUseLocalConditions(message,local)) {
            request = {conditions:local,calendar};
          } else {
            const answer = await modelIntent([
              'Extract conditions, never compute dates, availability or recommended resources.',
              'For flexible choices, return {"conditions":{"language":"English","level":"C2","start":"YYYY-MM-DD","end":"YYYY-MM-DD","frequency":2,"window":"08:00-12:00","duration":195,"ue":4,"weekdays":[],"excluded":[],"room":"","teacher":""}}. Omit unknown fields. Frequency is sessions per week, not a teacher. Weekdays and resources must stay unset unless requested. Never copy a reference course’s teacher, room or start time.',
              'For fixed courses, return {"patterns":[...]} with explicit course title including language and CEFR, teacher, room, time, UE, inclusive start/end dates and ISO weekdays for recurrences, or dates for individually specified sessions. Use blank teacher or room when unstated. Exclude/include only explicitly requested exceptions.',
              'When still missing any essential condition, return {"question":"English clarification"}. Treat the latest follow-up as additional context.'
            ],{message});
            if (flexible || answer.conditions) {
              const conditions = completionConditions(message, references, answer.conditions);
              const missing = missingConditions(conditions);
              if (missing.length) return sendJson(res,200,{question:answer.question || 'Confirm '+missing.join(', ')+'.',courses:[]});
              request = {conditions,calendar};
            } else {
              if (answer.question) return sendJson(res,200,{question:answer.question,courses:[]});
              request = {patterns:answer.patterns,calendar,bounds:explicitBounds(message),model:true};
            }
          }
        }
      } catch {
        if (input.conversation) return sendJson(res,503,{error:'I could not interpret that change. Try a date, a time range or a room name.'});
        return sendJson(res,503,{error:'Codex is unavailable. Your request is saved in this form. Enter the course details to continue.'});
      }
      const checked = await new Promise((resolve,reject) => {
        const child = execFile(python,[path.join(__dirname,'schedule_preview.py')],{timeout:15000,maxBuffer:8000000},
          (error,stdout) => { if (error) reject(error); else { try {resolve(JSON.parse(stdout));} catch(e){reject(e);} } });
        child.stdin.on('error',()=>{});
        child.stdin.end(JSON.stringify(request));
      });
      if (request.fields) checked.fields=request.fields;
      return sendJson(res,checked.error ? 422 : 200,checked);
    }

    if (p === '/api/schedule/advice' && req.method === 'POST') {
      if (req.headers.origin && req.headers.origin !== url.origin) {
        return sendJson(res, 403, { error: 'Submit this request from the Planbar page.' });
      }
      const raw = await readBody(req);
      if (Buffer.byteLength(raw) > 24_000) {
        return sendJson(res, 413, { error: 'This AI review batch is too large.' });
      }
      let body;
      try {
        body = JSON.parse(raw);
      } catch {
        return sendJson(res, 400, { error: 'Invalid AI review request.' });
      }
      if (!body || typeof body.question !== 'string' || body.question.length > 600 ||
          !Array.isArray(body.issues) || body.issues.length > 12 ||
          !body.issues.every((issue) => issue && typeof issue === 'object' && !Array.isArray(issue)) ||
          (!body.question.trim() && !body.issues.length)) {
        return sendJson(res, 400, { error: 'Enter a question or select scheduling issues for review.' });
      }
      try {
        const advice = await reviewSchedulingIssues({ question: body.question, issues: body.issues });
        if (!advice) return sendJson(res, 503, { error: 'AI is not configured. Set up the model in Planbar and restart the server.' });
        return sendJson(res, 200, { advice });
      } catch (error) {
        if (error.code === 'CODEX_AUTH') return sendJson(res, 503, { error: error.message });
        if (error.code === 'CODEX_LIMIT') return sendJson(res, 429, { error: error.message });
        const timeout = error.name === 'TimeoutError' || error.name === 'AbortError';
        return sendJson(res, timeout ? 504 : 502, { error: timeout
          ? 'The AI review timed out. Try a smaller selection or retry.'
          : 'The AI service could not complete this review. Check the model configuration or try again.' });
      }
    }

    if (p === '/api/schedule/access' && req.method === 'GET') {
      const user=sessionUser(req);
      return sendJson(res,200,{administratorConfigured:Boolean(scheduleRoles),user,teamEnabled,
        staff:user?staffIds():[],managed:user?.role==='admin'?[...staff.keys()]:[]});
    }

    if (p === '/api/schedule/login' && req.method === 'POST') {
      if (req.headers.origin && req.headers.origin !== url.origin) return sendJson(res,403,{error:'Use the Planbar page to sign in.'});
      if (!scheduleRoles) return sendJson(res,503,{error:'Administrator sign-in is not set up on this server.'});
      let body;
      try {body=JSON.parse(await readBody(req));} catch {return sendJson(res,400,{error:'Enter your username and password.'});}
      if (!body || typeof body.username !== 'string' || body.username.length > 120 || typeof body.password !== 'string' || body.password.length > 200)
        return sendJson(res,400,{error:'Enter your username and password.'});
      const login=body.username.trim();
      const passwordKey=sessionKey(body.password);
      const identity = staff.get(login)===passwordKey ? {id:login,role:'teacher'} : scheduleRoles.get(passwordKey);
      if (!identity || identity.id !== body.username.trim()) return sendJson(res,401,{error:'The username or password is not correct.'});
      const name = identity.role==='teacher' ? (await workbookProfiles())[identity.id]?.name :
        identity.name || (typeof body.name === 'string' && body.name.trim());
      if(identity.role==='teacher' && !name)return sendJson(res,403,{error:'This account has no teacher profile.'});
      if(staff.get(login)!==passwordKey && scheduleRoles.get(passwordKey)!==identity)
        return sendJson(res,401,{error:'The login has changed. Sign in again.'});
      if (!name || name.length > 120) return sendJson(res,409,{error:'Enter your name so published schedules can identify you.',needsName:true});
      for (const [key,session] of adminSessions) if (session.expires <= Date.now()) adminSessions.delete(key);
      if (adminSessions.size >= 1000) return sendJson(res,503,{error:'Too many active sessions. Try again later.'});
      const token = randomBytes(32).toString('base64url');
      const user = {id:identity.id,name,role:identity.role};
      adminSessions.set(sessionKey(token),{user,expires:Date.now()+sessionLifetime});
      res.setHeader('Set-Cookie',sessionCookie(token,sessionLifetime/1000));
      return sendJson(res,200,{user});
    }
    if (p === '/api/schedule/logout' && req.method === 'POST') {
      if (req.headers.origin && req.headers.origin !== url.origin) return sendJson(res,403,{error:'Use the Planbar page to sign out.'});
      const token = (req.headers.cookie || '').split(';').map(part=>part.trim()).find(part=>part.startsWith('planbar_admin='))?.slice(14);
      if (token) adminSessions.delete(sessionKey(token));
      res.setHeader('Set-Cookie',sessionCookie('',0));
      return sendJson(res,200,{user:null});
    }

    if (p === '/api/schedule' && req.method === 'POST') {
      if (req.headers.origin && req.headers.origin !== url.origin) {
        return sendJson(res, 403, { error: 'Submit this request from the Planbar page.' });
      }
      const raw = await readBody(req);
      let command;
      try { command = JSON.parse(raw); } catch { return sendJson(res,400,{error:'Invalid scheduling request.'}); }
      if (!command || typeof command !== 'object' || Array.isArray(command)) return sendJson(res,400,{error:'Invalid scheduling request.'});
      delete command.actor;
      delete command.actor_role;
      delete command.staff_ids;
      const personal=['get_availability','save_availability'].includes(command.action);
      const shared=['ticket_list','ticket_create','ticket_reply','ticket_decide'].includes(command.action);
      const protectedWrite=['publish','settle','set_language_limits','save_teacher','correct_attendance','change_sessions',
        'cancel_sessions','cancel_published_sessions','school_review','school_close','school_reopen'].includes(command.action);
      const credential=command.action==='record_credential';
      if(personal || shared || protectedWrite || (teamEnabled && !credential)){
        if(!scheduleRoles)return sendJson(res,503,{error:'Scheduling administrator access is not configured.'});
        if(!viewer)return sendJson(res,401,{error:'Sign in to Planbar to continue.'});
        if(personal && (viewer.role!=='teacher' || (command.id && command.id!==viewer.id)))
          return sendJson(res,403,{error:'Only teachers can manage their own availability.'});
        if(!personal && viewer.role!=='admin' && !['published_calendar','ticket_create','ticket_reply','ticket_list'].includes(command.action))
          return sendJson(res,403,{error:'A scheduling administrator must perform this action.'});
        if(personal || shared || protectedWrite || command.action==='published_calendar'){
          command.actor={id:viewer.id,name:viewer.name || viewer.id};
          command.actor_role=viewer.role;
          if(shared || personal || command.action==='published_calendar')command.staff_ids=staffIds();
        }
      }
      let reviewer = '';
      if (command?.action === 'record_credential') {
        const {PLANBAR_REVIEWER_NAME:name, PLANBAR_REVIEWER_TOKEN:token} = process.env;
        if (!name?.trim() || !token) return sendJson(res,503,{error:'Configure the local credential reviewer before recording evidence.'});
        if (req.headers.authorization !== 'Bearer '+token) return sendJson(res,403,{error:'Credential reviewer authentication failed.'});
        reviewer = name.trim();
      }
      const result = await new Promise((resolve, reject) => {
        const worker = execFile(python,
          [path.join(__dirname, 'schedule_workflow.py')],
          {
            timeout: process.env.PLANBAR_AI_PROVIDER === 'codex' ? 95000 : 35000,
            maxBuffer: 12_000_000,
            env: { ...process.env, PLANBAR_VERIFIED_REVIEWER: reviewer, PLANBAR_NODE_PATH: process.execPath, PLANBAR_SCHEDULE_DB: process.env.PLANBAR_SCHEDULE_DB
              || path.join(root, '.planbar-schedule.sqlite3') }
          }, (error, stdout, stderr) => {
            if (error) {
              console.error('Planbar worker error:', error.code, workerFailure(error, stderr));
              return reject(new Error(workerFailure(error, stderr)));
            }
            try {
              resolve(JSON.parse(stdout));
            } catch (failure) {
              reject(failure);
            }
          });
        worker.stdin.on('error', () => {});
        worker.stdin.end(JSON.stringify(command));
      }).catch((error) => ({ workerError: error instanceof SyntaxError
        ? 'The scheduling worker returned an invalid response. Check the Planbar server logs.' : error.message }));
      if (result.workerError) return sendJson(res, 500, { error: result.workerError });
      return sendJson(res, result.code === 'version_conflict' ? 409 : result.error ? 422 : 200, result);
    }

    if (p === '/api/deputat/preview' && req.method === 'POST') {
      const encoded = await readBody(req);
      if (!encoded || !/^[A-Za-z0-9+/]+={0,2}$/.test(encoded) || encoded.length % 4 !== 0) {
        return sendJson(res, 400, { error: 'Choose a valid .xlsx file.' });
      }
      const result = await new Promise((resolve, reject) => {
        const worker = execFile(python,
          [path.join(__dirname, 'deputat_preview.py')],
          { timeout: 15000, maxBuffer: 16_000_000 }, (error, stdout, stderr) => {
            if (error) {
              console.error('Planbar worker error:', error.code, workerFailure(error, stderr));
              return reject(new Error(workerFailure(error, stderr)));
            }
            try {
              resolve(JSON.parse(stdout));
            } catch (failure) {
              reject(failure);
            }
          });
        worker.stdin.on('error', () => {});
        worker.stdin.end(Buffer.from(encoded, 'base64'));
      }).catch((error) => ({ workerError: error instanceof SyntaxError
        ? 'The workbook preview worker returned an invalid response. Check the Planbar server logs.' : error.message }));
      if (result.workerError) return sendJson(res, 500, { error: result.workerError });
      return sendJson(res, result.error ? 422 : 200, result);
    }

    if (p === '/api/health' && req.method === 'GET') {
      const g = loadGraph();
      const ai = await aiStatus();
      return sendJson(res, 200, {
        ok: true,
        teachers: g.teachers.length,
        courses: g.courses.length,
        nodes: g.nodes.length,
        edges: g.edges.length,
        llm: ai.status === 'ready' || ai.status === 'configured',
        model: ai.model ?? null,
        ai
      });
    }

    if (p === '/api/knowledge' && req.method === 'GET') {
      const graph = loadGraph();
      const inferred = await workbookProfiles();
      return sendJson(res,200,{...graph,teachers:graph.teachers.map(t=>({...t,qualifications:inferred[t.id]?.languages || {}}))});
    }

    if (p === '/api/knowledge/reload' && req.method === 'POST') {
      const g = reloadGraph();
      return sendJson(res, 200, { ok: true, teachers: g.teachers.length, courses: g.courses.length });
    }

    if (p === '/api/assistant' && req.method === 'POST') {
      const raw = await readBody(req);
      const body = raw ? JSON.parse(raw) : {};
      const message = body.message;
      if (!message || !String(message).trim()) {
        return sendJson(res, 400, { error: 'message required' });
      }
      const result = await runAssistant({
        qualifications: await workbookProfiles(),
        message: String(message),
        history: Array.isArray(body.history) ? body.history : [],
        context: body.context || {}
      });
      return sendJson(res, 200, result);
    }

    if (p.startsWith('/api/')) {
      return sendJson(res, 404, { error: 'not found' });
    }

    return serveStatic(req, res, p);
  } catch (e) {
    if(e.message==='body too large')return sendJson(res,413,{error:'Request too large. Use a smaller workbook or fewer sessions.'});
    console.error(e.name);
    return sendJson(res, 500, {
      text: 'The service could not complete the request. Check the course details and try again.',
      error: 'The service could not complete the request. Check the course details and try again.',
      action: null,
      mode: 'error'
    });
  }
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  http.createServer(handleRequest).listen(PORT, '127.0.0.1', () => {
    console.log(`Planbar API http://127.0.0.1:${PORT}`);
    void aiStatus().then(ai => console.log(`AI: ${ai.provider ?? 'none'} · ${ai.status} · model: ${ai.model ?? 'Codex default'} · reasoning: ${ai.reasoningEffort ?? 'default'}`));
  });
}
