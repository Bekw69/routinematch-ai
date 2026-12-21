"""English and Kazakh chat messages in the words the rule-based assistant knows.

The rules in intent.py and assistant.py read Russian. Instead of three copies of every rule, a message in
English or Kazakh is first rewritten phrase by phrase: "make it cheaper" and "арзанырақ қыл" both become
"сделай дешевле". The result is used only to find out what is asked. The chat keeps the original text.
A Russian message is returned unchanged.
"""

from __future__ import annotations

import re
from typing import Callable, Iterable, Union

Replacement = Union[str, Callable[[re.Match], str]]

_NUMBER = r"\$?\s?\d[\d\s]*(?:[.,]\d+)?"

# Order matters: whole phrases go before single words.
_EN: list[tuple[str, Replacement]] = [
    (r"(\d),(\d{3})", r"\1 \2"),
    (r"(\d)\s?k\b", r"\1 тысяч"),
    # Own data, sections and lists
    (r"what do you (?:remember|know)(?: about me)?", "что ты помнишь обо мне"), (r"what(?:'s| is) my name", "как меня зовут"),
    (r"what(?:'s| is| do i have) (?:on|in) my (?:wish ?list|favou?rites)", "что в избранном"), (r"what(?:'s| is| do i have) on my shelf", "что на полке"),
    (r"what (?:did i|have i) (?:buy|bought)|my purchases", "мои покупки"), (r"what (?:did not|didn'?t) suit me", "что мне не подошло"),
    (r"(?:do not|don'?t) (?:add|save|remember)(?: anything| it)?", "не добавляй"),
    (r"(?:set|change|update|edit|switch)(?: my| the)? (skin|hair) type (?:to|as) (?=\w)", r"измени тип \1 на "),
    (r"измени тип skin на (?:very )?(?:(dry)|(oily)|(sensitive)|(combination)|(normal))(?: skin)?",
     lambda m: "измени тип кожи на " + ("сухую", "жирную", "чувствительную", "комбинированную", "нормальную")[m.lastindex - 1]),
    (r"измени тип hair на (?:(curly)|(wavy)|(straight))(?: hair)?", lambda m: "измени тип волос на " + ("кудрявые", "волнистые", "прямые волосы")[m.lastindex - 1]),
    (r"(?:set|change|update|edit|fill in)(?: my| the)? (?:profile|questionnaire)", "измени профиль"),
    (r"open|go to|switch to|take me to", "открой"), (r"(?:to|on|onto|in) (?:my |the )?shelf", "на полку"), (r"shelf", "полка"),
    (r"(?:to|in|into|on) (?:my |the )?(?:wish ?list|favou?rites)|wish ?list|favou?rites", "в избранное"), (r"profile|questionnaire", "профиль"), (r"today", "сегодня"),
    (r"first(?: one)?", "первый"), (r"second(?: one)?", "второй"), (r"third(?: one)?", "третий"), (r"all of them|them all|both", "все"),
    (r"similar|alike", "похожий"), (r"(?:do you )?remember|remind me|you (?:recommended|suggested)|last time", "помнишь"),
    # What is asked
    (r"what(?:'s| is| else is| am i)?\s*missing|what do i (?:lack|still need)|what else (?:do i need|should i (?:add|buy|get))", "чего не хватает"),
    (r"(?:give me |any |some )*(?:care )?(?:advice|tips)(?: on care)?", "дай совет"),
    (r"what (?:can|should|could) (?:i|we|be) improve\w*", "что улучшить"),
    (r"check my (?:plan|routine)", "проверь рутину"),
    (r"(?:do not|don'?t|please don'?t) (?:change|touch|replace|reduce|lower|increase|cut)(?: anything| it)?|leave (?:it|everything) as is|without changing", "не меняй"),
    (r"why did you (?:choose|pick|select|suggest|recommend)", "почему ты выбрал"),
    (r"(?:at )?what (?:exchange )?rate", "по какому курсу"),
    (r"how much", "сколько"), (r"how (?:is|are|do|does|did|was)?\b", "как "), (r"why\b", "почему"),
    (r"what (?:is|are|does)\b|what's", "что такое"), (r"explain", "объясни"), (r"tell me (?:more )?about", "расскажи о"),
    (r"where (?:do|does|is|are|did)\b", "откуда"), (r"when\b", "когда"),
    # Money
    (r"too expensive|expensive|pricey|costly", "дорого"),
    (rf"({_NUMBER}\s?(?:%|percent|₸|tenge|kzt|usd|dollars?|тысяч(?: tenge)?)?)\s*(?:cheaper|less)\b", r"дешевле на \1"),
    (r"more expensive|pricier|premium|luxury|high-end|upscale", "подороже"),
    (r"cheaper|less expensive|more affordable|(?:at )?a lower price", "дешевле"),
    (r"save (?:some )?money", "сэкономь"), (r"savings?\b|save\b", "экономия"),
    (r"(?:fit|stay|keep it) (?:in|into|within|under)", "уложись в"),
    (r"reduce|lower|decrease|cut\b", "снизь"), (r"increase|raise", "увеличь"),
    (r"spendings?|expenses|spent|spend", "расходы"), (r"(?:per|a|in a|each|every) month|monthly", "в месяц"),
    (r"costs?\b", "стоимость"), (r"prices?\b", "цены"), (r"exchange rate|rate\b", "курс"),
    (r"set (?:the |my |a )?budget(?: to| of| at)?", "поставь бюджет"), (r"budget(?: of| to| is)?", "бюджет"),
    (r"by (?=\$?\s?\d)", "на "), (r"(?:up to|under|below|within|to) (?=\$?\s?\d)", "до "), (r"for (?=\$?\s?\d)", "на "),
    (r"percent", "%"), (r"dollars?|bucks|usd", "долларов"), (r"tenge|kzt", "тенге"), (r"thousand", "тысяч"),
    # Steps
    (r"(?:fewer|less) steps|(?:shorter|simpler|smaller) (?:routine|plan|set)|simpler|simplify", "меньше шагов"),
    # Skin and hair
    (r"oily scalp|(?:my )?hair gets? (?:oily|greasy)", "жирная кожа головы"),
    (r"(?:oily|greasy) (?:skin|face)|(?:skin|face) is (?:oily|greasy)", "жирная кожа"),
    (r"(?:very )?dry (?:skin|face)|(?:skin|face) is dry", "сухая кожа"), (r"combination(?: skin)?", "комбинированная кожа"),
    (r"sensitive(?: skin)?|skin is sensitive", "чувствительная кожа"), (r"normal skin", "нормальная кожа"),
    (r"acne|pimples?|breakouts?", "прыщи"), (r"blackheads?", "черные точки"), (r"pores?\b", "поры"),
    (r"wrinkles?|anti-?aging", "морщины"), (r"dark spots?|pigmentation", "пигментация"), (r"redness", "покраснение"),
    (r"moisturi[sz]ing|hydration|hydrating", "увлажнение"),
    (r"dandruff", "перхоть"), (r"curly hair|curls", "кудрявые волосы"), (r"wavy hair", "волнистые волосы"), (r"straight hair", "прямые волосы"),
    (r"dry hair", "сухие волосы"), (r"damaged hair", "поврежденные волосы"), (r"hair loss|thinning hair", "выпадают волосы"),
    # Without
    (r"(?:fragrance|perfume|scent)[- ]free|unscented|(?:without|no) (?:fragrance|perfume|scent)", "без отдушек"),
    (r"sulfate[- ]free|(?:without|no) sulfates?", "без сульфатов"), (r"silicone[- ]free|(?:without|no) silicones?", "без силиконов"),
    (r"alcohol[- ]free|(?:without|no) alcohol", "без спирта"), (r"pregnan\w+", "беременность"),
    # Products
    (r"tooth ?paste", "зубная паста"), (r"tooth ?brush", "зубная щётка"), (r"(?:dental )?floss", "зубная нить"), (r"mouth ?wash", "ополаскиватель"),
    (r"(?:nail )?polish remover", "снятие лака"), (r"nail polish", "лак для ногтей"), (r"nail care|cuticle(?: oil)?|nails?\b", "ногти"),
    (r"make-?up remover|micellar water|remove make-?up", "снятие макияжа"),
    (r"(?:face|facial) (?:wash|cleanser)|cleanser|cleansing (?:gel|foam)", "умывалка"),
    (r"hand cream", "крем для рук"), (r"foot cream|foot care", "крем для ног"), (r"body (?:cream|lotion|milk)", "крем для тела"),
    (r"face cream|moisturi[sz]er", "крем для лица"), (r"sun ?screen|sun ?block|sun ?cream|sun protection", "солнцезащита spf"),
    (r"serum", "сыворотка"), (r"toner", "тоник"), (r"shampoo", "шампунь"), (r"conditioner", "кондиционер"), (r"hair mask", "маска для волос"),
    (r"hair oil", "масло для волос"), (r"heat protect\w*", "термозащита"), (r"hair ?dryer|blow-?dry\w*", "феном"),
    (r"(?:hair )?styling(?: product)?|hairspray", "укладка"),
    (r"shower gel|body wash", "гель для душа"), (r"(?:shower |bath |body )?(?:sponge|loofah)|(?:shower|body) brush", "мочалка"),
    (r"deodorant|antiperspirant", "дезодорант"), (r"lip balm", "бальзам для губ"), (r"lipstick|lip gloss|lip tint", "помада"),
    (r"after ?shave|after shaving", "после бритья"), (r"shaving (?:gel|cream|foam)", "гель для бритья"), (r"shaving|shave", "бритьё"), (r"razor", "станок"),
    (r"hair removal|waxing", "депиляция"), (r"beard(?: oil| balm| care)?", "бороды"), (r"stubble", "щетина"),
    (r"mascara", "тушь"), (r"foundation", "тональный"), (r"eyebrows?|lashes", "брови"), (r"make-?up", "макияж"),
    (r"perfumes?|fragrances?|scents?|cologne", "аромат"), (r"lighter|softer|fresher", "легче"), (r"stronger|brighter|richer|longer[- ]lasting", "ярче"),
    (r"cream", "крем"), (r"spf", "spf"),
    # Parts of care
    (r"(?:full|complete|whole) (?:care|set|routine)", "полный уход"), (r"basic (?:care|set|routine)", "базовый уход"), (r"care", "уход"), (r"minimal", "минимальный"), (r"extended", "расширенный"),
    (r"face", "лица"), (r"scalp", "кожи головы"), (r"skin", "кожи"), (r"hair", "волос"), (r"body", "тела"), (r"hands?\b", "рук"), (r"lips?\b", "губ"), (r"feet|foot|heels", "стоп"), (r"teeth", "зубов"),
    (r"(?:i'?m|i am) an? (?:man|guy|boy)|for (?:a man|men|him)|male", "для мужчин"), (r"(?:i'?m|i am) an? (?:woman|girl)|for (?:a woman|women|her)|female", "для женщин"),
    # Verbs
    (r"(?:did not|didn'?t|does not|doesn'?t|do not|don'?t) (?:suit|work for|work|fit)(?: me)?|not for me|irritates?(?: my skin| me)?|i (?:don'?t|do not) like (?=this|the)", "не подошел "),
    (r"i have (?=(?:an? )?(?:жирн|сух|комб|чувств|норм|прыщ|перхот|черные|кудряв|волнист|прям|повреж|покрасн|морщ|пигмент|поры|кож|very))", "у меня "),
    (r"i(?:'ve| have)? already (?:have|own|got|use|bought)|i(?:'ve| have) got|i have|i own", "у меня уже есть"), (r"i (?:have )?bought", "купил"),
    (r"replace|swap|substitute", "замени"), (r"(?:another|different|alternative)(?: one)?", "другой "), (r"change", "поменяй"),
    (r"add|include", "добавь"), (r"remove|take out", "убери"), (r"recommend|suggest|advise", "посоветуй "),
    (r"choose|pick|select|build|put together|create|assemble|compose|find", "подбери"), (r"show", "покажи"), (r"set\b", "набор"),
    (r"make(?: it)?", "сделай"), (r"(?:can|could|may|would) (?:you|i|we)|is it possible|is there", "можно"),
    (r"i(?:'d| would) like|i want(?: to)?|want(?: to)?", "хочу"), (r"i need", "хочу нужен "), (r"need", "нужен "), (r"let'?s", "давай"), (r"please", "пожалуйста"),
    (r"routine|plan", "рутина"), (r"this|that", "это"), (r"and", "и"), (r"for", "для"), (r"without", "без"), (r"with", "с"), (r"the|an?|my", ""),
]

_AMOUNT = rf"({_NUMBER}\s?(?:%|пайыз|₸|\$|теңге|доллар|мың(?: теңге)?)?)(?:-?(?:ге|ға|ке|қа|дан|ден))?"
_KK: list[tuple[str, Replacement]] = [
    # Own data, sections and lists
    (r"мен туралы не (?:білесің|білесіз|есіңде|есіңізде)\w*", "что ты помнишь обо мне"), (r"(?:менің )?(?:атым|есімім) кім", "как меня зовут"),
    (r"сөрем\w* не бар", "что на полке"), (r"таңдаулы\w* не бар", "что в избранном"), (r"не сатып алдым|сатып алғандарым\w*", "мои покупки"), (r"маған не жарамады", "что мне не подошло"),
    (r"қоспа(?:ңыз|шы)?|сақтама\w*", "не добавляй"),
    (r"тері түрі?м?\w* (?:(құрғақ)|(майлы)|(сезімтал)|(аралас)|(қалыпты))\w*(?: (?:деп|етіп))? (?:өзгерт|ауыстыр|жаз|қой)\w*",
     lambda m: "измени тип кожи на " + ("сухую", "жирную", "чувствительную", "комбинированную", "нормальную")[m.lastindex - 1]),
    (r"шаш\w* түрі?м?\w* (?:(бұйра)|(толқынды)|(тік))\w*(?: (?:деп|етіп))? (?:өзгерт|ауыстыр|жаз|қой)\w*",
     lambda m: "измени тип волос на " + ("кудрявые", "волнистые", "прямые волосы")[m.lastindex - 1]),
    (r"(?:профил\w*|сауалнама\w*) (?:өзгерт|жаңарт|толтыр)\w*", "измени профиль"),
    (r"аш|ашшы|ашыңыз|өтші|өтіңіз", "открой"), (r"сөре(?:ге|ме|мізге|ңе)", "на полку"), (r"сөре\w*", "полка"), (r"таңдаулы\w*|қалаулы\w*", "в избранное"),
    (r"профил\w*|сауалнама\w*", "профиль"), (r"бүгін\w*", "сегодня"),
    (r"бірінші\w*", "первый"), (r"екінші\w*", "второй"), (r"үшінші\w*", "третий"), (r"барлығын|бәрін|екеуін де", "все"),
    (r"ұқсас\w*", "похожий"), (r"есіңде ме|есіңізде ме|ұсынған\w*", "помнишь"),
    # What is asked
    (r"не(?:м|міз)? жетіспей\w*|не жетпей\w*|тағы не (?:керек|қос\w*|ал\w*)", "чего не хватает"),
    (r"кеңес\w*(?: бер\w*)?", "дай совет"), (r"нені жақсарт\w*", "что улучшить"), (r"жоспар\w* тексер\w*", "проверь рутину"),
    (r"(?:ештеңе\w* )?(?:өзгертпе\w*|ауыстырма\w*|тиіспе\w*|төмендетпе\w*|азайтпа\w*)", "не меняй"),
    (r"неліктен|неге|не үшін", "почему"), (r"қандай бағам\w*", "по какому курсу"), (r"қалай\w*", "как"), (r"қанша\w*|неше\w*", "сколько"),
    (r"деген(?:іміз)? не|не деген", "что такое"), (r"түсіндір\w*", "объясни"), (r"қайдан", "откуда"), (r"қашан", "когда"),
    (r"таңдады\w*", "выбрал"),
    # Money
    (rf"{_AMOUNT} дейін (?:төмендет\w*|азайт\w*|түсір\w*|арзан\w*)(?: қыл\w*)?", r"снизь до \1"),
    (rf"{_AMOUNT} дейін (?:көбейт\w*|арттыр\w*|ұлғайт\w*|көтер\w*)", r"увеличь до \1"),
    (rf"{_AMOUNT} дейін", r"до \1"),
    (rf"{_AMOUNT}\s+(?:арзан\w*|төмендет\w*|азайт\w*|түсір\w*|кеміт\w*)(?: (?:қыл|ет)\w*)?", r"снизь на \1"),
    (rf"{_AMOUNT}\s+(?:көбейт\w*|арттыр\w*|ұлғайт\w*|көтер\w*)", r"увеличь на \1"),
    (r"арзандат\w*", "сделай дешевле"), (r"арзан\w*", "дешевле"), (r"қымбатырақ", "дороже"), (r"қымбат\w*", "дорого"),
    (r"үнемдегі\w*", "хочу сэкономить"), (r"үнем\w*", "экономия"), (r"бюджет\w*", "бюджет"), (r"шығын\w*|жұмса\w*", "расходы"),
    (r"айына|айлық|(?:бір )?айда(?:ғы)?|ай сайын", "в месяц"), (r"бағам\w*", "курс"), (r"баға\w*", "цены"), (r"құны\w*", "стоимость"), (r"сома\w*", "сумма"),
    (r"қадам\w* (?:аз\w*|қысқарт\w*)|аз\w* қадам\w*|жеңілдет\w*|қарапайым\w*|ықшам\w*", "меньше шагов"), (r"қадам\w*", "шаг"),
    (r"төмендет\w*|азайт\w*|түсір\w*|қысқарт\w*|кеміт\w*", "снизь"), (r"көбейт\w*|арттыр\w*|ұлғайт\w*|көтер\w*", "увеличь"), (r"сыйғыз\w*|сыйдыр\w*", "уложись в"),
    (r"теңге\w*", "тенге"), (r"доллар\w*", "долларов"), (r"мың\w*", "тысяч"), (r"пайыз\w*", "%"),
    # Skin and hair
    (r"бас тері\w* майлы|майлы бас тері\w*", "жирная кожа головы"), (r"бас тері\w*", "кожи головы"),
    (r"майлы (?:бет\w* )?тері\w*|тері\w* майлы\w*", "жирная кожа"), (r"құрғақ (?:бет\w* )?тері\w*|тері\w* құрғақ\w*", "сухая кожа"),
    (r"аралас тері\w*|тері\w* аралас\w*", "комбинированная кожа"), (r"сезімтал(?: тері\w*)?", "чувствительная кожа"), (r"қалыпты тері\w*", "нормальная кожа"),
    (r"безеу\w*|бөртпе\w*", "прыщи"), (r"қара нүкте\w*", "черные точки"), (r"кеуек\w*|тері тесік\w*", "поры"), (r"әжім\w*", "морщины"),
    (r"дақ(?:тар\w*|ты|қа)?|пигмент\w*", "пигментация"), (r"қызар\w*", "покраснение"), (r"ылғалдандыр(?:у\w*)", "увлажнение"),
    (r"қайызғақ\w*", "перхоть"), (r"бұйра шаш\w*|шаш\w* бұйра", "кудрявые волосы"), (r"толқынды шаш\w*|шаш\w* толқынды", "волнистые волосы"), (r"тік шаш\w*|шаш\w* тік", "прямые волосы"),
    (r"құрғақ шаш\w*|шаш\w* құрғақ", "сухие волосы"), (r"шаш\w* түс\w*", "выпадают волосы"),
    # Without
    (r"(?:хош )?иіссіз", "без отдушек"), (r"сульфатсыз", "без сульфатов"), (r"силиконсыз", "без силиконов"), (r"спиртсіз", "без спирта"), (r"жүкті\w*", "беременность"),
    # Products
    (r"тіс паста\w*", "зубная паста"), (r"тіс (?:щ[её]тка|щетка)\w*", "зубная щётка"), (r"тіс жіб\w*|тіс жіп\w*", "зубная нить"), (r"ауыз (?:қуысын )?шай\w*", "ополаскиватель"),
    (r"лак\w* кетір\w*", "снятие лака"), (r"тырнақ лак\w*", "лак для ногтей"), (r"тырнақ\w*", "ногти"), (r"макияж\w* кетір\w*", "снятие макияжа"),
    (r"(?:бет )?жуын\w*(?: құрал\w*| гел\w*| көбі\w*)?|жуғыш\w*", "умывалка"),
    (r"қол\w*(?: арналған)? крем\w*", "крем для рук"), (r"аяқ\w*(?: арналған)? крем\w*", "крем для ног"), (r"дене\w*(?: арналған)? (?:крем|лосьон)\w*", "крем для тела"),
    (r"бет\w*(?: арналған)? крем\w*", "крем для лица"), (r"ылғалдандырғыш\w*", "увлажняющий"), (r"күннен қорға\w*", "солнцезащита spf"), (r"термоқорға\w*|шаш\w* ыстықтан қорға\w*", "термозащита"),
    (r"сарысу\w*", "сыворотка"), (r"сусабын\w*", "шампунь"), (r"жөке\w*|ысқыш\w*", "мочалка"), (r"ерін бальзам\w*|ерінге арналған бальзам\w*", "бальзам для губ"), (r"ерін далаб\w*|далап\w*", "помада"),
    (r"қырын\w*(?:нан)? кейін\w*", "после бритья"), (r"қырын\w*(?: арналған)? (?:гел|көбі|крем)\w*", "гель для бритья"), (r"қырын\w*", "бритьё"), (r"ұстара\w*", "станок"),
    (r"түк\w* кетір\w*", "депиляция"), (r"сақал\w*", "бороды"), (r"кірпік бояу\w*", "тушь"), (r"қас(?:қа|ты|ы)?", "брови"),
    (r"хош иіс\w*|иіссу\w*|әтір\w*|парфюм\w*", "аромат"), (r"жеңіл\w*", "легче"), (r"қанығырақ|қанық\w*|күштірек|ашығырақ", "ярче"),
    # Parts of care
    (r"толық күтім\w*", "полный уход"), (r"негізгі күтім\w*", "базовый уход"), (r"күтім\w*", "уход"), (r"кеңейтілген", "расширенный"), (r"шағын|минималды", "минимальный"),
    (r"бет(?:ке|ті|ім\w*|ің\w*|і)?", "лица"), (r"тері\w*", "кожи"), (r"шаш\w*", "волос"), (r"дене\w*", "тела"), (r"қол(?:ға|ды|ым\w*|ың\w*|ы|дар\w*)?", "рук"), (r"ерін\w*|ерн\w*", "губ"), (r"аяқ\w*|аяғ\w*|табан\w*|өкше\w*", "стоп"), (r"тіс\w*", "зубов"),
    (r"ер(?:лер\w*| адам\w*|кек\w*)", "для мужчин"), (r"әйел\w*|қыз(?:ға|бын|дар\w*)", "для женщин"),
    # Verbs
    (r"жарама(?:ды|йды)|жақпа(?:ды|йды)|ұнама(?:ды|йды)|сай келме\w*|тітіркендір\w*", "не подошел"),
    (r"менде((?:\s+\S+){0,3}?\s+(?:кожа|волосы|прыщи|перхоть|черные точки|поры|морщины|пигментация|покраснение))\s+бар\w*", r"у меня\1"),
    (r"менде((?:\s+\S+){0,5}?)\s+(?:бұрыннан\s+|қазір\s+)?бар(?!\s+ма)", r"у меня уже есть\1"), (r"сатып алдым|алып қойдым", "купил"), (r"менің|менде", "у меня"),
    (r"қосымша", "дополнительно"), (r"қос\w*", "добавь"), (r"ауыстыр\w*|алмастыр\w*", "замени"), (r"өзгерт\w*", "измени"), (r"басқа\w*", "другой "), (r"алып таста\w*|өшір\w*", "убери"), (r"жаңарт\w*", "обнови"), (r"көрсет\w*", "покажи"),
    (r"жинақ\w*", "набор"), (r"(?:таңда|құрастыр|құр(?!с)|жина|ірікте|тауып)\w*(?: бер\w*)?", "подбери"), (r"ұсын\w*", "посоветуй "),
    (r"қойыңыз|қойшы|қой|орнат\w*", "поставь"), (r"(?:қыл|жаса)\w*|етіп бер\w*|етші", "сделай"), (r"бола ма|болады ма|мүмкін бе", "можно"),
    (r"болса екен|болсын|қалаймын|(?:ал|ет|қыл)ғым келеді", "хочу"), (r"керек емес", "не нужен"), (r"керек|қажет", "хочу нужен "), (r"өтінемін\w*", "пожалуйста"),
    (r"бұл|осы|мына", "это"), (r"(\w{4,}?)(?:сыз|сіз)", r"без \1"), (r"және", "и"), (r"не", "что"),
]

# Kazakh is often typed without its own letters: "арзанырак кыл".
_FOLD = str.maketrans("әғқңөұүһіӘҒҚҢӨҰҮҺІ’", "агкноуухиАГКНОУУХИ'")
_KK_LETTERS = re.compile(r"[әғқңөұүһі]", re.I)
_KK_WORDS = re.compile(
    r"(?<!\w)(?:арзан\w*|керек|жоспар\w*|кадам\w*|ауыстыр\w*|терим\w*|шашым\w*|канша|неге|калай|менде|маган|кенес|жетиспей\w*|бюджетти|тенгеге|сусабын\w*|кутим\w*|деген|бойынша|кыл|тандап|атым\w*|соре\w*|туралы|озгертпе\w*)(?!\w)", re.I)


# In Kazakh "не" means "what", so a Russian "не" in the result is written with a mark until the end.
_NOT = "\uf8ff"


def _compile(table: list[tuple[str, Replacement]], fold: bool = False) -> list[tuple[re.Pattern[str], Replacement]]:
    result = []
    for source, target in table:
        if fold:
            source = source.translate(_FOLD)
            target = re.sub(r"\bне\b", _NOT, target) if isinstance(target, str) else target
        if not source.startswith(r"(\d)"):
            # A phrase that looks ahead for a number has its own right border.
            source = rf"(?<!\w)(?:{source})" + ("" if "(?=" in source else r"(?!\w)")
        result.append((re.compile(source, re.I), target))
    return result


_TABLES = {"en": _compile(_EN), "kk": _compile(_KK, fold=True)}


def message_language(text: str) -> str:
    """"en" for a message in Latin letters only, "kk" for Kazakh, otherwise "ru"."""
    if _KK_LETTERS.search(text):
        return "kk"
    if not re.search(r"[а-яё]", text, re.I):
        return "en" if re.search(r"[a-z]{2}", text, re.I) else "ru"
    return "kk" if _KK_WORDS.search(text) else "ru"


def to_russian(text: str, keep: Iterable[str] = ()) -> str:
    """Rewrite a request in the words the rules know. Names in `keep` (products, brands) stay as they are."""
    language = message_language(text)
    if language == "ru":
        return text
    names: list[str] = []
    result = text.replace("’", "'")
    for name in sorted({n for n in keep if n and len(n) > 2}, key=len, reverse=True):
        pattern = re.compile(rf"(?<!\w){re.escape(name)}(?!\w)", re.I)
        if pattern.search(result):
            result = pattern.sub(chr(0xE000 + len(names)), result)
            names.append(name)
    if language == "kk":
        result = result.translate(_FOLD)
    for pattern, target in _TABLES[language]:
        result = pattern.sub(target, result)
    result = result.replace(_NOT, "не")
    for index, name in enumerate(names):
        result = result.replace(chr(0xE000 + index), name)
    return re.sub(r"[ \t]{2,}", " ", result).strip()


# Words that carry no request on their own. "I'm allergic to nuts, please" asks for nothing else.
_FILLERS = {"the", "and", "you", "for", "with", "that", "this", "also", "too", "because", "but", "пожалуйста", "это"}


def request_words(text: str) -> int:
    return len([w for w in re.findall(r"[а-яёa-z]{3,}", text.lower()) if w not in _FILLERS])
