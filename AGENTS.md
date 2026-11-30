# Сопровождение Spotatui Overlay

- Оверлей содержит `media-sound/spotatui` (профиль Release).
  Принятое состояние — `main`. Применяйте
  [Gentoo Overlay Standard v0.2](https://github.com/vovanbl411/gentoo-overlay-standard/blob/15601aaac42493e30b80ce52b61a4a90f0446721/STANDARD.md).
  Принятие стандарта и принятие оверлея по S2 — отдельные решения владельца.
- Версии определяйте по ebuild. Сохраняйте текущий и предыдущий ebuild
  для отката, включая точный суффикс `-rN`. Обычная ротация меняет только
  ebuild и Manifest. Изменения USE, зависимостей, бэкенда, Rust minimum,
  лицензий и других условий упаковки требуют отдельного ревью.
  [Контракт пакета и подготовка](docs/AUTOMATION.md)
- Сохраняйте проверки provenance, Cargo, Manifest и независимую проверку
  handoff. Prepare читает репозиторий, Publish создаёт только отсутствующий
  ref и Draft PR. Не обходите конфликт или неоднозначную запись:
  решение принимает владелец.
- Из корня репозитория выполните две локальные проверки без сети:

  ```sh
  PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s scripts -p 'test_*.py' -v
  python3 scripts/release_automation.py check-manifest --root .
  ```

  Вторая команда сверяет имена crate distfiles из CRATES всех ebuild
  с Manifest; байты архивов и их хеши не проверяются.
- Держите изменения в согласованном scope. Владелец проверяет точный head,
  базу, diff, CI и применимые проверки пакета, затем сливает PR вручную.
  GitHub settings и принятие по S2 требуют отдельного согласования.
  [CI, приёмка и восстановление](docs/CI_AND_SECURITY.md)
