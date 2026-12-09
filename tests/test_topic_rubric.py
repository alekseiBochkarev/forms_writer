"""Тесты текстовых рубрик (rubric source=topic): литература, СССР, цитаты.

Покрыто: dry-run без сети, генерация с механикой `question_style`, публикация
без картинок (мок Яндекс Форм), отмена при недоборе, независимость от
фото-источников. Все сетевые границы (LLM, фактчек, Яндекс Формы, соцсети)
заглушены.
"""

from __future__ import annotations

import types

import pytest

import factcheck
import rubric_flow
from config import load_config
from state import load_state


def _topic_cfg(tmp_path, **overrides):
    """Конфиг для текстовой рубрики: без фото-источников и кино-флагов."""
    base = {
        "rubrics_state_file": str(tmp_path / "rubrics_state.json"),
        "state_file": str(tmp_path / "state.json"),
        "shuffle": True,
        "publish": True,
        "number_surveys": False,
        "stats": True,
        "show_results": True,
        "show_correct": True,
        "segments": None,
        "pass_scores": None,
        "photo_title_history": 10,
        "dry_run": True,
        "force": False,
        "yandex_token": "t",
        "yandex_org_id": "org",
        "yandex_org_header": "X-Cloud-Org-Id",
        "llm_api_key": "k",
        "language": "ru",
        # Текстовой рубрике фото-конвейер не нужен.
        "photo_flow_enabled": False,
        "photo_sources": [],
    }
    base.update(overrides)
    cfg = types.SimpleNamespace(**base)
    cfg.rubrics = load_config({"dry_run": True}, require_questions=False).rubrics
    cfg.enabled_photo_sources = lambda: list(cfg.photo_sources or [])
    return cfg


class _RecordingClient:
    """Фейковый клиент Яндекс Форм: пишет вызовы, ничего не сетит."""

    def __init__(self):
        self.created = []
        self.questions = []
        self.comments = []
        self.quizzes = []
        self.published = []
        self.deleted = []

    def next_survey_name(self, base):
        return base

    def create_survey(self, name):
        self.created.append(name)
        return "sid-topic"

    def add_enum_question(self, survey_id, question, options, correct_index,
                          shuffle=True, image=None):
        self.questions.append(
            {"question": question, "options": options,
             "correct_index": correct_index, "image": image}
        )
        return len(self.questions)

    def add_comment_question(self, survey_id, label, header=False):
        self.comments.append(label)
        return 99

    def update_survey(self, survey_id, payload):
        self.quizzes.append(payload)

    def set_access(self, *a, **k):
        pass

    def publish(self, survey_id):
        self.published.append(survey_id)

    def delete_survey(self, survey_id):
        self.deleted.append(survey_id)


class _ClientFactory:
    """Вызываемая замена класса клиента со статическим public_url."""

    def __init__(self, client):
        self._client = client

    def __call__(self, *a, **k):
        return self._client

    @staticmethod
    def public_url(survey_id):
        return f"https://forms.yandex.ru/u/{survey_id}/"


_TOPIC_TEXTS = [
    "Кто написал роман «Война и мир»?",
    "Кто автор «Преступления и наказания»?",
    "Кто написал «Мастера и Маргариту»?",
    "Кто автор «Евгения Онегина»?",
    "Кто написал «Мёртвые души»?",
    "Кто автор «Отцов и детей»?",
    "Кто написал «Тихий Дон»?",
    "Кто автор «Героя нашего времени»?",
    "Кто написал «Вишнёвый сад»?",
    "Кто автор «Двенадцати стульев»?",
    "Кто написал «Собачье сердце»?",
    "Кто автор «Анны Карениной»?",
]


def _questions(count: int):
    result = []
    for index in range(count):
        result.append(
            {
                "topic": "Литература",
                "question": _TOPIC_TEXTS[index % len(_TOPIC_TEXTS)],
                "options": [f"автор {index + 1}", "автор A", "автор B", "автор C"],
                "correct_index": 0,
            }
        )
    return result


def _stub_generation(monkeypatch, count: int, captured: dict | None = None):
    def fake_generate(cfg, topic, want, avoid=None, extra=0, style=""):
        if captured is not None:
            captured.update(
                {"topic": topic, "want": want, "extra": extra, "style": style}
            )
        return _questions(count)

    monkeypatch.setattr(rubric_flow, "generate_topic_questions", fake_generate)
    monkeypatch.setattr(factcheck, "filter_questions", lambda cfg, qs: list(qs))


def test_topic_dry_run_does_not_touch_network(monkeypatch, tmp_path):
    """DRY-RUN текстовой рубрики: LLM, Яндекс Формы и соцсети не вызываются."""
    monkeypatch.setattr(
        "llm.requests.post",
        lambda *a, **k: pytest.fail("в dry-run LLM не вызывается"),
    )
    monkeypatch.setattr(
        rubric_flow, "_publish_plain_form",
        lambda *a, **k: pytest.fail("в dry-run форма не публикуется"),
    )

    cfg = _topic_cfg(tmp_path)
    state = load_state(cfg.rubrics_state_file)

    assert rubric_flow.run_rubric(cfg, state, "f", dry_run=True) == 0
    assert not (tmp_path / "rubrics_state.json").exists()


def test_topic_publish_without_photo_sources(monkeypatch, tmp_path):
    """Текстовой рубрике не нужны фото-источники: форма публикуется без картинок."""
    captured: dict = {}
    _stub_generation(monkeypatch, 10, captured)

    client = _RecordingClient()
    import yandex_forms
    monkeypatch.setattr(yandex_forms, "YandexFormsClient", _ClientFactory(client))
    monkeypatch.setattr(
        rubric_flow.publisher, "publish_announcement", lambda *a, **k: ["telegram"]
    )

    cfg = _topic_cfg(tmp_path, dry_run=False, force=True)
    state = load_state(cfg.rubrics_state_file)

    assert rubric_flow.run_rubric(cfg, state, "f", dry_run=False, force=True) == 0

    rubric = cfg.rubrics.get("f")
    assert len(client.questions) == 10
    for question in client.questions:
        assert question["image"] is None
        assert 0 <= question["correct_index"] < 4
    assert client.comments == [rubric.comment_prompt]
    assert client.published == ["sid-topic"]

    saved = load_state(cfg.rubrics_state_file)
    entry = saved["published"][-1]
    assert entry["rubric_id"] == "f"
    assert entry["series_no"] == 1
    assert entry["threshold"] == rubric.threshold
    assert entry["count"] == 10
    assert entry["theme"] == ", ".join(rubric.text_themes)
    assert entry["title"]
    # механика вопросов передана в генерацию, тема — из text_themes
    assert captured["style"] == rubric.question_style
    assert captured["topic"] == rubric.text_themes[0]


def test_topic_publish_cancels_below_minimum(monkeypatch, tmp_path):
    """Меньше минимума (порог+1 и 80% плана) — публикация отменена."""
    _stub_generation(monkeypatch, 3)
    monkeypatch.setattr(
        rubric_flow, "_publish_plain_form",
        lambda *a, **k: pytest.fail("публикация при недоборе невозможна"),
    )

    cfg = _topic_cfg(tmp_path, dry_run=False, force=True)
    state = load_state(cfg.rubrics_state_file)

    assert rubric_flow.run_rubric(cfg, state, "f", dry_run=False, force=True) == 1
    assert not (tmp_path / "rubrics_state.json").exists()


def test_topic_dry_run_uses_rubric_themes(monkeypatch, tmp_path, caplog):
    """DRY-RUN печатает темы и механику рубрики, не требуя PHOTO_THEMES."""
    cfg = _topic_cfg(tmp_path)
    state = load_state(cfg.rubrics_state_file)

    with caplog.at_level("INFO"):
        assert rubric_flow.run_rubric(cfg, state, "j", dry_run=True) == 0

    text = caplog.text
    assert "советские фильмы" in text
    assert "цитате" in text.lower() or "цитата" in text.lower()
