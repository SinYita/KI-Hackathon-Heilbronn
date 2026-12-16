import fs from 'fs';
import path from 'path';
import { fileURLToPath } from 'url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const graphPath = path.join(__dirname, '..', 'knowledge', 'graph.json');

let cache = null;

export function loadGraph() {
  if (cache) return cache;
  if (!fs.existsSync(graphPath)) {
    throw new Error('knowledge/graph.json missing. Run: npm run build:kg');
  }
  cache = JSON.parse(fs.readFileSync(graphPath, 'utf8'));
  return cache;
}

export function reloadGraph() {
  cache = null;
  return loadGraph();
}

function matchTeacher(graph, { teacherId, name } = {}) {
  if (teacherId) {
    return graph.teachers.find((t) => t.id === teacherId) || null;
  }
  if (!name) return null;
  const lower = String(name).toLowerCase();
  const m = lower.match(/(?:planung|teacher)\s*(\d+)/);
  if (m) {
    const id = `t${m[1]}`;
    return graph.teachers.find((t) => t.id === id) || null;
  }
  return graph.teachers.find((t) => {
    const full = `${t.firstName} ${t.lastName}`.toLowerCase();
    return full === lower || full.includes(lower) || t.firstName.toLowerCase() === lower || t.lastName.toLowerCase() === lower;
  }) || null;
}

export function runTool(name, args = {}) {
  const graph = loadGraph();

  if (name === 'lookup_quotas') {
    return {
      teachers: graph.teachers.map((t) => {
        const idx = graph.indexes.byTeacher[t.id] || {};
        return {
          id: t.id,
          name: `${t.firstName} ${t.lastName}`,
          used: idx.ue2027 || 0,
          quota: t.quota,
          pct: idx.utilisation || 0
        };
      })
    };
  }

  if (name === 'lookup_teacher') {
    const t = matchTeacher(graph, args);
    if (!t) return { error: 'Teacher not found', hint: 'Use Teacher 1 through Teacher 7 or t1 through t7' };
    const idx = graph.indexes.byTeacher[t.id] || {};
    const courses = graph.courses.filter((c) => c.teacherId === t.id).map((c) => ({
      id: c.id,
      name: c.name,
      semester: c.semesterLabel || c.semester,
      time: c.time,
      start: c.start,
      end: c.end,
      ue2027: c.ue2027 || 0,
      language: c.language,
      level: c.level
    }));
    return {
      teacher: {
        id: t.id,
        name: `${t.firstName} ${t.lastName}`,
        languages: t.languages,
        maxLevel: t.maxLevel,
        quota: t.quota,
        used: idx.ue2027 || 0,
        pct: idx.utilisation || 0
      },
      courses
    };
  }

  if (name === 'search_courses') {
    const q = String(args.query || '').toLowerCase();
    let list = graph.courses.slice();
    if (args.teacherId) list = list.filter((c) => c.teacherId === args.teacherId);
    if (args.semester) list = list.filter((c) => c.semester === args.semester);
    if (q) {
      list = list.filter((c) =>
        c.name.toLowerCase().includes(q) ||
        (c.language || '').toLowerCase().includes(q) ||
        (c.level || '').toLowerCase().includes(q) ||
        (c.room || '').toLowerCase().includes(q)
      );
    }
    return {
      count: list.length,
      courses: list.slice(0, 25).map((c) => ({
        id: c.id,
        name: c.name,
        teacherId: c.teacherId,
        semester: c.semesterLabel || c.semester,
        start: c.start,
        end: c.end,
        time: c.time,
        ue2027: c.ue2027 || 0
      }))
    };
  }

  if (name === 'propose_change') {
    const t = matchTeacher(graph, { teacherId: args.teacherId });
    if (!t) return { ok: false, error: 'Unknown teacherId' };
    if (!args.from || !args.to) return { ok: false, error: 'from and to are required (YYYY-MM-DD)' };
    const reason = args.reason || 'Unplanned absence';
    const changeType = args.changeType || 'substitute';
    return {
      ok: true,
      action: {
        kind: 'apply-absence',
        label: 'Open change request',
        payload: {
          teacher: { id: t.id, firstName: t.firstName, lastName: t.lastName },
          from: args.from,
          to: args.to,
          reason,
          changeType,
          courseId: args.courseId || null,
          note: args.note || ''
        }
      }
    };
  }

  return { error: `Unknown tool: ${name}` };
}
