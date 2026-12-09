# Автоматизация

[English](AUTOMATION.en.md)

## Путь обновления

`release-watcher.yml` (05:23 UTC ежедневно или вручную) вызывает `watch_release.py`. Discover выбирает stable release численно, проверяет SHA тега и открытые PR. Закрытые PR не запрещают повторную подготовку. `release-update.yml` также можно запустить вручную с точным тегом.

Prepare: `prepare_release.py` создаёт изолированную копию точной базы; `prepare_spotatui_release.py` сверяет исходники, Cargo-контракт и лицензии. `scripts/ci/independent-crates.sh` использует закреплённые pycargoebuild, pkgdev, pkgcheck и Gentoo images; проверяет Manifest и resolver. Handoff содержит patch, tree, base, run, attempt, upstream SHA и crates metadata/archive.

Publish: `publish_release.py` проверяет происхождение handoff и точный diff; `crates_github.py` публикует или проверяет уже опубликованные assets, затем создаётся ветка и Draft PR. Только main, успешный Prepare и доверенные workflow. Dry-run не выполняет удалённых записей.

## Distfiles

Новые stable releases используют `crates-v<VERSION>`, assets `spotatui-<VERSION>-overlay-crates.tar.xz` и одноимённый JSON. Существующие индивидуальные crates сохраняются для fallback. Проверяются Cargo.lock, SHA и Manifest. Перед принятием архива в обоих режимах проверяются точный набор файлов, их SHA-256 и права доступа по локальным `.crate`, сверенным с Cargo.lock. Assets не перезаписываются. Git-зависимости требуют ручного решения.

## Повтор и восстановление

При ошибке остановить публикацию, проверить summary, logs, remote main, branch, PR, release/tag и assets. Не удалять и не перезаписывать данные автоматически. Повторять только после подтверждения идентичности либо ручного устранения конфликта. Полная сборка и playback проверяются отдельно.
