# Development checks

Run these commands from the project root after [installing dependencies](quick-start.md#install-and-start). Tests use temporary schedules. No live Codex login is needed.

## Scheduling and API

Run the test files sequentially to limit concurrent Python workers.

```sh
.venv/bin/python -m unittest discover -s server -p 'test_*.py'
node --test --test-concurrency=1 server/test_schedule_intent.mjs server/test_assistant_flow.mjs server/test_demo.mjs
```

## Interface

Install test tools in a temporary directory. Use Node.js 22.22.2+, 24.15+ or 26+ with jsdom 31. Run the following in the same terminal.

```sh
TEST_DIR=$(mktemp -d)
npm install --prefix "$TEST_DIR" --no-audit --no-fund playwright jsdom@31
export NODE_PATH="$TEST_DIR/node_modules"
node --test --test-concurrency=1 server/test_assistant_dom.cjs server/test_teacher_settings_dom.cjs
```

For browser checks, install Google Chrome and free ports 19817, 19819, 19821 and 19825. Set `PLANBAR_TEST_EVIDENCE` to choose a screenshot directory.

```sh
node server/test_registrar_ui.cjs
node server/test_team_ui.cjs
node server/test_assistant_ui.cjs
node server/test_availability_ui.cjs
```

## Styles

The compiled stylesheet is included. Rebuild after changing Tailwind classes.

```sh
npx --yes tailwindcss@3.4.17 -c server/tailwind.config.cjs -i server/styles.css -o planbar.css --minify
```
