import http from 'http';
import fs from 'fs';
import path from 'path';
import { fileURLToPath, pathToFileURL } from 'url';
import { runAssistant } from './assistant.js';
import { loadGraph, reloadGraph } from './knowledge.js';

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
    'Access-Control-Allow-Origin': '*',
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
        req.destroy();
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
  if (!filePath.startsWith(root)) {
    res.writeHead(403);
    return res.end('Forbidden');
  }
  if (!fs.existsSync(filePath) || fs.statSync(filePath).isDirectory()) {
    res.writeHead(404);
    return res.end('Not found');
  }
  const ext = path.extname(filePath).toLowerCase();
  res.writeHead(200, { 'Content-Type': MIME[ext] || 'application/octet-stream' });
  fs.createReadStream(filePath).pipe(res);
}

const server = http.createServer(async (req, res) => {
  const url = new URL(req.url || '/', `http://${req.headers.host || '127.0.0.1'}`);
  const p = url.pathname;

  if (req.method === 'OPTIONS') {
    res.writeHead(204, {
      'Access-Control-Allow-Origin': '*',
      'Access-Control-Allow-Headers': 'Content-Type',
      'Access-Control-Allow-Methods': 'GET,POST,OPTIONS'
    });
    return res.end();
  }

  try {
    if (p === '/api/health' && req.method === 'GET') {
      const g = loadGraph();
      return sendJson(res, 200, {
        ok: true,
        teachers: g.teachers.length,
        courses: g.courses.length,
        nodes: g.nodes.length,
        edges: g.edges.length,
        llm: !!(process.env.OPENAI_API_KEY || process.env.AI_GATEWAY_API_KEY || process.env.GOOGLE_API_KEY || process.env.GEMINI_API_KEY),
        model: process.env.OPENAI_MODEL || process.env.AI_MODEL || null
      });
    }

    if (p === '/api/knowledge' && req.method === 'GET') {
      return sendJson(res, 200, loadGraph());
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
    console.error(e);
    return sendJson(res, 500, {
      text: `Assistant error: ${e.message || e}`,
      action: null,
      mode: 'error'
    });
  }
});

server.listen(PORT, '127.0.0.1', () => {
  console.log(`Planbar API http://127.0.0.1:${PORT}`);
  console.log(`model: ${process.env.OPENAI_MODEL || 'n/a'}`);
  console.log(`LLM: ${process.env.OPENAI_API_KEY || process.env.AI_GATEWAY_API_KEY || process.env.GOOGLE_API_KEY || process.env.GEMINI_API_KEY ? 'configured' : 'local fallback'}`);
});
