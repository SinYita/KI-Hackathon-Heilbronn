# Scheduling in Planbar Assistant

For the public sample logins, use the [isolated demo](OPERATIONS.md#run-the-demo). For persistent schedules, follow the [first installation guide](OPERATIONS.md#first-installation) and configure an administrator. Run these commands from the project root.

```sh
npm ci --prefix server
python3 -m venv .venv
.venv/bin/python -m pip install -r server/requirements-preview.txt -r server/requirements-schedule.txt
node server/index.mjs
```

Open [Assistant](http://127.0.0.1:8787/#assistant). Describe a course in English or select **Excel + → Import and check**. Codex distinguishes new requests, edits, questions and requests that need clarification. It extracts constraints. Only an administrator can confirm publication. A local parser double-checks complete single-session requests and can handle them if AI times out. Questions use read-only access. Both scheduling paths use Google OR-Tools CP-SAT and recheck conflicts before publication.

## Times, resources and annual teaching units (UE)

- **Assistant** checks qualified teachers and available rooms for the requested time first. It offers other times on the same day only if the requested single session cannot fit. Even a single alternative needs confirmation. Select it and confirm, or explicitly request “Confirm and publish option 1”. Each option shows the projected annual UE and target, with an over-target warning when applicable. Recurring courses prioritize complete sessions within the requested window before balancing workloads.
- **Excel** needs headers in the first 25 rows for course name, date range or start and end dates, and UE by year. Check weekdays, times, sessions, UE per session and annual totals. Specified times, teachers and rooms remain fixed. On a teacher sheet such as `Planung 2`, an empty teacher cell inherits the sheet number. Other blank teacher or room fields allow automatic assignment. To release an assignment, enter `Auto`, select **Use these details** and give the reason. Enter `Online` for remote teaching. **Generate schedule draft** assigns eligible rows together and keeps each row's teacher and room consistent across sessions. Resolve conflicts or correct time slots manually.
- **Availability** checks qualifications, limits, published and settled sessions, actual substitutions and rescheduling, competing assignments in the batch and known closures. Cancellation releases the resources. Under **Profile → Plan hours**, enter weekly hours with an effective date and optional inclusive end date. Preview conflicts before saving. Record full or partial days off under **Change → Time off & conflicts**. Assistant and Excel apply the rules for each session date and check again at publication. Request changes to published sessions separately. The solver can fill an unspecified teacher but flags an unavailable named teacher without replacing them. Every session must fit any teacher and room windows supplied through the Excel API. Preferred days and a clear calendar do not guarantee attendance. Verify unrecorded leave and closures with the school.
- **Workload** combines existing and proposed UE by teacher and calendar year. Completed sessions use actual teacher, date and UE. Upcoming sessions use planned values. Cancelled sessions are excluded. Use a uniquely attributable annual target or fall back to the profile quota when targets conflict or are missing. The solver minimizes the sum of squared deviations divided by each target. Annual settlement still requires confirmed targets and carryover evidence.
- **Testing** uses `node --test server/test_schedule_intent.mjs server/test_assistant_flow.mjs` and `.venv/bin/python -m unittest discover -s server -p 'test_*.py'`. With Playwright and Chrome, run `node server/test_assistant_ui.cjs`. A temporary school and synthetic workbooks cover option selection, conflict checks, parallel classes, publication and Dashboard retrieval.

## Publication and attendance

Review the entire batch and clear conflicts before publication. Published Excel drafts appear on Dashboard with the publisher and time. Sessions remain Scheduled until they end, when they become Completed and count toward actual UE. An administrator can select **Cancel session** in course details. Cancelled sessions contribute zero actual UE and keep their planned UE.

Use **Attendance and annual UE → Correct attendance or record an exception** for changes to dates, teachers or UE. Planned UE follows the original teacher and date. Actual UE follows the person and date of delivery. Settlement retains workbook targets, actuals, pending values and formulas. Confirm the effective annual target including any approved opening balance, the signed carryover and the evidence for each. Missing items remain pending until all teacher years are confirmed.

Publication and settlement records stay on the local server. Refreshing Dashboard reads official plans without importing duplicates. Unpublished demo entries never count automatically as actual teaching. Open historical records by ID under **Saved plans**. P5 rows 18–20 and P7 row 17 still await aim confirmation.

## AI review

**Ask AI about issues** can include selected issues, pending rows or the latest error. Expand **Review selected details** before clicking **Send to AI**. The official Codex SDK reuses the local Codex login. If prompted, run `codex login` and restart Planbar. Optional AI header matching sends only unfamiliar header names. Issue summaries are sent only when you select **Send to AI**. AI suggestions cannot approve, publish or settle annual UE.

## Requests and publication checks

1. A single entry point handles new courses, changes, questions and clarification. The model returns only constrained fields. Conflicting explicit dates, times or rooms need clarification. Complete single sessions can proceed offline.
2. Schedule, workload and qualification queries use read-only access to official data. Schedules reflect effective teachers and rescheduled dates. Cancelled sessions free their slots. A query invalidates previous options.
3. Each option ID identifies the sessions, teacher, time, room, UE, teaching evidence and annual load. It grants no permissions.
4. Selection alone opens a confirmation view. An administrator must confirm or explicitly publish a specified option. The server verifies the session, solves again against current data, matches the option, creates and validates the sessions, publishes and stores a receipt in one SQLite write transaction. Changed options require a new choice. Failures roll back and retries cannot publish twice.
5. The server supplies rooms and configured closures. Clients can narrow the choices. Recurring courses skip statutory holidays in Baden-Württemberg, calculated by year. Choose another date for a conflicting fixed session. Sample school breaks are separate. Verify capacity, equipment, unrecorded closures and absences with the school. Annual workload targets trigger warnings when exceeded.

## Qualifications and renewal

The server reads positive UE entries with explicit language and CEFR level from the teacher sheets in `deputat.xlsx`. This provides evidence of teaching experience. Formal credentials require separate evidence. Levels apply within one language, so German C1 covers German A1 through C1. Review flags unknown teachers, missing languages or levels and requests above the supported level. Exceptions need a trusted credential source. Confirm dates, availability and rooms separately. A new request cannot raise a qualification. Teacher details, candidate filtering and Assistant share one profile.

**Review schedules** opens a record. For a published or settled plan, enter **Baseline year** and choose **Preview next year** to create a separate review. Sessions align with nearby matching weekdays in the next year. Compare dates for each class and verify holidays, resources and UE. The original plan stays intact. A natural-language preview can accept a single-session reschedule. **Start a new request** clears the context.

### Teacher qualification evidence

Create, substitution approval and the scheduling worker check teacher identity, course language and CEFR level against the reference workbook and recorded credentials. The local Create calendar remains in the browser. The server stores the accepted assignment and evidence. The solver also requires a verified profile. Resource skills alone cannot authorize teaching.

For the local single-reviewer deployment, set `PLANBAR_REVIEWER_NAME` and a private `PLANBAR_REVIEWER_TOKEN` in the server environment and restart it. An administrator can open a teacher profile or an Assistant review row, enter the credential language, highest level and HTTPS document reference, and authenticate with that token. Use a stable document reference without embedded access tokens. The reviewer checks the referenced document. The server binds the record to the teacher and records the configured reviewer and UTC time. Reopened plans show the evidence used. Older free-text notes remain readable but cannot authorize publication.

### Shared requests and school year close

Create or disable logins under **Teacher sign-in** in a teacher profile. Use separate browser profiles on the same service for different users. The assigned substitute must respond under **Ticket** before an administrator approves. Approval and schedule updates share one transaction. Conflicts leave the entire request pending.

Under **Dashboard → School year**, combine UE across plans by calendar year. Check targets and carryovers before locking the school year. Settling one plan leaves the school year open. See [School year close](OPERATIONS.md#school-year-close) for aggregation and reopening rules.

### Publication and settlement permissions

At startup the server reads `PLANBAR_SCHEDULE_IDENTITIES`. Configure a unique `id`, a role (`admin` or `teacher`) and the lowercase hexadecimal SHA-256 digest of each personal access token. See `.env.example`. Run the following locally once per person. Share the first line privately with that user and put the second line in the server configuration. Restart after configuration changes.

```sh
node -e "const c=require('node:crypto'), t=c.randomBytes(32).toString('base64url'); console.log(t); console.log(c.createHash('sha256').update(t).digest('hex'))"
```

Use **Sign in** once for publication, attendance and annual reviews. The HttpOnly, SameSite=Strict cookie expires after 8 hours, sign-out or server restart. The server checks authorization on every write.

An administrator entry may include a name, for example `{"id":"admin","name":"Psyche","role":"admin","sha256":"<password SHA-256>"}`. The server records the authenticated name and publication time and ignores any actor supplied in the request. Accounts without a configured name provide one at sign-in for that session.

HTTP clients can use Bearer authentication in the Authorization header. An absent or invalid identity returns 401. Teachers attempting administrator actions receive 403. Missing or invalid administrator configuration returns 503. Reviewer credentials are configured separately.
