# DMRLogger

[English README](README.md)

DMRLogger — self-hosted recorder/transcriber для BrandMeister DMR. Он напрямую подключается к BrandMeister master по HomeBrew/MMDVM HBP, записывает настроенные talkgroup/time slot маршруты, декодирует голос, делает расшифровку, обогащает metadata через RadioID.net и публикует записи/сводки в Telegram.

> Статус: экспериментальный, но рабочий проект для технически уверенных операторов.

## Что умеет

- Подключается к BrandMeister HBP master как отдельный listen-only hotspot/peer.
- Записывает настроенные пары `(Talkgroup, Timeslot)`.
- Сохраняет DMRD packets, AMBE payloads, metadata, WAV/MP3 и transcript-файлы.
- Декодирует AMBE через `mbelib` и `dmr_ambe33_to_wav`.
- Делает Telegram-friendly MP3 через `ffmpeg`.
- Расшифровывает речь через `faster-whisper`.
- Кеширует публичные данные RadioID.net.
- Публикует аудио, расшифровки и ежедневные summary в Telegram topics/chats/channels.
- Поддерживает русский и английский язык публичных постов через конфиг.

## Быстрый старт без Docker

```bash
git clone https://github.com/hamoneria/DMRLogger.git
cd DMRLogger
cp .env.example .env
cp configs/bm_direct_routes.example.json configs/bm_direct_routes.json
make
```

Отредактируйте `.env` и `configs/bm_direct_routes.json`. Минимально нужны:

```bash
BM_MASTER=2503.master.brandmeister.network
BM_PORT=62031
BM_CALLSIGN=NOCALL
BM_RADIO_ID=123456789
BM_HOTSPOT_PASSWORD=change-me
BM_DIRECT_TELEGRAM_BOT_TOKEN=123456:replace-me
TELEGRAM_CHAT_ID=-1000000000000
```

## Звук и распознавание в версии 0.2

Перед подключением замените `NOCALL` на свой позывной в `BM_CALLSIGN`.
Программа читает переменные окружения и проектный `.env`. Сохраните каталог
`state` при обновлении, чтобы не отправлять аудио повторно.

Рекордер сохраняет все шесть голосовых пакетов цикла DMR. Короткие пропуски
от 1 до 10 пакетов обозначаются паузой в WAV. Оба декодера выравнивают громкость
за всю передачу перед преобразованием в PCM16. Старые записи автоматически
не пересобираются.

Docker собирает оба декодера. Без Docker после `make` можно выполнить `make neo`
с установленными CMake 3.20+, curl, tar и компилятором C. Скрипт загружает
исходники и проверяет SHA-256. При `BM_PLAYBACK_DECODER=auto` для прослушивания
используется mbelib-neo, если он установлен рядом со штатным декодером.
Можно явно выбрать `neo` или `mbelib`.

Аудио отправляется первым. Один фоновый поток распознаёт WAV от классического
mbelib. Модель загружается один раз. При пустом тексте или длинной серии повторов
программа один раз пробует WAV второго декодера, если он используется.
При повторной неудаче текст в Telegram не отправляется.

- `posting.send_transcript=true` включает ответы с текстом под аудио.
  При `false` текст сохраняется для локального архива и сводок. В примере
  с темами публикация текста выключена, в старых конфигах без этого поля включена.
- `transcription_language` внутри группы задаёт язык речи. Далее по приоритету
  идут одноимённое поле в корне JSON, `BM_TRANSCRIBE_LANGUAGE` и прежний язык
  подписей. Поддерживаются коды языков выбранной модели и `auto`.
- `WHISPER_MODEL=base` и `BM_WHISPER_THREADS=1` подходят для начальной проверки
  на слабом CPU. По умолчанию число потоков выбирает библиотека.
- `BM_TRANSCRIBE_PROVIDER=local-command` позволяет подключить локальный движок.
  Укажите путь к программе в `BM_TRANSCRIBE_COMMAND`. Она получает аргументы
  `WAV_PATH LANGUAGE MODEL` и выводит текст UTF-8 в stdout.

Пример группы с японской речью и английскими подписями

```json
{
  "tg": 91, "slot": 1, "language": "en",
  "transcription_language": "ja",
  "posting": {"send_transcript": true},
  "destination": {"type": "chat", "chat_id_env": "TELEGRAM_CHAT_ID"}
}
```

После перезапуска незавершённое распознавание продолжится. Включение публичного
режима не публикует старые локальные тексты. Ранее отправленные записи без
статуса распознавания в старом файле состояния считаются завершёнными.
Для сводки только со статистикой задайте `summary.use_llm=false`.

## Язык публичных постов

Подписи, заголовки расшифровок и сводки доступны на русском и английском языках.

Глобально в `configs/bm_direct_routes.json`:

```json
"posting": {
  "enabled": true,
  "language": "ru"
},
"summary": {
  "enabled": true,
  "language": "ru"
}
```

Поддерживаются значения:

- `ru` — русский, значение по умолчанию для обратной совместимости.
- `en` — английский.

Можно переопределить язык на конкретном маршруте:

```json
{
  "tg": 91,
  "slot": 1,
  "label": "TG91",
  "language": "en",
  "destination": {"type": "topic", "message_thread_id": 101}
}
```

Также поддерживаются env defaults:

```bash
BM_POST_LANGUAGE=ru
BM_SUMMARY_LANGUAGE=ru
```

`posting.language` управляет отдельными аудио/transcript постами. `summary.language` управляет LLM prompt и fallback daily summary.

## Telegram destination modes

Маршрут задаётся через `tg` + `slot` и может публиковаться в разные layouts:

1. Один Telegram group с forum topic на каждый TG:

```json
"destination": {"type": "topic", "chat_id_env": "TELEGRAM_CHAT_ID", "message_thread_id": 101}
```

2. Один channel/chat на каждый TG:

```json
"destination": {"type": "chat", "chat_id_env": "TELEGRAM_CHAT_ID_TG91"}
```

3. Один общий chat/channel с hashtags:

```json
"posting": {"enabled": true, "default_mode": "single_chat", "add_hashtags": true, "language": "ru"}
```

4. Только локальная запись без Telegram posting:

```json
"destination": {"type": "none"}
```

## Daily summaries

Summary настраивается верхнеуровневым блоком `summary` и может переопределяться в route-level `summary`:

```json
"summary": {
  "enabled": true,
  "mode": "per_route",
  "interval": "24h",
  "at": "09:00",
  "timezone": "Europe/Moscow",
  "pin": true,
  "unpin_previous": true,
  "use_llm": true,
  "fallback": true,
  "language": "ru"
}
```

LLM provider выбирается env-переменными; при ошибке provider публичный пост не должен раскрывать техническую ошибку и откатывается к stats-only fallback summary.

## Docker

В [релизе 0.2.0](https://github.com/hamoneria/DMRLogger/releases/tag/v0.2.0)
доступен образ Linux x86-64 с обоими декодерами, FFmpeg и Faster-Whisper Base.
Для установки из архива вход в реестр не требуется. В каталоге исходников
версии 0.2.0 скачайте образ и проверьте контрольную сумму.

```bash
release=https://github.com/hamoneria/DMRLogger/releases/download/v0.2.0
curl -fLO "$release/dmrlogger-0.2.0-linux-amd64.tar.gz"
curl -fLO "$release/SHA256SUMS"
sha256sum -c SHA256SUMS && docker load -i dmrlogger-0.2.0-linux-amd64.tar.gz
```

Для новой установки скопируйте `.env.example` в `.env`, а
`configs/bm_direct_routes.example.json` в `configs/bm_direct_routes.json`.
Укажите свои параметры станции, группы и темы Telegram. При обновлении
сохраните действующие файлы и каталог `data`. В `.env` задайте
`DMRLOGGER_IMAGE=ghcr.io/hamoneria/dmrlogger:0.2.0`.

```bash
docker compose -f docker-compose.example.yml up --pull never -d
```

## Основные файлы

- `bm_hbp_recorder.py` — HBP recorder.
- `post_direct_recordings_telegram.py` — decode/transcribe/enrich/post.
- `daily_dmr_summary.py` — сбор статистики и публикация daily summaries.
- `configs/bm_direct_routes.example.json` — пример Telegram group + topics.
- `configs/bm_direct_routes.channels.example.json` — пример channel per TG.
- `configs/bm_direct_routes.single_channel.example.json` — пример один channel + hashtags.
- `.env.example` — пример environment variables.

## Тесты

```bash
make test
```

## Очистка архива

В Docker включите профиль `cleanup`. Для установки без Docker запустите
`bash run_cleanup.sh`. Удаление выполняется для всей передачи, включая
аудио, исходные пакеты, JSON и расшифровку. Первыми удаляются старые записи.
Срок задаёт `BM_RETENTION_DAYS`, объём архива — `BM_RETENTION_MAX_BYTES`,
резерв свободного места — `BM_RETENTION_MIN_FREE_BYTES`. Значение 0
отключает соответствующий лимит. При нехватке места записи могут храниться
меньше указанного срока. Завершённые передачи защищены первые 300 секунд
(`BM_RETENTION_PROTECT_SECONDS`), незавершённые — не менее часа после
последней записи. Для проверки без удаления задайте `BM_RETENTION_DRY_RUN=1`.
