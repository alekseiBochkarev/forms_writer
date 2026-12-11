"""Календарь ежедневных выпусков: эрудиция и кино всегда плюс потоки по ротации.

GitHub Actions запускает workflow по фиксированным cron, а какие именно
дополнительные выпуски выходят сегодня, решает этот модуль по номеру дня UTC.
Ротация детерминированная: её видно заранее, и она не зависит от того, успел ли
предыдущий job.

Эрудиция и рубрика d (советское кино) выходят ежедневно. Пул из одиннадцати
остальных кандидатов (новые тесты, фото и текстовые рубрики эксперимента) идёт в
фиксированном порядке по два потока в день, поэтому за одиннадцать дней каждый
дополнительный поток выходит ровно дважды — четыре теста в день.

Примеры:
    python rotation.py                        # план на сегодня (UTC)
    python rotation.py --date 2026-11-12      # план на конкретную дату
    python rotation.py --is-scheduled photo   # код 0, если поток выходит сегодня
"""

from __future__ import annotations

import argparse
from datetime import date, datetime, timezone
from typing import List, Optional

# Ежедневные выпуски: выходят всегда — эрудиция и советское кино (рубрика d).
MANDATORY_FLOWS = ("erudition", "rubric:d")

# Пул дополнительных потоков. Порядок фиксирован — он задаёт цикл ротации.
EXTRA_FLOWS = (
    "new_tests",
    "rubric:b",
    "rubric:e",
    "photo",
    "rubric:f",
    "rubric:g",
    "rubric:h",
    "rubric:i",
    "rubric:j",
    "rubric:k",
    "rubric:l",
)

# Сколько дополнительных выпусков в день (плюс обязательные эрудиция и кино).
# Два потока в день: одиннадцать кандидатов пула проходятся за 5–6 дней, поэтому
# каждая рубрика (в т.ч. f–l про литературу и СССР) выходит не реже раза в неделю.
EXTRA_PER_DAY = 2

FLOW_LABELS = {
    "erudition": "эрудиция (общая, 13 вопросов)",
    "new_tests": "новые тесты (15 вопросов, 10/15)",
    "rubric:b": "рубрика b — Знаток по фото (10/8)",
    "rubric:d": "рубрика d — Кино: кадры и факты (15/10)",
    "rubric:e": "рубрика e — Эрудит: фото и факты (30/20)",
    "photo": "фото-тест (10 вопросов с картинками)",
    "rubric:f": "рубрика f — Литература: автор по книге (10/7)",
    "rubric:g": "рубрика g — Литература: герой и отрывок (15/10)",
    "rubric:h": "рубрика h — СССР: песни из кино (15/10)",
    "rubric:i": "рубрика i — СССР: быт и школа (15/10)",
    "rubric:j": "рубрика j — Кино: цитата (15/10)",
    "rubric:k": "рубрика k — Русский язык (15/10)",
    "rubric:l": "рубрика l — Литература: писатель по фото (15/10)",
}


def today_utc() -> date:
    """Текущая дата по UTC — по ней же считаются cron-слоты GitHub Actions."""
    return datetime.now(timezone.utc).date()


def planned_extras(day: date) -> List[str]:
    """`EXTRA_PER_DAY` дополнительных потоков на дату.

    Сдвиг на `EXTRA_PER_DAY` элементов в день: окна идут подряд, без пропусков,
    поэтому за круг пул проходится целиком и в соседние дни потоки разные.
    """
    start = EXTRA_PER_DAY * day.toordinal()
    return [EXTRA_FLOWS[(start + i) % len(EXTRA_FLOWS)] for i in range(EXTRA_PER_DAY)]


def planned_flows(day: Optional[date] = None) -> List[str]:
    """Полный план на дату: обязательные выпуски и ротация."""
    day = day or today_utc()
    return [*MANDATORY_FLOWS, *planned_extras(day)]


def is_scheduled(flow: str, day: Optional[date] = None) -> bool:
    """Выходит ли поток в эту дату."""
    if flow in MANDATORY_FLOWS:
        return True
    return flow in planned_extras(day or today_utc())


def parse_args(argv: Optional[List[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="План ежедневных выпусков тестов")
    parser.add_argument("--date", help="дата в формате YYYY-MM-DD (по умолчанию — сегодня UTC)")
    parser.add_argument(
        "--is-scheduled",
        metavar="FLOW",
        help="проверить поток (например, erudition, rubric:d или photo) и выйти",
    )
    return parser.parse_args(argv)


def main(argv: Optional[List[str]] = None) -> int:
    args = parse_args(argv)
    day = date.fromisoformat(args.date) if args.date else today_utc()

    if args.is_scheduled:
        return 0 if is_scheduled(args.is_scheduled, day) else 1

    print(f"План на {day.isoformat()} (UTC):")
    for number, flow in enumerate(planned_flows(day), 1):
        print(f"  {number}. {FLOW_LABELS.get(flow, flow)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
