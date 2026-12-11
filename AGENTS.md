# AGENTS.md

Руководство для AI-агентов, работающих в этом репозитории.

## О проекте

Автоматическое создание и публикация тестов-викторин в Яндекс Формах.
Приложение генерирует вопросы на общую эрудицию через LLM (OpenAI-совместимый
API), собирает из них тест с правильными ответами, перемешиванием вариантов и
сегментами результатов, публикует форму и анонсирует её в Telegram.
Запускается ежедневно через GitHub Actions.

## Структура

- `main.py` — точка входа и CLI (`--dry-run`, `--check`, `--check-telegram`, `--force`, `--delete-survey`, `--rename-survey`).
- `config.py` — загрузка настроек из переменных окружения / `.env`.
- `llm.py` — генерация вопросов через LLM.
- `yandex_forms.py` — клиент API Яндекс Форм (создание формы, вопросы, публикация).
- `publisher.py` — публикация анонса в Telegram (Bot API).
- `dedup.py` — проверка вопросов на повторы (точные и похожие формулировки).
- `rotation.py` — расписание выпусков: эрудиция и кино (рубрика `d`) каждый
  день + два потока из пула `новые тесты / b / e / фото / f–l` по ротации
  (`--date`, `--is-scheduled`).
- `state.py` — состояние: дата публикации и список уже заданных вопросов.
- `samples/questions.json` — пример готовых вопросов (запуск без LLM).
- `docs/test_policy.md` — политика написания тестов: матрица рубрик, шаблоны
  заголовков, недельный микс, правило замера (медиана через 2 недели).
- `docs/test_rubrics.csv` — та же матрица в CSV (рубрика, заголовок, механика,
  ожидаемые прочтения).
- `state.json` — состояние: дата последней публикации и id форм.
- `.github/workflows/daily.yml` — планировщик ежедневного запуска (эрудиция, всегда).
- `.github/workflows/daily_rubrics.yml` — рубрики b/d/e и текстовые f–l; кино (d)
  выходит каждый день, остальные — по ротации.
- `.github/workflows/daily_new_tests.yml`, `daily_photo.yml` — дополнительные
  потоки, которые запускаются только в свои дни по ротации (`rotation.py`);
  `workflow_dispatch` её игнорирует (ручной запуск = force).
- `requirements.txt` — зависимости Python.

## Запуск локально

Нужен Python 3.11+ и переменные окружения (или файл `.env` по образцу
`.env.example`):

- `LLM_API_KEY` — ключ модели (например, AITunnel: `sk-aitunnel-…`).
- `LLM_BASE_URL` — адрес API модели (по умолчанию `https://api.openai.com/v1`,
  для AITunnel — `https://api.aitunnel.ru/v1`).
- `LLM_MODEL` — название модели.
- `YANDEX_FORMS_TOKEN` — OAuth-токен с правом `forms:write`.
- `YANDEX_ORG_ID` — идентификатор организации (заголовок `X-Cloud-Org-Id`).
- `TG_BOT_TOKEN`, `TG_TARGET_CHANNEL` — для анонса в Telegram (опционально).

```bash
pip install -r requirements.txt
python main.py --dry-run          # проверка без обращения к API
python main.py --check             # проверить доступ к Яндекс Формам
python main.py                     # создать и опубликовать форму
python main.py --questions-file samples/questions.json
python rotation.py                 # какой план выпусков на сегодня (UTC)
```

## Секреты в CI

`.github/workflows/daily.yml` использует GitHub Secrets:
`LLM_API_KEY`, `YANDEX_FORMS_TOKEN`, `YANDEX_ORG_ID`,
а также `TG_BOT_TOKEN` (для анонса в Telegram). Несекретные настройки задаются
через Variables (`TG_TARGET_CHANNEL` и др.).

## Соглашения

- Комментарии и код на русском / английском вперемешку — сохраняйте существующий стиль.
- Не коммитьте секреты и `.env` в git; для ключей — только GitHub Secrets.
- `state.json` обновляется приложением и коммитится workflow (не вручную).
- Для изменений в расписании правится `.github/workflows/daily.yml` (cron в UTC).
- Какие дополнительные потоки выходят в конкретный день, задаёт `rotation.py`
  (обязательные — `MANDATORY_FLOWS`: эрудиция и кино; пул — `EXTRA_FLOWS`, число
  в день — `EXTRA_PER_DAY`); проверка в workflow:
  `python rotation.py --is-scheduled <flow>`.
- Новые настройки добавляйте в `config.py`, `.env.example` и README (таблица переменных).
- Новые рубрики и заголовки сверяйте с `docs/test_policy.md`: приоритетные
  рубрики, шаблоны и запрещённые форматы описаны там.
- Текстовые рубрики — `source=topic` (`themes`/`text_themes` + `question_style`),
  фото — `source=photo`, смешанные — `source=mixed`.
- Перед изменениями в API Яндекс Форм сверяйтесь с
  https://yandex.ru/support/forms/ru/api-ref/.
- Токен Яндекс Форм даёт полный доступ ко всем формам — обращайтесь с ним аккуратно.