import fs from 'fs';
import path from 'path';
import { fileURLToPath } from 'url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const root = path.join(__dirname, '..');

function extractArray(source, name) {
  const re = new RegExp(`const ${name} = (\\[[\\s\\S]*?\\n  \\];)`);
  const m = source.match(re);
  if (!m) throw new Error(`Could not extract ${name}`);
  // eslint-disable-next-line no-new-func
  return Function(`"use strict"; return (${m[1].replace(/;$/, '')});`)();
}

function extractSemesters(source) {
  const re = /const SEMESTERS = (\[[\s\S]*?\n  \];)/;
  const m = source.match(re);
  if (!m) {
    return [
      { id: 'wise-2627', label: '26W-27S' },
      { id: 'sose-27', label: '27S-27W' },
      { id: 'wise-2728', label: '27W-28S' }
    ];
  }
  // eslint-disable-next-line no-new-func
  return Function(`"use strict"; return (${m[1].replace(/;$/, '')});`)();
}

// Prefer live index.html seed (already imported from deputat.xlsx Planung sheets)
const indexPath = path.join(root, 'index.html');
const source = fs.readFileSync(indexPath, 'utf8');

const teachers = extractArray(source, 'TEACHER_SEED');
const courses = extractArray(source, 'COURSE_DEFS');
const semesters = extractSemesters(source);

const nodes = [];
const edges = [];

semesters.forEach((s) => {
  nodes.push({ id: s.id, type: 'Semester', label: s.label, props: { ...s } });
});

teachers.forEach((t) => {
  nodes.push({
    id: t.id,
    type: 'Teacher',
    label: `${t.firstName} ${t.lastName}`,
    props: {
      firstName: t.firstName,
      lastName: t.lastName,
      languages: t.languages,
      maxLevel: t.maxLevel,
      quota: t.quota
    }
  });
});

courses.forEach((c) => {
  nodes.push({
    id: c.id,
    type: 'Course',
    label: c.name,
    props: {
      name: c.name,
      language: c.language,
      level: c.level,
      time: c.time,
      weekdays: c.weekdays || [c.weekday],
      start: c.start,
      end: c.end,
      units: c.units,
      room: c.room,
      semester: c.semester,
      semesterLabel: c.semesterLabel,
      ue2027: c.ue2027 || 0,
      ue2028: c.ue2028 || 0,
      teacherId: c.teacherId
    }
  });
  if (c.teacherId) {
    edges.push({ id: `teaches-${c.teacherId}-${c.id}`, type: 'TEACHES', from: c.teacherId, to: c.id });
  }
  if (c.semester) {
    edges.push({ id: `in-${c.id}-${c.semester}`, type: 'IN_SEMESTER', from: c.id, to: c.semester });
  }
});

const byTeacher = {};
teachers.forEach((t) => {
  const mine = courses.filter((c) => c.teacherId === t.id);
  const ue = mine.reduce((n, c) => n + (Number(c.ue2027) || 0), 0);
  byTeacher[t.id] = {
    courseCount: mine.length,
    ue2027: ue,
    utilisation: t.quota ? Math.round((ue / t.quota) * 100) : 0,
    courses: mine.map((c) => c.id)
  };
});

const graph = {
  source: 'deputat.xlsx Planung sheets via index.html seed',
  generatedAt: new Date().toISOString(),
  semesters,
  teachers,
  courses,
  nodes,
  edges,
  indexes: { byTeacher }
};

const outDir = path.join(root, 'knowledge');
fs.mkdirSync(outDir, { recursive: true });
const outPath = path.join(outDir, 'graph.json');
fs.writeFileSync(outPath, JSON.stringify(graph, null, 2));
console.log(`Wrote ${outPath}`);
console.log(`nodes=${nodes.length} edges=${edges.length} teachers=${teachers.length} courses=${courses.length}`);
