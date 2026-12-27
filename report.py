"""Render the laboratory report from the measured summary."""
from argparse import ArgumentParser
from html import escape
from math import log10
from pathlib import Path
import json

from reportlab.graphics.shapes import Drawing, Line, PolyLine, Rect, String
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle


ROOT = Path(__file__).resolve().parent
parser = ArgumentParser(description=__doc__)
parser.add_argument('--output', type=Path, default=ROOT / 'lab2-report.pdf')
parser.add_argument('--student', help='Student name for the title page')
parser.add_argument('--group', help='Student group for the title page')
args = parser.parse_args()
D = json.loads((ROOT / 'data' / 'summary.json').read_text(encoding='utf-8'))
S = D['summary']
C = json.loads((ROOT / 'config.json').read_text(encoding='utf-8'))
SCENARIOS = ('stable', 'churn', 'shock')
ALGORITHMS = ('Pastry', 'ping-pong')
SCENARIO_NAMES = ('Стабильная', 'Отказы', 'Массовый сбой')
INK = colors.HexColor('#1D272F')
MUTED = colors.HexColor('#475569')
GRID = colors.HexColor('#D6DEE5')
BLUE = colors.HexColor('#205B85')
ORANGE = colors.HexColor('#AA5024')
LIGHT_BLUE = colors.HexColor('#86ABC4')
LIGHT_ORANGE = colors.HexColor('#DDA079')
COLORS = (BLUE, ORANGE)
LIGHT_COLORS = (LIGHT_BLUE, LIGHT_ORANGE)
FILL = colors.HexColor('#EDF3F7')
SHADE = colors.HexColor('#FBEEE5')
for name, file in [('Book', 'times.ttf'), ('Bold', 'timesbd.ttf'), ('Label', 'calibri.ttf')]:
    pdfmetrics.registerFont(TTFont(name, str(Path(r'C:\Windows\Fonts') / file)))
pdfmetrics.registerFontFamily('Book', normal='Book', bold='Bold')
styles = {
    'title': ParagraphStyle('title', fontName='Bold', fontSize=28, leading=32, spaceAfter=12, textColor=INK),
    'h1': ParagraphStyle('h1', fontName='Bold', fontSize=19, leading=22, spaceAfter=10, textColor=INK),
    'h2': ParagraphStyle('h2', fontName='Bold', fontSize=14, leading=17, spaceBefore=9, spaceAfter=6, keepWithNext=True, textColor=INK),
    'p': ParagraphStyle('p', fontName='Book', fontSize=11.6, leading=15, spaceAfter=8, textColor=INK),
    'small': ParagraphStyle('small', fontName='Book', fontSize=10.4, leading=13, spaceAfter=8, textColor=MUTED),
    'cell': ParagraphStyle('cell', fontName='Book', fontSize=10.2, leading=12, textColor=INK),
    'th': ParagraphStyle('th', fontName='Bold', fontSize=10, leading=12, textColor=INK),
}
story = []


def p(text, style='p'):
    story.append(Paragraph(text, styles[style]))


def page(title):
    story.append(PageBreak())
    p(title, 'h1')


def table(headers, rows, widths):
    data = [[Paragraph(v, styles['th']) for v in headers]]
    data += [[Paragraph(str(v), styles['cell']) for v in row] for row in rows]
    obj = Table(data, colWidths=widths, repeatRows=1, hAlign='LEFT')
    obj.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, 0), FILL), ('LINEBELOW', (0, 0), (-1, 0), 0.6, GRID),
        ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white, colors.HexColor('#F7F9FA')]),
        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'), ('TOPPADDING', (0, 0), (-1, -1), 5),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 5), ('LINEBELOW', (0, -1), (-1, -1), 0.5, GRID),
    ]))
    story.extend([obj, Spacer(1, 8)])


def num(value, places=2):
    return f'{value:.{places}f}'.replace('.', ',')


def label(d, x, y, text, *, size=9, color=MUTED, anchor='start'):
    d.add(String(x, y, str(text), fontName='Label', fontSize=size, fillColor=color, textAnchor=anchor))


def frame(d, x, y, w, h, ticks, transform):
    for value, name in ticks:
        screen_y = y + h * transform(value)
        d.add(Line(x, screen_y, x + w, screen_y, strokeColor=GRID, strokeWidth=.45))
        label(d, x - 5, screen_y - 3, name, size=8, anchor='end')
    d.add(Line(x, y, x + w, y, strokeColor=MUTED, strokeWidth=.6))


def overview():
    specs = [
        ('hops', 'Среднее число хопов', [0, 1, 2, 3, 4, 5], False),
        ('latency_ms', 'Средняя задержка, мс', [0, 10, 20, 30, 40], False),
        ('messages', 'Среднее число сообщений', [1, 10, 100, 1000, 10000], True),
        ('success', 'Успешные запросы, %', [0, 25, 50, 75, 100], False),
        ('state', 'Записи на узел в стабильной сети', [0, 15, 30, 45, 60], False),
        ('maintenance', 'Служебные сообщения на узел в минуту', [0, 10, 20, 30, 40], False),
    ]
    d = Drawing(472, 449)
    for index, (metric, title, values, logarithmic) in enumerate(specs):
        x, y, w, h = 39 + (index % 2) * 234, 44 + (2 - index // 2) * 138, 187, 94
        top = values[-1]
        if logarithmic:
            transform = lambda v: log10(max(1, v)) / log10(top)
        else:
            transform = lambda v: v / top
        label(d, x, y + h + 8, title, color=INK, size=10)
        frame(d, x, y, w, h, [(v, str(v)) for v in values], transform)
        group_names = ('Стабильная',) if metric == 'state' else ('Стаб.', 'Отказы', 'Масс. сбой')
        segment = w / len(group_names)
        for g, group in enumerate(group_names):
            mid = x + (g + .5) * segment
            width = 17 if len(group_names) > 1 else 28
            label(d, mid, y - 15, group, anchor='middle', size=8)
            for a, algo in enumerate(ALGORITHMS):
                raw = S[f'{SCENARIOS[g]}/{algo}'][metric]
                value = raw['mean'] if isinstance(raw, dict) else raw
                bx = mid + (-width - 1 if a == 0 else 1)
                bh = h * transform(value)
                if bh:
                    d.add(Rect(bx, y, width, bh, strokeWidth=0, fillColor=COLORS[a]))
                elif not value:
                    label(d, bx + width / 2, y + 2, '0', anchor='middle', size=8, color=COLORS[a])
    return d


def histogram():
    d = Drawing(472, 458)
    for row, scenario in enumerate(SCENARIOS):
        for col, algo in enumerate(ALGORITHMS):
            x, y, w, h = 35 + col * 239, 55 + (2 - row) * 135, 192, 90
            raw = {int(k): v for k, v in D['histograms'][f'{scenario}/{algo}'].items()}
            bins = [[n] for n in range(7)]
            step, top = 1, 65
            transform = lambda v: v / top
            label(d, x, y + h + 8, f'{SCENARIO_NAMES[row]} · {algo}', color=INK, size=10)
            frame(d, x, y, w, h, [(n, f'{n}%') for n in range(0, 61, 20)], transform)
            segment = w / len(bins)
            for idx, bucket in enumerate(bins):
                value = 100 * sum(raw.get(n, 0) for n in bucket) / sum(raw.values())
                d.add(Rect(x + idx * segment + 1, y, segment - 2, h * transform(value), strokeWidth=0, fillColor=COLORS[col]))
                label(d, x + idx * segment + segment / 2, y - 13, idx * step, size=8, anchor='middle')
            label(d, x + w / 2, y - 26, 'Число хопов', size=8, anchor='middle')
    return d


def timelines():
    specs = [
        ('hops', 'Хопы', [0, 1, 2, 3, 4, 5], False),
        ('latency_ms', 'Задержка, мс', [0, 10, 20, 30, 40, 50], False),
        ('messages', 'Сообщения на поиск', [1, 10, 100, 1000, 5000], True),
        ('success', 'Успешные запросы, %', [80, 85, 90, 95, 100], False),
        ('state', 'Записи на узел', [0, 15, 30, 45, 60], False),
        ('maintenance', 'Служебные сообщения на узел в минуту', [0, 10, 20, 30, 40], False),
    ]
    d = Drawing(472, 445)
    for index, (metric, title, values, logarithmic) in enumerate(specs):
        x, y, w, h = 39 + (index % 2) * 235, 40 + (2 - index // 2) * 137, 186, 98
        low, top = values[0], values[-1]
        if logarithmic:
            transform = lambda v: log10(max(low, min(top, v)) / low) / log10(top / low)
        else:
            transform = lambda v: (max(low, min(top, v)) - low) / (top - low)
        shock_x = C['shock_start_s'] / C['duration_s']
        d.add(Rect(x + w * shock_x, y, w * (1 - shock_x), h, fillColor=SHADE, strokeWidth=0))
        frame(d, x, y, w, h, [(v, str(v)) for v in values], transform)
        label(d, x, y + h + 8, title, color=INK, size=10)
        if metric in ('hops', 'latency_ms', 'messages', 'success', 'state'):
            for algo in ALGORITHMS:
                baseline = S[f'stable/{algo}'][metric]['mean']
                level = y + h * transform(baseline)
                d.add(Line(x, level, x + w, level, strokeColor=COLORS[ALGORITHMS.index(algo)], strokeWidth=.45, strokeDashArray=[1, 3]))
        for scenario, dash in [('churn', [3, 2]), ('shock', None)]:
            for algo, color in zip(ALGORITHMS, COLORS):
                points = []
                seq = D['series'][f'{scenario}/{algo}']
                for pos, index_value in enumerate(seq):
                    points.extend((x + w * (pos + .5) / len(seq), y + h * transform(index_value[metric])))
                d.add(PolyLine(points, strokeColor=color, strokeWidth=1 if dash is None else .75, strokeDashArray=dash))
        for minute in (0, 10, 20, 30):
            label(d, x + w * minute / 30, y - 13, minute, anchor='middle', size=8)
    return d


def recovery_chart():
    d = Drawing(472, 165)
    x, y, w, h = 45, 28, 395, 108
    top = 600
    step = w / len(C['seeds'])
    frame(d, x, y, w, h, [(v, str(v)) for v in (0, 120, 240, 360, 480, 600)], lambda v: v / top)
    label(d, x, y + h + 12, 'Время до подтверждения восстановления, с (тёмный: −2 п.п., светлый: −0,5 п.п.)', color=INK, size=9.5)
    bars = (
        ('Pastry', 'seconds', BLUE),
        ('Pastry', 'seconds_strict', LIGHT_BLUE),
        ('ping-pong', 'seconds', ORANGE),
        ('ping-pong', 'seconds_strict', LIGHT_ORANGE),
    )
    bar_w = 18
    for col, seed in enumerate(C['seeds']):
        mid = x + (col + .5) * step
        label(d, mid, y - 14, seed, anchor='middle')
        for idx, (algo, key, fill) in enumerate(bars):
            v = D['recovery'][algo][col][key]
            bx = mid + (idx - 2) * (bar_w + 2) + 1
            if v is not None:
                if v > 0:
                    d.add(Rect(bx, y, bar_w, h * min(v, top) / top, strokeWidth=0, fillColor=fill))
                label(d, bx + bar_w / 2, y + h * min(v, top) / top + 3, v, size=7.5, color=INK, anchor='middle')
            else:
                label(d, bx + bar_w / 2, y + 3, 'н/д', anchor='middle', size=7.5)
    return d


def footer(canvas, doc):
    canvas.setStrokeColor(GRID)
    canvas.line(48, 41, A4[0] - 48, 41)
    canvas.setFont('Book', 10)
    canvas.setFillColor(MUTED)
    canvas.drawString(48, 27, 'Лабораторная работа № 2')
    canvas.drawRightString(A4[0] - 48, 27, str(doc.page))


story.append(Spacer(1, 93))
p('Лабораторная работа № 2', 'h1')
p('Распределённый поиск. Сравнение Pastry и ping-pong', 'title')
p('Вариант № 3')
story.append(Spacer(1, 22))
table(('Параметр варианта', 'Значение'), [
    ('Алгоритм на основе DHT', 'Pastry'), ('Количество узлов', '1 200'),
    ('Процент отказов', '6%'), ('Поисковых запросов на алгоритм и прогон', '17 400'),
], [292, 205])
story.append(Spacer(1, 15))
if args.student:
    p(f'<b>Выполнил</b> {escape(args.student)}')
if args.group:
    p(f'<b>Группа</b> {escape(args.group)}')
p('Конфигурация, симулятор, скрипты анализа и исходные данные доступны в '
  '<link href="https://github.com/LuckyP0tat0/lab2-pastry-ping-pong" color="#205B85"><u>репозитории на GitHub</u></link>.')

page('Цель и методика')
p('Цель работы состоит в сравнении задержки, трафика, объёма состояния и устойчивости Pastry и ping-pong '
  'при одинаковой нагрузке на стабильной сети, при регулярном уходе и возвращении узлов и при массовом сбое.')
p('Алгоритмы', 'h2')
p('Pastry использует 128-битные идентификаторы, таблицу маршрутизации по шестнадцатеричным префиксам '
  'и набор ближайших по идентификатору соседей. Запрос движется к узлу с более длинным общим префиксом '
  'с ключом. В пределах диапазона листьев выбирается ближайший по числовому расстоянию узел. '
  'Запасной шаг увеличивает префикс либо сокращает расстояние при сохранении его длины. '
  'При выборе записи для ячейки таблицы предпочтение отдаётся узлу с меньшей сетевой задержкой. '
  '[Rowstron и Druschel, 2001].')
p('В модели ping-pong каждый узел знает только своих непосредственных соседей по неориентированному '
  'графу (в среднем около 7 контактов) и рассылает поисковый запрос волной с ограничением TTL = 5 и '
  'подавлением дубликатов. При обнаружении владельца ответ PONG возвращается инициатору. Для поддержания '
  'связности графа при отказах узлы асинхронно раз в 120 с в свою фазу проверяют соседей и заменяют отключившиеся связи.')
p('Сеть, ключи и нагрузка', 'h2')
p('Симулятор Python строит связный взвешенный неориентированный граф из кольца и случайных '
  'двусторонних связей. Вес ребра равен 1–4 мс. В Pastry логическое сообщение идёт по кратчайшему пути, '
  'а в ping-pong запрос передаётся непосредственно по рёбрам оверлейного графа между активными соседями.')
p('Владельцем ключа в обоих алгоритмах служит активный узел с ближайшим по числу идентификатором '
  '(динамическое назначение в DHT). Возвращающиеся узлы выполняют протокол присоединения (join), '
  'обновляя свой набор листьев и уведомляя соседей.')
p('Каждый прогон длится 30 минут. Случайные ключи и моменты запросов создаются с зернами 307, 308 и 309. '
  'Для сравниваемых алгоритмов совпадают граф, расписание активности и запросы, включая инициатора. '
  'Ожидание ответа от контакта составляет 40 мс.')

page('Сценарии и правила измерения')
table(('Сценарий', 'Условия прогона'), [
    ('1. Стабильная сеть', 'Все 1 200 узлов доступны весь прогон. Фоновый обмен служебными сообщениями поддержки активен.'),
    ('2. Сеть с отказами', 'Недоступны 72 узла (6%). Каждые 2 с четыре случайных узла возвращаются (выполняя join), а четыре доступных уходят.'),
    ('3. Массовый сбой', 'К сценарию 2 на 15-й минуте добавляется одномоментное отключение 120 доступных узлов (10%) без их возврата.'),
], [132, 365])
p('Таблица Pastry содержит до восьми листьев с каждой стороны и по одному контакту на заполненную '
  'ячейку префикса. Каждый активный узел раз в 30 с в собственной асинхронной фазе проверяет 4 контакта '
  '(ближайшие листья слева и справа, случайный лист и случайную запись таблицы), а при потере листа '
  'запрашивает крайний живой лист для восстановления Leaf Set.')
p('Метрики', 'h2')
table(('Метрика', 'Что учитывается'), [
    ('Хопы', 'Доставленные сообщения запроса между узлами. В Pastry это пересылки по маршруту, в ping-pong это доставленные PING. Ответы и недоставленные запросы в число хопов не входят.'),
    ('Задержка и трафик', 'До получения ответа инициатором. Время включает ожидание недоступных узлов. Трафик включает отправленные запросы, ответы и попытки к недоступным узлам.'),
    ('Состояние и поддержка', 'Число уникальных контактов, включая листья и таблицу Pastry. Поддержка измеряется в служебных сообщениях на активный узел за минуту.'),
    ('Доля успеха', 'Запросы к правильному владельцу, завершённые до тайм-аута. Хопы, задержка и трафик сравниваются среди успешных поисков.'),
    ('Восстановление', 'От начала сбоя до конца второго подряд 30-секундного окна с долей успеха не ниже исходного уровня минус 2 п. п. Исходный уровень измерен за пять окон до сбоя.'),
], [132, 365])
p('Материалы прогона', 'h2')
p('Выполнено 313 200 поисков в девяти парных прогонах. Настройки находятся в config.json, симулятор '
  'в simulate.py, расчёт метрик в analyze.py, проверка чувствительности в sensitivity.py, '
  'графики PNG в figures.py. По каждому запросу сохранены время запуска, ключ, '
  'владелец, инициатор, исход, хопы, задержка и сообщения. В отдельной таблице сохранены '
  'служебный трафик и время активности узлов.')

page('Результаты измерений')
rows = []
for scenario, name in zip(SCENARIOS, SCENARIO_NAMES):
    for algo in ALGORITHMS:
        result = S[f'{scenario}/{algo}']
        cells = [f'{num(result[k]["mean"])} ± {num(result[k]["sd"])}' for k in ('hops', 'latency_ms', 'messages', 'success')]
        rows.append((name, algo, *cells, num(result['maintenance'])))
table(('Сценарий', 'Алгоритм', 'Хопы', 'Задержка, мс', 'Сообщения', 'Успех, %', 'Поддержка'), rows,
      [67, 63, 67, 88, 83, 65, 64])
p('Хопы, задержка и сообщения приведены как среднее ± выборочное стандартное отклонение по успешным '
  'запросам. Для процента успеха стандартное отклонение рассчитано по трём прогонам. Поддержка измерена '
  'в сообщениях на активный узел за минуту.', 'small')
p('Границы задержек и объём состояния', 'h2')
table(('Сценарий', 'Pastry, P95 в мс', 'ping-pong, P95 в мс'), [
    (name, S[f'{scenario}/Pastry']['latency_ms']['p95'], S[f'{scenario}/ping-pong']['latency_ms']['p95'])
    for scenario, name in zip(SCENARIOS, SCENARIO_NAMES)
], [197, 150, 150])
p(f'В стабильной сети узел Pastry хранил {num(S["stable/Pastry"]["state"]["mean"])} ± '
  f'{num(S["stable/Pastry"]["state"]["sd"])} контакта. В ping-pong каждый узел хранил только своих соседей по графу: '
  f'{num(S["stable/ping-pong"]["state"]["mean"])} ± {num(S["stable/ping-pong"]["state"]["sd"])} контакта. '
  'P95 показывает задержку, в которую уложились не менее 95% успешных запросов.')
p('Восстановление после массового сбоя', 'h2')
table(('Зерно', 'Pastry до сбоя, %', 'Pastry 1-е окно, %', 'Pastry, с (−2 / −0,5 п.п.)', 'ping-pong до сбоя, %', 'ping-pong, с (−2 / −0,5 п.п.)'), [
    (a['seed'], num(a['baseline']), num(a['first_window']),
     f'{a["seconds"]} / {a["seconds_strict"]}',
     num(b['baseline']),
     f'{b["seconds"]} / {b["seconds_strict"]}')
    for a, b in zip(D['recovery']['Pastry'], D['recovery']['ping-pong'])
], [44, 82, 86, 98, 86, 101])
p('Критерий восстановления применим к сценарию 3: в стабильном сценарии и в сценарии регулярных '
  'отказов отдельного массового события нет. 0 с у ping-pong означает, что в окне обнаружения '
  'успешность не опускалась ниже указанного порога.', 'small')

page('Сравнение метрик')
p('Pastry показан синим, ping-pong оранжевым. Логарифмическая шкала использована только для '
  'числа сообщений на поиск. Для остальных метрик шкала линейная.', 'small')
story.append(overview())
p('Рис. 1. Средние значения по трём прогонам каждого сценария.', 'small')

page('Распределение числа хопов')
p('Столбцы показывают долю успешных запросов внутри каждого сочетания алгоритма и сценария. '
  'Для обоих алгоритмов шаг равен одному хопу. Нулевой хоп соответствует '
  'случаю, когда инициатор сам владел ключом.', 'small')
story.append(histogram())
p('Рис. 2. Распределение числа хопов по успешным запросам.', 'small')

page('Поведение сети во времени')
p('Каждая точка соответствует 30-секундному окну по времени запуска запроса. Синий цвет обозначает '
  'Pastry, оранжевый ping-pong. Сплошная линия относится к массовому сбою, штриховая к обычным '
  'отказам. Тонкий пунктир показывает средние значения в стабильной сети. Светлая полоса отмечает '
  'период после массового сбоя (с 15-й минуты до конца прогона), когда 10% узлов отключены навсегда. '
  'По горизонтали отложены минуты.', 'small')
story.append(timelines())
p('Рис. 3. Метрики по 30-секундным окнам. Вертикальная шкала доли успеха начинается с 80%.', 'small')

page('Обсуждение и выводы')
stable = S['stable/Pastry']
churn = S['churn/Pastry']
base = S['stable/ping-pong']
churn_base = S['churn/ping-pong']
shock = S['shock/Pastry']
shock_base = S['shock/ping-pong']
msg_ratio = round(base['messages']['mean'] / stable['messages']['mean'] / 10) * 10
p_first_lo = min(e['first_window'] for e in D['recovery']['Pastry'])
p_first_hi = max(e['first_window'] for e in D['recovery']['Pastry'])
p_rec_lo = min(e['seconds'] for e in D['recovery']['Pastry'])
p_rec_hi = max(e['seconds'] for e in D['recovery']['Pastry'])
p_strict_lo = min(e['seconds_strict'] for e in D['recovery']['Pastry'])
p_strict_hi = max(e['seconds_strict'] for e in D['recovery']['Pastry'])
pp_msg_lo = min(base['messages']['mean'], churn_base['messages']['mean'], shock_base['messages']['mean'])
pp_msg_hi = max(base['messages']['mean'], churn_base['messages']['mean'], shock_base['messages']['mean'])
p_maint_lo = stable['maintenance']
p_maint_hi = max(churn['maintenance'], shock['maintenance'])
p(f'В стабильной сети Pastry выполнил 100% запросов за {num(stable["hops"]["mean"])} хопа (теоретическая оценка '
  f'log_16(1200) ≈ 2,56) и {num(stable["latency_ms"]["mean"])} мс, затратив всего {num(stable["messages"]["mean"])} '
  f'сообщения на поиск. Неструктурированный ping-pong по графу (TTL = 5) выполнил {num(base["success"]["mean"])}% '
  f'запросов за {num(base["hops"]["mean"])} хопа и {num(base["latency_ms"]["mean"])} мс, но сгенерировал в среднем '
  f'{num(base["messages"]["mean"], 0)} сообщений на один поиск — примерно в {msg_ratio} раз больше трафика, чем Pastry.')
p(f'В сценарии массового сбоя Pastry сохранил высокую долю успешных поисков ({num(shock["success"]["mean"])}%) '
  f'при {num(shock["messages"]["mean"])} сообщениях на запрос и служебном трафике {num(shock["maintenance"])} '
  f'сообщ./мин на узел. У ping-pong доля успешных поисков снизилась до {num(shock_base["success"]["mean"])}% '
  f'при {num(shock_base["messages"]["mean"], 0)} сообщениях на один успешный поиск. Причины неудач Pastry при сбое: '
  + ', '.join(f'{reason} — {count}' for reason, count in sorted(shock['failures'].items()))
  + '; у ping-pong: '
  + ', '.join(f'{reason} — {count}' for reason, count in sorted(shock_base['failures'].items())) + '.')
story.append(recovery_chart())
p('Рис. 4. Подтверждение восстановления после массового ухода узлов по трём зернам. '
  'Тёмные столбцы — порог −2 п.п., светлые — строгий порог −0,5 п.п.; Pastry показан синим, ping-pong оранжевым.', 'small')
p(f'После одномоментного отключения 120 узлов на 15-й минуте успешность Pastry в первом окне проседает до '
  f'{num(p_first_lo, 1)}–{num(p_first_hi, 1)}%, после чего асинхронный протокол стабилизации перестраивает '
  f'Leaf Set и префиксные таблицы, возвращая долю успеха к порогу −2 п.п. за {p_rec_lo}–{p_rec_hi} с '
  f'и к строгому порогу −0,5 п.п. за {p_strict_lo}–{p_strict_hi} с (включая два подтверждающих 30-секундных окна). '
  'После постоянного ухода 120 узлов активных узлов остаётся 1 008 вместо 1 128 при прежней скорости churn '
  '(4 узла каждые 2 с), поэтому среднее время активной жизни узла снижается с 9,4 до 8,4 мин.')
p(f'Итог: Pastry обеспечивает масштабируемый поиск за O(log_16 N) хопов с минимальным поисковым трафиком (~3,5–3,7 '
  f'сообщения) и высокой отказоустойчивостью ({num(shock["success"]["mean"])}%–{num(churn["success"]["mean"])}% '
  f'успеха при отказах) ценой умеренного состояния (~43 контакта) и фонового трафика стабилизации '
  f'({num(p_maint_lo, 1)}–{num(p_maint_hi, 1)} сообщ./мин). Неструктурированный ping-pong хранит лишь ~7 соседей графа, '
  f'но создаёт лавинообразный трафик ({num(pp_msg_lo, 0)}–{num(pp_msg_hi, 0)} сообщений на запрос) и заметно '
  f'теряет полноту поиска при отказах узлов (при фиксированном TTL = 5).')
p('Источники', 'h2')
p('Методичка «Лабораторная работа 2. Распределенный поиск, DHT» и таблица «ЛР2_варианты», строка 3. '
  'A. Rowstron и P. Druschel, '
  '<link href="https://www.microsoft.com/en-us/research/publication/pastry-scalable-distributed-object-location-and-routing-for-large-scale-peer-to-peer-systems/" color="#205B85"><u>Pastry</u></link>, Middleware 2001.', 'small')

doc = SimpleDocTemplate(str(args.output), title='Лабораторная работа № 2. Pastry и ping-pong',
                        author=args.student or '', pagesize=A4,
                        leftMargin=49, rightMargin=49, topMargin=46, bottomMargin=53)
doc.build(story, onFirstPage=footer, onLaterPages=footer)
