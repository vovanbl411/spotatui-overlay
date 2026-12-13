# CI и безопасность

[English](CI_AND_SECURITY.en.md)

## CI

F07 (этап 07): сохранить повторный запуск unit-тестов в Prepare, пока не подтверждено, что обязательная проверка CI запускается для автоматических PR и блокирует слияние при ошибке или отсутствии результата.

CI запускается на PR в main и push в main. Обязательный job: Overlay policy (структура, Manifest, unit tests, shell syntax, pkgcheck). Prepare проверяет итоговый кандидат дополнительно, включая Portage resolver. Успех CI не означает успешную сборку или playback.

## Права и принятие

Discover и Prepare — contents:read и pull-requests:read; Publish — actions:read, contents:write, pull-requests:write только из доверенного main. Checkout не сохраняет credentials. Проверяются base SHA, artifact ID/digest, run/attempt, точный diff и конфликтующие refs/PR. Архивы опубликованы и доступны до Draft PR.

Владелец включает защиту main от удаления, прямого push и force-push, обязательный Overlay policy и ручное слияние. Проверить права Actions и фактический запуск CI для автоматического PR. Workflow, запущенный созданием PR через GITHUB_TOKEN, может требовать одобрения пользователя с write-доступом; одобрить запуск, если требуется, и дождаться успешного результата на точном head. Отсутствие результата не равно PASS. Не использовать auto-merge. Принимать точный head после review.

## Runtime и восстановление

Для новой версии отдельно выполнить сборку, установку и запуск с ALSA playback и применимыми USE. При сбое автоматизации руководствоваться AUTOMATION.md; не публиковать credentials или содержимое auth/cache.
