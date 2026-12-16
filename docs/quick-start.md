# Run the Planbar demo

Use macOS or Linux with Git, Node.js 22+ and Python 3.11 or 3.12. Make sure `python3` selects that Python version.

## Install and start

If you already have the project, skip the first two commands and start in the project root.

```sh
git clone https://github.com/SinYita/KI-Hackathon-Heilbronn.git
cd KI-Hackathon-Heilbronn
npm ci --prefix server
python3 -m venv .venv
.venv/bin/python -m pip install -r server/requirements-preview.txt -r server/requirements-schedule.txt
npm run demo --prefix server
```

Open [Planbar on port 8790](http://127.0.0.1:8790/). The demo uses a temporary database and a local parser. It runs the scheduling engine without a Codex login. Press **Ctrl+C** and run the last command again to reset the data.

## Demo logins

Use the username at sign-in. These sample passwords work only in demo mode.

| Account | Username | Password |
| --- | --- | --- |
| Administrator | `admin` | `demo-admin` |
| Lena Hoffmann | `t1` | `demo-t1` |
| Sofia Wagner | `t5` | `demo-t5` |
| Markus Weber | `t2` | `demo-t2` |
| Anna Schneider | `t3` | `demo-t3` |
| Jonas Becker | `t4` | `demo-t4` |
| Tim Fischer | `t6` | `demo-t6` |
| Clara Meyer | `t7` | `demo-t7` |

Sign out between roles or use separate browser profiles. Tabs in the same profile share a session.

## Try a class and a substitution

1. **Admin** — In **Assistant**, enter `Schedule a German A1 class on 2027-01-13 from 10:00 to 11:30.` Choose Lena, then **Confirm and publish → View on Dashboard**.
2. **Lena** — Under **Change → Time off & conflicts**, choose **Add leave**, set both dates to the class date and choose **Save time off**. Select Sofia for the affected class and choose **Request cover**.
3. **Sofia** — Open **Ticket → Incoming** and accept the request.
4. **Admin** — Open **Ticket** and approve it. Check the same week in each teacher’s **Schedule**. Sofia now teaches the class in the original slot.

If the date has passed, choose a future teaching day and use the teachers offered for that date. Use **Refresh tickets** to see a new response.

[Project overview](../README.md) · [Persistent setup and Codex](setup.md)
