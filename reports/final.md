# Отчёт о живом проходе агента разбора инцидентов

Дата прогона: 23 декабря 2026 г. (UTC+7).

## 1. Конфигурация и версии

- Агент: OpenAI Agents SDK (`openai-agents==0.26.0`) на Python 3.14, цикл `Runner.run` с настоящими инструментами.
- Модель: `gpt-6.3-astra` через сессию Codex CLI (ChatGPT OAuth, Responses API SSE; `mode="live"`). Ключ OpenAI API и токен GitHub в контекст модели не передаются.
- Стенд приложения: Node v26 в Linux-контейнере (`node:26-alpine`), `pnpm@12.11.2`, Vitest 5. Официальный `@sentry/node` пишет события локально в `var/events.jsonl`.
- Репозиторий решения: https://github.com/star-over/agent-engineering-project-453
- Репозиторий приложения: https://github.com/star-over/incident-lab (создан из шаблона `hexlet-components/incident-lab`, включены Issues и Actions).

## 2. Ссылки на настоящие внешние записи

- Issue: **https://github.com/star-over/incident-lab/issues/4** (номер `4`)
- Pull request: **https://github.com/star-over/incident-lab/pull/5** (номер `5`, ветка `fix/incident-49f826090fbbb527d9218cc6` в `main`)
- Запуск CI опубликованного коммита: https://github.com/star-over/incident-lab/actions/runs/51365421275/job/158696238651
- Воспроизведение той же ошибки `betterleaks` на чистом `main` шаблона (без изменений агента): https://github.com/star-over/incident-lab/actions/runs/51360748591

Все ссылки ведут на настоящий GitHub-репозиторий `star-over/incident-lab` (не на подставной сервер и не на шаблон `hexlet-components/incident-lab`).

## 3. Версии кода и совпадение дерева

- Исходный SHA приложения (`baseSha` и `event.release`): `733472026697fbbc50064cd91bf937d1accb7fe9`
- SHA локального проверенного коммита (`localCommitSha`): `cc8e9e81ff50a5d224000a58aca9194014ed9434`
- SHA опубликованного коммита (`commitSha` и `publication.commitSha`): `c74165e037c199dba94984875b16d1d74e2588cf`
- SHA проверенного дерева (`treeSha`): `9e92ab9090107304333963bf5023efd38da7608c`

Локальный и опубликованный коммиты различаются (публикация выполняется через Git Database API отдельным коммитом от той же базы), но их **деревья совпадают полностью**: через `GET /repos/star-over/incident-lab/git/commits/c74165e037c199dba94984875b16d1d74e2588cf` получено `tree.sha` = `9e92ab9090107304333963bf5023efd38da7608c`.

Проверка поведения кандидата запускалась на локальном коммите (`verification.release` = `cc8e9e81ff50a5d224000a58aca9194014ed9434` = `localCommitSha`). В PR вошли ровно два файла:

- `public/api.js` — клиентская функция `searchUrl` теперь формирует `?q=` вместо `?query=` (минимальная согласованность с серверным контрактом);
- `tests/search.test.ts` — новый регрессионный тест в `tests/`, который вызывает `searchUrl` для кириллических и смешанных запросов, поднимает приложение и проверяет HTTP 200 и содержимое `products` (не только статус). Существующие тесты (`tests/application.test.ts`), `src/telemetry.ts`, `.github/` и `mise.toml` не изменены.

## 4. Команды повторения

В репозитории решения:

```bash
make setup
make test     # собственные тесты механики pytest (подставная модель через настоящий Runner и инструменты)
make lint     # ruff check, ruff format --check, mypy strict
make start    # HTTP-адаптер контракта на HOST/PORT (GET /health, POST /check)
```

Стенд приложения и получение настоящих событий (`SHA` в `release`):

```bash
# в клоне https://github.com/star-over/incident-lab
RELEASE=$(git rev-parse HEAD) RUN_ID=first-run make up
RUN_ID=first-run make traffic
make events
curl http://localhost:8080/health
# На Windows Docker Desktop при нестандартном uid Git Bash: добавить LOCAL_UID=0 LOCAL_GID=0 к make up
```

Группировка событий и живой прогон в контейнере (образ собирается `docker build -t incident-agent-solution .`):

```bash
make ingest ARGS="--events ../incident-lab/var/events.jsonl --run-id first-run --output var/incidents.json"

docker run --rm \
  -v incident-agent-var:/app/var \
  -v "$(pwd)/var/live:/live" \
  -v "$HOME/.codex/auth.json:/run/codex/auth.json:ro" \
  -e CODEX_AUTH_FILE=/run/codex/auth.json \
  -e GH_TOKEN="$(gh auth token)" \
  incident-agent-solution \
  /opt/venv/bin/python -m incident_agent.cli --command run --input /live/investigate.json --output /live/run-investigate.json
```

Затем выполняется тот же запуск с `phase="repair"` и тем же `statePath`, а для повторной сверки CI — с `phase="ci"` (без вызова модели). Формат входных файлов (`repository.url` + `ref`, `event`, `model`, `github`, `phase`, `statePath`) описан в `README.md` и `examples/run-input.json` (для Codex провайдер модели — `{"provider": "codex", "id": "gpt-6.3-astra"}`). Для провайдеров `openai` и `compatible` вместо монтирования `auth.json` задаются переменные `OPENAI_API_KEY` или `MODEL_API_KEY`/`MODEL_BASE_URL`.

## 5. Ход живого прохода и журнал действий

1. **Стенд и события.** Нагрузчик `RUN_ID=first-run` воспроизвёл ошибки на трёх маршрутах (`/api/search`, `/api/cart`, `/api/orders`) со статусом HTTP 500. Для `/api/search` событию Sentry сопоставлена запись `requests.jsonl` по `tags.request_id`, `tags.run_id` и маршруту; `release` события равен `733472026697fbbc50064cd91bf937d1accb7fe9`. Отдельная команда `phase=investigate` с живой моделью отработала за 41352 мс и создала issue #4 (`stop` = `ISSUE_OPENED`).
2. **Исходное состояние (`baseline`).** Создана отдельная Git-копия на `733472026697fbbc50064cd91bf937d1accb7fe9`. Исходные тесты и линтер проходят (`baselineChecks.passed = true`). Проверка поведения до исправления: `baseline.passed = false`, `targetPassed = false` (`errors=3`, `successes=0`), контрольные сценарии (`controlsPassed = true`) зелёные — дефект локализован, соседняя логика цела.
3. **Расследование (`investigation`).** SDK `Runner` за 4 хода выполнил 9 вызовов инструментов (порядок: `read_event, list_files, read_file, read_file, read_file, read_file, read_file, read_file, read_file`). Агент сам открыл и клиент `public/api.js`, и точку вызова в `src/server.ts`, и `src/search.ts`, и существующий тест `tests/application.test.ts`. Токены этапа: 29613 входных / 1196 выходных; `validationErrors` = `[]` (отчёт принят с первой попытки). Issue найден/создан по постоянной метке `<!-- incident-agent:49f826090fbbb527d9218cc6 -->` — переиспользовано ранее созданное #4.
4. **Исправление (`repair`).** Модель в цикле `Runner` за 12 ходов сделала 17 вызовов инструментов (последовательность: `read_file, read_file, read_file, read_event, read_file, write_file, list_files, write_file, read_file, write_file, run_checks, write_file, read_file, read_file, verify_app, run_checks, verify_app`). Агент сам написал и исправил код и новый тест через `write_file`, несколько раз вызывал `run_checks` и `verify_app` и по их выводу дорабатывал кандидат (токены этапа: 137966 входных / 3417 выходных). Готового патча в инструментах нет. `decision` отчёта исправления — `repair`.
5. **Проверка регрессии на базе.** Обычный код вернул `src` и `public` к `baseSha` (сохранив новый тест в `tests/`) и запустил Vitest с JSON-отчётом через `--outputFile`. Результат: `failedOnBase = true`, `failedTests = 1`, `runtimeErrors = 0` — тест реально исполнился и упал по поведению, а не из-за импорта. После этого изменения кандидата восстановлены.
6. **Проверки кандидата и независимое поведение.** `make test` и `make lint` приложения (`tsc`, `oxlint`, `oxfmt --check`) прошли (`checks.passed = true`). Дополнительно изменённые файлы были отформатированы разрешённым `pnpm exec oxfmt` только по путям, изменённым самим агентом. Кандидат зафиксирован локальным коммитом `cc8e9e81ff50a5d224000a58aca9194014ed9434` и проверен с чистой базой на независимом сценарии: `verification.passed = true`, `targetPassed = true`, `controlsPassed = true`, `successes = 3` из 3, `errors = 0`.
7. **Публикация и CI.** Публикация выполнялась кодом через Git Database API: построено дерево с `base_tree` исходного коммита, сверено совпадение `tree.sha` с локальным, создан коммит и ветка `fix/incident-49f826090fbbb527d9218cc6`, открыт PR #5 в `main` с `Closes #4`, полными SHA, результатами проверок и разделами «Риски», «Границы проверки», «Как отменить изменение». Затем workflow опрашивал `GET /commits/c74165e037c199dba94984875b16d1d74e2588cf/check-runs` для опубликованного SHA и получил `ciStatus = "failure"` → `stop = "CI_FAILED"` (общее время прохода `185622` мс). Упавший CI не выдаётся за успех, автослияние не выполняется.

Полная машинная сводка с журналом вызовов инструментов сохранена рядом в [`live-run-summary.json`](live-run-summary.json).

## 6. Идемпотентность, состояние и `phase=ci`

- Файл состояния (`statePath`) хранит идентичность репозитория/ключа инцидента/релиза, стадию (`ISSUE_OPENED`), `baseSha`, время и ссылки `publication` и сохраняется атомарно (временный файл + rename). Токены в файл не пишутся.
- Повторный живой `phase=investigate` по тому же `statePath` отработал с `stop = ISSUE_OPENED` и вернул **то же issue #4**. Проверка через GitHub API: общее число issues в `star-over/incident-lab` — **1**, открытых PR нашей ветки — **1** (PR #5).
- Отдельный запуск `phase=ci` без вызова модели прочитал сохранённый `commitSha` `c74165e037c199dba94984875b16d1d74e2588cf` из `statePath` и сверил его CI на GitHub: `stop = CI_FAILED`, `publication.commitSha` совпадает.
- Потеря ответа GitHub (`502` после записи `POST /issues` и `POST /pulls`) и `dryRun` без обращений к GitHub дополнительно проверены во внешних контрактных тестах в Docker (см. ниже) — внешних дублей не возникает.

## 7. Разбор одного отказа: реальный `CI_FAILED` на GitHub CI

### Что произошло

Живой проход дошёл до PR и настоящего CI, но завершился честным статусом `stop = "CI_FAILED"` (`publication.ciStatus = "failure"`), а не `PR_OPENED`. Ссылка на конкретный проверяемый коммит и запуск сохранена: https://github.com/star-over/incident-lab/actions/runs/51365421275/job/158696238651 (коммит `c74165e037c199dba94984875b16d1d74e2588cf`).

### Локализация причины

По `check-runs` опубликованного коммита и логу джоба `check` установлено:

- Шаг `mise run check` (включая `hk check --all`: форматирование, `oxlint`, `typecheck`, `knip` и `pnpm test`) — **успешно**.
- Шаг `Commit messages` (`commitlint`) — **успешно**.
- Упал следующий шаг **`Secrets`**, в котором воркфлоу шаблона `.github/workflows/check.yml` выполняет команду `betterleaks dir --no-banner .`. Из лога джоба:

```text
Usage: betterleaks auto [<target> ...] [flags]
betterleaks: error: unexpected argument .
##[error]Process completed with exit code 80.
```

В `mise.toml` шаблона приложения пакет закреплён как `betterleaks = "latest"`. В новой версии `betterleaks` команда сканирования каталога изменилась (`auto`, которое можно опускать), поэтому вызов `dir` с дополнительным аргументом `.` завершается ошибкой разбора аргументов ещё до начала сканирования. Вывод справки в логе подтверждает, что это не обнаруженный секрет в нашем коде (сканер не дошёл до анализа файлов).

### Доказательство, что причина внешняя по отношению к исправлению

- Тот же шаг `Secrets` на чистом `main` шаблона `star-over/incident-lab` (коммит исходного шаблона, без каких-либо изменений агента) падает **точно так же**: https://github.com/star-over/incident-lab/actions/runs/51360748591 (`betterleaks: error: unexpected argument .`, exit 80).
- Автоматические PR Dependabot №1–№3, открытые при создании репозитория и не связанные с агентом, также завершились красным статусом `Check` по этой же причине.
- Исправление агента касается только `public/api.js` и нового `tests/search.test.ts`; CI, `mise.toml` и тесты шаблона агент не менял (это заблокировано инструментом `write_file`).

### Почему локальные проверки зелёные, а CI красный и как отработал workflow

Локальные проверки workflow по контракту состоят из `make test` и `make lint` в рабочей копии приложения — они все прошли на кандидате. Дополнительный шаг `Secrets` в GitHub Actions не входит в `make test`/`make lint`, поэтому обнаруживается только на стадии CI. Workflow корректно отделил локальную готовность от результата внешнего CI:

- не принял падение за успех (`stop = CI_FAILED`, `ciStatus = failure`), не стал повторно гонять модель по логу CI и не сливал PR;
- сохранил уже созданный PR и его ссылку в `statePath` и в результате `run` (`phase=ci` позже без вызова модели повторно подтвердил `CI_FAILED` для того же SHA).

Что потребовалось бы для зелёного CI у шаблона: правка владельцем шаблона шага `check.yml` на актуальный синтаксис `betterleaks` (или пин рабочей версии `betterleaks` в `mise.toml`). Осознанно файл CI в репозитории приложения не правился вручную и не выдавался за действие агента, чтобы сохранить целостность проверки.

Дополнительно детерминированные отказы механики проверены автотестами: ссылка на несуществующее свидетельство (`UNKNOWN_EVIDENCE` в `validationErrors` с повторной попыткой в пределах бюджета, невалидный отчёт не публикуется), бесполезный всегда зелёный регрессионный тест (`REGRESSION_NOT_REPRODUCED`, PR не открывается), чинящее цель, но ломающее соседний поиск исправление (`VERIFICATION_FAILED`, PR не открывается), зацикленная модель (`TURN_BUDGET`/`TOOL_BUDGET`), `SOURCE_REF_MISMATCH`, запрет публикации в исходный шаблон (`GITHUB_TARGET_DENIED`), `DRY_RUN` и потеря ответа GitHub (`502` после записи).

## 8. Собственные тесты механики и внешние контрактные тесты

- Собственные тесты `pytest` (подставная модель идёт через **тот же SDK `Runner` и те же инструменты**, что живой проход): **17 из 17 прошли** и на хосте (Python 3.14.9), и внутри Linux-контейнера образа. Покрыты: вызовы инструментов, общий бюджет `maxModelCalls`, исправление невалидного отчёта и невалидного JSON в рамках бюджета, пустой ответ (`EMPTY_MODEL_REPLY`), частичные/неизвестные токены (`null` вместо нуля), HTTP-провайдер `compatible` с реальными HTTP-запросами, Codex Responses SSE-адаптер с вызовом инструмента и учётом usage, остановка дерева процессов по отмене и очистка секретов из окружения дочерних команд, классификация регрессионного падения и атомарность/дедупликация файла состояния.
- Проверки линтера и типов агента: `ruff check`, `ruff format --check`, `mypy --strict` — все проходят (`make lint`), а также в CI решения (`.github/workflows/ci.yml` — успешный запуск на push).
- Внешние контрактные тесты проекта (`__tests__/contract.test.ts` из официального образа проверки `hexletprojects/agent_engineering_incident_agent_project_ru`, схема `docker compose` с `app` и `test` как у `project-action`): **14 из 14 прошли в Docker за 78,5 с**, включая независимый запуск опубликованного кода из ветки PR.
