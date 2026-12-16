# Planbar

**AI-assisted scheduling and substitute management for language schools.**

Planbar turns plain English requests and Excel workbooks into class timetables. When a teacher calls in sick, it finds qualified substitutes who can cover the same time slot. Once a substitute accepts and an administrator approves, Planbar updates both teachers’ schedules and workloads.

https://github.com/user-attachments/assets/1b3ef6c1-a067-4400-9d89-60d231afd48c

## Architecture

```mermaid
flowchart LR
    A[Course request] --> B[AI or local parser]
    B --> D[Scheduling engine]
    C[Excel import] --> D
    D --> E[Admin approval]
    E -->|Recheck conflicts| F[(SQLite)]
    F --> G[Timetable]
```

The scheduling engine checks teacher qualifications, availability, rooms and school closures. It balances annual teaching loads and rechecks conflicts before publication.

## Tech stack

| Layer | Technologies |
| --- | --- |
| Frontend | JavaScript, HTML, Tailwind CSS |
| API and AI | Node.js, OpenAI Codex SDK (optional) |
| Scheduling | Python, Google OR-Tools CP-SAT |
| Data | SQLite, openpyxl, Pydantic |

[Run the demo](OPERATIONS.md#run-the-demo) · [Scheduling rules](SCHEDULING.md)
