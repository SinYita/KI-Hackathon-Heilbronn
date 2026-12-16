# Planbar

**AI-assisted scheduling and substitute management for language schools.**

KI Hackathon Heilbronn · Second place

A new class needs a qualified teacher, an open room and a time that works. If the teacher calls in sick, the school needs cover without disrupting students. Planbar handles both decisions in the same timetable.

[![Watch the Planbar product demo](docs/media/planbar-preview.jpg)](docs/media/Planbar_Demo.mp4?raw=true)

**[Open the 2:20 demo](docs/media/Planbar_Demo.mp4?raw=true)** · [Video file](docs/media/Planbar_Demo.mp4) · [Run locally](#run-the-demo) · [Demo logins](#demo-logins)

| Time | What to watch for |
| --- | --- |
| 00:00 | Why a free room alone cannot solve a timetable conflict |
| 00:23 | Describe a German A1 class, review three options and publish to the Dashboard |
| 00:45 | Report an absence, choose a substitute, collect acceptance and approve the change |
| 01:29 | Manage teacher profiles and future teaching hours |
| 01:42 | Import eight weekly courses from Excel. Three meetings each produce 24 sessions for review |
| 01:49 | Compare the weekly timetable, teacher workloads and annual teaching units |
| 02:02 | Ask the Assistant about classes, qualifications and workloads |

The film uses sample data, animated product views and synthetic English narration. The scheduling walkthrough uses the local parser and the real scheduling engine. If GitHub does not preview the MP4, open the video file and select **Download raw file**.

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

## Follow the film

### 1. Publish a class

Sign in as `admin`, open **Assistant** and paste this request.

> Schedule a German A1 class on 2027-01-13 from 10:00 to 11:30.

Choose **Lena Hoffmann**, review the room and workload, then select **Confirm and publish → View on Dashboard**. The class lasts 90 minutes, or two teaching units (UE). Times use Europe/Berlin.

If the date has passed, use another future teaching day throughout the walkthrough. Candidate names may change with the date and existing bookings.

### 2. Find cover without cancelling

| Who | Action | Result |
| --- | --- | --- |
| Lena (`t1`) | **Change → Time off & conflicts → Add leave**. Set both dates to January 13, 2027 and save. | Planbar flags German A1 and keeps the original booking. |
| Lena | Select **Sofia Wagner** under the affected class and choose **Request cover**. | Sofia receives a ticket. |
| Sofia (`t5`) | Open **Ticket → Incoming** and select **Accept**. | The request awaits administrator approval. |
| Administrator | Open **Ticket**, review the response and select **Approve**. | Planbar checks for conflicts again, updates both timetables and transfers the planned UE. |

Select **Refresh tickets** if the request has not appeared yet. Check **Schedule** for both teachers in the week of January 11. The class keeps its original time and room.

## How Planbar makes decisions

| Component | Responsibility |
| --- | --- |
| Assistant | Optional Codex integration interprets requests, edits and questions. A local parser handles supported requests without a model. |
| Scheduling engine | Python and Google OR-Tools CP-SAT check teaching levels, availability, bookings, rooms and closures. The engine considers annual workloads and flags excess hours. |
| Administrator | Reviews proposals and approves publication or changes. The server rechecks the selected option before writing to SQLite. |

Teaching levels come from the school records and verified entries. Staff still confirm formal credentials, room capacity and equipment. A recorded absence blocks new assignments and flags affected bookings for review.

## More workflows

- **Teachers** can set weekly hours with future start and end dates, request postponement or cancellation and check their own teaching totals.
- **Administrators** can review Excel imports, manage teachers and logins, correct completed hours and close a school year.
- **History** lets staff explore the reference timetable separately from published bookings.

## Setup and development

| Guide | Contents |
| --- | --- |
| [Operations](OPERATIONS.md) | Persistent setup on port 8787, optional Codex configuration, sign-in, teacher accounts and annual review |
| [Scheduling](SCHEDULING.md) | Workbook checks, qualifications, conflict rules and publication permissions |
| [Test commands](OPERATIONS.md#local-checks) | Python, Node.js, DOM and browser checks |

Use `npm start --prefix server` with your own [administrator configuration](SCHEDULING.md#publication-and-settlement-permissions) for persistent local work. The sample logins are scoped to `npm run demo`.
