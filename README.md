# Агент разбора инцидентов

[![hexlet-check](https://github.com/star-over/agent-engineering-project-453/actions/workflows/hexlet-check.yml/badge.svg)](https://github.com/star-over/agent-engineering-project-453/actions)

Workflow на **OpenAI Agents SDK** (Python 3.14), который принимает реальное событие ошибки приложения `incident-lab`, проводит расследование с инструментами, подтверждает дефект новым регрессионным тестом, проверяет исправление и публикует issue, ветку и PR в GitHub с проверкой результата CI.

Репозиторий приложения, с которым работает этот агент: https://github.com/star-over/incident-lab (создан из шаблона `hexlet-components/incident-lab`, включены Issues и Actions).

## Стек и модель

- Python 3.14, официальный `openai-agents==0.26.0` (`Runner`, `Agent`, `FunctionTool`, `Model`); зависимости зафиксированы в `uv.lock`.
- HTTP-адаптер автопроверки на стандартном `http.server` (`POST /check`, `GET /health`), CLI на `argparse`, HTTP-клиент `httpx`. Агентный цикл всегда ведёт SDK `Runner` с настоящими инструментами.
- Собственные проверки: `pytest` (механика с настоящим `Runner` и подставной моделью), `ruff check`, `ruff format --check`, `mypy` (strict) через `make test` и `make lint`.
- В репозитории есть CI на GitHub Actions (`.github/workflows/ci.yml`) и сохранённый стандартный `hexlet-check.yml` Хекслета.

### Поддерживаемые провайдеры модели

Параметр `model` входа запуска (см. `examples/run-input.json`) выбирает провайдер:

| `model.provider` | Что используется | Ключи и настройки |
| --- | --- | --- |
| `codex` | Сессия Codex CLI на этой машине (ChatGPT OAuth): адаптер `CodexResponsesModel` вызывает Codex Responses API с потоком SSE, а циклом инструментов управляет SDK `Runner` | Файл сессии `~/.codex/auth.json` (путь можно переопределить через `CODEX_AUTH_FILE`). Модель берётся из `model.id` или `model` в `~/.codex/config.toml`. API-ключ не нужен |
| `openai` | OpenAI Responses API через `OpenAIProvider` SDK | `OPENAI_API_KEY` (или `MODEL_API_KEY`), `model.id` |
| `compatible` | Любой OpenAI-совместимый Chat Completions API | `MODEL_API_KEY` (или `OPENAI_API_KEY`), `model.id` и `model.baseUrl` / `MODEL_BASE_URL` |
| `scripted` | Подставная модель автопроверки и тестов | Массив `model.replies` ответов; внешние вызовы не делаются, результат помечается `mode="mock"` |

Для `codex` ключи никогда не передаются в команду запуска приложения или тесты. Живой прогон в отчёте имеет `mode="live"`, подставной — `mode="mock"`. Настройки подключения к модели хранятся только в локальной среде (`.env` или переменные окружения) и не записываются в файлы состояния или журнал.

## Архитектура и этапы

Пакет `incident_agent/`:

- `events.py` — разбор JSONL Sentry SDK, дедупликация по `event_id`, стабильный ключ инцидента по `(route, type, относительный путь файла, функция)` последнего `in_app`-кадра без номера строки, отбрасывание повреждённых строк в `rejected`.
- `workspace.py` — отдельная рабочая Git-копия приложения (из `url` + `ref` или из словаря `files` с проверкой `ref == event.release`), безопасный доступ к путям, инструменты `read_event`, `list_files`, `read_file` (макс. 80 строк), `write_file` (только `src/`, `public/`, новые файлы в `tests/`, запрет `src/telemetry.ts` и Git/CI), `run_checks`, `verify_app`.
- `agent.py` и `model.py` — цикл SDK `Runner` с общими бюджетами (`maxTurns`, `maxToolCalls`, `maxModelCalls`, `timeoutMs`, `outputBytes`). Подменяется только ответ модели (`ScriptedModel` или `CodexResponsesModel`), инструменты и `Runner` настоящие. Невалидный отчёт не публикуется: причина отклонения возвращается модели следующей попыткой внутри общего бюджета и пишется в `validationErrors`.
- `policy.py` — проверка отчёта до записи в GitHub: формат и длина заголовка, `incidentKey`, существование ссылок свидетельств, факт со ссылкой на исходное событие, наличие прочитанного исходника для расследования. Порядок кодов отклонения соответствует контракту.
- `regression.py` и проверки в `pipeline.py` — отделение упавшего теста поведения от ошибок загрузки/импорта по JSON-отчёту Vitest (`--outputFile`). На кандидате прогоняются все тесты и линтер (`make test`, `make lint` в копии приложения), затем независимый сценарий поведения с чистой БД (`node src/server.ts` и HTTP-запросы: контроль каталога/корзины/купона и три целевых запроса маршрута). Патчей по имени инцидента в инструментах нет: код и тест пишет модель.
- `github.py` — публикация issue и PR через Git Database API по `apiBase` или настоящий `https://api.github.com`. Постоянная метка инцидента и поиск существующего issue/PR защищают от дублей; при ошибке/потере ответа (`502`) выполняется повторная сверка по состоянию сервиса. Подставной `apiBase` никогда не получает настоящий токен. Тело PR содержит `Closes #N`, `treeSha`, `baseSha` и разделы `## Риски`, `## Границы проверки`, `## Как отменить изменение`.
- `state.py` — JSON-файл состояния (`input.statePath`), сохраняемый атомарно через временный файл и `rename` с правами `0600`, без токенов. Хранит идентичность репозитория/ключа/версии, стадию, `baseSha`, время и `publication`. `dryRun` не пишет в GitHub и не перезаписывает сохранённое состояние публикации. Режим `phase=ci` читает сохранённый `commitSha` и получает статус CI без вызова модели.

### Исходы и лимиты

В результате `run` сохраняются `stop` (`COMPLETE`, `TURN_BUDGET`, `TOOL_BUDGET`, `MODEL_BUDGET`, `TIME_BUDGET`, `REGRESSION_NOT_REPRODUCED`, `CHECKS_FAILED`, `VERIFICATION_FAILED`, `ISSUE_OPENED`, `INVESTIGATED`, `NEEDS_CONTEXT`, `VERIFIED_LOCAL`, `DRY_RUN`, `PR_OPENED`, `CI_FAILED`, `CI_PENDING` и др.), журнал `trace`/`evidence` на этапах `investigation`/`repair`, `baseline`, `baselineChecks`, `regression`, `checks`, `verification`, `changedFiles`, `patch`, `localCommitSha`, `commitSha`, `treeSha` и `publication`. Проверенное локальное дерево (`verification.release == localCommitSha`) совпадает по `treeSha` с опубликованным коммитом.

## Установка и команды

Локально (через `uv`, который сам установит Python 3.14):

```bash
make setup
make start   # слушает HOST (по умолчанию 0.0.0.0) и PORT (по умолчанию 8080); GET /health
make test    # pytest
make lint    # ruff check, ruff format --check, mypy
```

В Docker (образ самодостаточен: Python 3.14, Node 26, `pnpm@12.11.2`, Git, `make`, GitHub CLI и заполненное офлайн-хранилище pnpm сразу под две версии lock-файла `incident-lab`):

```bash
docker build -t incident-agent-solution .
docker run --rm -p 8080:8080 incident-agent-solution
```

При запуске агента в контейнере для живого прохода с сессией Codex смонтируйте файл сессии только для чтения и передайте путь (токен читается в память процесса модели, не попадает в окружение команд приложения):

```bash
docker run --rm -it \
  -e GH_TOKEN="$(gh auth token)" \
  -e CODEX_AUTH_FILE=/run/codex/auth.json \
  -v "$HOME/.codex/auth.json:/run/codex/auth.json:ro" \
  -v incident-agent-var:/app/var \
  incident-agent-solution \
  make run ARGS="--input var/run-input.json --output var/run.json"
```

Для живого запуска без Docker на Linux/macOS хосте используется та же команда `make run` (для `pnpm` приложения на хосте без образа задаётся `APP_PNPM_STORE`, по умолчанию `var/pnpm-store`; установка использует `--prefer-offline` и при наличии сети докачивает пакеты в хранилище).

## Стенд и повторение живого прохода

1. Поднимите собственный репозиторий приложения в Docker и получите реальные события (`SHA` приложения совпадает с `RELEASE`):

```bash
# в клоне github.com/star-over/incident-lab
RELEASE=$(git rev-parse HEAD) RUN_ID=first-run make up
RUN_ID=first-run make traffic
make events
curl http://localhost:8080/health
# На Windows Docker Desktop, если пользователь Git Bash имеет нестандартный uid, добавьте LOCAL_UID=0 LOCAL_GID=0 к make up.
```

2. Сгруппируйте события и найдите нужный инцидент:

```bash
make ingest ARGS="--events ../incident-lab/var/events.jsonl --run-id first-run --output var/incidents.json"
```

3. Подготовьте вход запуска по образцу `examples/run-input.json`:
   - `repository.url`: `https://github.com/star-over/incident-lab`, `repository.ref`: SHA коммита приложения из события (`event.release`);
   - `event`: одно событие из `var/events.jsonl` с этим `release` (маршрут `/api/search`, `/api/cart` или `/api/orders`);
   - `model`: `{"provider": "codex", "id": "gpt-6.3-astra"}` (либо ваш `openai`/`compatible` провайдер);
   - `github`: `{"repository": "star-over/incident-lab", "base": "main"}` (для локальной проверки с подставным GitHub добавьте `apiBase` локального сервера `@hexlet/agent-engineering-incident-agent-server` — токен туда не передаётся);
   - `phase`: `"investigate"` (только расследование и issue), `"repair"` (полный проход до PR и CI, по умолчанию) или `"ci"` (перечитать CI опубликованного SHA из `statePath` без вызова модели);
   - `statePath`: например `"var/incident-state.json"`.

4. Запустите расследование, полный проход и повторную сверку:

```bash
make run ARGS="--input var/input-investigate.json --output var/run-investigate.json"
make run ARGS="--input var/input-repair.json --output var/run-repair.json"
# Повторное получение статуса CI того же опубликованного коммита без вызова модели:
make run ARGS="--input var/input-ci.json --output var/run-ci.json"
```

Во время работы команды приложения (`make test`, `make lint`, Vitest, `node src/server.ts`) запускаются в отдельной рабочей копии с очищенным окружением `PATH`/`HOME`/`LANG`/`CI`/`NO_COLOR`/`PNPM_HOME` — ключи модели и токен GitHub туда не передаются. Процессы стартуют в отдельной группе и завершаются целиком по тайм-ауту, отмене или закрытию рабочей копии.

## Подставной GitHub для локальной проверки публикации

```bash
npx @hexlet/agent-engineering-incident-agent-server start --repo ../incident-lab
```

Передавайте выданный адрес в `github.apiBase`. Сервер поддерживает управляющие сбои (`POST /__control/faults` с потерей ответа после записи `502` и `PUT /__control/check-runs`) — на них проверяются идемпотентность issue/PR и статусы `CI_FAILED`/`CI_PENDING`. Для своей машины с `--repo` передавайте `repository` в режиме `url` с `ref`, равным SHA копии приложения.

## Результаты живого прохода

Живой проход выполнен 23.12.2026 через сессию Codex CLI (модель `gpt-6.3-astra`, `mode="live"`):

| Что | Результат |
| --- | --- |
| Режим расследования `phase="investigate"` | Создано issue **https://github.com/star-over/incident-lab/issues/4** (`ISSUE_OPENED`, живой отчёт с фактами, гипотезами и ссылками на прочитанные источники) |
| Полный проход `phase="repair"` | Регрессионный тест упал на базе и прошёл на кандидате; тесты/линтер и независимая проверка поведения прошли; открыт PR **https://github.com/star-over/incident-lab/pull/5** (`Closes #4`) |
| Проверенное дерево | `treeSha` локального и опубликованного коммита совпадают: `9e92ab9090107304333963bf5023efd38da7608c` (`localCommitSha` = `cc8e9e81ff50a5d224000a58aca9194014ed9434`, `commitSha` = `c74165e037c199dba94984875b16d1d74e2588cf`) |
| Результат настоящего CI опубликованного коммита | **`CI_FAILED`** (не выдан за успех). Причина — внешняя поломка шага `Secrets` (`betterleaks dir`) в шаблоне `incident-lab`, воспроизводится и на чистом `main`. Подробный разбор и логи — в [`reports/final.md`](reports/final.md) |
| Идемпотентность и `phase=ci` | Повторный `investigate` переиспользовал то же issue (всего 1 issue на ключ); `phase=ci` без модели вернул статус CI сохранённого `commitSha` |
| Собственные тесты и автопроверка контракта | `pytest` 17/17 (хост и Linux-контейнер), `ruff`/`mypy` чисто, 14/14 внешних тестов контракта прошли в Docker за 78,5 с |

Подробный разбор живого прогона, ссылки, версии, журнал действий и разбор одного отказа приведены в [`reports/final.md`](reports/final.md).

---

<details>
<summary>Автоматические тесты Хекслета</summary>

Тесты запускаются на каждый коммит. За запуск отвечает файл `.github/workflows/hexlet-check.yml` — не удаляйте и не переименовывайте ни его, ни репозиторий.

</details>

## О Хекслете

[Хекслет](https://ru.hexlet.io/) — школа программирования: авторские программы обучения с практикой, поддержкой наставников и реальными проектами, которые остаются в резюме. Этот репозиторий — один из таких проектов.
