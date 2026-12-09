"""Генерация вопросов через LLM (OpenAI-совместимый Chat Completions API)."""

from __future__ import annotations

import json
import logging
import re
import time
from typing import Any, Dict, List

import requests

log = logging.getLogger(__name__)

SYSTEM_PROMPT = (
    "Ты — составитель викторин для широкой аудитории. "
    "Ты придумываешь корректные вопросы на общую эрудицию и всегда отвечаешь строго в формате JSON."
)

# Лимиты на «завязку» и пояснение. Значения по умолчанию нужны для заглушек
# конфига (тесты, старые вызовы), где этих атрибутов ещё нет.
DEFAULT_CONTEXT_MAX_CHARS = 240
DEFAULT_EXPLANATION_MAX_CHARS = 420


def _wants_context(cfg: Any) -> bool:
    return bool(getattr(cfg, "question_context_enabled", False))


def _wants_explanation(cfg: Any) -> bool:
    return bool(getattr(cfg, "feedback_enabled", False))


def _context_limit(cfg: Any) -> int:
    return int(getattr(cfg, "question_context_max_chars", DEFAULT_CONTEXT_MAX_CHARS))


def _explanation_limit(cfg: Any) -> int:
    return int(
        getattr(cfg, "explanation_max_chars", DEFAULT_EXPLANATION_MAX_CHARS)
    )


def clip_text(text: Any, limit: int) -> str:
    """Сжать текст в одну строку и обрезать по лимиту на границе предложения.

    `limit <= 0` — без обрезки. Обрезка «в середине слова» недопустима: если
    рядом с лимитом есть конец предложения, режем по нему, иначе ставим
    многоточие.
    """
    value = " ".join(str(text or "").split())
    if limit <= 0 or len(value) <= limit:
        return value
    cut = value[:limit]
    boundary = max(cut.rfind(". "), cut.rfind("! "), cut.rfind("? "))
    if boundary >= limit // 2:
        return cut[: boundary + 1].strip()
    return cut.rstrip(" ,;:—-") + "…"


def _content_rules(with_context: bool, with_explanation: bool) -> str:
    """Требования к «завязке» и пояснению — общие для всех генераторов."""
    rules = ""
    if with_context:
        rules += (
            "- у каждого вопроса добавь поле \"context\": 1–2 предложения (120–240 "
            "символов) живой завязки перед вопросом — конкретная сценка, деталь или "
            "историческая рамка, из которой естественно вырастает вопрос; в завязке "
            "НЕ должно быть правильного ответа, его синонимов и пересказа "
            "формулировки вопроса, без «А вы знали» и без обращения к читателю;\n"
        )
    if with_explanation:
        rules += (
            "- добавь поле \"explanation\": 2–3 предложения (200–420 символов), "
            "почему верный вариант верен, плюс один проверяемый факт по теме; не "
            "пересказывай вопрос и не перечисляй остальные варианты;\n"
        )
    return rules


def _schema_context_line(with_context: bool) -> str:
    if not with_context:
        return ""
    return '      "context": "Короткая завязка перед вопросом.",\n'


def _schema_explanation_line(with_explanation: bool) -> str:
    if not with_explanation:
        return ""
    return '      "explanation": "Почему верный вариант верен — и один факт.",\n'


def _build_user_prompt(
    topic: str,
    count: int,
    language: str,
    avoid: List[str] | None = None,
    personality_focus: bool = False,
    personality_mix: int = 0,
    with_context: bool = False,
    with_explanation: bool = False,
) -> str:
    avoid_block = ""
    if avoid:
        listed = "\n".join(f"- {q}" for q in avoid[:150])
        avoid_block = (
            "\nВАЖНО: не повторяй вопросы, которые уже были раньше. "
            "Ниже список уже заданных вопросов — не используй их и не перефразируй:\n"
            f"{listed}\n"
        )
    if personality_focus:
        head = (
            f"Составь ровно {count} вопросов о жизни и творчестве «{topic}» "
            f"на языке «{language}».\n"
        )
        theme_block = (
            "- все вопросы — об этой личности (разные грани: биография, творчество, "
            "окружение, признание, места, редкие детали);\n"
            "- опирайся на достоверные, но НЕ самые известные факты "
            "(биографические редкости: кто открыл талант, где дебютировал, где музей "
            "и т.п.); избегай общеизвестных школьных фактов и спорных формулировок;\n"
        )
    else:
        head = f"Составь ровно {count} вопросов на тему «{topic}» на языке «{language}».\n"
        theme_block = (
            "- вопросы из РАЗНЫХ областей (история, география, наука, литература, "
            "искусство, спорт, технологии, языкознание и т.п.), без повторов тем;\n"
        )
    mix_block = ""
    if not personality_focus and personality_mix > 0:
        mix_block = (
            f"- включи {personality_mix} вопрос(а) с биографическими фактами о "
            "знаменитых деятелях искусства (не самые известные факты);\n"
        )
    return (
        head
        + "Требования:\n"
        + theme_block
        + mix_block
        + "- все вопросы должны быть разными и не повторять друг друга;\n"
        + "- у каждого вопроса ровно 4 варианта ответа и РОВНО ОДИН правильный;\n"
        + "- факты должны быть достоверными и однозначными, без спорных формулировок;\n"
        + "- варианты должны быть правдоподобными, но только один — верный.\n"
        + _content_rules(with_context, with_explanation)
        + f"{avoid_block}\n"
        + "Верни JSON строго такого вида:\n"
        + "{\n"
        + '  "questions": [\n'
        + "    {\n"
        + _schema_context_line(with_context)
        + '      "topic": "История",\n'
        + '      "question": "В каком году ... ?",\n'
        + '      "options": ["...", "...", "...", "..."],\n'
        + _schema_explanation_line(with_explanation)
        + '      "correct_index": 2\n'
        + "    }\n"
        + "  ]\n"
        + "}\n"
        + "Никакого текста кроме JSON."
    )


def extract_json(content: str) -> Dict[str, Any]:
    """Достать JSON из ответа модели, даже если он обёрнут в ```json ... ```."""
    content = content.strip()
    fence = re.search(r"```(?:json)?\s*(.*?)```", content, re.DOTALL)
    if fence:
        content = fence.group(1).strip()
    start = content.find("{")
    end = content.rfind("}")
    if start == -1 or end == -1:
        raise ValueError("В ответе модели не найден JSON")
    return json.loads(content[start : end + 1])


# Совместимый алиас для старого приватного имени.
_extract_json = extract_json


def _validate_questions(
    items: List[Dict[str, Any]],
    *,
    strict: bool = True,
    with_context: bool = False,
    with_explanation: bool = False,
    context_max: int = DEFAULT_CONTEXT_MAX_CHARS,
    explanation_max: int = DEFAULT_EXPLANATION_MAX_CHARS,
) -> List[Dict[str, Any]]:
    """Проверить вопросы модели и привести их к единому виду.

    `strict=True` (по умолчанию) бросает ValueError на первом некорректном
    вопросе — так работают основные потоки, где лучше повторить генерацию.
    `strict=False` пропускает битые элементы с предупреждением: используется в
    `generate_topic_questions`, где один кривой вопрос не должен отменять уже
    собранный смешанный выпуск.

    `with_context`/`with_explanation` включают приём соответствующих полей:
    отсутствующее или битое значение не роняет вопрос, а заменяется пустой
    строкой (завязку/пояснение просто не выводим). Длинный текст обрезается по
    границе предложения — см. `clip_text`.
    """
    result = []
    for item in items:
        if not isinstance(item, dict):
            if strict:
                raise ValueError(f"Вопрос должен быть объектом: {item}")
            log.warning("Пропускаю вопрос неверного формата: %s", item)
            continue
        options = item.get("options") or []
        if len(options) != 4:
            if strict:
                raise ValueError(f"У вопроса должно быть 4 варианта: {item}")
            log.warning("Пропускаю вопрос с %s вариантами: %s", len(options), item)
            continue
        correct = item.get("correct_index")
        if not isinstance(correct, int) or not (0 <= correct < 4):
            if strict:
                raise ValueError(f"Некорректный correct_index: {item}")
            log.warning("Пропускаю вопрос с некорректным correct_index: %s", item)
            continue
        question = (item.get("question") or "").strip()
        if not question:
            if strict:
                raise ValueError(f"Пустой текст вопроса: {item}")
            log.warning("Пропускаю вопрос с пустым текстом: %s", item)
            continue
        context = (
            clip_text(item.get("context"), context_max) if with_context else ""
        )
        explanation = (
            clip_text(item.get("explanation"), explanation_max)
            if with_explanation
            else ""
        )
        result.append(
            {
                "topic": (item.get("topic") or "").strip(),
                "question": question,
                "options": [str(o) for o in options],
                "correct_index": correct,
                "context": context,
                "explanation": explanation,
            }
        )
    return result


# 4xx, при которых fallback без response_format осмыслен (провайдер его не
# поддерживает / не понимает поле). Для 401/403 fallback не делаем.
FALLBACK_STATUSES = frozenset({400, 404, 415, 422})


def post_chat(cfg, payload: Dict[str, Any]) -> Dict[str, Any]:
    """Выполнить Chat Completions-запрос с ретраями и fallback без response_format.

    Основной цикл повторяет только транзиентные ошибки: таймауты/сетевые сбои,
    HTTP 429 и 5xx (пауза `llm_retry_delay * 2**attempt`). При 4xx из
    ``FALLBACK_STATUSES`` один раз отправляется отдельный запрос без
    ``response_format`` — он НЕ расходует retry-бюджет. Если всё исчерпано —
    RuntimeError с фактическим числом сделанных запросов и кодом ответа.
    Исходный ``payload`` не мутируется.
    """
    url = f"{cfg.llm_base_url}/chat/completions"
    headers = {
        "Authorization": f"Bearer {cfg.llm_api_key}",
        "Content-Type": "application/json",
    }
    attempts = max(1, cfg.llm_retries + 1)
    request_payload = dict(payload)
    requests_made = 0
    last_error: Exception | None = None
    fallback_payload: Dict[str, Any] | None = None

    for attempt in range(attempts):
        requests_made += 1
        try:
            response = requests.post(
                url, json=request_payload, headers=headers, timeout=cfg.llm_timeout
            )
        except requests.exceptions.RequestException as exc:
            last_error = exc
            if attempt < attempts - 1:
                delay = cfg.llm_retry_delay * (2 ** attempt)
                log.warning(
                    "LLM-запрос не удался (%s), повтор через %.1f с", exc, delay
                )
                time.sleep(delay)
                continue
            break

        status = response.status_code
        if status == 429 or status >= 500:
            last_error = requests.HTTPError(f"HTTP {status}", response=response)
            if attempt < attempts - 1:
                delay = cfg.llm_retry_delay * (2 ** attempt)
                log.warning("LLM вернула HTTP %s, повтор через %.1f с", status, delay)
                time.sleep(delay)
                continue
            break

        if status >= 400:
            last_error = requests.HTTPError(f"HTTP {status}", response=response)
            if status in FALLBACK_STATUSES and "response_format" in request_payload:
                fallback_payload = dict(payload)
                fallback_payload.pop("response_format", None)
                log.warning("Ответ %s, повтор без response_format", status)
            break

        return response.json()

    # Fallback отдельным запросом, вне retry-бюджета (ровно один раз).
    if fallback_payload is not None:
        requests_made += 1
        try:
            response = requests.post(
                url, json=fallback_payload, headers=headers, timeout=cfg.llm_timeout
            )
        except requests.exceptions.RequestException as exc:
            last_error = exc
        else:
            if response.status_code < 400:
                return response.json()
            last_error = requests.HTTPError(
                f"HTTP {response.status_code}", response=response
            )

    raise RuntimeError(
        f"LLM-запрос не удался после {requests_made} запросов: {last_error}"
    ) from last_error


TEXT_SYSTEM_PROMPT = (
    "Ты — автор вводных и заключительных частей для викторин. "
    "Ты пишешь живо и по-доброму, без канцелярита, и всегда отвечаешь "
    "строго в формате JSON."
)


def _format_topics(topics: List[str]) -> str:
    unique = []
    for topic in topics:
        value = (topic or "").strip()
        if value and value not in unique:
            unique.append(value)
    return ", ".join(unique[:8]) if unique else "разные области знаний"


def _build_intro_prompt(
    topics: List[str],
    min_paragraphs: int,
    max_paragraphs: int,
    language: str,
    previous_intros: List[str] | None = None,
    theme: str | None = None,
    avoid_words: List[str] | None = None,
) -> str:
    avoid_block = ""
    if previous_intros:
        listed = "\n".join(f"- {text[:300]}" for text in previous_intros[-5:])
        avoid_block = (
            "\nВводные прошлых выпусков (не повторяй их формулировки и обороты):\n"
            f"{listed}\n"
        )
    theme_block = ""
    if (theme or "").strip():
        theme_block = (
            f"Сквозная тема выпуска: «{theme.strip()}». Обязательно обыграй её "
            "во вводной (как общий повод/настроение), но НЕ раскрывай ответы.\n"
        )
    forbidden_block = ""
    if avoid_words:
        listed = ", ".join(
            sorted({str(w).strip() for w in avoid_words if str(w).strip()})
        )
        if listed:
            forbidden_block = (
                "ЗАПРЕЩЕНО использовать в тексте эти слова и их однокоренные "
                "формы (это возможные правильные ответы, их нельзя раскрывать "
                "или упоминать): "
                f"{listed}.\n"
            )
    return (
        f"Напиши вводную часть теста на языке «{language}» из "
        f"{min_paragraphs}–{max_paragraphs} абзацев.\n"
        f"Широкие темы вопросов: {_format_topics(topics)}.\n"
        f"{theme_block}"
        f"{forbidden_block}"
        "Строй вводную по плану:\n"
        "1) хук/польза (зачем проходить тест, чем он полезен);\n"
        "2) анонс 3–5 широких отраслей из списка выше, без конкретных вопросов;\n"
        "3) мягкий призыв начать.\n"
        "КРИТИЧЕСКИ ВАЖНО: не называй правильные ответы и их синонимы, "
        "не подсказывай ответы и не пересказывай формулировки вопросов — "
        "вводная не должна раскрывать правильные варианты. Перечислять все темы "
        "не нужно — достаточно нескольких широких направлений.\n"
        f"{avoid_block}\n"
        "Верни JSON строго такого вида:\n"
        '{"intro": "текст первого абзаца\\n\\nтекст второго абзаца"}\n'
        "Абзацы разделяй двойным переводом строки. Никакого текста кроме JSON."
    )


def _build_outro_prompt(
    topics: List[str],
    count: int,
    min_paragraphs: int,
    max_paragraphs: int,
    language: str,
    theme: str | None = None,
    feedback_mode: bool = False,
) -> str:
    theme_block = ""
    if (theme or "").strip():
        theme_block = f"Сквозная тема выпуска: «{theme.strip()}».\n"
    instruction = (
        "2) короткая инструкция посчитать, сколько раз верный ответ был выбран "
        "с первой попытки (пояснение открывается сразу после верного выбора), и "
        "предложить написать этот результат в комментариях;\n"
        if feedback_mode
        else "2) короткая инструкция посмотреть правильные ответы;\n"
    )
    return (
        f"Напиши заключительную часть теста на языке «{language}» из "
        f"{min_paragraphs}–{max_paragraphs} абзацев после {count} вопросов.\n"
        f"Темы вопросов: {_format_topics(topics)}.\n"
        f"{theme_block}"
        "Строй заключительную по плану:\n"
        "1) тёплая концовка и благодарность за участие;\n"
        f"{instruction}"
        "3) вопрос для вовлечения читателя (например, был ли вопрос, на который "
        "он не знал ответа);\n"
        "4) лёгкий призыв подписаться/поставить лайк/поделиться. Без переспама.\n"
        "Не называй правильные ответы. Не придумывай образы и факты, которых нет "
        "в тесте.\n\n"
        "Верни JSON строго такого вида:\n"
        '{"outro": "текст первого абзаца\\n\\nтекст второго абзаца"}\n'
        "Абзацы разделяй двойным переводом строки. Никакого текста кроме JSON."
    )


def _request_text(cfg, system: str, user: str, key: str) -> str:
    payload = {
        "model": cfg.llm_model,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        "temperature": cfg.llm_temperature,
        "response_format": {"type": "json_object"},
    }
    data = post_chat(cfg, payload)
    content = data["choices"][0]["message"]["content"]
    value = str(extract_json(content).get(key) or "").strip()
    if not value:
        raise ValueError(f"Модель вернула пустое поле «{key}»")
    return value


def generate_intro(
    cfg,
    topics: List[str],
    previous_intros: List[str] | None = None,
    theme: str | None = None,
    avoid_words: List[str] | None = None,
) -> str:
    """Сгенерировать вводную часть (2–4 абзаца) по широким темам вопросов.

    В промпт передаются темы (`q["topic"]`), сквозная тема выпуска (`theme`) и
    список слов-ответов (`avoid_words`) для запрета на упоминание — без самих
    вариантов ответа.
    """
    user = _build_intro_prompt(
        topics,
        cfg.intro_min_paragraphs,
        cfg.intro_max_paragraphs,
        cfg.language,
        previous_intros,
        theme,
        avoid_words,
    )
    log.info("Запрашиваю вводную часть у модели %s ...", cfg.llm_model)
    return _request_text(cfg, TEXT_SYSTEM_PROMPT, user, "intro")


def generate_conclusion(
    cfg, topics: List[str], count: int, theme: str | None = None
) -> str:
    """Сгенерировать заключительную часть (1–3 абзаца) с инструкцией и CTA."""
    user = _build_outro_prompt(
        topics,
        count,
        cfg.outro_min_paragraphs,
        cfg.outro_max_paragraphs,
        cfg.language,
        theme,
        feedback_mode=_wants_explanation(cfg),
    )
    log.info("Запрашиваю заключительную часть у модели %s ...", cfg.llm_model)
    return _request_text(cfg, TEXT_SYSTEM_PROMPT, user, "outro")


TOPIC_SYSTEM_PROMPT = (
    "Ты — составитель тематических викторин. Ты придумываешь точные вопросы "
    "по заданной теме и всегда отвечаешь строго в формате JSON."
)


def generate_topic_questions(
    cfg,
    topic: str,
    count: int,
    avoid: List[str] | None = None,
    extra: int = 0,
    style: str = "",
) -> List[Dict[str, Any]]:
    """Сгенерировать вопросы по одной конкретной теме (для смешанных рубрик).

    Отличается от `generate_questions` тем, что тема задаётся явно и вопросы
    должны быть из разных граней темы, а не из разных областей знаний. Для
    кинотем отдельно запрещаем визуальные вопросы: кадры и фото идут отдельным
    блоком того же выпуска.

    `extra` — запас кандидатов сверх нужного числа: часть отфильтруют фактчек
    и дедупликация. `style` — необязательная механика вопросов одной фразой
    (например, «по названию книги назовите автора»): для текстовых рубрик она
    важнее «разных граней» темы, поэтому добавляется отдельным требованием.
    Формат элементов тот же, что у `generate_questions`.
    """
    target = max(1, int(count)) + max(0, int(extra))
    with_context = _wants_context(cfg)
    with_explanation = _wants_explanation(cfg)
    style_block = (
        f"- механика вопросов: {style.strip()}; придерживайся её во всех "
        "вопросах выпуска;\n"
        if (style or "").strip()
        else ""
    )
    avoid_block = ""
    if avoid:
        # Берём самые свежие вопросы: история хранится в хронологическом
        # порядке, и старые выпуски менее важны для защиты от повторов.
        listed = "\n".join(f"- {q}" for q in avoid[-150:])
        avoid_block = (
            "\nВАЖНО: не повторяй вопросы, которые уже были раньше. "
            "Ниже список уже заданных вопросов — не используй их и не перефразируй:\n"
            f"{listed}\n"
        )
    user = (
        f"Составь ровно {target} вопросов по теме «{topic}» на языке "
        f"«{cfg.language}».\n"
        "Требования:\n"
        "- вопросы из разных граней темы: история и контекст, авторы и "
        "создатели, персонажи и исполнители, известные фразы, годы и факты, "
        "первоисточники, музыка, награды и признание;\n"
        "- НЕ спрашивай, что изображено на кадре, фото или плакате: "
        "визуальный блок идёт отдельно в этом же тесте;\n"
        f"{style_block}"
        "- все вопросы разные, без повторов и близких перефразировок;\n"
        "- у каждого вопроса ровно 4 варианта ответа и РОВНО ОДИН правильный;\n"
        "- факты достоверные и однозначные, без спорных формулировок;\n"
        "- неверные варианты правдоподобные, но строго неверные; без "
        "«все вышеперечисленное» и «нет верного ответа».\n"
        f"{_content_rules(with_context, with_explanation)}"
        f"{avoid_block}\n"
        "Верни JSON строго такого вида:\n"
        "{\n"
        '  "questions": [\n'
        "    {\n"
        f"{_schema_context_line(with_context)}"
        '      "topic": "Кино",\n'
        '      "question": "Кто снял фильм ...?",\n'
        '      "options": ["...", "...", "...", "..."],\n'
        f"{_schema_explanation_line(with_explanation)}"
        '      "correct_index": 2\n'
        "    }\n"
        "  ]\n"
        "}\n"
        "Никакого текста кроме JSON."
    )
    payload = {
        "model": cfg.llm_model,
        "messages": [
            {"role": "system", "content": TOPIC_SYSTEM_PROMPT},
            {"role": "user", "content": user},
        ],
        "temperature": cfg.llm_temperature,
        "response_format": {"type": "json_object"},
    }

    log.info(
        "Запрашиваю %s тематических вопросов по теме «%s» у модели %s ...",
        target,
        topic,
        cfg.llm_model,
    )
    data = post_chat(cfg, payload)
    content = data["choices"][0]["message"]["content"]
    questions = _validate_questions(
        extract_json(content).get("questions", []),
        strict=False,
        with_context=with_context,
        with_explanation=with_explanation,
        context_max=_context_limit(cfg),
        explanation_max=_explanation_limit(cfg),
    )
    if len(questions) < target:
        log.warning(
            "Тематических вопросов получено %s из %s запрошенных",
            len(questions),
            target,
        )
    return questions


TRAP_SYSTEM_PROMPT = (
    "Ты — составитель викторин-ловушек для широкой аудитории. Ты придумываешь "
    "вопросы с когнитивной ловушкой, в которых всегда есть ровно один "
    "однозначно верный ответ, и отвечаешь строго в формате JSON."
)

# Запас кандидатов: генерируем вдвое больше, чем нужно, — часть отфильтруют
# фактчек и дедупликация.
TRAP_CANDIDATE_FACTOR = 2

# Жёсткая часть промпта-ловушек: требования к когнитивной ловушке и к тому,
# чтобы верный ответ был ровно один и проверялся без оговорок.
TRAP_RULES = (
    "Это вопросы-ЛОВУШКИ: среди вариантов есть интуитивно-правдоподобный, но "
    "НЕверный ответ, в который чаще всего попадают из-за распространённого "
    "заблуждения, ложной аналогии или ощущения «кажется, что...».\n"
    "Требования:\n"
    "- вопросы на общую эрудицию из РАЗНЫХ областей (история, наука, география, "
    "язык, природа), без повторов тем;\n"
    "- в каждом вопросе есть когнитивная ловушка: соблазнительный неверный "
    "вариант, в который ведут заблуждения вроде «самая большая планета — "
    "Земля?», ложные аналогии или ощущение «кажется, что...»;\n"
    "- РОВНО ОДИН вариант ОДНОЗНАЧНО верный — факт, проверяемый без оговорок и "
    "спорных толкований (иначе его отфильтрует фактчекер);\n"
    "- ровно 4 варианта ответа, без «все вышеперечисленное» и «нет верного»;\n"
    "- три неверных варианта правдоподобны и привлекательны как ловушка, но "
    "строго неверны;\n"
    "- все вопросы разные и не повторяют друг друга.\n"
)


def _build_trap_prompt(
    count: int,
    language: str,
    avoid: List[str] | None = None,
    with_context: bool = False,
    with_explanation: bool = False,
) -> str:
    avoid_block = ""
    if avoid:
        listed = "\n".join(f"- {q}" for q in avoid[:150])
        avoid_block = (
            "\nВАЖНО: не повторяй вопросы, которые уже были раньше. "
            "Ниже список уже заданных вопросов — не используй их и не перефразируй:\n"
            f"{listed}\n"
        )
    return (
        f"Составь ровно {count} вопросов-ловушек на языке «{language}».\n"
        + TRAP_RULES
        + _content_rules(with_context, with_explanation)
        + f"{avoid_block}\n"
        + "Верни JSON строго такого вида:\n"
        + "{\n"
        + '  "questions": [\n'
        + "    {\n"
        + _schema_context_line(with_context)
        + '      "topic": "География",\n'
        + '      "question": "Какая планета Солнечной системы самая большая?",\n'
        + '      "options": ["Земля", "Юпитер", "Сатурн", "Нептун"],\n'
        + _schema_explanation_line(with_explanation)
        + '      "correct_index": 1\n'
        + "    }\n"
        + "  ]\n"
        + "}\n"
        + "Никакого текста кроме JSON."
    )


def generate_trap_questions(
    cfg, count: int, avoid: List[str] | None = None
) -> List[Dict[str, Any]]:
    """Сгенерировать вопросы-ловушки для рубрики-ловушки (source=trap).

    Возвращает КАНДИДАТОВ с запасом (`count` * `TRAP_CANDIDATE_FACTOR`) — после
    фактчекинга и дедупликации вызывающий код отбирает `count`. Формат элементов
    идентичен `generate_questions`: topic, question, options[4], correct_index
    (схема и парсер переиспользуются).
    """
    target = max(1, int(count)) * TRAP_CANDIDATE_FACTOR
    with_context = _wants_context(cfg)
    with_explanation = _wants_explanation(cfg)
    payload = {
        "model": cfg.llm_model,
        "messages": [
            {"role": "system", "content": TRAP_SYSTEM_PROMPT},
            {
                "role": "user",
                "content": _build_trap_prompt(
                    target,
                    cfg.language,
                    avoid,
                    with_context=with_context,
                    with_explanation=with_explanation,
                ),
            },
        ],
        "temperature": cfg.llm_temperature,
        "response_format": {"type": "json_object"},
    }

    log.info("Запрашиваю %s вопросов-ловушек у модели %s ...", target, cfg.llm_model)
    data = post_chat(cfg, payload)
    content = data["choices"][0]["message"]["content"]
    return _validate_questions(
        extract_json(content).get("questions", []),
        with_context=with_context,
        with_explanation=with_explanation,
        context_max=_context_limit(cfg),
        explanation_max=_explanation_limit(cfg),
    )


def generate_questions(cfg, avoid: List[str] | None = None) -> List[Dict[str, Any]]:
    """Сгенерировать список вопросов через LLM.

    avoid — список ранее заданных вопросов, которые повторять не нужно.
    Возвращает список словарей: topic, question, options[4], correct_index.

    Если `cfg.personality_focus` включён — все вопросы об одной личности
    (`cfg.topic`); иначе при `cfg.personality_mix_count > 0` в общий тест
    добавляются вопросы о деятелях искусства.
    """
    personality_focus = bool(getattr(cfg, "personality_focus", False))
    personality_mix = (
        0 if personality_focus else int(getattr(cfg, "personality_mix_count", 0) or 0)
    )
    with_context = _wants_context(cfg)
    with_explanation = _wants_explanation(cfg)
    payload = {
        "model": cfg.llm_model,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {
                "role": "user",
                "content": _build_user_prompt(
                    cfg.topic,
                    cfg.count,
                    cfg.language,
                    avoid,
                    personality_focus,
                    personality_mix,
                    with_context=with_context,
                    with_explanation=with_explanation,
                ),
            },
        ],
        "temperature": cfg.llm_temperature,
        "response_format": {"type": "json_object"},
    }

    log.info("Запрашиваю %s вопросов у модели %s ...", cfg.count, cfg.llm_model)
    data = post_chat(cfg, payload)
    content = data["choices"][0]["message"]["content"]
    questions = _validate_questions(
        extract_json(content).get("questions", []),
        with_context=with_context,
        with_explanation=with_explanation,
        context_max=_context_limit(cfg),
        explanation_max=_explanation_limit(cfg),
    )

    if len(questions) != cfg.count:
        raise ValueError(
            f"Модель вернула {len(questions)} вопросов вместо {cfg.count}"
        )
    return questions