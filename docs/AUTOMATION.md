# Автоматизация релизов Spotatui

Автоматизация готовит ротацию ebuild для стабильного релиза.
У неё два задания с разными правами и отдельная ручная приёмка:

```text
Prepare (read-only)                    Publish (write)       Владелец
Discover → Prepare → Validate → ZIP → Проверка → Draft PR → Review и merge
```

[Релизный workflow](../.github/workflows/prepare-release.yml) задаёт
расписание, окружение и передачу ZIP.
[release_automation.py](../scripts/release_automation.py) отвечает за
поиск релиза, подготовку и проверку handoff.
[publish_release.py](../scripts/publish_release.py) применяет проверенный
кандидат, создаёт ветку и Draft PR.
[CI, права и восстановление](CI_AND_SECURITY.md)

## Prepare

### Discover и план ротации

Workflow запускается ежедневно в 05:23 UTC или вручную через
`workflow_dispatch` с опцией `dry_run`. Он допускает только доверенную
ревизию workflow из `main` (см. [границы записи](CI_AND_SECURITY.md#права-и-границы-записи)).
Перед discovery сверяются checkout и unit-тесты.

`discover()` читает `releases/latest` у LargeModGames/spotatui,
проверяет стабильность, тег `vX.Y.Z` и канонический URL. Текущая версия
определяется по ebuild (с учётом ревизии), а не по README.
Для новой версии проверяется история PR по точному head
`automation/spotatui-vX.Y.Z`, включая закрытые PR.
Сохраняются ID релиза и полный SHA коммита: lightweight tag разрешается
напрямую, annotated tag — через объекты тегов. Неверный SHA, цикл или
неизвестный тип останавливают поиск.

`candidate_plan()` добавляет новый ebuild, сохраняет текущий как fallback
с точным именем, включая `-rN`, и удаляет старый fallback при его наличии.
Более двух подходящих ebuild требуют ручного решения.

| Исход | Что означает |
| --- | --- |
| `release-available` | Есть новый релиз, известен SHA, построен план. |
| `up-to-date` | Версия релиза не новее текущей в checkout. |
| `already-processed` | В истории есть PR с точным automation head. |
| `ignored-release` | Полученный релиз помечен как draft или prerelease. |

Discover записывает JSON и сводку. Workflow читает выход `outcome`.
Ошибки API или некорректные данные дают неуспешный статус команды.
Dry-run оставляет исход поиска и ставит `dry_run: true`. Он делает GET
для релиза, PR и тега по необходимости. Скачивание архивов, подготовка в
Gentoo, загрузка handoff и публикация пропускаются.

### Исходники и Cargo-контракт

Prepare получает план и SHA checkout. Для текущего релиза и кандидата
он скачивает канонический архив
`https://github.com/LargeModGames/spotatui/archive/refs/tags/vX.Y.Z.tar.gz`.
Разрешены HTTPS и известные адреса перенаправления GitHub codeload.
Перед распаковкой базового архива сверяются размер, BLAKE2B и SHA512
с принятым Manifest. Поэтому сравнение Cargo опирается на байты уже
упакованного релиза. Повторная выдача архива того же тега с другими
байтами остановит подготовку.

Скрипт ограничивает размер и читает gzip до конца. В tar он проверяет
завершающие нулевые блоки, отсутствие ненулевого хвоста и совпадение SHA
с Git-комментарием из заголовков PAX. Файлы должны лежать внутри
`spotatui-X.Y.Z/`. Допустимы только обычные файлы и каталоги,
без дубликатов, переходов по `..` и ссылок. `Cargo.toml` и `Cargo.lock`
должны быть обычными файлами. Код проверяет связь ответа API и метаданных
канонического архива, полагаясь на GitHub и HTTPS. Он не восстанавливает
Git tree из tar и не проверяет подписи тегов.

Контракт упаковки: amd64 glibc, ALSA для Spotify, базовые Cargo features
`tui` и `streaming`, дополнительные features выбираются через USE
без Cargo default features. Системные зависимости задаёт ebuild.
[USE и требования](../README.md#use-флаги-и-требования)

`check_source_contract()` сравнивает Cargo-метаданные текущего и нового
релиза. Требуют ручного ревью изменения:

- версии Rust, лицензии приложения или объявленного файла лицензии;
- используемых ebuild features и их достижимых зависимых features;
- известных нативных зависимостей с учётом типа и целевой платформы;
- crate-лицензий, не покрытых принятым LICENSE.

Версия приложения должна соответствовать ebuild и тегу. Git-зависимости
запрещены; внешние записи Cargo.lock допускаются только из стандартного
реестра crates.io, локальные записи не создают distfiles.
Это проверка известных мест контракта, а не полный анализ сборки.
При остановке требуется upstream diff и решение по упаковке, не повтор
с теми же входами.
[Пример ручного ревью Cargo-контракта: PR #10](https://github.com/vovanbl411/spotatui-overlay/pull/10) ·
[Разбор причины остановки](https://github.com/vovanbl411/spotatui-overlay/blob/0baee29344fcfe38657c141e23f7f3ad79ee9871/docs/AUTOMATION.md#L143-L154)

### CRATES, Manifest и метаданные

Cargo.lock фиксирует версии и SHA-256 registry crate, CRATES — список
`name@version` для cargo.eclass, Manifest — имена, размеры, BLAKE2B
и SHA512 distfiles Gentoo.

Prepare принимает ровно pycargoebuild 0.16.0: проверено, что этот вызов
скачивает registry crate и сверяет SHA-256 с lock. Смена версии требует
проверки поведения.

```bash
pycargoebuild --no-config --no-manifest --distdir "$distdir" \
  --license-mapping "$license_mapping" --input "$input_ebuild" \
  --output "$generated" "$source_dir"
```

Конфигурация пользователя отключена; Manifest генерирует Portage.
Используется license mapping из дерева Gentoo и временный ebuild.
Скрипт сверяет список crate и лицензии, исходные хеши Cargo.toml и
Cargo.lock, а также CRATES принятого ebuild с его lock. Новый ebuild
получается заменой только CRATES в принятом шаблоне.

Workflow использует закреплённые gentoo/portage и gentoo/stage3.
Checkout смонтирован read-only; рабочие файлы, distfiles, отчёт и ZIP
остаются в RUNNER_TEMP. Временный оверлей содержит метаданные,
новый ebuild, сохранённый fallback и принятый Manifest, без старого fallback.

```bash
DISTDIR="$distdir" ebuild "$candidate_path" manifest
pkgcheck scan --repo "$output" --profile default/linux/amd64/23.0 --exit
```

Prepare требует точного объединения distfiles нового ebuild и fallback,
сохранения принятых размеров и хешей fallback и совпадения общих crate.
До и после генерации Manifest сверяются размеры и хеши скачанных
distfiles; записи удалённой версии, не нужные другим ebuild, исчезают.
После pkgcheck проверяется неизменность ebuild и Manifest.
`metadata/md5-cache` — производный кэш, исключённый из Git.

Эти проверки не подтверждают resolver, компиляцию, установку или runtime.
Для них нужна [ручная приёмка](CI_AND_SECURITY.md#приёмка-владельцем).

### Handoff

Prepare передаёт ровно три обычных файла в ZIP (режим 0644):

- `release-handoff.json`;
- `media-sound/spotatui/spotatui-<версия>.ebuild`;
- `media-sound/spotatui/Manifest`.

JSON связывает базовый и upstream SHA, ID и тег релиза, размер и хеши
архива, SHA-256 Cargo-файлов, обязательные проверки, ротацию,
хеши файлов кандидата, run ID и attempt.

ZIP загружается как один файл на один день. Readiness сверяет ID и
digest загрузки с локальным ZIP и выставляет `publish_ready=true`.
Publish скачивает по ID без распаковки и независимо сверяет SHA-256 ZIP
с доверенным результатом upload того же Prepare. Внутренних хешей
недостаточно: их можно заменить вместе с содержимым.
`validate_handoff()` также сверяет контекст, состав, режимы, хеши файлов,
ротацию, допустимые изменения ebuild и Manifest с доверенным checkout.
Файлы ZIP не исполняются как код публикации.

## Publish

[Код публикации](../scripts/publish_release.py) выполняет следующие
операции; условия допуска и права описаны в
[CI_AND_SECURITY.md](CI_AND_SECURITY.md#права-и-границы-записи).

1. Проверяет контекст запуска, чистоту checkout и индекса, точный
   fetch/push URL origin и актуальность удалённой main.
2. Проверяет handoff, применяет только разрешённые пути и проверяет
   staged paths, режимы, Git tree и единственного родителя коммита.
   Пустой или неожиданный diff блокирует публикацию.
3. Проверяет историю точного head, открытые PR на ту же версию
   (включая `-rN` под другой веткой), отсутствие ref кандидата и
   актуальность main. Для точного `git ls-remote --exit-code` код 0
   означает найденный ref, 2 — отсутствие, остальные — ошибка.
4. Создаёт новую ветку — это первая удалённая запись:

   ```bash
   git push --porcelain --no-follow-tags --recurse-submodules=no \
     --force-with-lease="$ref:" origin "$commit:$ref"
   ```

   Пустое ожидаемое значение lease требует отсутствия ref в момент записи.
   Успех требует точного `[new branch]` и успешного exit;
   `up-to-date` не подтверждает создание или принадлежность ветки запуску.
5. Повторно проверяет конфликты PR, main и SHA новой ветки, затем
   отправляет POST для Draft PR и проверяет ответ. Атомарно защищено
   только создание ветки, остальные проверки — отдельные операции.

В Draft PR указаны версия, SHA, ротация, изменения crate, результаты
проверок, артефакт и ссылка на run. Существующий ref не перезаписывается,
не удаляется и не переиспользуется. При неоднозначной записи — только
read-only lookup и [решение владельца](CI_AND_SECURITY.md#диагностика-и-восстановление).

## Локальная работа

Две обязательные команды и их назначение приведены в [AGENTS.md](../AGENTS.md).
Для тестов нужны Linux, Git, Bash и Python 3.11+; они используют временные
файлы, синтетические версии, локальные Git-репозитории и подмену API,
без сети и зависимости от текущих версий пакета.
[Тесты Prepare](../scripts/test_release_automation.py) ·
[Тесты Publish](../scripts/test_publish_release.py)

Для диагностики discovery на текущем upstream можно выполнить
из корня оверлея read-only dry-run (нужна сеть):

```sh
work=$(mktemp -d) &&
env -u GH_TOKEN python3 scripts/release_automation.py discover --root "$PWD" \
  --repository vovanbl411/spotatui-overlay --dry-run \
  --result "$work/release.json" --summary "$work/summary.md" &&
  cat "$work/summary.md"
```

Команда использует публичные GET и сохраняет результаты только во
временной папке; проверьте Outcome и Dry run. План относится к выбранному
checkout и состоянию API на момент запуска.
