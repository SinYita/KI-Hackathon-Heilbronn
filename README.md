# Planbar

**AI-assisted timetabling and substitute management for language schools**

Describe a class in plain English or import an Excel workbook. Planbar proposes a timetable that fits your teachers and rooms. When a teacher calls in sick, Planbar finds qualified substitutes for the same time and room. Once a substitute accepts and an administrator approves, both teachers’ schedules and workloads update.

https://github.com/user-attachments/assets/1b3ef6c1-a067-4400-9d89-60d231afd48c

## Architecture

```mermaid
flowchart TD
    A[Course request] --> B[Codex or local parser]
    B --> C[Scheduling engine]
    X[Excel import] --> C
    E[Cover request] --> F[Eligible substitutes]
    F --> G[Substitute accepts]
    C -->|Schedule options| H[Admin approval]
    G --> H
    H -->|Recheck conflicts| I[(SQLite)]
```

Codex extracts course details from natural language. The demo uses a local parser. The scheduling engine checks qualifications, availability, room bookings and closures, then balances annual teaching loads. Only an administrator can publish a schedule.

## Tech stack

| Layer | Technologies |
| --- | --- |
| Interface | JavaScript, HTML, Tailwind CSS |
| API and language understanding | Node.js, OpenAI Codex SDK |
| Constraint optimization | Python, Google OR-Tools CP-SAT |
| Data and validation | SQLite, openpyxl, Pydantic |

[Demo and logins](docs/quick-start.md) · [Local setup](docs/setup.md) · [Scheduling rules](docs/scheduling.md) · [Tests](docs/testing.md)
