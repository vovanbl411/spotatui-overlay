# Spotatui для Gentoo

Оверлей содержит `media-sound/spotatui` — терминальный клиент Spotify
с воспроизведением через librespot. Поддерживается amd64 с glibc.
Профили musl исключены: upstream использует для них rodio, а этот оверлей
использует ALSA для Spotify.
[Файлы пакета](media-sound/spotatui/) · [Upstream](https://github.com/LargeModGames/spotatui)

## Подключение и синхронизация

От администратора создайте `/etc/portage/repos.conf/spotatui-overlay.conf`:

```ini
[spotatui-overlay]
location = /var/db/repos/spotatui-overlay
sync-type = git
sync-uri = https://github.com/vovanbl411/spotatui-overlay.git
auto-sync = yes
```

Оставьте основной репозиторий Gentoo подключённым: оверлей использует его
eclass и профили. Синхронизируйте оверлей от администратора:

```sh
emaint sync -r spotatui-overlay
```

Команда обновляет только дерево этого оверлея, не установленные пакеты.
`auto-sync = yes` включает его в общую синхронизацию Portage.

## Установка и KEYWORDS

Для стабильного профиля разрешите тестовый keyword в
`/etc/portage/package.accept_keywords` (или в файле внутри этого каталога):

```text
media-sound/spotatui::spotatui-overlay ~amd64
```

Запись относится только к пакету из этого оверлея. Проверьте план
(версию, репозиторий, USE и зависимости), затем установите от администратора:

```sh
emerge -pv media-sound/spotatui::spotatui-overlay
emerge --ask media-sound/spotatui::spotatui-overlay
```

`-pv` показывает подробный план без установки; `--ask` запрашивает
подтверждение перед установкой. Явная установка может добавить пакет в world.

## USE-флаги и требования

В ebuild у дополнительных флагов нет значения по умолчанию `+`.
Фактические значения зависят от профиля и ваших настроек Portage.

| USE-флаг | Cargo feature | Назначение и требования |
| --- | --- | --- |
| `cover` | `cover-art` | Обложки в терминальном интерфейсе |
| `internet-radio` | `internet-radio` | Интернет-радио, нужен доступ к потоку станции |
| `local-files` | `local-files` | Воспроизведение поддерживаемых локальных аудиофайлов |
| `mpris` | `mpris` | Управление плеером через MPRIS, нужна сеансовая шина D-Bus |
| `qobuz` | `qobuz` | Источник Qobuz, нужны доступ к сервису и учётная запись |
| `subsonic` | `subsonic` | Источник Subsonic, нужны совместимый сервер и учётная запись |
| `visualizer` | `audio-viz` | Аудиовизуализатор, нужен запущенный PipeWire |
| `youtube` | `youtube` | Поиск и воспроизведение YouTube через `yt-dlp` |

Пример включения обложек и MPRIS в `/etc/portage/package.use`
(или в файле внутри этого каталога):

```text
media-sound/spotatui::spotatui-overlay cover mpris
```

Для Spotify нужна подписка Spotify Premium. ALSA требуется для сборки
и воспроизведения Spotify, в том числе с `visualizer`. Актуальный ebuild
с `visualizer` требует PipeWire и сборочный `llvm-core/clang`;
у сохранённого fallback сборочные зависимости могут отличаться.
`mpris` добавляет D-Bus, `youtube` — yt-dlp. FFmpeg необязателен.

Оверлей отключает Cargo default features и явно включает TUI и Spotify
streaming. Самообновление, телеметрия, Discord RPC, скрипты, AI DJ/MCP,
GUI и Soloist не включены.
[Метаданные USE](media-sound/spotatui/metadata.xml) · [Ebuild](media-sound/spotatui/)

## Обновление и откат

После синхронизации проверьте план через `emerge -pv`, затем выполните
от администратора:

```sh
emerge --ask --update --newuse media-sound/spotatui::spotatui-overlay
```

`--update --newuse` учитывает новую версию и изменения USE;
Portage может пересобрать пакет и обновить зависимости.

Оверлей хранит текущий ebuild и обычно один предыдущий для отката.
Выберите точную версию из [каталога пакета](media-sound/spotatui/)
синхронизированной копии, включая суффикс `-rN`, если он есть:

```sh
emerge -pv '=media-sound/spotatui-<версия>::spotatui-overlay'
emerge --ask --oneshot '=media-sound/spotatui-<версия>::spotatui-overlay'
```

`=` фиксирует версию, `--oneshot` не добавляет атом отката в world.
Проверьте план: один слот означает замену установленной версии.
Следующее обычное обновление может снова выбрать новую версию.

Откат зависит от наличия ebuild, distfiles и совместимых зависимостей.
Настройки, кэш и данные сеанса остаются на месте; их совместимость со старой
версией не гарантируется. Сохраните важные данные и проверьте нужные
функции после установки.

## Сопровождение

Автоматизация готовит обновления стабильных релизов и открывает Draft PR.
Сборка, runtime и решение о слиянии относятся к отдельной приёмке владельцем.

[Автоматизация](docs/AUTOMATION.md) · [CI, приёмка и восстановление](docs/CI_AND_SECURITY.md)
