"""Translate chat requests to bounded previews. No write access or model-supplied product IDs."""
import json
import re

import httpx

from app.ai.assistant import SLOT_TEXT_ALIASES, _extract_profile_patch_from_text, _extract_budget_from_text
from app.ai.completions import complete
from app.ai.lexicon import message_language, to_russian
from app.currency import format_amount_from_usd
from app.memory import blocked_ids, extract_from_message, liked_text
from app.models import UserProfile


VIEWS = {"shelf": ("полк", "Полка"), "routine": ("рутин|план", "Рутина"),
         "today": ("сегодня", "Сегодня"), "profile": ("профил|анкет", "Профиль"), "chat": ("чат", "Чат")}
OPTION_KEYS = dict(skin_type="skin_types", hair_type="hair_types", body_skin_type="body_skin_types",
                   has_beard="beard_options", shaving_habit="shaving_habits", uses_makeup="makeup_usage_options",
                   fragrance_intensity="fragrance_intensities", makeup_finish="makeup_finishes",
                   makeup_coverage="makeup_coverages", routine_complexity="complexities", gender="genders")
FIELDS = set(OPTION_KEYS) | {k for k in UserProfile.model_fields if k.endswith("_goals")} | {
    "domains", "avoidances", "stores", "hair_traits", "fragrance_families", "fragrance_occasions"}
NAME = re.compile(r"(?:меня зовут|зови меня|мо[её] имя|(?:смени|измени|поменяй|установи|обнови|сменить|изменить|поменять) (?:мо[её] )?имя(?: в профиле| профиля| аккаунта)?(?: на)?)"
                  r"\s*[:—-]?\s*[«\"]?([а-яёa-z][а-яёa-z-]{0,39}(?:\s+(?-i:[А-ЯЁA-Z])[а-яёa-z-]+){0,2})", re.I)

# The same request in English and Kazakh. A name is taken from the message itself: the lexicon would spoil it.
NAME_IN = {
    "en": re.compile(r"(?:my name is|(?:change|set|update) my name to|(?-i:[Cc]all me(?= [A-Z])))\s+[\"“]?([a-z][a-z'-]{0,39}(?:\s+(?-i:[A-Z])[a-z'-]+){0,2})", re.I),
    "kk": re.compile(r"(?:(?:менің\s+)?(?:атым|есімім)(?:ды)?)\s*[:—-]?\s*[«\"]?(?!кім|не\b)([а-яёәғқңөұүһіa-z][а-яёәғқңөұүһіa-z-]{0,39}(?:\s+(?-i:[А-ЯЁӘҒҚҢӨҰҮҺІA-Z])[а-яёәғқңөұүһіa-z-]+){0,2})(?:[»\"]?\s+(?:деп|етіп)(?:\s+(?:өзгерт|сақта|жаз)\w*)?)?", re.I),
}


def answer(content, actions=None, title="Подтвердите изменения", ids=()):
    proposal = None
    if actions:
        navigation = actions[0]["action_type"] == "navigate"
        proposal = dict(title=title, summary="Чат сохранится." if navigation else
                        "Изменения сохранятся только после подтверждения.", actions=actions)
    return dict(content=content, ai_source="local_catalog_helper", proposal=proposal, product_ids=list(ids))


def options(meta):
    return {k: {item["id"]: item["label"] for item in meta[OPTION_KEYS.get(k, k)]} for k in sorted(FIELDS)}


def profile_tool(text, choices, cfg):
    """Only the current command and public questionnaire choices go to the tool planner."""
    if cfg["provider"] != "cloud" or not cfg.get("api_key"):
        return {}
    props = {}
    for field, values in choices.items():
        item = {"type": "string", "enum": list(values)}
        props[field] = dict(type="array", items=item) if isinstance(getattr(UserProfile(), field), list) else item
    tool = dict(name="edit_questionnaire", description="Предложить только явно запрошенные ответы анкеты.",
                parameters=dict(type="object", properties=props))
    payload = dict(model=cfg["model"], tools=[dict(type="function", function=tool)], tool_choice="auto",
                   messages=[dict(role="system", content="Вызови edit_questionnaire для изменения анкеты. "
                                  "Не заполняй отсутствующие ответы. Для вопроса функций не вызывай."),
                             dict(role="user", content=text)], max_tokens=700)
    try:
        with httpx.Client(timeout=cfg.get("timeout", 20)) as client:
            msg = complete(client, cfg["base_url"], cfg["api_key"], payload)["choices"][0]["message"]
        fn = msg["tool_calls"][0]["function"]
        args = json.loads(fn["arguments"])
        if fn["name"] != tool["name"] or not isinstance(args, dict):
            return {}
        patch = {}
        for k, v in args.items():
            if k not in choices or isinstance(v, list) != isinstance(getattr(UserProfile(), k), list):
                return {}
            if not all(isinstance(x, str) and x in choices[k] for x in (v if isinstance(v, list) else [v])):
                return {}
            if v:
                patch[k] = v
        return patch
    except (httpx.HTTPError, KeyError, TypeError, ValueError, IndexError):
        return {}


def named(catalog, text):
    lower = text.casefold()
    hits = sorted((p for p in catalog.products if p.name.casefold() in lower),
                  key=lambda p: (lower.index(p.name.casefold()), -len(p.name)))
    result = []
    for p in hits:
        if not any(p.name in other.name for other in result):
            result.append(p)
    return result


def last_selection(catalog, history, category=None):
    for msg in reversed(history):
        if msg["role"] != "assistant" or msg.get("proposal_status") == "rejected":
            continue
        ids = msg.get("product_ids") or [a.get("product_id") for a in (msg.get("proposal") or {}).get("actions", [])]
        items = [catalog.by_id[i] for i in dict.fromkeys(ids) if i in catalog.by_id]
        if not items and not ids and not msg.get("proposal"):
            items = named(catalog, msg["content"])
        matches = [p for p in items if not category or p.category == category]
        if matches:
            return matches
    return []


def safe_choices(catalog, profile, excluded):
    return [p for p in catalog.filter_products(avoidances=profile.avoidances, exclude_ids=excluded)
            if not (p.category == "fragrance" and "fragrance_sensitive" in profile.avoidances)]


def product_action(product, wishlist, currency):
    return dict(action_type="add_wishlist" if wishlist else "add_shelf", product_id=product.id,
                product_name=product.name, display_delta=format_amount_from_usd(product.price_usd, currency),
                reason="Добавить в «Хочу купить»" if wishlist else "Добавить на полку как уже имеющееся средство")


def personal_reply(bot, args, cfg, store, ws_id, meta):
    text, profile, currency = args["user_text"], args["profile"], args["currency"]
    catalog, shelf = bot.catalog, args["shelf"]
    language, name, names = message_language(text), None, [p.name for p in catalog.products]
    if language != "ru":
        given = NAME_IN[language].search(text)
        if given:
            name, text = given[1], text.replace(given[0], " ", 1)
    original, text = text, to_russian(text, keep=names)
    lower = text.lower()
    if re.search(r"\bне (?:добавляй|добавь|меняй|изменяй|сохраняй|запоминай)\b", lower):
        return answer("Ничего не меняю.")
    if re.search(r"\b(?:открой|перейди|переключи|перенеси меня)\b", lower):
        for view, (pattern, label) in VIEWS.items():
            if re.search(pattern, lower):
                return answer(f"Открыть раздел «{label}»?", [dict(action_type="navigate", slot=view, reason=label)],
                              "Переход к разделу")
    if re.search("как меня зовут|какое у меня имя|как мо[её] имя|помнишь мо[её] имя", lower):
        name = store.get_workspace_state(ws_id)["display_name"]
        return answer(f"В профиле указано имя {name}." if name else "Имя пока не указано. Напишите «Меня зовут …».")
    if re.search("что (?:ты )?(?:обо мне )?(?:помнишь|знаешь)|что (?:у меня )?на (?:моей )?полке|что я покупал|мои покупки|что мне не подошло|что в избранном", lower):
        lines = []
        state = store.get_workspace_state(ws_id)
        if state["display_name"]:
            lines.append("Имя — " + state["display_name"])
        if profile:
            labels = options(meta())
            lines.append("Бюджет — " + format_amount_from_usd(profile.budget_usd, currency))
            for k, label in (("skin_type", "Кожа"), ("hair_type", "Волосы")):
                if getattr(profile, k) in labels[k]:
                    lines.append(label + " — " + labels[k][getattr(profile, k)])
        for kind, label in (("like", "Нравится"), ("dislike", "Не нравится"), ("allergy", "Аллергия")):
            values = [m["text"] for m in args["memories"] if m["kind"] == kind]
            if values:
                lines.append(label + " — " + ", ".join(values))
        for status, label in (("using", "На полке"), ("wishlist", "Хочу купить"), ("disliked", "Не подошло")):
            values = [p["name"] for p in shelf if p["status"] == status]
            if values:
                lines.append(label + " — " + ", ".join(values))
        purchases = store.list_purchases(ws_id)[:5]
        if purchases:
            lines.append("Последние покупки — " + ", ".join(f"{p['name']} ({p['purchased_on']})" for p in purchases))
        return {**answer("\n".join(lines) or "Сохранённых данных пока нет."), "ai_source": "account_summary"}

    if language == "ru":
        given = NAME.search(text)
        name = given[1] if given else None
    edit = re.search(r"(?:измен|обнов|заполн|поменя|исправ|укаж|запиш|добав|установ|отмет).{0,35}(?:анкет|профил|тип кож|тип волос|цел[ьи] ухода)", lower)
    wishlist = bool(re.search("избранн|хочу купить|список желаний|вишлист", lower))
    add = (wishlist or "полк" in lower) and re.search("добав|полож|сохран|занес|внес|отправ|закин|постав|перенес", lower)
    build = re.search(r"(?:подбер|собер|состав|созда|подобр|собра).{0,45}(?:уход|набор|рутин|план)", lower) or (
        # The verb comes last in Kazakh.
        language == "kk" and re.search(r"(?:уход|набор|рутин|план).{0,45}подбери", lower))
    recall = re.search(r"(?:помнишь|напомни|раньше|ты советовал|ты рекомендовал|ты предлагал|прошл\w+ раз|из подборки)", lower)
    cheaper = re.search(r"дешевле|подешевле|более бюджетн", lower)
    follow = cheaper and (recall or re.search(r"аналог|похож|перв|втор|трет|вместо него|из них|этот|этого", lower))
    if cheaper and re.fullmatch(r"(?:а )?(?:есть )?(?:можно )?(?:по)?дешевле[?!. ]*", lower):
        last = next((m for m in reversed(args["history"]) if m["role"] == "assistant"), {})
        follow = bool(last.get("product_ids") and not last.get("proposal"))
    if not (name or edit or add or recall or follow):
        return None
    base = profile or UserProfile(gender=args["default_gender"], currency=currency)
    found, rest = extract_from_message(original)
    asked, rest = rest, to_russian(rest, keep=names)
    memories = [*args["memories"], *found]
    blocked = blocked_ids(catalog, memories) | set(base.disliked_product_ids)
    blocked.update(i["product_id"] for i in shelf if i["status"] == "disliked")
    actions = []
    if name and name.lower() in {"на", "в", "профиля", "аккаунта", "профиль"}:
        return answer("Какое имя сохранить в профиле?")
    if name and len(name) > 60:
        return answer("Имя слишком длинное. Введите до 60 символов.")
    if name:
        actions.append(dict(action_type="rename", profile_patch={"display_name": name}, reason="Имя — " + name))
    if (edit and not name) or name and re.search(r"кожа|волос|бюджет", lower):
        choices = options(meta())
        patch = profile_tool(original, choices, cfg) if edit else {}
        parsed, _ = _extract_profile_patch_from_text(rest, base, currency, args["default_gender"])
        if not patch:
            for key in ("skin_type", "hair_type", "routine_complexity", "avoidances", "skincare_goals", "haircare_goals"):
                if parsed[key] != getattr(base, key):
                    patch[key] = parsed[key]
        if "бюджет" in lower and _extract_budget_from_text(text, currency) is not None and parsed["budget_usd"] != base.budget_usd:
            patch["budget_usd"] = parsed["budget_usd"]
        for key in list(patch):
            if isinstance(patch[key], list):
                patch[key] = sorted(set(getattr(base, key)) | set(patch[key]))
        if patch:
            labels = []
            for key, value in patch.items():
                if key == "budget_usd":
                    labels.append("Бюджет — " + format_amount_from_usd(value, currency))
                else:
                    labels.extend(choices[key].get(x, x) for x in (value if isinstance(value, list) else [value]))
            actions.append(dict(action_type="update_profile", profile_patch=patch, reason="Анкета — " + ", ".join(labels)))
            base = UserProfile(**{**base.model_dump(), **patch})
        elif edit and not name and not build:
            return answer("Уточните, какой ответ изменить. Например, «Измени тип кожи на сухую в анкете».")
    if name or edit or build:
        for entry in found:
            label = {"like": "Люблю", "dislike": "Не люблю", "allergy": "Аллергия"}[entry["kind"]]
            actions.append(dict(action_type="remember", memory_kind=entry["kind"], memory_text=entry["text"],
                                reason=label + " — " + entry["text"]))
    if build:
        _, proposal = bot._build_routine_from_chat_proposal(
            rest, base, args["routine"], shelf, currency, args["default_gender"], blocked, liked_text(memories))
        result = proposal.model_dump()
        if rest != asked:
            patch = result["actions"][0]["profile_patch"]
            patch["concerns_text"] = patch["concerns_text"].replace(rest.strip(), asked.strip())[:500]
        if name:
            result["actions"][0]["profile_patch"]["display_name"] = name
        if add:
            for a in result["actions"]:
                if a["action_type"] == "replace_slot":
                    a.update(product_action(catalog.by_id[a["product_id"]], wishlist, currency))
        result["actions"] = actions + result["actions"]
        return dict(content="Проверьте состав набора и изменения перед сохранением.", proposal=result,
                    ai_source="local_catalog_helper")

    if add or recall or follow:
        matches = [(len(alias), cat) for cat, aliases in SLOT_TEXT_ALIASES.items() for alias in aliases if alias in lower]
        category = max(matches)[1] if matches else None
        prior = last_selection(catalog, args["history"], category)
        if add and category and re.search("подбер|выбер|порекомендуй|посоветуй|найди", lower):
            if category == "fragrance":
                selection = bot.perfume_advice(text, base, currency, blocked, liked_text(memories), base.gender)
                prior = named(catalog, selection)
            else:
                limit = _extract_budget_from_text(text, currency)
                prior = [p for p in safe_choices(catalog, base, blocked) if p.category == category
                         and (not base.store_names or p.store_name in base.store_names)
                         and (limit is None or p.price_usd <= limit)]
                prior.sort(key=lambda p: p.price_usd)
            prior = prior[:1]
        elif add and args["routine"] and re.search(r"из (?:моей )?рутины|из (?:моего )?плана|всю рутину", lower):
            prior = [catalog.by_id[s.product_id] for s in args["routine"].steps
                     if s.product_id in catalog.by_id and (not category or s.slot == category)]
        picked = named(catalog, text)
        index = next((i for i, key in enumerate(["перв", "втор", "трет"]) if key in lower), None)
        if picked and len(picked) > 1 and add and "все" not in lower:
            picked = picked[:1]
        if not picked and index is not None:
            picked = prior[index:index+1]
        elif not picked:
            words = set(re.findall(r"[a-z0-9-]{3,}", lower))
            if language == "en":
                # What the lexicon left in English is either a part of a product name or an ordinary word.
                known = {w for p in catalog.products for w in re.findall(r"[a-z0-9-]{3,}", p.name.lower())}
                proper = {w.lower() for w in re.findall(r"(?<=\s)[A-Z][A-Za-z0-9-]{2,}", original)}
                words &= (known - {"one", "all", "the", "for", "and", "with", "this", "that", "its"}) | proper
            if words:
                hits = [p for p in catalog.products if words.issubset(set(re.findall(r"[a-z0-9-]{3,}", p.name.lower())))]
                picked = [p for p in hits if p in prior] or hits
            else:
                picked = prior
        if not picked:
            return answer("Не нашёл подходящий товар. Уточните название или сначала попросите подборку.")
        if follow or (recall and cheaper):
            origin = picked[0]
            pool = catalog.filter_products(category=origin.category, gender=base.gender, stores=base.store_names,
                                           max_price=origin.price_usd, avoidances=base.avoidances, exclude_ids=blocked)
            eligible = {p.id for p in safe_choices(catalog, base, blocked)}
            pool = [p for p in pool if p.id in eligible and p.price_usd < origin.price_usd]
            pool.sort(key=lambda p: (-len(set(p.key_ingredients) & set(origin.key_ingredients)),
                                     -len(set(p.fragrance_families) & set(origin.fragrance_families)), p.price_usd))
            picked = pool[:3]
            if not picked:
                return answer("Более дешёвых вариантов для этого товара с вашими ограничениями не нашёл.")
            heading = f"Дешевле, чем {origin.name}, в той же категории:"
        else:
            heading = "В прошлой подборке:"
        if add:
            if len(picked) > 1 and not re.search(r"\b(?:все|всё|всех|их|оба|обе|набор|рутину|подборку)\b", lower):
                return answer("Какой товар добавить? Напишите, например, «Добавь второй в избранное».",
                              ids=[p.id for p in picked[:5]])
            allowed = {p.id for p in safe_choices(catalog, base, blocked)}
            if any(p.id not in allowed for p in picked):
                return answer("Выбранный товар не подходит под ваши ограничения.")
            actions.extend(product_action(p, wishlist, currency) for p in picked)
        else:
            return answer(heading + "\n" + "\n".join(f"• {p.name} — {format_amount_from_usd(p.price_usd, currency)}"
                                                    for p in picked), ids=[p.id for p in picked])
    if actions:
        return answer("Вот что я предлагаю сохранить.", actions)
    return None
