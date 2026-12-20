"""What a chat message asks for: an explanation or a change of the plan.

A question never becomes a change. A change needs a command ("сделай дешевле"), a polite request
("можно дешевле?") or an amount given as a wish ("бюджет 20 000 ₸").
"""

from __future__ import annotations

import re
from typing import Literal, Optional

from app.currency import DEMO_KZT_PER_USD, CurrencyCode, format_currency_value

_WORD_START = r"(?<![а-яёa-z])"
_WORD_END = r"(?![а-яёa-z])"

MONEY = re.compile(r"дешев|дешёв|эконом|сниз|бюджет|дорог|удешев|стоимост|расход|трат|курс|cheaper|budget", re.I)
# Words that can stand for "change how much I spend". "Дорогой крем" and "уложить волосы" are about other things.
_BUDGET = re.compile(
    r"дешев|дешёв|эконом|сниз|бюджет|удешев|cheaper|budget|уложи(?:сь|ться|тесь)" + r"|(?<![а-яё])дорого(?:вато)?(?![а-яё])", re.I)
_SPENDING = re.compile(r"расход|трат|стоимост|сумм", re.I)
_DOWN = re.compile(r"дешев|дешёв|сниз|сокра[тщ]|уменьш|эконом|дорого|удешев|уреж|урез|cheaper", re.I)
_UP = re.compile(r"увелич|подним|повыс|больше", re.I)

_QUESTION = re.compile(
    _WORD_START + r"(?:как|почему|зачем|отчего|откуда|сколько|насколько|когда|что\s+(?:такое|значит|означает|будет|входит)"
    r"|чем\s+отлича\w+|в\s+ч[её]м\s+разница|правда\s+ли|по\s+как\w+|какой\s+курс|объясн\w*|поясн\w*|расскажи(?:те)?|расч[её]т\w*|формул\w*|поня(?:ть|тно)|узнать|how|why|what)" + _WORD_END,
    re.I,
)
_COMMAND = re.compile(
    _WORD_START + r"(?:сделай|снизь|уменьши|сократи|урежь|удешеви|пересчитай|пересобери|уложи|уложись|поставь|установи|измени|поменяй|смени"
    r"|задай|увеличь|подними|повысь|замени|подбери|собери|составь|найди|сэкономь|убери|упрости|добавь|обнови|отметь|перенеси|исключи)"
    r"(?:те|ся|тесь)?" + _WORD_END,
    re.I,
)
_BUDGET_COMMAND = re.compile(
    _WORD_START + r"(?:сделай|снизь|уменьши|сократи|урежь|удешеви|пересчитай|пересобери|уложи|уложись|поставь|установи|измени|поменяй|смени"
    r"|задай|увеличь|подними|повысь|подбери|собери|составь|найди|сэкономь|обнови|предложи|покажи)(?:те|ся|тесь)?" + _WORD_END, re.I)
_POLITE = re.compile(
    _WORD_START + r"(?:можно|можешь|можете|хочу|хочется|хотел\w*|нужн\w+|надо|давай(?:те)?|помоги(?:те)?|попробуй(?:те)?|пожалуйста|please)" + _WORD_END, re.I)
_CHEAPER = re.compile(_WORD_START + r"(?:по)?деше?вле|подеш[её]вле|cheaper", re.I)
_NEGATED = re.compile(
    _WORD_START + r"(?:ничего\s+не|не)\s+(?:надо\s+|нужно\s+|хочу\s+)?(?:меня\w+|измен\w+|поменя\w+|сниж\w+|сниз\w+|уменьш\w+|сокраща\w+|трога\w+|замен\w+|пересч\w+)"
    r"|без\s+изменени\w+", re.I)


def is_refusal(text: str) -> bool:
    """"Не меняй бюджет" without a question in it."""
    return bool(_NEGATED.search(text) and not _QUESTION.search(text))


def is_question(text: str) -> bool:
    """A question about how something works. A command in the same message wins."""
    return bool(_NEGATED.search(text) or (_QUESTION.search(text) and not _COMMAND.search(_NEGATED.sub(" ", text))))


def wants_budget_change(text: str, has_amount: bool) -> bool:
    if is_question(text):
        return False
    if not _BUDGET.search(text):
        # "Сократи расходы", "уменьши до 20 000 ₸"
        return bool(direction(text) and _BUDGET_COMMAND.search(text) and (has_amount or _SPENDING.search(text)))
    return bool(has_amount or _BUDGET_COMMAND.search(text) or _POLITE.search(text) or _CHEAPER.search(text))


def is_about_totals(text: str) -> bool:
    """Savings, budget, spending and the rate concern the whole plan even when a product is named."""
    return bool(re.search(r"эконом|бюджет|расход|трат|курс|в\s+месяц", text, re.I))


def direction(text: str) -> Optional[Literal["down", "up"]]:
    if _DOWN.search(text):
        return "down"
    return "up" if _UP.search(text) else None


def is_relative_amount(text: str) -> bool:
    """"Снизь на 5 000" is a difference, "снизь до 5 000" and "уложись в 5 000" are targets."""
    return bool(re.search(r"(?:сниз|уменьш|сокра|уреж|увелич|подним|повыс|дешевле|сэконом)\w*(?:\s+[а-яё]+){0,2}\s+на\s+\$?\s*\d", text, re.I))


# --- Answers to questions about money ---

def explain_money(text: str, currency: CurrencyCode) -> Optional[str]:
    """Formula and example for a question about savings, cost, spending, budget or the rate. Changes nothing."""
    if is_refusal(text):
        return None
    if not MONEY.search(text) and not re.search(r"в\s+месяц|цен[аыуе]?" + _WORD_END, text, re.I):
        return None
    kzt = currency == "KZT"

    def money(kzt_amount: int, usd_amount: float) -> str:
        return format_currency_value(kzt_amount if kzt else usd_amount, currency)

    first, second = money(6000, 12), money(4000, 8)
    month_a, month_b, saved = money(3000, 6), money(1500, 3), money(1500, 3)
    monthly = f"Стоимость в месяц = цена ÷ на сколько дней хватает × 30. Например, {first} на 60 дней — это {month_a} в месяц."
    in_tenge = format_currency_value(12 * DEMO_KZT_PER_USD, "KZT")
    lower = text.lower()
    if re.search(r"эконом|дешев|дешёв", lower):
        answer = (
            f"Экономия в месяц — это разница между стоимостью вашего средства и похожего за 30 дней. {monthly} "
            f"Похожее за {second} на 80 дней — это {month_b} в месяц. Экономия {month_a} − {month_b} = {saved} в месяц.\n\n"
            "В сводке «до» сложена самая большая экономия по каждому средству на полке. Это оценка, а не уже сбережённые деньги."
        )
    elif re.search(r"курс|доллар|тенге|\$|₸", lower):
        answer = (
            f"Валюта пересчитывается по условному курсу 1 $ = {DEMO_KZT_PER_USD:.0f} ₸. Это постоянное число для прототипа, а не курс банка на сегодня. "
            f"Например, 12 $ — это {in_tenge}."
        )
    elif "бюджет" in lower:
        answer = (
            "Бюджет — это предел на новые покупки в плане. Сумма плана = цены всех средств к покупке. То, что уже есть на полке, считается за 0. "
            f"Например, при бюджете {money(30000, 60)} и покупках на {money(26000, 52)} остаётся {money(4000, 8)}."
        )
    elif re.search(r"расход|трат", lower):
        answer = (
            "Расходы за месяц — это сумма покупок, которые вы отметили кнопкой «Куплено», по цене, которую вы указали. "
            f"Например, {first} и {second} за месяц дают {money(10000, 20)}. Стоимость ухода в месяц считается иначе, по расходу средств: "
            f"{monthly[0].lower()}{monthly[1:]}"
        )
    elif re.search(r"в\s+месяц|стоимост", lower):
        answer = f"{monthly} Это оценка по расходу средства. Настоящие траты видны в разделе «Расходы»."
    elif "дорог" in lower:
        return None
    else:
        answer = (
            "Цены в плане — это ориентир каталога: часть записана со страниц магазинов, часть — примерная оценка. "
            "Сегодняшнюю цену смотрите в магазине по кнопке «Купить»."
        )
    return f"{answer}\n\nЯ ничего не менял. Если хотите вариант дешевле, напишите «Сделай дешевле» или назовите сумму."
