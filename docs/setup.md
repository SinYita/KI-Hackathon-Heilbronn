# Persistent local setup

Use this mode to keep schedules across restarts or enable Codex. For disposable data and sample accounts, use the [demo](quick-start.md).

## Start with a private administrator

Follow the [installation commands](quick-start.md#install-and-start) through the Python dependency installation. Stay in the project root.

Run this in a private terminal to create a password and a configuration line. The first command preserves an existing `.env`.

```sh
[ -f .env ] || cp .env.example .env
node - <<'NODE'
const crypto = require('node:crypto')
const password = crypto.randomBytes(32).toString('base64url')
const sha256 = crypto.createHash('sha256').update(password).digest('hex')
const user = { id: 'registrar', name: 'Registrar', role: 'admin', sha256 }
console.log('Password for registrar:', password)
console.log('PLANBAR_SCHEDULE_IDENTITIES=' + JSON.stringify([user]))
NODE
```

1. Store the password privately. For a fresh setup, replace the commented `PLANBAR_SCHEDULE_IDENTITIES` example in `.env` with the second output line. For an existing installation, preserve existing accounts and use unique usernames and password digests.
2. Choose the [language mode](#language-mode), then run `npm start --prefix server`. Open [Planbar on port 8787](http://127.0.0.1:8787/) and sign in as `registrar` with the generated password.

## Language mode

`npm ci` installs the OpenAI Codex SDK. The example configuration enables Codex. Set `PLANBAR_AI_PROVIDER` before startup.

| Setting in `.env` | Behavior |
| --- | --- |
| `disabled` | The local parser supports explicit single-session requests. Standard Excel imports still work. |
| `codex` | Codex interprets requests and edits. It can also help match unfamiliar workbook headers and review selected import issues. |

For Codex, run `server/node_modules/.bin/codex login`, then `server/node_modules/.bin/codex login status`. Leave the model unset to use the CLI default or choose a model available to your account. Restart after configuration changes. Check [AI status](http://127.0.0.1:8787/api/ai/status). A `ready` result confirms CLI sign-in. It does not test a model response.

Review data before sending it to the model. The import review shows the selected details before **Send to AI**. The model cannot approve publication or settle teaching hours.

## Teacher access and storage

- In **Dashboard → Teachers**, open a teacher profile and choose **Teacher sign-in → Create teacher login**. Use the username (for example, `t2`) at sign-in. The password appears once. Share it privately with the teacher along with their username. The password stays valid until reset or disabled.
- Resetting or disabling a managed login ends its sessions. File-configured accounts are managed in `.env`. Sessions also end at sign-out, server restart or after eight hours.
- Keep `.env`, `.planbar-schedule.sqlite3` and its adjacent `.staff.json` file private. Back them up together with the service stopped. `PLANBAR_SCHEDULE_DB` changes the database path.
- The service listens on `127.0.0.1`. Use `PORT=8788 npm start --prefix server` to change its port. The demo uses `PLANBAR_DEMO_PORT` instead.

[Scheduling and qualification rules](scheduling.md) · [Development checks](testing.md)
