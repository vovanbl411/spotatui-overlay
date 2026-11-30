# CI, безопасность и восстановление

[Автоматизация](AUTOMATION.md) · [Установка и откат](../README.md)

## Что проверяется и когда

| Когда | Проверки |
| --- | --- |
| PR в main (`pull_request`) | Repository CI на предлагаемом изменении (обычно тестовый merge ref). |
| Push в main | Те же проверки на принятом состоянии, включая merge. Push в feature-ветку сам по себе CI не запускает. |
| Prepare | Unit-тесты, а для нового кандидата вне dry-run — исходники, Cargo, CRATES, Manifest и pkgcheck. |
| Приёмка владельцем | Точный PR head, diff, доказательства Prepare и CI, resolver, сборка и runtime отдельно. |

[Repository CI](../.github/workflows/ci.yml) содержит два задания:
**Python automation** (unit-тесты и сверка имён CRATES с Manifest) и
**Gentoo package metadata checks** (pkgcheck для default/linux/amd64/23.0).
Это не проверка сборки или runtime. Для кандидата смотрите сводку
конкретного run и attempt из Draft PR; dry-run, отсутствие релиза
и ошибка подготовки — разные исходы.

## Права и границы записи

| Задание | Права |
| --- | --- |
| Repository CI | contents: read |
| Prepare | contents: read, pull-requests: read |
| Publish | contents: write, pull-requests: write |

Релизный workflow по умолчанию имеет `permissions: {}`.
Checkout не сохраняет credentials, Actions закреплены полными SHA,
образы Gentoo — digest. Смена пинов требует отдельной проверки.

Prepare и Publish допускаются только в vovanbl411/spotatui-overlay для
refs/heads/main из .github/workflows/prepare-release.yml@refs/heads/main,
по schedule или workflow_dispatch, с github.workflow_sha == github.sha.
Publish дополнительно требует успешный Prepare, выключенный dry-run,
readiness, корректные artifact ID/digest, run ID и attempt.
Код берётся из доверенной ревизии. Prepare может писать артефакт и сводку,
но не ветки и PR. Publish независимо проверяет ZIP и создаёт только
отсутствующий ref и Draft PR. Merge выполняет владелец.
[Workflow](../.github/workflows/prepare-release.yml) ·
[preflight()](../scripts/publish_release.py) · [Handoff](AUTOMATION.md#handoff)

## Настройки GitHub

При принятии оверлея владелец отдельно подтверждает default branch main,
эффективную защиту (rulesets и legacy protection), права и bypass,
защиту от удаления, неконтролируемого push/force-push, ручной merge
через PR и выбранные required checks. Для checks сверяются имя,
источник и фактическое выполнение на PR.
[Политика GitHub стандарта](https://github.com/vovanbl411/gentoo-overlay-standard/blob/15601aaac42493e30b80ce52b61a4a90f0446721/STANDARD.md#политика-github)

В настройках Actions проверьте, разрешены ли закреплённые Actions,
может ли Publish получить нужные разрешения `GITHUB_TOKEN` и
разрешено ли Actions создавать PR. GitHub для PR, созданных или
обновлённых с помощью `GITHUB_TOKEN`, ставит запуски `pull_request`
по `opened`, `synchronize` и `reopened` в ожидание одобрения.
Пользователь с правом записи запускает их через
**Approve workflows to run**. Перед принятием смотрите фактическое
состояние проверок на нужном head.
[Поведение событий GitHub Actions](https://docs.github.com/en/actions/how-tos/write-workflows/choose-when-workflows-run/trigger-a-workflow)

Принятие по S2 и административные настройки требуют подтверждения
владельца, а не вывода из успешного CI. Не считайте неподтверждённые
права, защиту и hosted-публикацию проверенными.
[Исходный снимок от 27 ноября 2026 года](https://github.com/vovanbl411/spotatui-overlay/blob/0baee29344fcfe38657c141e23f7f3ad79ee9871/docs/CI_AND_SECURITY.md#L73-L80).
Актуальные данные: [ветка](https://api.github.com/repos/vovanbl411/spotatui-overlay/branches/main),
[правила ветки](https://api.github.com/repos/vovanbl411/spotatui-overlay/rules/branches/main),
[rulesets](https://api.github.com/repos/vovanbl411/spotatui-overlay/rulesets).

## Диагностика и восстановление

Начните с первого отказавшего шага и сводки. Зафиксируйте run, attempt,
SHA базы и кандидата (если известен). При отказе Publish проверьте
последнее подтверждённое действие и фактические ref/PR: ветка может остаться.

| Сбой | Действие |
| --- | --- |
| Discover / API | Проверить HTTP-статус, релиз, историю PR или тег. Повтор допустим после устранения сбоя чтения. |
| Source verification | Сверить URL, SHA тега, PAX, tar, размер и хеши принятой базы. Расхождение блокирует публикацию. |
| Cargo contract | Проверить upstream diff и принять решение по упаковке. Повтор с теми же входами не поможет. |
| CRATES generation and integrity | Проверить версию pycargoebuild, скачивание и checksum lock; непроверенная версия или неверный хеш блокируют Prepare. |
| Manifest generation / verification | Сверить состав distfiles, fallback, размеры и хеши в DISTDIR. |
| pkgcheck | Исправить диагностику упаковки или входные условия указанного профиля. |
| Handoff / readiness | Сверить успешность Prepare, ID, SHA-256, ZIP, базу, run и attempt. Если причина устранена и удалённой записи не было, нужен новый полный прогон от актуальной базы; повтор Publish со старым ZIP не пройдёт attempt. |
| Устарела main | До push — новый Prepare; после push — ручное восстановление. |
| Существующий ref / PR | Сверить SHA, историю точного head и открытые PR того же релиза. Повтор не обходит конфликт; ошибка lookup не означает отсутствие ref. |
| Неоднозначный push | Только read-only lookup, без POST. Даже совпадение SHA не доказывает принадлежность ветки запуску. |
| Branch creation confirmed, но PR отсутствует | Ветка могла остаться; проверить SHA, базу и всю историю PR до ручного решения. |
| Неоднозначный POST | Проверить read-only lookup по точному head, номер, Draft, base, SHA и данные запуска. Пустой ответ не доказывает отсутствия записи; автоматически не повторять POST. |

Проверка удалённого состояния без изменения checkout (подставьте версию
из сводки):

```sh
version='X.Y.Z'
branch="automation/spotatui-v${version}"
git -c credential.helper= ls-remote --refs https://github.com/vovanbl411/spotatui-overlay \
  refs/heads/main "refs/heads/$branch"
curl --disable --fail --silent --show-error --include --get \
  --data-urlencode 'state=all' --data-urlencode "head=vovanbl411:$branch" \
  https://api.github.com/repos/vovanbl411/spotatui-overlay/pulls
```

Первая команда читает refs, вторая — публичный REST API, включая
закрытые PR. Учитывайте страницы из Link; ошибка доступа или лимит API
не означают пустой список.

При возможной записи владелец сначала сверяет принадлежность ветки,
head, родителя и Git tree с проверенным кандидатом, затем актуальный
`main` и конфликты. Если ветка подтверждена, база актуальна и конфликтов
нет, владелец может закончить публикацию вручную через Draft PR.
Если ожидаемый PR уже существует, продолжите проверку в нём. Устаревшая база или
чужая ветка требуют отдельного решения. Автоматизация не восстанавливает
ветки, не записывает повторно и не обходит закрытые PR.

## Приёмка владельцем

1. Сверьте точный head PR, целевую `main`, родителя коммита и diff.
   Проверьте upstream release notes, изменения Cargo, ebuild и Manifest.
   Сопоставьте SHA базы, handoff и результаты Prepare с конкретной
   попыткой. Проверьте результаты CI на том же head.
2. На тестовом Gentoo подключите отдельную рабочую копию этого PR.
   В ней `git rev-parse HEAD` должен совпадать с SHA из PR.
   Команда `emerge -pv media-sound/spotatui::spotatui-overlay` показывает
   план без установки. Сверьте версию, репозиторий, профиль, USE и
   зависимости. Это проверка resolver.
3. Соберите точного кандидата из исходников с заявленными USE и
   проверьте запуск, вход и воспроизведение Spotify через ALSA.
   Для включённых возможностей выполните относящиеся к ним проверки,
   например MPRIS в сеансе D-Bus, визуализацию с PipeWire или
   воспроизведение локального файла. Зафиксируйте ревизию, профиль,
   архитектуру, USE и результат каждого сценария. Установка binpkg
   сама по себе не подтверждает компиляцию из исходников.
4. После применимых проверок примите PR ручным слиянием и проверьте CI
   на обновлённой `main`. Если head сменился, перепроверьте новый diff
   и результаты для нового SHA.

Незавершённые проверки не считать пройденными. Для принятого 0.49.0
последняя документированная приёмка оставляла открытыми чистые сборки
с visualizer и без него, сборку на Rust 1.95.0 и runtime.
[Результаты и открытые проверки 0.49.0](https://github.com/vovanbl411/spotatui-overlay/blob/0baee29344fcfe38657c141e23f7f3ad79ee9871/docs/CI_AND_SECURITY.md#L152-L170) ·
[PR #10](https://github.com/vovanbl411/spotatui-overlay/pull/10).
Историческое подтверждение минимальной сборки и Spotify runtime
не распространяется на текущие версии и дополнительные USE:
[исходная запись](https://github.com/vovanbl411/spotatui-overlay/blob/0baee29344fcfe38657c141e23f7f3ad79ee9871/README.md#L134-L137).
