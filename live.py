"""Vestomat Live — срочные новости молнией в Telegram (@vestomat_live, https://t.me/vestomat_live).

Каждая сборка (раз в 15 минут) stories_live.run зовёт post(). Два шага:

1. Сигнал — код, бесплатно. Тема резко пошла: за последний WINDOW о ней написали не меньше MIN_OUTLETS изданий и не
   меньше MIN_SIDES основных сторон. Новая тема или новый всплеск в старой (25.11 главная новость дня — задержание
   главреда Informer — случилась внутри давно идущей темы). Одну тему спрашиваем не чаще раза в AGAIN.
   Сама по себе вспышка — не важность: сербские издания перепечатывают агентства, и «10 изданий за час» случается
   8–20 раз в день, в том числе на ДТП и находку тела (замер 22–25.11).
2. Решение — Sonnet по правилам (PROMPT): меняет ли это повседневную жизнь человека, живущего в Сербии, и надо ли ему
   узнать об этом сейчас, а не вечером из Daily. Канал на русском — всё про русских и россиян в Сербии важнее. Мировая
   политика — нет. Ночью (NIGHT) — только исключительное. Не больше PER_DAY срочных постов за день по Белграду;
   исключительное — сверх предела (12.12 три молнии о взрывах в Бариче к 9 утра закрыли бы канал до полуночи, что бы
   ни случилось). Ничего не случилось — молчим: нормы нет. О теме, где решали недавно (вопрос за AGAIN, пост за
   SAME_THEME), Sonnet спрашиваем, только если Haiku нашёл в новых новостях новое событие (NEW_PROMPT, с 18.12).

Пост — молния: факт одной-двумя фразами и ссылки на 2–3 издания разных сторон.

Отправляет worker/ (POST /live): в канал LIVE_CHAT_ID, а пока он не задан — черновиком в чат жалоб. Под каждым
черновиком (а когда пишем в канал — под его копией в чате жалоб) кнопки «✓ срочно» / «✗ могло подождать»; ответ на
пост одной фразой — почему. Раз в день, первой сборкой после REJECTED_AT, — список тем, которые модель сочла
несрочными, с кнопкой «надо было» у каждой: так видны пропуски. Отметки копит worker (GET /live), и каждый запрос к
модели получает последние FEEDBACK из них как прецеденты редактора.

Опровержения (17.12, после молнии о «пожаре на заводе Крушик», который оказался замыканием на городской подстанции у
ворот): WATCH после поста сборка смотрит новые новости его темы и похожих тем. Через CHECK_AT после поста или сразу, если
в заголовке слово опровержения (DENIAL), Haiku (REFUTE_PROMPT) решает, опровергнут ли факт из поста, — не обновлён,
а именно опровергнут. Да — в чат жалоб уходит алерт с готовой правкой и кнопками: «Исправить пост» (деталь: неверное
зачёркнуто, ниже уточнение) и «Исправить + поправка» (само событие: ещё и пост-ответ на исходный, его увидят все — правку
Telegram не показывает). В канал без кнопки ничего не уходит. Один алерт на пост.

    .venv/bin/python live.py [stories.json]   — локально: прогон по сохранённому состоянию, сборка за сборкой каждые
                                                 15 минут: какие темы дали бы сигнал, без запроса к модели и отправки
"""
import html
import json
import os
import re
import sys
import traceback
from datetime import datetime, timedelta, timezone

import numpy as np

import stories
import translate

WINDOW = timedelta(minutes=60)
MIN_OUTLETS = 8  # за WINDOW — столько изданий
MIN_SIDES = 3  # и столько основных сторон: тема одной стороны — её повестка, а не срочное
AGAIN = timedelta(hours=3)  # одну тему спрашиваем не чаще: вспышка длится часа два-три
# после поста о теме второй пост о ней раньше — только исключительное: 03.12 ушли две молнии за 15 минут — Вучич
# предложил SNS не идти на выборы, и комитет это решил. Модель сочла решение новым событием
# 04–05.12 гололёд дал три молнии за сутки: аварии, «187 ДТП за ночь», красное предупреждение — одна ситуация.
# Поэтому сутки: идущая ситуация — один пост, дальше — только исключительное (официальное усиление угрозы)
SAME_THEME = timedelta(hours=24)
RECENT = timedelta(hours=36)  # посты канала за столько видит модель — любой темы: одно событие бывает в двух темах
# 06.12 тепло (утром) и вода (через 4 часа) в Новом Белграде и Земуне — две темы, две молнии; модель сочла их разными.
# Пользователь: один район — одна авария (свет и вода в Земуне), разные районы — разные новости. Это правило промпта,
# а не кода — темы разные. Дубли читались ещё и из-за размытого текста («в нескольких районах», пересказ вчерашнего)
FRESH = timedelta(hours=3)  # новость, опубликованная раньше, в вспышку не идёт: кэш пропал — сборка видит всё разом
PER_DAY = 3  # urgent; exceptional — сверх
NIGHT = (23, 7)  # с 23:00 до 7:00 по Белграду — только исключительное
REJECTED_AT = 20  # список несрочного за день — первой сборкой после 20:00 по Белграду, вместе с Daily
REJECTED_MAX = 12
STALE = timedelta(minutes=45)  # пост, который не дошёл до Telegram за столько, не шлём: молния опоздала
KEEP = timedelta(days=7)
SHOWN = 5  # сколько новостей каждой стороны за WINDOW видит модель: самые типичные, по одной на издание
BEFORE = 6  # и сколько новостей темы до вспышки — что было известно раньше
# 08.12 в 17:19 ушла молния «Минздрав распорядился освободить ГАК на Вишеградской» — эвакуации было больше недели
# (s18101, с 30.11, 250 новостей). Раскладка открыла для новостей дня новую тему (s22339), и модель видела тему
# без прошлого: before пуст, posted пуст. Поэтому к каждой вспышке — похожие темы (related): их начало, что писали и
# что канал о них постил. Похожие — голосованием соседей: для каждой новости вспышки RELATED_K ближайших новостей
# других тем (e5, как в раскладке); тема с долей голосов от RELATED_SHARE — похожая. Сходство средних векторов не
# годится: у e5 почти всё ≈ 0.9, и «Эвакуация ГАК» выходила похожей на выборы и гололёд. Замер на 178 вспышках
# 04–08.12: ГАК — 0.90, повтор REM — 0.93–0.98, а случайные соседи в основном ниже 0.4. Решает модель, а не код:
# от 0.85 бывают и разные события (смерти актёра и министра — 0.93)
RELATED = 2
RELATED_K = 5
RELATED_SHARE = 0.5
FEEDBACK = 30
WATCH = timedelta(hours=48)  # столько после поста ищем опровержение
CHECK_AT = (timedelta(hours=2), timedelta(hours=6), timedelta(hours=24))  # когда спрашивать, если в теме есть новое
REFUTE_NEWS = 25  # сколько новых новостей видит модель: сначала со словами опровержения, потом самые свежие
REFUTE_MODEL = "claude-haiku-5-5"
# слово опровержения в заголовке — спросить сразу, не дожидаясь CHECK_AT. Одних слов мало: 17.12 Tanjug написал
# «vatrogasci nisu intervenisali» — без «demant», а это опровергало «тушат шесть машин»
DENIAL = re.compile(r"demant|демант|netačn|нетачн|nije tačn|није тачн|opovrg|оповрг|lažn|лажн|dezinformac|дезинформац|"
                    r"ne odgovara istini|не одговара истини|neistin|неистин|ispravk|исправк|nisu intervenis|нису интервенис|"
                    r"nije bilo|није било|ne stoji|не стоји|nije potvrđ|није потврђ|опроверг|ложн|фейк|не подтверд|"
                    r"не соответству", re.I)
SIDES = ["independent", "mainstream", "state", "progov"]
# 12–17.12 тема взрыва в Бариче (3000+ новостей) давала вспышку каждую сборку: у горячей темы за час всегда набирается
# 8+ изданий с новостями после прошлого вопроса, и Opus спрашивали о ней каждые 15 минут — 50–66 раз в день, каждый раз
# «no, развитие старой ситуации». Срочное стоило $1.2–1.75 в день вместо $0.5–0.8. Поэтому повторный вопрос о теме —
# её спрашивали за AGAIN или о ней был пост за SAME_THEME — сначала задаём Haiku (NEW_PROMPT): есть ли в новых новостях
# новое событие по сравнению с тем, что уже знали. Нет — Opus не спрашиваем и отметку asked не двигаем: через AGAIN
# после прошлого вопроса тема идёт к Opus как обычно. Сомневается — к Opus. Ошибка Haiku — тоже к Opus
NEW_MODEL = "claude-haiku-5-5"
KNOWN = 10  # сколько новостей темы до прошлого вопроса видит Haiku — то, что Opus уже видел
# и столько последних решений Opus о теме: 18.12 Haiku видел одно решение, и не то — давний пост о Бариче («urgent:
# жителям разрешили вернуться») вместо свежего «no, развитие», и все 15 раз пропустил тему к Opus: смерть ещё одной
# пострадавшей и заседание правительства по прежнему промпту были «новыми жертвами» и «решением власти»
DECISIONS = 3
VOTES = 2  # сколько раз подряд Haiku должен счесть новость новой, чтобы тема пошла к Opus
REPEAT = "повтор (Haiku): "  # причина отсева фильтром — в rejected
NEW_PROMPT = """Ты помощник дежурного редактора Telegram-канала срочных новостей Сербии. О каждой теме ниже редактор уже решал недавно, а сербские издания продолжают о ней писать. Твоя задача — не решать, срочно ли это, а только отсеять повторы: может ли что-то из новых новостей изменить его решение.

Вход — JSON: themes — темы, у каждой id (вида T…), name — название; decisions — последние решения редактора об этой теме, от старого к новому, со временем: no — счёл несрочным, urgent или exceptional — отправил пост, и почему; posted — что канал уже отправлял об этой теме; known — новости темы, которые редактор видел, когда решал; new — новости после его последнего решения.

Повтор (new: false) — в new то же, что редактор уже видел, или событие того же рода, что он уже счёл несрочным: подробности, пересказы, реакции и заявления, заседания, совещания, создание групп и штабов, помощь, сборы и пожертвования, оценки ущерба, счёт пострадавших и умерших, расследование, похороны, репортажи, личные истории, рекомендации. Это повтор, даже если именно этого факта в known нет: важно, что редактор уже отклонял новости такого рода в этой теме.
Новое (new: true) — в new событие другого рода или масштаба, которого редактор ещё не оценивал: новое ЧП (ещё один взрыв, пожар, обрушение, жертвы в другом месте), официальное усиление угрозы (чрезвычайная ситуация, эвакуация, закрыли школы, дороги, границы), задержание или отставка ответственных на высоком уровне, решение власти, которое прямо меняет жизнь людей (вступает в силу, отменено, перенесено).
Если хоть одна новость в new может быть таким новым событием — new: true: пропуск срочного хуже лишнего вопроса.

Для каждой темы верни: id; new; reason — одной короткой фразой: что нового (или почему повтор)."""
NEW_SCHEMA = {
    "type": "object",
    "properties": {
        "themes": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"id": {"type": "string"}, "new": {"type": "boolean"}, "reason": {"type": "string"}},
                "required": ["id", "new", "reason"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["themes"],
    "additionalProperties": False,
}
# под каждой молнией — отсылка к вечерней сводке: канал срочного приводит читателей в Daily
FOOTER = '<i>Итоги дня в 20:00 — <a href="https://t.me/vestomat_daily">@vestomat_daily</a></i>'
# до 22.12 решал Opus 5.5: ≈3.4 цента за вопрос, $0.47 за 22.12 при 14 вопросах и двух постах. Sonnet вдвое дешевле — решение
# пользователя, строгий максимум на всё — $2 в день. Дальше в комментариях «Opus» — тот, кто решает, то есть MODEL
MODEL = "claude-sonnet-5-6"
PRICE = (2.0, 10.0)  # вход / выход за 1M токенов, $ — как в daily.py
EFFORT = "medium"

PROMPT = """Ты дежурный редактор Telegram-канала срочных новостей Сербии на русском языке. Читатели — русскоязычные люди, живущие в Сербии: россияне, белорусы, украинцы и другие. Вечером у них есть отдельная сводка дня, поэтому сюда — только то, что нужно узнать сейчас, а не вечером. Лишний пост раздражает, пропуск обесценивает канал. Если сомневаешься — не срочно.

Главное — событие должно случиться сейчас, в последние часы. Прежде чем решать, найди, когда случилось главное, о чём пишут в hour: сверь с before, related и их since. Заголовки часто пересказывают прошлое как новое («Минздрав рассказал, когда узнал о трещинах: вот почему роженицы были вынуждены переехать», «что известно о задержании»). Если главное — эвакуация, задержание, решение, авария — случилось раньше, а за час добавились реакции, объяснения, требования комитетов и депутатов, отчёты, заявления, — это развитие старой ситуации, а не новое событие: no. Тема может быть молодой (age_hours мал), а ситуация — старой: смотри related. 08.12 канал отправил «Минздрав распорядился освободить ГАК на Вишеградской» — эвакуацию недельной давности, потому что её новости дня попали в новую тему. Это ложная молния, так нельзя.

Вход — JSON: candidates — темы, о которых за последний час резко начали писать сербские издания, id вида C…: name — название темы; outlets_hour — сколько изданий написали за час; age_hours — сколько часов тема идёт; hour — новости за последний час по сторонам (independent — критичные к правящей партии SNS, mainstream — крупные порталы, state — государственные СМИ, progov — близкие к SNS), в квадратных скобках номер; before — что писали в этой теме раньше; posted — что канал уже отправлял об этой теме и сколько минут назад; related — другие темы, похожие на эту вспышку: часто это та же ситуация, разрезанная на несколько тем, — since (с какого дня и часа тема идёт), news (сколько в ней новостей), before и posted, как у самой темы. Ещё: recent — все посты канала за последние 36 часов, о любой теме, со временем; night — сейчас ночь; posted_today — сколько постов уже было сегодня: предел 3 — только для urgent, после него urgent не уйдёт; exceptional уходит и сверх предела, но ставь его только по правилам ниже, а не чтобы обойти предел. В конце этой инструкции — editor, поправки редактора канала к прошлым решениям: учитывай их как прецеденты, они важнее общих правил; «ложная молния» — пост, который опровергли после отправки: не спеши с похожим по первым сообщениям, пока его не подтвердят разные стороны или официальный источник. Поправка «пропустил — это было срочно» говорит, какие события срочны, на будущее; само пропущенное событие уже старое — не отправляй его позже, даже если канал о нём не писал.

Срочно (urgent) — новое событие, которое меняет повседневную жизнь человека в Сербии или касается его безопасности:
- решения власти, которые касаются жизни людей: цены, тарифы, налоги, зарплаты, пенсии, законы и правила, которые вступают в силу, отставка правительства или премьера, назначение выборов;
- ключевые события выборов: кто идёт кандидатом в президенты или во главе списка от власти, оппозиции или студентов — когда его официально назвали (это событие, а не заявление), снятие кандидата, бойкот, перенос или отмена выборов, их итоги. Анонс («в 12 назовут кандидата») — ещё не срочно, срочно — когда назвали;
- ЧП с жертвами или угрозой многим людям: стрельба, взрывы, крупные пожары, обрушения, массовые отравления; отключения воды, света, газа, связи; опасная погода, наводнения, землетрясения;
- задержания и обвинения против людей наверху: министры, мэры, руководители госкомпаний, крупный бизнес, главы СМИ;
- массовые протесты, блокады дорог, мостов, границ, забастовки транспорта — то, что меняет, как людям передвигаться и жить;
- резкие экономические события: банки, курс динара, бензин, NIS, крупные закрытия и увольнения;
- всё, что касается русских, россиян, белорусов, украинцев в Сербии: визы, ВНЖ, высылки, задержания, банки и карты, правила для иностранцев.
Исключительное (exceptional) — то, ради чего стоит разбудить человека: массовые жертвы, теракт, угроза жизни многим прямо сейчас, падение правительства, событие на всю страну.
Не срочно (no):
- мировая политика, в том числе решения ЕС, России, США, Косово — если они не меняют жизнь в Сербии прямо сейчас;
- бытовая криминальная хроника: ДТП, находка тела, бытовые убийства, драки — если нет угрозы многим;
- заявления, обвинения, перепалки и интервью политиков без нового события; встречи с послами, визиты, рутинные заседания, анонсы;
- развитие темы, о которой канал уже писал, если нет нового события (было задержание — теперь подробности допроса: не срочно; назначили преемника — срочно);
- то же событие, что уже есть в posted или recent, другими словами или с подробностями. Предложение и его принятие, анонс и сам факт, заявление и решение по нему в тот же день — одно событие: если канал уже написал о предложении, то его принятие — не срочно, кроме случая, когда решили иначе, чем предлагали;
- предложение, которое вот-вот рассмотрят (заседание идёт, голосование сегодня), — подожди решения: срочно будет оно;
- счёт последствий: сколько ДТП, пострадавших, вызовов скорой, отключённых домов — это не новое событие, а подробности; им место в вечерней сводке.
Идущая ситуация — гололёд, снег, жара, наводнение, отключения, протесты, которые идут несколько дней, — это одна новость: о ней один пост. Отключения и аварии тепла, горячей и холодной воды, света в одном районе — тоже одна ситуация, даже если это разные службы и причины: утром в Земуне свет, днём в Земуне вода — одна авария. Разные районы — разные события: утром Земун, днём Борча — две новости. Если о ситуации уже был пост в posted или recent за последние сутки, даже в другой теме, новый пост — только exceptional: официальное усиление угрозы (красное метеопредупреждение, чрезвычайная ситуация, закрыли школы, дороги, границы), массовые жертвы или решение, которое меняет всё. Иначе — no, даже если цифры выросли.
Чем больше постов уже было сегодня, тем выше планка. Ночью — только исключительное.

Для каждого кандидата верни: id; level — no, urgent или exceptional; reason — почему, одной короткой фразой (её прочитает редактор). Для urgent и exceptional ещё:
- text — молния: что произошло, одна-две фразы до 260 знаков, факты, которые подтверждают разные стороны, без оценок и без «срочно»/«внимание». Имена — как принято по-русски («Вучич», «Скупщина»), сербские названия изданий и партий — латиницей. Начинай с конкретного нового: что именно случилось и где. Не пересказывай вчерашнее, то, что уже есть в recent, и то, что было в before и related, — старое не подавай как новое. Отключение пиши так: что отключено, в каких районах (названия, а не «в нескольких районах»), с какого времени, когда обещают дать. Если в recent есть пост о похожем, текст должен сразу показать отличие (другой район, другая служба), чтобы не читался как повтор;
- picks — 2–3 новости из hour для ссылок: {side, pick}, по возможности разных сторон, самые информативные; не видео и не «онлайн»-ленты.
Если два кандидата — про одно событие, срочным отметь только один."""
# 14–21.12 Opus спросили ≈410 раз, и 400 ответов были «no» — $0.7–1.3 в день. С 22.12 сначала Haiku по тем же правилам: точно не
# срочное дважды подряд — к Opus не идёт. Отсеянное видно в вечернем списке с кнопкой «надо было»: по ней видно, не режет ли лишнего
GATE_PROMPT = """Ты помощник дежурного редактора Telegram-канала срочных новостей Сербии. Ты не решаешь, что публиковать, а отсеиваешь то, что точно не срочно: остальное решит редактор. Ниже — его инструкция: правила и описание входа.

""" + PROMPT[:PROMPT.index("Для каждого кандидата верни:")] + """Твоя задача другая: тексты не пиши и уровень не ставь. Для каждого кандидата верни: id; maybe — может ли редактор по этим правилам счесть его urgent или exceptional; reason — почему, одной короткой фразой по-русски.
maybe: false — только если кандидат явно подпадает под «Не срочно»: заявления и перепалки без нового события, мировая политика, бытовая хроника, спорт и культура, анонсы, развитие давней ситуации без нового события.
maybe: true — если за последние часы случилось само событие из списка «Срочно» (ЧП, отключение, задержание, решение власти, протест, банки, правила для иностранцев) или есть любое сомнение. «Если сомневаешься — не срочно» — правило для редактора, не для тебя: пропуск срочного хуже лишнего вопроса."""
GATE_SCHEMA = {
    "type": "object",
    "properties": {
        "candidates": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"id": {"type": "string"}, "maybe": {"type": "boolean"}, "reason": {"type": "string"}},
                "required": ["id", "maybe", "reason"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["candidates"],
    "additionalProperties": False,
}
SCHEMA = {
    "type": "object",
    "properties": {
        "candidates": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "id": {"type": "string"},
                    "level": {"type": "string", "enum": ["no", "urgent", "exceptional"]},
                    "reason": {"type": "string"},
                    "text": {"type": "string"},
                    "picks": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {"side": {"type": "string", "enum": SIDES}, "pick": {"type": "integer"}},
                            "required": ["side", "pick"],
                            "additionalProperties": False,
                        },
                    },
                },
                "required": ["id", "level", "reason"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["candidates"],
    "additionalProperties": False,
}

REFUTE_PROMPT = """Ты проверяешь посты Telegram-канала срочных новостей Сербии на русском. Пост — молния, отправленная по первым сообщениям сербских изданий; после неё издания пишут дальше. Найди, опровергнуто ли что-то из того, что пост утверждает.

Вход — JSON: posts — посты, у каждого id (вида P…), text — текст поста, at — когда отправлен, sources — новости, по которым он написан, after — новости темы после поста, в квадратных скобках номер, с изданием, стороной (independent — критичные к власти, mainstream — крупные порталы, state — государственные, progov — близкие к власти) и временем.

Опровержение (refuted: true) — после поста стало известно, что факт из поста неверен: событие не случилось, случилось не там, не с теми, не так или не в таком масштабе; издание отозвало новость; официальный источник по существу (полиция, пожарные, суд, больница, ведомство, компания о собственном событии) говорит, что было иначе.
Не опровержение (refuted: false):
- развитие и обновление: пожар потушили, задержанного отпустили, решение вступило в силу, назвали причину, появились подробности;
- счёт уточняется по ходу: пострадавших стало больше или меньше, подсчёт голосов изменился;
- заявление политика или партии, что это ложь, без новых фактов; власть отрицает обвинения против себя, а другие стороны отрицание не подтверждают — это спор, а не опровержение;
- противоречие в мелочи, которой в посте нет;
- новость о другом событии, пусть и похожем.
Если сомневаешься — refuted: false. Ложная тревога отвлекает редактора, но в канал без него ничего не уйдёт.

Для refuted: true ещё:
- level: detail — главное событие было, неверна подробность (масштаб, место, участники, число, причина); event — главного события не было или оно было совсем другим (не пожар на заводе, а замыкание; не задержали; не приняли);
- claim — что в посте оказалось неверным и как на самом деле, одной фразой;
- by — кто опровергает: издание и на кого ссылается;
- strike — точный кусок текста поста, который неверен, дословно, символ в символ, как можно короче; если неверное нельзя выделить куском — пусто;
- note — уточнение, которое встанет под пост: как на самом деле, со ссылкой на источник («по данным Tanjug, …»), до 200 знаков, без оценок и извинений;
- notice — только для event: текст поста-поправки ответом на исходный, до 260 знаков: что сообщили раньше и что оказалось на самом деле, кто это сказал. Имена по-русски, названия изданий латиницей;
- picks — номера 1–3 новостей из after, которые показывают опровержение, по возможности разных сторон."""
REFUTE_SCHEMA = {
    "type": "object",
    "properties": {
        "posts": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "id": {"type": "string"},
                    "refuted": {"type": "boolean"},
                    "level": {"type": "string", "enum": ["detail", "event"]},
                    "claim": {"type": "string"},
                    "by": {"type": "string"},
                    "strike": {"type": "string"},
                    "note": {"type": "string"},
                    "notice": {"type": "string"},
                    "picks": {"type": "array", "items": {"type": "integer"}},
                },
                "required": ["id", "refuted"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["posts"],
    "additionalProperties": False,
}


def when(it: dict) -> str:
    """Когда новость вышла: время публикации, но не позже, чем сборка её увидела."""
    return min(it.get("published") or it["seen"], it["seen"])


def local_day(iso: str, tz) -> str:
    return datetime.fromisoformat(iso).astimezone(tz).date().isoformat()


def is_night(now: str, tz) -> bool:
    hour = datetime.fromisoformat(now).astimezone(tz).hour
    return hour >= NIGHT[0] or hour < NIGHT[1]


def signals(state: dict, now: str, asked: dict) -> list[tuple[str, list[str]]]:
    """Темы со вспышкой: (сюжет, его новости за WINDOW) — о Сербии, не регулярные сводки, не меньше MIN_OUTLETS изданий
    и MIN_SIDES сторон за WINDOW. Тему, спрошенную за AGAIN, — только если новая вспышка набралась из новостей после
    вопроса: анонс «в 12 студенты назовут кандидата» не должен закрыть на три часа саму новость. Сначала — где больше
    изданий."""
    t = datetime.fromisoformat(now)
    since, fresh, again = (t - WINDOW).isoformat(), (t - FRESH).isoformat(), (t - AGAIN).isoformat()
    out = []
    for sid, story in state["stories"].items():
        if state.get("serbia", {}).get(sid) == "foreign" or state.get("routine", {}).get(sid):
            continue
        last = asked.get(sid, "")
        after = last if last > again else ""  # спрошена недавно — в счёт только то, чего модель ещё не видела
        urls = [u for u in story["urls"] if after < state["items"][u]["seen"] <= now and when(state["items"][u]) >= since
                and (state["items"][u].get("published") or now) >= fresh]
        outlets = {state["items"][u]["source"] for u in urls}
        sides = {state["items"][u]["section"] for u in urls} & set(SIDES)
        if len(outlets) >= MIN_OUTLETS and len(sides) >= MIN_SIDES:
            out.append((len(outlets), sid, urls))
    out.sort(reverse=True)
    return [(sid, urls) for _, sid, urls in out]


def typical(vectors: dict, urls: list[str]) -> list[str]:
    have = [u for u in urls if u in vectors]
    if not have:
        return list(urls)
    v = np.stack([vectors[u] for u in have]).astype(np.float32)
    return [have[i] for i in np.argsort(-(v @ v.mean(axis=0)))] + [u for u in urls if u not in vectors]


def by_side(state: dict, vectors: dict, urls: list[str]) -> dict[str, list[str]]:
    """Сторона → её новости, самые типичные первыми, по одной на издание, не больше SHOWN."""
    sides = {}
    for u in typical(vectors, urls):
        it = state["items"][u]
        mine = sides.setdefault(it["section"], []) if it["section"] in SIDES else None
        if mine is not None and len(mine) < SHOWN and it["source"] not in {state["items"][x]["source"] for x in mine}:
            mine.append(u)
    return {s: v for s, v in sides.items() if v}


def related(state: dict, vectors: dict, found: list[tuple[str, list[str]]], now: str) -> dict[str, list[str]]:
    """Сюжет вспышки → другие темы о той же ситуации, самые похожие первыми, не больше RELATED. Каждая новость вспышки
    голосует за темы своих RELATED_K ближайших соседей среди новостей других тем, вышедших до now."""
    owner = {u: sid for sid, story in state["stories"].items() for u in story["urls"]}
    have = [u for u in vectors if u in owner and state["items"][u]["seen"] <= now]
    if not have:
        return {}
    m = np.stack([vectors[u] for u in have]).astype(np.float32)
    own = np.array([owner[u] for u in have])
    out = {}
    for sid, urls in found:
        mine = own == sid
        votes, n = {}, 0
        for u in urls:
            if u not in vectors:
                continue
            n += RELATED_K
            sim = np.where(mine, -1.0, m @ np.asarray(vectors[u], dtype=np.float32))
            for i in np.argpartition(-sim, RELATED_K)[:RELATED_K]:
                votes[own[i]] = votes.get(own[i], 0) + 1
        out[sid] = [o for o, v in sorted(votes.items(), key=lambda x: -x[1]) if n and v / n >= RELATED_SHARE][:RELATED]
    return out


def name_of(state: dict, sid: str, urls: list[str]) -> str:
    return state.get("names", {}).get(sid) or state["items"][urls[0]].get("what") or state["items"][urls[0]]["title"]


def line(state: dict, u: str) -> str:
    it = state["items"][u]
    return f'{it["source"]}: {it["title"]}' + (f' — {it["what"]}' if it.get("what") else "")


def request_of(state: dict, vectors: dict, found: list[tuple[str, list[str]]], live: dict, now: str, tz,
               rel: dict | None = None) -> str:
    t = datetime.fromisoformat(now)
    day = local_day(now, tz)
    ago = lambda p: int((t - datetime.fromisoformat(p["t"])).total_seconds() // 60)
    since = lambda sid: datetime.fromisoformat(state["stories"][sid]["created"]).astimezone(tz).strftime("%d.%m %H:%M")
    posted = lambda sid: [f'{ago(p)} мин назад: {p["text"]}' for p in live["posts"] if p["sid"] == sid and p.get("sent")]
    out = []
    for k, (sid, urls) in enumerate(found):
        story = state["stories"][sid]
        earlier = [u for u in story["urls"] if u not in set(urls)]
        out.append({
            "id": f"C{k}", "name": name_of(state, sid, urls),
            "outlets_hour": len({state["items"][u]["source"] for u in urls}),
            "age_hours": round((t - datetime.fromisoformat(story["created"])).total_seconds() / 3600, 1),
            "hour": {s: [f"[{i}] {line(state, u)}" for i, u in enumerate(news)]
                     for s, news in by_side(state, vectors, urls).items()},
            "before": [line(state, u) for u in typical(vectors, earlier[-60:])[:BEFORE]],
            "posted": posted(sid),
            "related": [{"name": name_of(state, other, state["stories"][other]["urls"]), "since": since(other),
                         "news": len(state["stories"][other]["urls"]),
                         "before": [line(state, u) for u in typical(vectors, state["stories"][other]["urls"][-60:])[:BEFORE]],
                         "posted": posted(other)}
                        for other in (rel or {}).get(sid, [])],
        })
    recent = [f'{ago(p)} мин назад: {p["text"]}' for p in live["posts"]
              if p.get("sent") and p["t"] > (t - RECENT).isoformat()]
    return json.dumps({"night": is_night(now, tz), "recent": recent,
                       "posted_today": sum(1 for p in live["posts"] if p.get("sent") and p["day"] == day),
                       "candidates": out}, ensure_ascii=False)


def system_of(feedback: list[dict], prompt: str = PROMPT) -> str:
    """Промпт и поправки редактора (editor) — одним системным промптом, чтобы они были в кэше вместе с ним."""
    editor = []
    for f in feedback[-FEEDBACK:]:
        verdict = {"ok": "верно, срочно", "no": "отправил зря — могло подождать до вечера",
                   "miss": "пропустил — это было срочно"}.get(f.get("verdict"))
        if f.get("refuted") and f.get("text"):  # пост опровергли после отправки — ложная молния
            editor.append(f'опровергли после отправки — ложная молния: «{f["text"]}»'
                          + (f' — на самом деле: {f["claim"]}' if f.get("claim") else ""))
            continue
        if verdict and f.get("text"):
            mine = f' (ты решил: {f["why"]})' if f.get("why") else ""  # пропуск — и почему модель сочла его несрочным
            editor.append(f'{verdict}: «{f["text"]}»{mine}' + (f' — редактор: {f["reason"]}' if f.get("reason") else ""))
    return prompt + ("\n\neditor — " + json.dumps(editor, ensure_ascii=False) if editor else "")


def gate_prompt(feedback: list[dict]) -> str:
    return system_of(feedback, GATE_PROMPT)


def decided(live: dict, sid: str, now: str) -> str:
    """Когда о теме решали недавно: вопрос за AGAIN или пост за SAME_THEME — позднее из двух; не решали — пусто."""
    t = datetime.fromisoformat(now)
    asked = live["asked"].get(sid, "")
    posts = [p["t"] for p in live["posts"] if p["sid"] == sid and p["t"] > (t - SAME_THEME).isoformat()]
    return max(([asked] if asked > (t - AGAIN).isoformat() else []) + posts, default="")


def new_request(state: dict, vectors: dict, again: list[tuple[str, list[str], str]], live: dict, tz) -> str:
    hhmm = lambda iso: datetime.fromisoformat(iso).astimezone(tz).strftime("%d.%m %H:%M")
    themes = []
    for k, (sid, urls, last) in enumerate(again):
        known = [u for u in state["stories"][sid]["urls"] if state["items"][u]["seen"] <= last]
        # решения Opus по времени; отсев самого фильтра — не решение редактора
        decisions = sorted((r for r in live["rejected"] + live["posts"] if r["sid"] == sid and r["t"] <= last
                            and not r.get("reason", "").startswith(REPEAT)), key=lambda r: r["t"])[-DECISIONS:]
        themes.append({"id": f"T{k}", "name": name_of(state, sid, urls),
                       "known": [line(state, u) for u in typical(vectors, known[-60:])[:KNOWN]],
                       "decisions": [f'{hhmm(r["t"])} {r.get("level", "no")}: {r.get("reason", "")}' for r in decisions],
                       "posted": [p["text"] for p in live["posts"] if p["sid"] == sid and p.get("sent")],
                       "new": [line(state, u) for news in by_side(state, vectors, urls).values() for u in news]})
    return json.dumps({"themes": themes}, ensure_ascii=False)


def only_new(state: dict, vectors: dict, found: list[tuple[str, list[str]]], live: dict, now: str, tz, client,
             spend) -> list[tuple[str, list[str]]]:
    """Вспышки для Opus: темы, о которых недавно не решали, — все; о которых решали (decided) — только если Haiku
    нашёл в новых новостях новое событие (NEW_PROMPT). Отсеянные — в rejected с причиной Haiku: их видно в списке
    несрочного за день."""
    again = [(sid, urls, last) for sid, urls in found if (last := decided(live, sid, now))]
    if not again:
        return found
    if not getattr(spend, "allowed", lambda _: True)("срочное фильтр"):  # предел шага — сбой фильтра: решает Opus
        return found
    old = set()
    # что Haiku счёл новым, спрашиваем второй раз: 19–21.12 он пропускал Барич к Opus через раз, и все ответы, кроме
    # одного, были «no». Настоящее новое событие должно пройти оба раза, а второй вопрос в 25 раз дешевле вопроса к Opus
    for vote in range(VOTES):
        rest = [a for a in again if a[0] not in old]
        if rest and not vote_new(state, vectors, rest, live, now, tz, client, spend, old):
            break
    return [(sid, urls) for sid, urls in found if sid not in old]


def gate(state: dict, vectors: dict, found: list[tuple[str, list[str]]], live: dict, now: str, tz, client, spend,
         feedback: list[dict], rel: dict) -> list[tuple[str, list[str]]]:
    """Вспышки для Opus: без тех, что Haiku по тем же правилам (gate_prompt) VOTES раза подряд счёл точно не срочными. Они —
    в rejected с причиной Haiku и в asked, как после отказа Opus. Не ответил — решает Opus."""
    if not found or not getattr(spend, "allowed", lambda _: True)("срочное фильтр"):
        return found
    sure, usd = {k: "" for k in range(len(found))}, 0.0  # номер темы → причина последнего «нет»
    for vote in range(VOTES):
        ask = sorted(sure)
        if not ask:
            break
        try:
            answer, usage = stories.ask_model(
                client, gate_prompt(feedback), request_of(state, vectors, [found[k] for k in ask], live, now, tz, rel),
                GATE_SCHEMA, "medium", NEW_MODEL)
        except Exception as exc:  # noqa: BLE001
            print(f"Live: отсев не ответил — {type(exc).__name__}: {exc}"[:300], file=sys.stderr)
            return found
        spend("срочное фильтр", usage)
        usd += usage["usd"]
        no = {}
        for a in answer.get("candidates", []):
            n = a.get("id", "")[1:]
            if n.isdigit() and int(n) < len(ask) and a.get("maybe") is False:
                no[ask[int(n)]] = a.get("reason", "")
        sure = no
    for k, reason in sure.items():
        sid, urls = found[k]
        live["asked"][sid] = now
        live["rejected"].append({"t": now, "sid": sid, "name": name_of(state, sid, urls), "level": "no", "reason": reason,
                                 "by": "haiku"})
    print((f"Live: отсев — тем {len(found)}, к Opus {len(found) - len(sure)}"
           + "".join(f"; {name_of(state, *found[k])[:50]} — {r}" for k, r in sure.items()) + f", ≈ ${usd:.4f}")[:600], file=sys.stderr)
    return [f for k, f in enumerate(found) if k not in sure]


def vote_new(state: dict, vectors: dict, again: list[tuple[str, list[str], str]], live: dict, now: str, tz, client,
             spend, old: set[str]) -> bool:
    """Один вопрос Haiku о темах again (NEW_PROMPT): повторы — в old и в rejected. False — не ответил."""
    try:
        answer, usage = stories.ask_model(client, NEW_PROMPT, new_request(state, vectors, again, live, tz), NEW_SCHEMA,
                                          "medium", NEW_MODEL)
    except Exception as exc:  # noqa: BLE001 — без фильтра решает Opus, как раньше
        print(f"Live: фильтр повторов не ответил — {type(exc).__name__}: {exc}"[:300], file=sys.stderr)
        return False
    spend("срочное фильтр", usage)
    notes = []
    for a in answer.get("themes", []):
        n = a.get("id", "")[1:]
        if n.isdigit() and int(n) < len(again) and a.get("new") is False:
            sid, urls, _ = again[int(n)]
            old.add(sid)
            name = name_of(state, sid, urls)
            live["rejected"].append({"t": now, "sid": sid, "name": name, "level": "no",
                                     "reason": f'{REPEAT}{a.get("reason", "")}'})
            notes.append(f"{name[:50]} — повтор")
    print((f"Live: фильтр повторов — тем {len(again)}, новых {sum(a[0] not in old for a in again)}"
           + (f" ({'; '.join(notes)})" if notes else "") + f", ≈ ${usage['usd']:.4f}")[:500], file=sys.stderr)
    return True


def esc(text: str) -> str:
    return html.escape(text, quote=False)


def links(state: dict, vectors: dict, urls: list[str], picks: list[dict]) -> list[str]:
    """2–3 новости для ссылок: что выбрала модель (по одной на издание), не хватает — самые типичные других сторон."""
    sides = by_side(state, vectors, urls)
    out = []
    for p in picks:
        news = sides.get(p.get("side"), [])
        if isinstance(p.get("pick"), int) and 0 <= p["pick"] < len(news):
            out.append(news[p["pick"]])
    for s in SIDES:
        if len(out) >= 2:
            break
        if s in sides and not any(state["items"][u]["section"] == s for u in out):
            out.append(sides[s][0])
    seen, kept = set(), []
    for u in out:
        if state["items"][u]["source"] not in seen:
            seen.add(state["items"][u]["source"])
            kept.append(u)
    return kept[:3]


def compose(state: dict, text: str, urls: list[str]) -> str:
    """Молния (HTML sendMessage): ⚡ факт жирным, ниже — ссылки, названия изданий через запятую, и последней строкой —
    куда идти за итогами дня (FOOTER)."""
    refs = ", ".join(f'<a href="{esc(u)}">{esc(state["items"][u]["source"])}</a>' for u in urls)
    return f"⚡ <b>{esc(text.strip())}</b>" + (f"\n\n{refs}" if refs else "") + f"\n\n{FOOTER}"


def post(state: dict, vectors: dict, now: str, tz, spend) -> None:
    """Срочное, если что-то случилось. Ошибка — в лог: сюжеты и сайт важнее."""
    try:
        _post(state, vectors, now, tz, spend)
    except Exception as exc:  # noqa: BLE001
        traceback.print_exc()
        print(f"Live: {type(exc).__name__}: {exc}"[:300], file=sys.stderr)


def send(post_: dict) -> bool:
    reply = translate.reports_api({"id": post_["id"], "text": post_["html"], "theme": post_["name"],
                                   "fact": post_["text"]}, "live")
    if reply and reply.get("ok"):
        post_["sent"] = reply.get("to", "?")
        print(f"Live: отправлено — {post_['sent']}: {post_['text'][:120]}", file=sys.stderr)
        return True
    print(f"Live: worker не принял — {reply}"[:300], file=sys.stderr)
    return False


def _post(state: dict, vectors: dict, now: str, tz, spend) -> None:
    live = state.setdefault("live", {"posts": [], "asked": {}, "rejected": [], "rejected_sent": ""})
    t = datetime.fromisoformat(now)
    old = (t - KEEP).isoformat()
    live["posts"] = [p for p in live["posts"] if p["t"] > old]
    live["rejected"] = [r for r in live["rejected"] if r["t"] > old]
    live["asked"] = {sid: a for sid, a in live["asked"].items() if a > old and sid in state["stories"]}
    # не дошло до Telegram — ещё раз, пока молния не опоздала
    for p in live["posts"]:
        if not p.get("sent") and p["t"] > (t - STALE).isoformat():
            send(p)
    rejected_list(state, live, now, tz)
    try:
        refutes(state, live, now, tz, spend)
    except Exception as exc:  # noqa: BLE001 — без проверки опровержений срочное всё равно должно идти
        traceback.print_exc()
        print(f"Live: опровержения не проверены — {type(exc).__name__}: {exc}"[:300], file=sys.stderr)
    day = local_day(now, tz)
    found = signals(state, now, live["asked"])
    if not found:
        return
    if not getattr(spend, "allowed", lambda _: True)("срочное"):  # предохранитель расходов (stories_live.spender)
        print("Срочное: остановлено предохранителем расходов", file=sys.stderr)
        return
    import anthropic

    client = anthropic.Anthropic(max_retries=translate.API_RETRIES)
    found = only_new(state, vectors, found, live, now, tz, client, spend)
    if not found:
        return
    feedback = (translate.reports_api(None, "live") or {}).get("feedback", [])
    rel = related(state, vectors, found, now)
    found = gate(state, vectors, found, live, now, tz, client, spend, feedback, rel)
    if not found:
        return
    request = stories.request(system_of(feedback), request_of(state, vectors, found, live, now, tz, rel), SCHEMA, EFFORT, MODEL)
    # без кэша: после отсева Opus спрашивают несколько раз в день, а запись в кэш на час вдвое дороже обычного входа
    request["system"] = [{"type": "text", "text": system_of(feedback)}]
    answer, usage = stories.answer_of(client.messages.create(**request), PRICE)
    spend("срочное", usage)
    night = is_night(now, tz)
    verdicts = []
    for a in answer.get("candidates", []):
        n = a.get("id", "")[1:]
        if not (n.isdigit() and int(n) < len(found)):
            continue
        sid, urls = found[int(n)]
        live["asked"][sid] = now
        level = a.get("level", "no")
        name = name_of(state, sid, urls)
        verdicts.append(f"{name[:50]} — {level}")
        lately = any(p["sid"] == sid and p["t"] > (t - SAME_THEME).isoformat() for p in live["posts"])
        go = level == "exceptional" or (level == "urgent" and not night and not lately)
        today = sum(1 for p in live["posts"] if p["day"] == day)
        if go and a.get("text", "").strip() and (today < PER_DAY or level == "exceptional"):
            chosen = links(state, vectors, urls, a.get("picks", []))
            p = {"id": f"{sid}-{t.astimezone(timezone.utc):%m%d%H%M}", "t": now, "day": day, "sid": sid, "name": name,
                 "level": level, "text": a["text"].strip(), "reason": a.get("reason", ""), "urls": chosen,
                 "related": rel.get(sid, [])}  # опровержение ищем и в похожих темах: одно событие бывает в двух
            p["html"] = compose(state, p["text"], chosen)
            live["posts"].append(p)
            send(p)
        else:
            why = (a.get("reason", "") if level == "no" else f"о теме уже писали меньше {int(SAME_THEME.total_seconds() // 3600)} ч назад"
                   if not go and lately else "ночь" if not go else f"предел {PER_DAY} в день")
            live["rejected"].append({"t": now, "sid": sid, "name": name, "level": level, "reason": why})
    print(f"Live: {len(found)} со вспышкой ({'; '.join(verdicts)}), ≈ ${usage['usd']:.3f}"[:500], file=sys.stderr)


def rejected_list(state: dict, live: dict, now: str, tz) -> None:
    """Раз в день, первой сборкой после REJECTED_AT по Белграду, — что модель сочла несрочным с прошлого списка, с
    кнопкой «надо было» у каждой темы. Одна тема — одна строка: последнее решение Opus, его время и причина. Отсевы
    фильтра (REPEAT) только считаем: 21.12 «повтор (Haiku)» закрыл в списке причины Opus, и кнопка отдала бы его модели
    как прецедент. Была молния о теме — пишем когда, чтобы тема не выглядела пропущенной."""
    local = datetime.fromisoformat(now).astimezone(tz)
    day = local.date().isoformat()
    if local.hour < REJECTED_AT or live.get("rejected_sent", "") >= day:
        return
    since = live.get("rejected_at", "")
    hhmm = lambda iso: datetime.fromisoformat(iso).astimezone(tz).strftime("%H:%M")
    last, filtered, repeats = {}, {}, {}
    for r in live["rejected"]:
        if r["t"] > since and r["reason"].startswith(REPEAT):
            filtered[r["sid"]] = r
            repeats[r["sid"]] = repeats.get(r["sid"], 0) + 1
        elif r["t"] > since:
            last[r["sid"]] = r
    # решал один фильтр (молния, а после неё одни отсевы) — показываем его причину: иначе его ошибку не увидеть
    items = sorted((filtered | last).values(), key=lambda r: r["t"])[-REJECTED_MAX:]

    def reason(r: dict) -> str:
        sent = [hhmm(p["t"]) for p in live["posts"] if p["sid"] == r["sid"] and p.get("sent") and p["t"] > since]
        notes = ([f"молния была в {', '.join(sent)}"] if sent else []) + (
            [f"повторов отсеяно: {repeats[r['sid']]}"] if repeats.get(r["sid"]) else [])
        return r["reason"] + (f" ({'; '.join(notes)})" if notes else "")

    rows = [{"id": f'{r["sid"]}-{datetime.fromisoformat(r["t"]).astimezone(timezone.utc):%m%d%H%M}', "name": r["name"],
             "reason": reason(r), "time": hhmm(r["t"])}
            for r in items]
    reply = translate.reports_api({"rejected": rows, "day": day}, "live")
    if reply and reply.get("ok"):
        live["rejected_sent"], live["rejected_at"] = day, now
        print(f"Live: список несрочного за день — {len(rows)} тем", file=sys.stderr)


def watched(state: dict, live: dict, now: str) -> list[tuple[dict, list[str]]]:
    """Посты, которые пора проверить на опровержение: (пост, новости его темы и похожих тем после прошлой проверки).
    Пора — прошли очередной CHECK_AT с прошлой проверки или в новом заголовке слово опровержения (DENIAL)."""
    t = datetime.fromisoformat(now)
    out = []
    for p in live["posts"]:
        if not p.get("sent") or p.get("refute") or p["t"] <= (t - WATCH).isoformat():
            continue
        last = p.get("checked", p["t"])
        new = sorted({u for sid in [p["sid"], *p.get("related", [])] if sid in state["stories"]
                      for u in state["stories"][sid]["urls"] if last < state["items"][u]["seen"] <= now},
                     key=lambda u: state["items"][u]["seen"])
        if not new:
            continue
        sent = datetime.fromisoformat(p["t"])
        due = any(last < (sent + c).isoformat() <= now for c in CHECK_AT)
        if due or any(DENIAL.search(line(state, u)) for u in new):
            out.append((p, new))
    return out


def refute_request(state: dict, todo: list[tuple[dict, list[str]]], tz) -> tuple[str, list[list[str]]]:
    """Вход модели и, для каждого поста, новости after по номерам. Всё, что после поста: новости с прошлой проверки —
    только повод спросить, а опровергнуть могли и раньше."""
    hhmm = lambda iso: datetime.fromisoformat(iso).astimezone(tz).strftime("%d.%m %H:%M")
    posts, shown = [], []
    for k, (p, _) in enumerate(todo):
        urls = sorted({u for sid in [p["sid"], *p.get("related", [])] if sid in state["stories"]
                       for u in state["stories"][sid]["urls"] if state["items"][u]["seen"] > p["t"]},
                      key=lambda u: state["items"][u]["seen"], reverse=True)
        urls = ([u for u in urls if DENIAL.search(line(state, u))] + [u for u in urls if not DENIAL.search(line(state, u))])[:REFUTE_NEWS]
        shown.append(urls)
        posts.append({"id": f"P{k}", "text": p["text"], "at": hhmm(p["t"]),
                      "sources": [line(state, u) for u in p.get("urls", []) if u in state["items"]],
                      "after": [f'[{i}] {state["items"][u]["section"]}, {hhmm(when(state["items"][u]))} — {line(state, u)}'
                                for i, u in enumerate(urls)]})
    return json.dumps({"posts": posts}, ensure_ascii=False), shown


def fixed(state: dict, p: dict, r: dict, urls: list[str], now: str, tz) -> tuple[str, str]:
    """(новый текст поста — неверное зачёркнуто, ниже уточнение со ссылками; пост-поправка ответом на исходный —
    только для level event, иначе пусто)."""
    body, strike = esc(p["text"]), esc(r.get("strike", "").strip())
    if strike and strike in body:
        body = body.replace(strike, f"<s>{strike}</s>", 1)
    refs = ", ".join(f'<a href="{esc(u)}">{esc(state["items"][u]["source"])}</a>' for u in p.get("urls", []) if u in state["items"])
    by = ", ".join(f'<a href="{esc(u)}">{esc(state["items"][u]["source"])}</a>' for u in urls)
    note = f'<i>Уточнение {datetime.fromisoformat(now).astimezone(tz):%H:%M}: {esc(r.get("note", "").strip() or r.get("claim", ""))}</i>'
    edit = f"⚡ <b>{body}</b>" + (f"\n\n{refs}" if refs else "") + f"\n\n{note}" + (f" ({by})" if by else "") + f"\n\n{FOOTER}"
    notice = r.get("notice", "").strip() if r.get("level") == "event" else ""
    return edit, (f"⚠️ <b>Поправка: {esc(notice)}</b>" + (f"\n\n{by}" if by else "") if notice else "")


def refutes(state: dict, live: dict, now: str, tz, spend) -> None:
    """Опровергнуто ли что-то из постов: алерт с готовой правкой — в чат жалоб, решает редактор (worker, кнопки
    live:fix / live:fixpost / live:nofix). Не дошёл алерт — шлём снова следующей сборкой."""
    for p in live["posts"]:
        if p.get("refute") and not p["refute"].get("sent"):
            send_refute(p)
    todo = watched(state, live, now)
    if not todo or not getattr(spend, "allowed", lambda _: True)("опровержения"):
        return
    import anthropic

    content, shown = refute_request(state, todo, tz)
    answer, usage = stories.ask_model(anthropic.Anthropic(max_retries=translate.API_RETRIES), REFUTE_PROMPT, content,
                                      REFUTE_SCHEMA, "medium", REFUTE_MODEL)
    spend("опровержения", usage)
    for p, _ in todo:
        p["checked"] = now
    found = []
    for a in answer.get("posts", []):
        n = a.get("id", "")[1:]
        if not (a.get("refuted") and n.isdigit() and int(n) < len(todo)) or not (a.get("note") or a.get("claim")):
            continue
        p, news = todo[int(n)][0], shown[int(n)]
        seen, urls = set(), []
        for i in a.get("picks", []):
            if isinstance(i, int) and 0 <= i < len(news) and state["items"][news[i]]["source"] not in seen:
                seen.add(state["items"][news[i]]["source"])
                urls.append(news[i])
        edit, notice = fixed(state, p, a, urls[:3], now, tz)
        p["refute"] = {"t": now, "level": a.get("level", "detail"), "claim": a.get("claim", ""), "by": a.get("by", ""),
                       "edit": edit, "notice": notice}
        send_refute(p)
        found.append(f'{p["name"][:50]} — {p["refute"]["level"]}: {p["refute"]["claim"][:100]}')
    print(f"Live: опровержения — проверено постов {len(todo)}" + (f", найдено: {'; '.join(found)}" if found else ", нет")
          + f", ≈ ${usage['usd']:.3f}", file=sys.stderr)


def send_refute(p: dict) -> None:
    r = p["refute"]
    reply = translate.reports_api({"refute": {"id": p["id"], "fact": p["text"], "level": r["level"], "claim": r["claim"],
                                              "by": r["by"], "edit": r["edit"], "notice": r["notice"]}}, "live")
    if reply and reply.get("ok"):
        r["sent"] = True
        print(f"Live: алерт об опровержении — {p['text'][:80]}", file=sys.stderr)
    else:
        print(f"Live: worker не принял алерт об опровержении — {reply}"[:300], file=sys.stderr)


if __name__ == "__main__":
    from pathlib import Path
    from zoneinfo import ZoneInfo

    root = Path(__file__).parent
    state = json.loads(Path(sys.argv[1] if len(sys.argv) > 1 else root / "cache" / "stories.json").read_text("utf-8"))
    tz = ZoneInfo("Europe/Belgrade")
    end = datetime.fromisoformat(state["built"])
    t = end - timedelta(days=4)
    asked, per_day = {}, {}
    while t <= end:
        now = t.isoformat()
        for sid, urls in signals(state, now, asked):
            asked[sid] = now
            day = local_day(now, tz)
            per_day.setdefault(day, []).append(
                f'{datetime.fromisoformat(now).astimezone(tz):%H:%M} {len({state["items"][u]["source"] for u in urls}):>2} '
                f'{"🌙" if is_night(now, tz) else "  "} {name_of(state, sid, urls)[:90]}')
        t += timedelta(minutes=15)
    for day, rows in per_day.items():
        print(f"\n{day}: {len(rows)} сигналов")
        print("\n".join(rows))
    found = signals(state, (end - timedelta(hours=10)).isoformat(), {})
    if found:
        print("\nвход модели (пример):\n" + request_of(state, {}, found[:2], {"posts": []}, (end - timedelta(hours=10)).isoformat(), tz,
                                                   [{"verdict": "no", "text": "пример", "reason": "просто заявление"}])[:3000])
