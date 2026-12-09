"""Тесты эксперимента с рубриками: реестр в config.py и состояние в state.py."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

import config
from config import DEFAULT_RUBRICS, KNOWN_RUBRIC_SOURCES, Rubric, load_rubrics
from state import (
    allow_publish_rubric,
    last_publish_date_rubric,
    load_state,
    next_series_no,
    record_publish,
    today_utc,
)


# --- Реестр рубрик (config.py) -----------------------------------------------


def test_load_rubrics_defaults_when_env_empty():
    """Без RUBRICS берутся встроенные рубрики a/b/d/e и текстовые f–l."""
    rubrics = load_rubrics()

    assert set(rubrics.rubrics) == {"a", "b", "d", "e", "f", "g", "h", "i", "j", "k", "l"}
    a = rubrics.get("a")
    assert a is not None
    assert a.series_name == "Знаток по кино"
    assert a.source == "photo"
    assert a.questions_count == 8
    assert a.threshold == 6
    assert a.title_templates
    assert a.comment_prompt
    assert a.enabled is True

    b = rubrics.get("b")
    assert b is not None
    assert b.source == "photo"
    assert b.questions_count == 10
    assert b.threshold == 8

    c = rubrics.get("c")
    assert c is None  # текстовые тесты на 10 вопросов (8/10) убраны из реестра

    d = rubrics.get("d")
    assert d is not None
    assert d.source == "mixed"
    assert d.questions_count == 15
    assert d.photo_count == 5
    assert d.threshold == 10
    assert d.themes == ["советские фильмы"]

    e = rubrics.get("e")
    assert e is not None
    assert e.source == "mixed"
    assert e.questions_count == 30
    assert e.photo_count == 15
    assert e.threshold == 20
    assert e.questions_count - e.photo_count == 15
    # Крупный выпуск не должен сваливаться в одну тему: фото-блок идёт по
    # нескольким темам, текстовый — по нескольким областям знаний.
    assert len(e.photo_themes) > 1
    assert len(e.text_themes) > 1
    assert not set(e.photo_themes) & set(e.text_themes)
    # темы фото-блока должны быть доступны в фото-потоке, иначе рубрика не
    # соберёт кадры
    assert set(e.photo_themes) <= set(config.DEFAULT_PHOTO_THEMES)
    assert e.comment_prompt

    # шаблоны содержат обещанные плейсхолдеры
    assert all("{threshold}" in t and "{count}" in t for t in a.title_templates)
    # у смешанных рубрик номер серии обязателен: иначе при фиксированных
    # 15/10 и 30/20 шаблоны исчерпаются и заголовки начнут повторяться
    assert all("{series_no}" in t for t in d.title_templates)
    assert all("{series_no}" in t for t in e.title_templates)
    # заголовок «e» называет число вопросов с фото, не называя категорию:
    # тема выпуска ротируется
    assert any("{photo_count}" in t for t in e.title_templates)


def test_load_rubrics_defaults_are_not_shared_mutable():
    """Дефолтные рубрики не делят списки шаблонов между вызовами."""
    first = load_rubrics()
    first.get("a").title_templates.append("x")
    second = load_rubrics()
    assert "x" not in second.get("a").title_templates


def test_load_rubrics_threshold_not_less_than_count_rejected():
    """threshold >= questions_count — ошибка валидации."""
    payload = [
        {
            "id": "x",
            "series_name": "Тест",
            "source": "photo",
            "questions_count": 8,
            "threshold": 8,
            "title_templates": ["Тест {threshold} из {count}"],
        }
    ]
    os.environ["RUBRICS"] = json.dumps(payload, ensure_ascii=False)
    try:
        with pytest.raises(ValueError) as exc:
            load_rubrics()
    finally:
        del os.environ["RUBRICS"]

    assert "threshold" in str(exc.value)


def test_load_rubrics_unknown_source_rejected():
    """Неизвестный source — ошибка с перечислением допустимых."""
    payload = [
        {
            "id": "x",
            "series_name": "Тест",
            "source": "quizlet",
            "questions_count": 10,
            "threshold": 8,
            "title_templates": ["Тест"],
        }
    ]
    os.environ["RUBRICS"] = json.dumps(payload, ensure_ascii=False)
    try:
        with pytest.raises(ValueError) as exc:
            load_rubrics()
    finally:
        del os.environ["RUBRICS"]

    message = str(exc.value)
    assert "quizlet" in message
    for source in KNOWN_RUBRIC_SOURCES:
        assert source in message


def test_load_rubrics_mixed_requires_photo_count():
    """source=mixed без photo_count или с photo_count >= count — ошибка."""
    payload = [
        {
            "id": "x",
            "series_name": "Смешанный тест",
            "source": "mixed",
            "questions_count": 15,
            "threshold": 10,
            "title_templates": ["Тест {threshold} из {count}"],
        }
    ]
    os.environ["RUBRICS"] = json.dumps(payload, ensure_ascii=False)
    try:
        with pytest.raises(ValueError) as exc:
            load_rubrics()
    finally:
        del os.environ["RUBRICS"]
    assert "photo_count" in str(exc.value)

    payload[0]["photo_count"] = 15
    os.environ["RUBRICS"] = json.dumps(payload, ensure_ascii=False)
    try:
        with pytest.raises(ValueError) as exc:
            load_rubrics()
    finally:
        del os.environ["RUBRICS"]
    assert "photo_count" in str(exc.value)


def test_load_rubrics_mixed_parses_photo_count():
    """source=mixed с корректным photo_count загружается."""
    payload = [
        {
            "id": "x",
            "series_name": "Смешанный тест",
            "source": "mixed",
            "questions_count": 15,
            "photo_count": 5,
            "threshold": 10,
            "themes": ["советские фильмы"],
            "title_templates": ["Тест {threshold} из {count}"],
        }
    ]
    os.environ["RUBRICS"] = json.dumps(payload, ensure_ascii=False)
    try:
        rubrics = load_rubrics()
    finally:
        del os.environ["RUBRICS"]

    rubric = rubrics.get("x")
    assert rubric.source == "mixed"
    assert rubric.photo_count == 5
    assert rubric.questions_count == 15


def test_load_rubrics_mixed_parses_photo_and_text_themes():
    """Мультитема смешанной рубрики: photo_themes и text_themes разбираются."""
    payload = [
        {
            "id": "x",
            "series_name": "Смешанный тест",
            "source": "mixed",
            "questions_count": 30,
            "photo_count": 15,
            "threshold": 20,
            "photo_themes": ["животные Африки", "породы собак", "неизвестная тема"],
            "text_themes": ["история", "география"],
            "title_templates": ["Тест {threshold} из {count}"],
        }
    ]
    os.environ["RUBRICS"] = json.dumps(payload, ensure_ascii=False)
    try:
        rubrics = load_rubrics()
    finally:
        del os.environ["RUBRICS"]

    rubric = rubrics.get("x")
    assert rubric.photo_themes == [
        "животные Африки",
        "породы собак",
        "неизвестная тема",
    ]
    assert rubric.text_themes == ["история", "география"]
    # фото-темы фильтруются по темам фото-потока: иначе выпуск не соберётся
    assert rubric.photo_theme_candidates(config.DEFAULT_PHOTO_THEMES) == [
        "животные Африки",
        "породы собак",
    ]
    # текстовые темы — произвольные области знаний, они не фильтруются
    assert rubric.text_topic_candidates("породы собак") == ["история", "география"]


def test_rubric_themes_fallback_to_release_theme():
    """Без photo_themes/text_themes обе части берут тему выпуска (рубрика «d»)."""
    d = load_rubrics().get("d")

    assert d.photo_theme_candidates(config.DEFAULT_PHOTO_THEMES) == ["советские фильмы"]
    assert d.text_topic_candidates("советские фильмы") == ["советские фильмы"]
    assert d.text_topic_candidates("") == []


def test_load_rubrics_photo_themes_rejected_for_non_mixed_source():
    """photo_themes/text_themes у photo/trap — ошибка: настройка не применится."""
    payload = [
        {
            "id": "x",
            "series_name": "Фото-тест",
            "source": "photo",
            "questions_count": 10,
            "threshold": 8,
            "photo_themes": ["породы собак"],
            "title_templates": ["Тест {threshold} из {count}"],
        }
    ]
    os.environ["RUBRICS"] = json.dumps(payload, ensure_ascii=False)
    try:
        with pytest.raises(ValueError) as exc:
            load_rubrics()
    finally:
        del os.environ["RUBRICS"]

    assert "source=mixed" in str(exc.value)


def test_load_rubrics_topic_parses_style_and_candidates():
    """source=topic: темы свободные (не из PHOTO_THEMES), стиль сохраняется."""
    payload = [
        {
            "id": "t",
            "series_name": "Литература",
            "source": "topic",
            "questions_count": 10,
            "threshold": 7,
            "text_themes": ["русская классика"],
            "question_style": "по названию книги назовите автора",
            "title_templates": ["Кто написал эти {count} книг?"],
        }
    ]
    os.environ["RUBRICS"] = json.dumps(payload, ensure_ascii=False)
    try:
        rubric = load_rubrics().get("t")
    finally:
        del os.environ["RUBRICS"]

    assert rubric.source == "topic"
    assert rubric.question_style == "по названию книги назовите автора"
    assert rubric.topic_candidates() == ["русская классика"]


def test_load_rubrics_topic_requires_topics():
    """source=topic без themes/text_themes — ошибка конфигурации."""
    payload = [
        {
            "id": "t",
            "series_name": "Литература",
            "source": "topic",
            "questions_count": 10,
            "threshold": 7,
            "title_templates": ["Тест {threshold} из {count}"],
        }
    ]
    os.environ["RUBRICS"] = json.dumps(payload, ensure_ascii=False)
    try:
        with pytest.raises(ValueError) as exc:
            load_rubrics()
    finally:
        del os.environ["RUBRICS"]

    assert "source=topic" in str(exc.value)


def test_load_rubrics_env_override_and_disabled():
    """RUBRICS из окружения полностью переопределяет встроенный список."""
    payload = [
        {
            "id": "z",
            "series_name": "Своя рубрика",
            "source": "trap",
            "questions_count": 12,
            "threshold": 9,
            "title_templates": ["Сможешь {threshold} из {count}?"],
            "comment_prompt": "Коммент?",
            "enabled": False,
            "slot": "night",
        }
    ]
    os.environ["RUBRICS"] = json.dumps(payload, ensure_ascii=False)
    try:
        rubrics = load_rubrics()
    finally:
        del os.environ["RUBRICS"]

    assert set(rubrics.rubrics) == {"z"}
    assert rubrics.get("z").enabled is False
    assert rubrics.enabled_rubrics() == []


def test_load_config_attaches_rubrics():
    """load_config поднимает реестр рубрик в cfg.rubrics."""
    cfg = config.load_config({"dry_run": True}, require_questions=False)

    assert cfg.rubrics is not None
    assert {r.id for r in cfg.rubrics.enabled_rubrics()} == {
        "a", "b", "d", "e", "f", "g", "h", "i", "j", "k", "l"
    }


# --- Состояние рубрик (state.py) ----------------------------------------------


def _entry(rubric_id: str, series_no: int, publish_ts: str) -> dict:
    return {
        "survey_id": f"s{series_no}",
        "date": publish_ts[:10],
        "rubric_id": rubric_id,
        "series_no": series_no,
        "publish_ts": publish_ts,
    }


def test_next_series_no_starts_at_one_and_increments():
    """next_series_no: старт с 1, далее max(series_no)+1 по записям рубрики."""
    state = {"published": [_entry("a", 3, "2026-10-01T06:00:00+00:00")]}
    assert next_series_no(state, "a") == 4
    # другая рубрика не видит чужих номеров
    assert next_series_no(state, "b") == 1
    # записи без series_no (старый формат) игнорируются
    state["published"].append({"survey_id": "old", "date": "2026-09-01"})
    assert next_series_no(state, "old") == 1


def test_next_series_no_ignores_repack_entries():
    """Репак-потомок (repack_of) с тем же series_no не сдвигает номер серии."""
    state = {
        "published": [
            _entry("c", 5, "2026-10-01T06:00:00+00:00"),
            # репак выпуска №5 — та же серия, в счётчик не входит
            {
                "survey_id": "r5",
                "date": "2026-10-01",
                "rubric_id": "c",
                "series_no": 5,
                "publish_ts": "2026-10-01T13:30:00+00:00",
                "repack_of": "s5",
            },
        ]
    }
    assert next_series_no(state, "c") == 6


def test_record_publish_backwards_compatible(tmp_path: Path):
    """record_publish дополняет published; старый state-файл читается без изменений."""
    path = tmp_path / "state.json"
    old_payload = {
        "last_publish_date": "2026-09-01",
        "published": [{"survey_id": "old1", "date": "2026-09-01"}],
        "asked_questions": ["Вопрос"],
    }
    path.write_text(json.dumps(old_payload, ensure_ascii=False), encoding="utf-8")

    state = load_state(str(path))
    entry = record_publish(
        state,
        survey_id="new1",
        url="https://forms.yandex.ru/u/new1/",
        rubric_id="a",
        series_no=1,
        threshold=6,
        count=8,
    )

    assert entry["rubric_id"] == "a"
    assert entry["series_no"] == 1
    assert entry["threshold"] == 6
    assert entry["count"] == 8
    assert entry["url"].startswith("https://")
    assert entry["publish_ts"].startswith(today_utc())
    # старый код: старые поля и структура сохранены
    assert state["published"][0] == old_payload["published"][0]
    assert state["last_publish_date"] == "2026-09-01"

    # repack_of сохраняется только когда задан
    entry2 = record_publish(state, survey_id="new2", rubric_id="a", series_no=2)
    assert "repack_of" not in entry2
    entry3 = record_publish(state, survey_id="new3", repack_of="new2")
    assert entry3["repack_of"] == "new2"


def test_allow_publish_rubric_once_per_utc_day():
    """allow_publish_rubric: дважды за день — False, force — True, другой день — True."""
    today = today_utc()
    state = {
        "published": [_entry("a", 1, f"{today}T05:00:00+00:00")],
    }

    assert allow_publish_rubric(state, "a") is False
    assert allow_publish_rubric(state, "a", force=True) is True
    # рубрика без публикаций за сегодня публикуется свободно
    assert allow_publish_rubric(state, "b") is True

    state["published"].append(_entry("a", 2, "2026-01-01T05:00:00+00:00"))
    assert last_publish_date_rubric(state, "a") == today


def test_allow_publish_rubric_other_day_allows():
    """Публикация вчерашнего дня не блокирует сегодняшний."""
    state = {"published": [_entry("c", 7, "2000-01-01T21:00:00+00:00")]}

    assert last_publish_date_rubric(state, "c") == "2000-01-01"
    assert allow_publish_rubric(state, "c") is True


def test_allow_publish_rubric_empty_state(tmp_path: Path):
    """Пустое состояние (нет published / нет publish_ts) — публикация разрешена."""
    assert allow_publish_rubric({}, "a") is True
    assert last_publish_date_rubric({"published": ["мусор"]}, "a") is None
    # запись рубрики без publish_ts учитывается по полю date
    state = {"published": [{"rubric_id": "a", "date": today_utc()}]}
    assert allow_publish_rubric(state, "a") is False
