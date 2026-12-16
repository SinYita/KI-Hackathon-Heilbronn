# Planbar operations

[Project overview](README.md) · [Demo logins](#demo-logins)

## Run the demo

Use Node.js 22 or newer and Python 3.11 or 3.12. Run these commands in a macOS or Linux terminal.

```sh
git clone https://github.com/SinYita/KI-Hackathon-Heilbronn.git
cd KI-Hackathon-Heilbronn
npm ci --prefix server
python3 -m venv .venv
.venv/bin/python -m pip install -r server/requirements-preview.txt -r server/requirements-schedule.txt
npm run demo --prefix server
```

Open **[Planbar on port 8790](http://127.0.0.1:8790/)**. No API key, Codex sign-in or `.env` file is required. Each launch creates a temporary database. Press **Ctrl+C** and run the last command again to reset the demo.

## Demo logins

Use the **username** column at sign-in. These public passwords work only with the local demo command. Use sample data and keep the demo on your own computer.

| Role | Username | Password |
| --- | --- | --- |
| Administrator · Psyche | `admin` | `demo-admin` |
| Class teacher · Lena Hoffmann | `t1` | `demo-t1` |
| Substitute · Sofia Wagner | `t5` | `demo-t5` |
| Markus Weber | `t2` | `demo-t2` |
| Anna Schneider | `t3` | `demo-t3` |
| Jonas Becker | `t4` | `demo-t4` |
| Tim Fischer | `t6` | `demo-t6` |
| Clara Meyer | `t7` | `demo-t7` |

For a live presentation, use three separate browser profiles or browsers. Tabs in one profile share a login. You can also sign out and switch accounts in one window.

Planbar runs locally. Administrators schedule language classes by describing a course, filling in a form or reviewing an Excel workbook. Teachers check their own timetable, set teaching hours and request changes.

## Start an existing installation

From the project root, start the persistent local service.

```sh
npm start --prefix server
```

Leave the terminal open and visit [Planbar](http://127.0.0.1:8787/). If the site is already running, use that instance. Press **Ctrl+C** in the server terminal to stop it.

For an isolated walkthrough, follow the [demo instructions](#run-the-demo). The demo uses its own temporary database and runs on port 8790.

## First installation

Install Node.js, npm and Python 3.11 or 3.12. The AI features also use the Codex CLI.

```sh
npm ci --prefix server
python3 -m venv .venv
.venv/bin/python -m pip install -r server/requirements-preview.txt -r server/requirements-schedule.txt
[ -f .env ] || cp .env.example .env
# Configure the administrator before starting the server.
```

Before starting, set up a [private administrator login](SCHEDULING.md#publication-and-settlement-permissions) in the root `.env`. To use the local parser, set `PLANBAR_AI_PROVIDER=disabled`.

For AI support, run `server/node_modules/.bin/codex login status` and, if needed, `server/node_modules/.bin/codex login`. Set `PLANBAR_AI_PROVIDER=codex` in the project’s local `.env`. The app uses the bundled Codex CLI 0.172.0 with the Codex SDK. Set `PLANBAR_CODEX_PATH` to an absolute path only if using another compatible executable.

```dotenv
PLANBAR_CODEX_MODEL=gpt-6.2-sol
PLANBAR_CODEX_REASONING_EFFORT=high
```

Restart the service after configuration changes. Check [AI status](http://127.0.0.1:8787/api/ai/status) for `ready`, model `gpt-6.2-sol` and reasoning effort `high`. These settings apply only to Planbar.

## Schedule and publish

1. Open **Assistant** and enter the course, date and time. Google OR-Tools CP-SAT checks the requested slot first and balances annual teaching units (UE) among eligible teachers. Choose an option to review it. An administrator can then confirm publication. Even a single option needs confirmation.
2. For a batch, choose **Assistant → Excel + → Import and check**. Review pending rows and select **Generate schedule draft**. Keep assigned teachers and rooms or enter `Auto` for unassigned fields. For manual entry, select **Create → Create draft**. See [Scheduling](SCHEDULING.md).
3. Review the draft, select **Publish**, then **View on Dashboard**. **Assistant → Saved plans** lists the 50 most recent plans by course and date. **Clear chat** discards the conversation and unsaved edits. Saved plans remain available.

### Assistant examples

| Task | Example | Result |
|---|---|---|
| Propose a course | Create English A1 on 2032-12-16 11:00-12:00 | Check the requested time before suggesting alternatives on the same day. |
| Change a proposal | Change to 14:00-15:00, room R 2.04 | Invalidate the previous choice and check availability again. |
| Select | Choose the second option | Review the date, teacher, room and UE. |
| Publish | Confirm and publish | Verify the administrator and recheck the selected option. |
| Check classes | What classes are on today? | Show published sessions excluding cancellations. |
| Check workload | Show this week’s workload | Separate scheduled and completed UE. |
| Check qualifications | Who can teach English A1? | Check teaching evidence and limits. Availability depends on the date. |
| Discard | Cancel | Clear the proposal and leave published classes unchanged. |

Times use Europe/Berlin. Both `12.16` and `16.12.2032` refer to December 16. A missing year defaults to the next occurrence. Use YYYY-MM-DD across years. A lookup ends the current proposal.

## Troubleshooting

- If port 8787 is occupied, check [Planbar](http://127.0.0.1:8787/) before starting a second instance. To use [port 8788](http://127.0.0.1:8788/), run `PORT=8788 npm start --prefix server`.
- For missing dependencies, repeat the Node and Python installation commands above.
- If AI is unavailable, check the status page, Codex sign-in and local configuration. Standard Excel imports still work with AI header matching disabled.

## Administrator sign-in and attribution

Use **Sign in** with the configured account. A fresh installation needs [configured identities](SCHEDULING.md#publication-and-settlement-permissions).

A session lasts up to eight hours. A refresh retains it. Signing out or restarting the service ends it. The server verifies each write, takes the publisher’s identity from the session and records the publication time in UTC. The page shows local time. Any view switch affects presentation only.

## Attendance and cancellations

One UE is 45 minutes. A published class remains **Scheduled** until its Berlin end time. Planbar then marks it **Completed** and counts the scheduled UE. The visible page refreshes within roughly 30 seconds. When the page is closed, the next read catches up. Planbar preserves manual corrections.

**Cancel session** sets actual UE to zero and preserves planned UE. Repeating a cancellation has no additional effect. Use **Correct attendance or record an exception** to record a changed date, teacher or UE. Annual targets and carryover still require review.

## Published and reference schedules

[Dashboard](http://127.0.0.1:8787/#dashboard) shows published sessions and totals for the displayed year and semester. [History](http://127.0.0.1:8787/#history) lets you filter the reference timetable by course, teacher, room and semester. Select a sample date for the corresponding week. These estimates do not reserve resources or count as attendance. Older reference links open History.

## Teacher accounts and requests

1. Administrators open **Dashboard → Teachers → Teacher sign-in → Create teacher login**. Share the displayed username (for example, `t2`) and password privately. Sign in with the username, not the teacher’s full name. The password is shown only once and can be reused until it is reset or the account is disabled. Resetting or disabling a managed account revokes its sessions. File-managed accounts remain in the configuration.
2. Teachers use separate devices or browser profiles connected to one server. Tabs in the same profile share a session. The default listener is local to 127.0.0.1. Use a school-approved secure connection for other devices.
3. Teachers can request changes only for their own published sessions. In **Ticket → Incoming**, substitutes accept or decline. Every substitute in a group must accept before an administrator can approve. One refusal ends the entire request.
4. The administrator checks the dates, rooms and responses before choosing **Approve** or **Reject**. Approval rechecks qualifications and availability. **Log** records the user and time. The page checks tickets every 12 seconds while visible. Use **Refresh tickets** for an immediate check. Planbar does not email participants.

Creating the first teacher account enables sign-in for shared data. Keep the database, its adjacent `.staff.json` file and administrator configuration together in private backups. Do not commit credentials. Resubmit unsigned requests from older browser-only demos.

## School year close

Use **Dashboard → School year → Load year** to combine all published and settled plans across semesters. Drafts and examples are excluded. **Attendance and annual UE** reviews a single plan only.

- Planned UE follow the scheduled date and teacher. Actual UE follow the recorded date and teacher. A cancelled class retains its planned UE and contributes zero actual UE. Teachers are grouped by ID and parallel classes remain separate.
- **Session breakdown** shows individual classes. A teacher without sessions, target evidence or nonzero opening carryover needs no decision.
- Resolve outstanding classes and requests before closing. Confirm one target, its source, a signed carryover and the rule behind it for each teacher. Source targets are comparison values and are never added together across plans.
- The previous closed year supplies the opening balance. Closing locks the year. Reopen later dependent years first and give a reason. The history preserves prior decisions.

## Teacher profile and availability

**Schedule** shows a weekly desktop timetable or a mobile agenda. Grey entries identify classes covered by colleagues and are excluded from the teacher’s total. A substitute sees the original teacher’s name. **Profile** shows the username, teaching levels, target, planned and actual UE by year. Administrators maintain identity and eligibility. Older profile links still work.

| Task | Where to go | Effect |
|---|---|---|
| Set future hours | Profile → Plan hours → Effective from → Review changes → Save teaching hours | The optional end date is inclusive. Earlier applicable hours resume afterwards. Edit or remove future rules under Upcoming changes. |
| Set a weekly pattern | Selected hours only, Unavailable every day or No weekly limits | A day can contain several periods. Existing bookings and leave still apply. |
| Report leave | Change → Time off & conflicts → Add leave → Save time off | All-day leave includes both dates. Clear All day for a continuous partial-day interval. Remove and save to withdraw leave. |
| Resolve conflicts | Review in Change or Change → Class changes | Request cover, postponement or cancellation. Saving hours or leave never sends invitations or changes published classes. |

The conflict list shows each class once with its reasons. **Request cover** invites the chosen teacher. Batch review selects unresolved sessions without pending tickets. Check the choices before **Submit request**. If nobody is available, use **Request change**. Postponements check hours, leave, rooms and closures at submission and approval.

The schedule and UE stay unchanged until approval. Approved cover transfers the selected sessions and planned UE. The substitute earns actual UE after completion. Declined or conflicting requests do not transfer workload. Use **Reload** after edits in another window. Withdrawing leave does not withdraw a submitted ticket.

## Local checks

Run the following commands from the project root. Browser checks use Playwright and local Chrome on ports 19817, 19819, 19821 and 19825. Tests use temporary databases and accounts and read the reference workbook without changing it. Set `PLANBAR_TEST_EVIDENCE` for screenshots.

```sh
.venv/bin/python -m unittest discover -s server -p 'test_*.py'
node --test server/test_schedule_intent.mjs server/test_assistant_flow.mjs server/test_demo.mjs
```

Install the optional browser test tools outside the project. These checks use a local Chrome installation.

```sh
TEST_DIR=$(mktemp -d)
npm install --prefix "$TEST_DIR" --no-audit --no-fund playwright jsdom@31
export NODE_PATH="$TEST_DIR/node_modules"
node server/test_registrar_ui.cjs
node server/test_team_ui.cjs
node server/test_assistant_ui.cjs
node server/test_availability_ui.cjs
```

With the same dependencies, run the in-memory interface tests.

```sh
node --test server/test_assistant_dom.cjs server/test_teacher_settings_dom.cjs
```

The compiled stylesheet is included. Rebuild only after changing style classes.

```sh
npx --yes tailwindcss@3.4.17 -c server/tailwind.config.cjs -i server/styles.css -o planbar.css --minify
```
