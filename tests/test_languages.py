"""Russian, English and Kazakh: dictionaries, themes and chat requests."""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.ai.assistant import RoutineAssistant
from app.ai.lexicon import message_language, to_russian
from app.main import _get_assistant, app
from app.memory import extract_from_message
from app.storage import LocalStore

FRONTEND = Path(__file__).resolve().parent.parent / "frontend"
CYRILLIC = re.compile("[А-Яа-яЁё]")
EN, KK = (json.loads((FRONTEND / "i18n" / f"{lang}.json").read_text(encoding="utf-8")) for lang in ("en", "kk"))


def gaps(text):
    return sorted(set(re.findall(r"\{(\w+)", text)))


def test_dictionaries_have_the_same_phrases_and_gaps():
    assert EN.keys() == KK.keys()
    for key in EN:
        assert EN[key].strip() and KK[key].strip(), key
        assert gaps(key) == gaps(EN[key]) == gaps(KK[key]), key


def test_english_has_no_russian_words():
    left = [v for v in EN.values() if CYRILLIC.search(v.replace("Золотое Яблоко", ""))]
    assert not left


def test_every_interface_phrase_is_translated():
    used = set()
    for path in FRONTEND.glob("*.js"):
        code = re.sub(r"/\*.*?\*/", "", path.read_text(encoding="utf-8"), flags=re.S)
        for phrase in re.findall(r"""\b(?:t|msg)\("((?:[^"\\]|\\.)*)\"""", code):
            used.add(json.loads(f'"{phrase}"'))
    html = re.sub(r"<!--.*?-->|<(svg|script|title)\b.*?</\1>", "", (FRONTEND / "index.html").read_text(encoding="utf-8"), flags=re.S)
    html = re.sub(r"<(\w+)[^>]*translate=\"no\"[^>]*>.*?</\1>", "", html, flags=re.S)
    used |= set(re.findall(r">([^<]+)<", html)) | set(re.findall(r'\b(?:placeholder|aria-label|title|alt|data-prompt)="([^"]+)"', html))
    clean = {" ".join(p.replace("&nbsp;", "\u00a0").replace("&times;", "×").replace("&amp;", "&").split(" ")) for p in used}
    clean = {re.sub(r"\s+", " ", p).strip() for p in clean if CYRILLIC.search(p)}
    known = {re.sub(r"\s+", " ", k) for k in EN}
    assert len(clean) > 400
    assert not {p for p in clean if p not in known and p != "Рус"}


def test_theme_and_language_are_set_before_the_first_paint():
    html = (FRONTEND / "index.html").read_text(encoding="utf-8")
    head = html.split("</head>")[0]
    assert re.search(r'<script src="/static/prefs\.js[^"]*"></script>', head)
    css = (FRONTEND / "styles.css").read_text(encoding="utf-8")
    assert re.search(r'\[data-theme="?dark"?\]', css)
    prefs = (FRONTEND / "prefs.js").read_text(encoding="utf-8")
    assert "prefers-color-scheme" in prefs and "localStorage" in prefs


@pytest.mark.parametrize("russian,english,kazakh", [
    ("сделай дешевле", "Make it cheaper", "Арзанырақ қыл"),
    ("как меня зовут", "What is my name", "Менің атым кім"),
    ("не меняй", "Don't change anything", "Ештеңе өзгертпе"),
    ("что ты помнишь обо мне", "What do you remember about me", "Мен туралы не білесің"),
])
def test_phrases_mean_the_same(russian, english, kazakh):
    assert set(to_russian(english).split()) == set(to_russian(kazakh).split()) == set(russian.split())


def test_russian_and_names_are_left_alone():
    assert to_russian("Замени CeraVe на что-то дешевле") == "Замени CeraVe на что-то дешевле"
    name = "CeraVe Moisturizing Cream"
    assert name in to_russian(f"Replace {name}", keep=[name])
    assert [message_language(t) for t in ("привет", "hello", "арзанырак кыл", "50 000 ₸")] == ["ru", "en", "kk", "ru"]


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setattr("app.config.Settings.resolve_chat_llm", lambda self, *a, **k: {
        "configured": False, "provider": "none", "base_url": "", "api_key": "", "model": None})
    monkeypatch.setattr(app.state, "store", LocalStore(tmp_path / "lang.db"), raising=False)
    return TestClient(app)


def ask(client, text, who):
    reply = client.post("/api/chat", json={"message": text}, headers={"X-Workspace-Id": who}).json()
    assert reply["user_message"]["content"] == text
    return reply["assistant_message"]


def actions(message):
    return [(a["action_type"], a.get("product_id"), a.get("new_budget_usd")) for a in (message["proposal"] or {}).get("actions", [])]


@pytest.mark.parametrize("variants", [
    ("Сделай дешевле на 20%", "Make it 20% cheaper", "20% арзанырақ қыл"),
    ("Снизь бюджет до 20 000 ₸", "Reduce the budget to 20 000 ₸", "Бюджетті 20 000 теңгеге дейін төмендет"),
    ("Добавь мочалку", "Add a shower sponge", "Душқа арналған жөке қос"),
    ("У меня уже есть шампунь", "I already have the shampoo", "Менде сусабын бар"),
    ("Хочу меньше шагов", "I want fewer steps", "Қадам азырақ болса екен"),
    ("Как рассчитывается экономия в месяц?", "How is the monthly saving calculated?", "Айлық үнем қалай есептеледі?"),
    ("Что такое бюджет?", "What is the budget?", "Бюджет деген не?"),
    ("Не меняй бюджет", "Don't change the budget", "Бюджетті өзгертпе"),
])
def test_chat_requests_give_the_same_result(client, variants):
    results = []
    for i, text in enumerate(variants):
        who = f"guest-language-{i}"
        client.post("/api/routine/generate", headers={"X-Workspace-Id": who},
                    json={"domains": ["skincare", "haircare"], "budget_usd": 70, "currency": "KZT"})
        message = ask(client, text, who)
        results.append((message["content"], actions(message)))
    assert results[0] == results[1] == results[2]
    if variants[0].endswith("?") or variants[0].startswith("Не"):
        assert not results[0][1]


def test_personal_chat_in_every_language(client):
    scripts = [
        ("Меня зовут Дана", "Посоветуй духи с ванилью", "Добавь второй в избранное", "Дана"),
        ("My name is Dana", "Recommend a perfume with vanilla", "Add the second one to my wishlist", "Dana"),
        ("Менің атым Әсел", "Ванилі бар әтір ұсын", "Екіншісін таңдаулыларға қос", "Әсел"),
    ]
    added = []
    for i, (name, perfume, add, expected) in enumerate(scripts):
        who = f"guest-personal-{i}"
        for text in (name, perfume, add):
            message = ask(client, text, who)
            if message["proposal"]:
                body = {"message_id": message["id"], "decision": "apply"}
                workspace = client.post("/api/chat/apply", json=body, headers={"X-Workspace-Id": who}).json()["workspace"]
        assert workspace["display_name"] == expected
        added.append([(item["product_id"], item["status"]) for item in workspace["shelf"]])
    assert added[0] and added[0] == added[1] == added[2]


@pytest.mark.parametrize("text,expected", [
    ("I'm allergic to niacinamide and lanolin", [("allergy", "niacinamide"), ("allergy", "lanolin")]),
    ("Менде ниацинамидке аллергия бар", [("allergy", "ниацинамид")]),
    ("I don't like vanilla", [("dislike", "vanilla")]),
    ("Ванильді ұнатпаймын", [("dislike", "Ваниль")]),
    ("I am not allergic to nuts", []),
    ("I don't like this cream", []),
])
def test_things_to_remember(text, expected):
    assert [(e["kind"], e["text"]) for e in extract_from_message(text)[0]] == expected


def test_wish_keeps_the_words_of_the_person(client):
    text = "Choose care for face and body for 25 000 ₸"
    patch = ask(client, text, "guest-wish")["proposal"]["actions"][0]["profile_patch"]
    assert patch["concerns_text"] == text


def test_model_is_asked_to_answer_in_the_chosen_language():
    def system(lang):
        return RoutineAssistant.chat_messages("hi", [], None, None, [], None, (), lang)[0]["content"]

    assert "English" in system("en") and "қазақ" in system("kk") and "по-русски" in system("ru")
    keep = _get_assistant().keep_sentence
    assert keep("Use a gentle cleanser twice a day.", "en") and not keep("Умывайтесь мягко.", "en")
    assert keep("Теріні күнде ылғалдандырыңыз.", "kk") and not keep("Умывайтесь мягко.", "kk")
    assert not keep("It costs 5 000.", "en") and keep("Умывайтесь мягко.", "ru")


@pytest.mark.skipif(not shutil.which("node"), reason="Node is needed to run the browser code")
def test_server_texts_are_translated_in_the_browser():
    texts = [
        "Новые расходы: 22 000 ₸ вместо 27 500 ₸ (−5 500 ₸).",
        "Открыть раздел «Полка»?",
        "• Dior Sauvage Eau de Parfum (60 мл · Eau de Parfum) — 67 500 ₸. Ноты: бергамот, ваниль.",
        "Собран стандартный набор (7 шагов: докупить 5, уже есть 2) на 21 650 ₸ из 22 500 ₸ (остаток 850 ₸).",
    ]
    script = """
      const fs=require('fs'),vm=require('vm'),dir=process.argv[1],out=[];
      const c={prefs:{lang:'en'},document:{},console};vm.createContext(c);
      vm.runInContext(fs.readFileSync(dir+'/i18n.js','utf8')+';globalThis.run=(d,x,l)=>{prefs.lang=l;dictionary=d;buildPatterns();return tr(x)};globalThis.day=(l)=>{prefs.lang=l;return formatDate(new Date(2026,11,20),{weekday:"long",day:"numeric",month:"long"})}',c);
      for(const l of ['en','kk']){const d=JSON.parse(fs.readFileSync(dir+'/i18n/'+l+'.json'));out.push(JSON.parse(process.argv[2]).map(x=>c.run(d,x,l)))}
      out.push(c.day('kk'));console.log(JSON.stringify(out))"""
    done = subprocess.run(["node", "-e", script, str(FRONTEND), json.dumps(texts)], capture_output=True, encoding="utf-8", check=True)
    english, kazakh, day = json.loads(done.stdout)
    assert not [t for t in english if CYRILLIC.search(t)], english
    assert not set(kazakh) & set(texts)
    assert day == "жексенбі, 20 желтоқсан"
