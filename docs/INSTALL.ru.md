# Самостоятельная установка и использование

[English instructions](INSTALL.en.md) · [README](../README.ru.md)

## 1. Требования

- Чистый сервер Ubuntu 24.04 или сопоставимый Linux с systemd, Python 3.12 и правами администратора. Установщик рассчитан на новую установку, отказывается перезаписывать существующее состояние и занимать уже используемые порты.
- Публичное DNS-имя в нижнем регистре с A/AAAA-записью на сервер и действующий HTTPS. Разреши TCP 80/443 для TLS и свой административный доступ. Не открывай наружу TCP 18768, 18769, 18770, Unix-сокет команд, ADB или базы данных.
- Android 13+ (SDK 33+). Для сборки: Python 3.12, JDK 17+, Android SDK platform 36 и Build Tools 36.0.0. Termux и Shizuku необязательны.
- MCP-клиент с поддержкой удалённого HTTPS MCP, OAuth и streamable HTTP.

Во всех компонентах используй один точный HTTPS origin, например `https://android.example.com` (замени на свой реальный домен). Без пути, порта, заглавных букв, завершающего слеша или учётных данных. Origin входит в подписи устройства и идентификаторы OAuth.

## 2. Установка Linux-сервера

На чистом VPS:

```bash
sudo apt update
sudo apt install python3 python3-venv curl iproute2 git caddy
git clone https://github.com/blazar-source/blazar-android-bridge.git
cd blazar-android-bridge
sudo bash deploy/install.sh https://android.example.com
```

Прочитай предварительные проверки, введи INSTALL для подтверждения. Скрипт создаёт отдельные учётные записи Agent/MCP, закрытое хранилище, Python venv и службы systemd на loopback. Введи уникальный сильный пароль владельца (20–256 символов); сохраняется scrypt-верификатор. Не отправляй пароль в чат или логи. При ошибке установки сохрани состояние и изучи причину; не запускай установщик поверх созданной инфраструктуры.

Скрипт подготовит конфигурацию Caddy для твоего домена: `/etc/blazar-android-native/Caddyfile.example`. Он не меняет прокси и firewall. Проверь шаблон. Только на **чистой установке Caddy** используй его как полный Caddyfile; при наличии других сайтов добавь блок домена к существующей конфигурации, не перезаписывая её:

```bash
sudo caddy validate --config /etc/blazar-android-native/Caddyfile.example --adapter caddyfile
# Только на чистом сервере, после просмотра шаблона:
sudo cp /etc/blazar-android-native/Caddyfile.example /etc/caddy/Caddyfile
sudo caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile
sudo systemctl reload caddy
```

При корректном DNS и сетевом доступе Caddy получит TLS-сертификат. Проверь HTTPS без отключения проверки сертификата:

```bash
curl -fsS https://android.example.com/.well-known/oauth-authorization-server
curl -fsS https://android.example.com/.well-known/oauth-protected-resource/mcp
curl -sS -o /dev/null -w '%{http_code}\n' https://android.example.com/mcp
```

Запрос MCP без авторизации должен возвращать 401, метаданные — точный issuer и MCP resource твоего сервера. Страница владельца: `https://android.example.com/owner/devices`. Не публикуй пароль или код. Сквозная установка этой публичной версии и HTTPS на новом VPS ещё не приняты.

## 3. Сборка собственного Android APK

На компьютере для сборки установи официальным Android SDK Manager или sdkmanager платформу Android SDK 36 и Build Tools 36.0.0. Укажи ANDROID_HOME, добавь Java/Javac/keytool и Python в PATH.

Отдельная команда загружает зависимости с проверкой SHA-256. Сборка откажется использовать отсутствующие или несовпадающие артефакты. Можно также вручную положить проверенные официальные файлы в `agent/build/shizuku-sdk/`.

Linux/macOS (Bash):

```bash
export ANDROID_HOME="$HOME/Android/Sdk"  # укажи свой путь
export BLAZAR_ANDROID_ORIGIN="https://android.example.com"
mkdir -p "$HOME/.blazar-signing"
keytool -genkeypair -storetype PKCS12 -keystore "$HOME/.blazar-signing/android-agent.p12" \
  -alias blazar-android -keyalg RSA -keysize 3072 -validity 3650 -dname "CN=My Android Agent"
export BLAZAR_KEYSTORE="$HOME/.blazar-signing/android-agent.p12"
export BLAZAR_KEY_ALIAS="blazar-android"
read -rs -p "Signing store password: " BLAZAR_STORE_PASS; echo
export BLAZAR_STORE_PASS
python3 agent/fetch_deps.py
python3 agent/build.py
unset BLAZAR_STORE_PASS BLAZAR_KEY_PASS
```

Windows (PowerShell):

```powershell
$env:ANDROID_HOME = "C:\AndroidSDK" # укажи свой путь
$env:BLAZAR_ANDROID_ORIGIN = "https://android.example.com"
$signing = Join-Path $HOME ".blazar-signing"
New-Item -ItemType Directory -Force $signing | Out-Null
$env:BLAZAR_KEYSTORE = Join-Path $signing "android-agent.p12"
$env:BLAZAR_KEY_ALIAS = "blazar-android"
keytool -genkeypair -storetype PKCS12 -keystore $env:BLAZAR_KEYSTORE -alias blazar-android -keyalg RSA -keysize 3072 -validity 3650 -dname "CN=My Android Agent"
$secret = Read-Host "Пароль ключа подписи" -AsSecureString
$env:BLAZAR_STORE_PASS = [System.Net.NetworkCredential]::new("", $secret).Password
python agent/fetch_deps.py
python agent/build.py
Remove-Item Env:BLAZAR_STORE_PASS -ErrorAction SilentlyContinue
```

Ключ создавай один раз, сохрани его в закрытом резервном хранилище и используй тот же keystore и alias при следующих сборках. Здесь используется твоя подпись, а не подпись автора. Если у ключа отдельный пароль, задай BLAZAR_KEY_PASS на время сборки и затем удали переменную. Не помещай пароли в историю команд или Git. Результат — `agent/build/blazar-agent.apk`, подпись проверяется сборщиком. Адрес сервера задаётся при сборке (в этой версии нет переключателя адреса внутри приложения). Для другого origin собери другой APK, не переноси привязку автоматически.

Установи APK штатным установщиком Android. APK с другой подписью нельзя установить поверх существующего приложения. Не обходи защиту Android и не удаляй работающий Agent без плана восстановления.

## 4. Подключение устройства

1. Открой Agent. Выбери получение кода или переход на страницу владельца.
2. В браузере открой свой `/owner/devices`, выбери добавление нового устройства, введи свободное имя в нижнем регистре и подтверди пароль владельца. Одноразовый код действует пять минут.
3. Вставь код в Agent, выбери Pair device. При потере ответа используй Recover pairing с тем же кодом в пределах срока действия. Не передавай код MCP-клиенту.
4. Разреши уведомление фоновой службы, запусти Agent и отдельно разреши удалённые команды. При необходимости включи восстановление после перезапуска. Доступ к экрану, файлам, Termux, установке APK и Shizuku выдаётся отдельно владельцем. Shizuku для обычного управления не нужен.
5. В совместимом MCP-клиенте укажи `https://android.example.com/mcp`, пройди OAuth владельца в своём браузере. Начни с `android_devices`, `android_status` и `android_device_info`.

Способ подключения зависит от клиента и может требовать поддерживающего удалённый MCP тарифа или настройки разработчика. Не вводи учётные данные в разговор с ИИ.

## 5. Эксплуатация и восстановление

- Страница владельца показывает разрешённые устройства, позволяет приостановить и возобновить новые запросы. Пауза не является отзывом ключа, не гарантирует остановку уже принятых команд или локальных задач. Перед паузой заверши активную работу. Для остановки Agent используй локальную кнопку; зарегистрированными службами управляй отдельно.
- Для отзыва ключа потерянного устройства используй штатную процедуру Linux-администратора. Сверь точное имя устройства: отзыв необратим для этой привязки.

```bash
sudo runuser -u blazar-android-native-agent -- env BLAZAR_ANDROID_ORIGIN=https://android.example.com \
  /opt/blazar-android-native/venv/bin/python /opt/blazar-android-native/agent_pairing.py \
  --db /var/lib/blazar-android-native-agent/devices.sqlite3 revoke your-device
```

  Устройство на замену подключай под новым именем. Не перепривязывай прежний ключ и не сбрасывай БД.
- При проблемах со связью проверь DNS, TLS, интернет/VPN владельца, разрешения уведомлений и фоновой работы. В Agent используй проверку подписанной связи. Heartbeat не гарантирует доставку каждой команды. Не повторяй операцию с неизвестным результатом до проверки её receipt.
- Для диагностики используй чтение статуса служб и локального журнала. Не публикуй секреты, данные устройств и полные логи в issues.

```bash
sudo systemctl status blazar-native-pairing.service blazar-native-commands.service blazar-native-mcp.service blazar-native-status.timer
sudo journalctl -u blazar-native-mcp.service -n 100 --no-pager
```

- Создавай согласованные закрытые резервные копии состояния, конфигурации и keystore. Не восстанавливай старую БД поверх новых receipts. Для обновления используй совместимый APK с прежней подписью и увеличенным versionCode; обычное обновление должно сохранять привязку и настройки. Android может отказать в понижении версии.
- Самостоятельный выпуск не включает межкомпьютерный координатор peer_transfer. Опциональные операции Termux выполняются в рамках разрешений владельца и ОС.

## 6. Проверки исходников

В изолированном Python-окружении с установленными закреплёнными серверными зависимостями:

```bash
export BLAZAR_ANDROID_ORIGIN=https://android.example.test
python -B test_agent_pairing.py
python -B test_native_commands.py
python -B test_command_service_linux.py
python -B test_owner_device_management.py
python -B test_android_owner_oauth.py --native --commands --control
python -B agent/test_setup_status.py
```

Для последней проверки нужен JDK. Это изолированные тесты с временными ключами и БД, а не операции на рабочих устройствах. Развёртывание на чистом VPS и физическое подключение нового устройства — отдельные этапы приёмки.
