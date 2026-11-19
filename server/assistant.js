import { buildSystemPrompt, ASSISTANT_TOOLS } from './prompt.js';
import { loadGraph, runTool } from './knowledge.js';

function apiConfig() {
  const apiKey = process.env.OPENAI_API_KEY || process.env.AI_GATEWAY_API_KEY || process.env.GOOGLE_API_KEY || process.env.GEMINI_API_KEY;
  if (!apiKey) return null;
  const baseURL = (process.env.OPENAI_BASE_URL || 'https://generativelanguage.googleapis.com/v1beta/openai/').replace(/\/?$/, '/');
  const model = process.env.OPENAI_MODEL || process.env.AI_MODEL || 'gemini-2.5-flash';
  return { apiKey, baseURL, model };
}

function localFallback(message) {
  const graph = loadGraph();
  const raw = String(message || '').trim();
  const lower = raw.toLowerCase();

  if (/\b(quotas?|utilisation|utilization|deputat|auslastung)\b/.test(lower)) {
    const rows = runTool('lookup_quotas').teachers
      .map((t) => `${t.name}: ${t.used}/${t.quota} (${t.pct}%)`)
      .join('\n');
    return { text: `Current Deputat (from Excel KG):\n${rows}`, action: null, mode: 'local' };
  }

  let teacher = null;
  const m = lower.match(/(?:planung|teacher)\s*(\d+)/);
  if (m) teacher = graph.teachers.find((t) => t.id === `t${m[1]}`);
  if (!teacher) {
    const sorted = graph.teachers.slice().sort((a, b) =>
      (`${b.firstName} ${b.lastName}`).length - (`${a.firstName} ${a.lastName}`).length
    );
    for (const t of sorted) {
      const full = `${t.firstName} ${t.lastName}`.toLowerCase();
      if (lower.includes(full) || lower.includes(t.lastName.toLowerCase())) {
        teacher = t;
        break;
      }
    }
  }

  const named = raw.match(/(\d{1,2})(?:\.|st|nd|rd|th)?\s*(?:\.|-|to|bis)?\s*(\d{1,2})?(?:\.|st|nd|rd|th)?\s*\.?\s*(January|February|March|April|May|June|July|August|September|October|November|December|Januar|Februar|März|Mai|Juni|Juli|Oktober|November|Dezember|Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sep|Oct|Okt|Nov|Dec|Dez)\.?/i);
  const isoPair = raw.match(/(\d{4}-\d{2}-\d{2})\s*(?:to|-|bis)\s*(\d{4}-\d{2}-\d{2})/i);
  const MONTHS = {
    january: 1, jan: 1, februar: 2, february: 2, feb: 2, march: 3, marz: 3, maerz: 3, mar: 3,
    april: 4, apr: 4, may: 5, mai: 5, june: 6, juni: 6, july: 7, juli: 7, august: 8, aug: 8,
    september: 9, sep: 9, october: 10, oktober: 10, oct: 10, okt: 10, november: 11, nov: 11,
    december: 12, dezember: 12, dec: 12, dez: 12
  };

  let from = null;
  let to = null;
  if (isoPair) {
    from = isoPair[1];
    to = isoPair[2];
  } else if (named) {
    const monKey = named[3].toLowerCase().replace('ä', 'a').replace('ö', 'o').replace('ü', 'u');
    const mon = MONTHS[monKey];
    const y = 2027;
    const d1 = Number(named[1]);
    const d2 = named[2] ? Number(named[2]) : d1;
    const pad = (n) => String(n).padStart(2, '0');
    from = `${y}-${pad(mon)}-${pad(d1)}`;
    to = `${y}-${pad(mon)}-${pad(d2)}`;
  }

  let reason = 'Unplanned absence';
  if (/\b(sick|ill|illness|krank)\b/.test(lower)) reason = 'Illness';
  else if (/\b(leave|urlaub|vacation)\b/.test(lower)) reason = 'Special leave';

  if (teacher && from && to) {
    const result = runTool('propose_change', {
      teacherId: teacher.id,
      from,
      to,
      reason,
      changeType: 'substitute'
    });
    return {
      text: `Absence for **${teacher.firstName} ${teacher.lastName}** - ${reason} - ${from} to ${to}.\nI can open a Change request now.`,
      action: result.action || null,
      mode: 'local'
    };
  }

  if (teacher) {
    const info = runTool('lookup_teacher', { teacherId: teacher.id });
    const lines = (info.courses || []).slice(0, 8).map((c) => `${c.semester}: ${c.name} (${c.ue2027} UE)`);
    return {
      text: `${info.teacher.name}: ${info.teacher.used}/${info.teacher.quota} UE (${info.teacher.pct}%)\n${lines.join('\n') || 'No courses'}\n\nTo start a Change, include dates (e.g. "Lena Hoffmann is sick 10-14 March").`,
      action: null,
      mode: 'local'
    };
  }

  return {
    text: 'Try: "Lena Hoffmann is sick 10-14 March", "Show quotas", or "Jonas Becker schedule".\n(LLM not configured - using local Excel KG fallback.)',
    action: null,
    mode: 'local'
  };
}

async function chatCompletions(cfg, body) {
  const res = await fetch(`${cfg.baseURL}chat/completions`, {
    method: 'POST',
    headers: {
      Authorization: `Bearer ${cfg.apiKey}`,
      'Content-Type': 'application/json'
    },
    body: JSON.stringify(body)
  });
  const text = await res.text();
  let data;
  try {
    data = JSON.parse(text);
  } catch {
    throw new Error(`Gemini HTTP ${res.status}: ${text.slice(0, 300)}`);
  }
  if (!res.ok) {
    throw new Error(data.error?.message || data.message || `Gemini HTTP ${res.status}`);
  }
  return data;
}

export async function runAssistant({ message, history = [], context = {} }) {
  const graph = loadGraph();
  const cfg = apiConfig();
  if (!cfg) return localFallback(message);

  const messages = [
    { role: 'system', content: buildSystemPrompt(graph, context) },
    ...history.slice(-12).map((m) => ({
      role: m.role === 'assistant' ? 'assistant' : 'user',
      content: String(m.text || m.content || '')
    })),
    { role: 'user', content: String(message || '') }
  ];

  let action = null;
  let replyText = '';
  let guard = 0;

  while (guard < 4) {
    guard += 1;
    const completion = await chatCompletions(cfg, {
      model: cfg.model,
      messages,
      tools: ASSISTANT_TOOLS,
      tool_choice: 'auto',
      temperature: 0.2
    });

    const msg = completion.choices?.[0]?.message;
    if (!msg) throw new Error('Empty Gemini response');
    messages.push(msg);

    const toolCalls = msg.tool_calls || [];
    if (!toolCalls.length) {
      replyText = msg.content || '';
      break;
    }

    for (const call of toolCalls) {
      const fn = call.function?.name;
      let args = {};
      try {
        args = JSON.parse(call.function?.arguments || '{}');
      } catch {
        args = {};
      }
      const result = runTool(fn, args);
      if (fn === 'propose_change' && result.ok && result.action) {
        action = result.action;
      }
      messages.push({
        role: 'tool',
        tool_call_id: call.id,
        content: JSON.stringify(result)
      });
    }
  }

  if (!replyText) {
    replyText = action
      ? 'I prepared a Change request. Click the button to open it.'
      : 'Done.';
  }

  return { text: replyText, action, mode: 'llm', model: cfg.model };
}
