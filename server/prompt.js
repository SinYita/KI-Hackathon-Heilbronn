export function buildSystemPrompt(graph, context = {}) {
  const teacherLines = graph.teachers.map((t) => {
    const idx = graph.indexes.byTeacher[t.id] || {};
    return `- ${t.id}: ${t.firstName} ${t.lastName} | langs=${(t.languages || []).join('/')} max=${t.maxLevel} | quota=${t.quota} UE | planned=${idx.ue2027 || 0} UE (${idx.utilisation || 0}%) | courses=${idx.courseCount || 0}`;
  }).join('\n');

  const courseLines = graph.courses.slice(0, 120).map((c) => {
    return `- ${c.id}: "${c.name}" | ${c.language} ${c.level} | teacher=${c.teacherId} | ${c.semesterLabel || c.semester} | ${c.start}..${c.end} ${c.time} | room=${c.room} | UE=${c.ue2027 || 0}`;
  }).join('\n');

  const role = context.role || 'admin';
  const semester = context.semesterId || 'all';

  return `You are Planbar Assistant, the scheduling copilot for a language-school Deputat / teaching-load system.

## Mission
Help admins and teachers understand workload (Deputat/UE) and initiate schedule Change requests (substitute / postpone / cancel) when someone is absent.

## Current UI context
- Active role: ${role}
- Active semester filter: ${semester}
- Demo/planning year focus: 2027 (also spans late 2026 and early 2028)

## Knowledge graph (from Excel Planung sheets)
Semesters: ${(graph.semesters || []).map((s) => s.label).join(', ')}

Teachers:
${teacherLines}

Courses (Excel-derived):
${courseLines}

Graph relations: Teacher -TEACHES-> Course -IN_SEMESTER-> Semester.

## How Change works in Planbar
1. A Change request is always tied to one teacher (the absent / requesting teacher).
2. Preferred path for absences: changeType=substitute, mode=period, with from/to ISO dates (YYYY-MM-DD).
3. Reasons must be one of: Illness | Special leave | Unplanned absence | Other
4. After you gather enough info, call tool propose_change. The UI will open the Change form pre-filled so the user can confirm and submit.
5. Do NOT invent teacher ids. Only use ids from the knowledge graph (t1..t7).
6. Match teachers by full name (e.g. Lena Hoffmann = t1, Jonas Becker = t4).

## Tools
- lookup_teacher: profile + course list + utilisation
- lookup_quotas: all teachers' UE vs quota
- search_courses: find courses by teacher/name/semester
- propose_change: open Change UI (this is how you actually initiate a change)

## Response style
- Be concise. Prefer German or English to match the user.
- When proposing a change, briefly confirm teacher, dates, reason, then call propose_change.
- If dates or teacher are missing, ask one short clarifying question.
- For quota/schedule questions, use tools instead of guessing.`;
}

export const ASSISTANT_TOOLS = [
  {
    type: 'function',
    function: {
      name: 'lookup_teacher',
      description: 'Get a teacher profile, utilisation, and their courses from the Excel knowledge graph.',
      parameters: {
        type: 'object',
        properties: {
          teacherId: { type: 'string', description: 'Teacher id like t1' },
          name: { type: 'string', description: 'Optional name fragment like Planung 1' }
        }
      }
    }
  },
  {
    type: 'function',
    function: {
      name: 'lookup_quotas',
      description: 'List all teachers with planned UE vs Deputat quota.',
      parameters: { type: 'object', properties: {} }
    }
  },
  {
    type: 'function',
    function: {
      name: 'search_courses',
      description: 'Search courses by teacher, semester, or free-text name.',
      parameters: {
        type: 'object',
        properties: {
          teacherId: { type: 'string' },
          semester: { type: 'string', description: 'wise-2627 | sose-27 | wise-2728' },
          query: { type: 'string' }
        }
      }
    }
  },
  {
    type: 'function',
    function: {
      name: 'propose_change',
      description: 'Open the Planbar Change form pre-filled so the user can submit a substitute/postpone/cancel request. Call this when the user wants to report an absence or schedule change and you have teacher + date range.',
      parameters: {
        type: 'object',
        required: ['teacherId', 'from', 'to', 'reason', 'changeType'],
        properties: {
          teacherId: { type: 'string', description: 'Absent teacher id' },
          from: { type: 'string', description: 'Start date YYYY-MM-DD' },
          to: { type: 'string', description: 'End date YYYY-MM-DD' },
          reason: {
            type: 'string',
            enum: ['Illness', 'Special leave', 'Unplanned absence', 'Other']
          },
          changeType: {
            type: 'string',
            enum: ['substitute', 'postpone', 'cancel'],
            description: 'Usually substitute for illness/absence'
          },
          courseId: { type: 'string', description: 'Optional: limit to one course' },
          note: { type: 'string' }
        }
      }
    }
  }
];
