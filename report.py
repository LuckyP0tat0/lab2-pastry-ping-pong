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
COLORS = (BLUE, ORANGE)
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
        ('hops', 'Среднее число хопов', [1, 10, 100, 1000], True),
        ('latency_ms', 'Средняя задержка, мс', [1, 10, 100, 1000, 10000], True),
        ('messages', 'Среднее число сообщений', [1, 10, 100, 1000, 10000], True),
        ('success', 'Успешные запросы, %', [0, 25, 50, 75, 100], False),
        ('state', 'Записи на узел в стабильной сети', [1, 10, 100, 1000, 10000], True),
        ('maintenance', 'Служебные сообщения на узел в минуту', [0, 2, 4, 6, 8], False),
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
            if col == 0:
                bins = [[n] for n in range(7)]
                step, top = 1, 65
            else:
                bins = [range(i, i + 100) for i in range(0, 1200, 100)]
                step, top = 100, 15
            transform = lambda v: v / top
            label(d, x, y + h + 8, f'{SCENARIO_NAMES[row]} · {algo}', color=INK, size=10)
            frame(d, x, y, w, h, [(n, f'{n}%') for n in (range(0, 61, 20) if col == 0 else (0, 5, 10, 15))], transform)
            segment = w / len(bins)
            for idx, bucket in enumerate(bins):
                value = 100 * sum(raw.get(n, 0) for n in bucket) / sum(raw.values())
                d.add(Rect(x + idx * segment + 1, y, segment - 2, h * transform(value), strokeWidth=0, fillColor=COLORS[col]))
                if col == 0 or idx % 3 == 0:
                    label(d, x + idx * segment + segment / 2, y - 13, idx * step, size=8, anchor='middle')
            label(d, x + w / 2, y - 26, 'Число хопов' if col == 0 else 'Нижняя граница интервала хопов', size=8, anchor='middle')
    return d


def timelines():
    specs = [
        ('hops', 'Хопы', [1, 10, 100, 1000], True),
        ('latency_ms', 'Задержка, мс', [10, 100, 1000, 10000, 20000], True),
        ('messages', 'Сообщения на поиск', [1, 10, 100, 1000, 2000], True),
        ('success', 'Успешные запросы, %', [80, 85, 90, 95, 100], False),
        ('state', 'Записи на узел', [10, 100, 1000, 2000], True),
        ('maintenance', 'Служебные сообщения на узел в минуту', [0, 2, 4, 6, 8, 10], False),
    ]
    d = Drawing(472, 445)
    for index, (metric, title, values, logarithmic) in enumerate(specs):
        x, y, w, h = 39 + (index % 2) * 235, 40 + (2 - index // 2) * 137, 186, 98
        low, top = values[0], values[-1]
        if logarithmic:
            transform = lambda v: log10(max(low, min(top, v)) / low) / log10(top / low)
        else:
            transform = lambda v: (max(low, min(top, v)) - low) / (top - low)
        d.add(Rect(x + w * .5, y, w * C['shock_duration_s'] / C['duration_s'], h, fillColor=SHADE, strokeWidth=0))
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
    d = Drawing(472, 157)
    x, y, w, h = 45, 28, 395, 106
    step = w / len(C['seeds'])
    frame(d, x, y, w, h, [(v, str(v)) for v in (0, 60, 120, 180, 240, 300)], lambda v: v / 300)
    label(d, x, y + h + 8, 'Время до подтверждения восстановления, с', color=INK, size=10)
    for col, seed in enumerate(C['seeds']):
        mid = x + (col + .5) * step
        label(d, mid, y - 14, seed, anchor='middle')
        for idx, algo in enumerate(ALGORITHMS):
            v = D['recovery'][algo][col]['seconds']
            bx = mid + (-32 if idx == 0 else 2)
            if v is not None:
                d.add(Rect(bx, y, 29, h * v / 300, strokeWidth=0, fillColor=COLORS[idx]))
                label(d, bx + 14.5, y + h * v / 300 + 3, v, size=8, color=INK, anchor='middle')
            else:
                label(d, bx + 15, y + 3, 'н/д', anchor='middle', size=8)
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
p('Локальный Git-репозиторий, конфигурация и исходные данные доступны в '
  '<link href="file:lab2-repository.zip" color="#205B85"><u>архиве lab2-repository.zip</u></link>. '
  'Архив и отчёт хранятся рядом.')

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
p('В модели ping-pong инициатор последовательно опрашивает известные адреса в порядке, который '
  'задаёт случайное начало и взаимно простой с числом узлов шаг. Каждый доступный адрес возвращает '
  'ответ, а поиск завершается при получении ответа от владельца. Адреса всех узлов заранее известны, '
  'поэтому служебный обмен для такого списка отсутствует. В методичке ping-pong назван базовым '
  'алгоритмом. Порядок обхода задан для этого эксперимента.')
p('Сеть, ключи и нагрузка', 'h2')
p('Симулятор Python строит связный взвешенный неориентированный граф из кольца и случайных '
  'двусторонних связей. Вес ребра равен 1–4 мс. Логическое сообщение идёт по кратчайшему пути. '
  'Граф представляет транспорт, а отказы действуют на конечные узлы поиска. Пропускная способность, '
  'очереди и потери на рёбрах в модель не входят.')
p('Владельцем ключа в обоих алгоритмах служит узел с ближайшим идентификатором в полном наборе. '
  'Ключ хранится у одного владельца, назначение не меняется при отказах. Узлы после возвращения '
  'сохраняют свой идентификатор. Владелец и ключ не подсказывают маршрутизатору следующий шаг.')
p('Каждый прогон длится 30 минут. Случайные ключи и моменты запросов создаются с зернами 307, 308 и 309. '
  'Для сравниваемых алгоритмов совпадают граф, расписание активности и запросы, включая инициатора. '
  'Максимальное ожидание ответа от контакта составляет 40 мс, тайм-аут поиска составляет 25 с.')

page('Сценарии и правила измерения')
table(('Сценарий', 'Условия прогона'), [
    ('1. Стабильная сеть', 'Все 1 200 узлов доступны весь прогон. Начальные таблицы Pastry заполнены, и дальнейших обменов для их поддержки нет.'),
    ('2. Сеть с отказами', 'Недоступны 72 узла. Каждые 2 с четыре случайных узла возвращаются, а четыре доступных уходят. Среднее время в активном состоянии составляет около 564 с.'),
    ('3. Массовый сбой', 'К сценарию 2 на 15-й минуте добавляется отключение 72 доступных узлов. Через 90 с это дополнительное ограничение снимается. Обычная смена доступности продолжается.'),
], [132, 365])
p('Таблица Pastry содержит до восьми листьев с каждой стороны и по одному контакту на заполненную '
  'ячейку префикса. При отказах каждые 30 с активный узел опрашивает до двух известных контактов '
  'из разных частей таблицы. Ответ приносит список контактов соседа. Просроченная проверенная '
  'запись удаляется, возвращающийся узел сохраняет ранее известные контакты. Инициализация таблиц '
  'выполняется до измерения, а обмен таблицами в ходе прогона моделируется синхронными раундами.')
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
  'в simulate.py, расчёт метрик в analyze.py. По каждому запросу сохранены время запуска, ключ, '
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
  f'{num(S["stable/Pastry"]["state"]["sd"])} контакта. В ping-pong каждый узел хранил 1 199 адресов. '
  'P95 показывает задержку, в которую уложились не менее 95% успешных запросов.')
p('Восстановление после массового сбоя', 'h2')
table(('Зерно', 'Pastry до сбоя, %', 'Pastry, с', 'ping-pong до сбоя, %', 'ping-pong, с'), [
    (a['seed'], num(a['baseline']), a['seconds'], num(b['baseline']), b['seconds'])
    for a, b in zip(D['recovery']['Pastry'], D['recovery']['ping-pong'])
], [52, 124, 81, 148, 92])
p('Критерий восстановления применим к сценарию 3: в стабильном сценарии и в сценарии регулярных '
  'отказов отдельного массового события нет.', 'small')

page('Сравнение метрик')
p('Pastry показан синим, ping-pong оранжевым. Для хопов, задержки, сообщений поиска и размера '
  'таблицы использована логарифмическая шкала. Для доли успеха и служебного трафика шкала линейная.', 'small')
story.append(overview())
p('Рис. 1. Средние значения по трём прогонам каждого сценария.', 'small')

page('Распределение числа хопов')
p('Столбцы показывают долю успешных запросов внутри каждого сочетания алгоритма и сценария. '
  'Для Pastry используется шаг в один хоп, для ping-pong шаг в сто хопов. Нулевой хоп соответствует '
  'случаю, когда инициатор сам владел ключом.', 'small')
story.append(histogram())
p('Рис. 2. Распределение числа хопов по успешным запросам.', 'small')

page('Поведение сети во времени')
p('Каждая точка соответствует 30-секундному окну по времени запуска запроса. Синий цвет обозначает '
  'Pastry, оранжевый ping-pong. Сплошная линия относится к массовому сбою, штриховая к обычным '
  'отказам. Тонкий пунктир показывает средние значения в стабильной сети. Светлая полоса охватывает '
  '90 секунд дополнительного отключения. По горизонтали отложены минуты.', 'small')
story.append(timelines())
p('Рис. 3. Метрики по 30-секундным окнам. Вертикальная шкала доли успеха начинается с 80%.', 'small')

page('Обсуждение и выводы')
stable = S['stable/Pastry']
base = S['stable/ping-pong']
shock = S['shock/Pastry']
shock_base = S['shock/ping-pong']
p(f'В стабильной сети оба алгоритма выполнили все запросы. Pastry в среднем доставлял запрос за '
  f'{num(stable["hops"]["mean"])} хопа и получал ответ за {num(stable["latency_ms"]["mean"])} мс. '
  f'У ping-pong эти значения составили {num(base["hops"]["mean"])} хопа и '
  f'{num(base["latency_ms"]["mean"] / 1000)} с. Последовательный обход в среднем проверял около '
  'половины списка, а переходы Pastry быстро сужали область поиска по префиксу.')
p(f'В сценарии массового сбоя Pastry потратил в среднем {num(shock["messages"]["mean"])} сообщения '
  f'на успешный поиск и завершил {num(shock["success"]["mean"])}% запросов. Ping-pong потратил '
  f'{num(shock_base["messages"]["mean"])} сообщения и завершил {num(shock_base["success"]["mean"])}%. '
  f'Среди неудачных поисков Pastry владелец уже был недоступен при старте в '
  f'{shock["failures"]["owner_offline_at_start"]} случаях. Ещё в '
  f'{shock["failures"]["owner_online_at_start"]} случаях владелец был доступен в момент старта. '
  'Этот показатель сам по себе не определяет причину сбоя. Среди возможных причин есть устаревшие '
  'контакты, отсутствие допустимого следующего шага и уход узла в ходе запроса.')
story.append(recovery_chart())
p('Рис. 4. Подтверждение восстановления после массового ухода узлов по трём зернам. '
  'Pastry показан синим, ping-pong оранжевым.', 'small')
p('Значения 180–270 с у Pastry и 150–210 с у ping-pong включают задержку подтверждения в двух '
  'последовательных окнах. Фиксированный владелец ключа, единственная копия данных и отключение '
  'на 90 с влияют на результат. Измеренное время характеризует также возврат владельцев, поэтому '
  'его нельзя приписать только восстановлению маршрутов.')
p('В этой модели Pastry снижает задержку, размер таблиц и трафик поиска. Ping-pong использует '
  'полный список адресов, передаёт больше сообщений, но сохраняет более высокую долю успеха при отказах. '
  'Сравнение относится к заданному способу опроса и упрощённой модели Pastry, где нет репликации, '
  'сетевых очередей и полноценной процедуры присоединения нового узла.')
p('Источники', 'h2')
p('Методичка «Лабораторная работа 2. Распределенный поиск, DHT» и таблица «ЛР2_варианты», строка 3. '
  'A. Rowstron и P. Druschel, '
  '<link href="https://www.microsoft.com/en-us/research/publication/pastry-scalable-distributed-object-location-and-routing-for-large-scale-peer-to-peer-systems/" color="#205B85"><u>Pastry</u></link>, Middleware 2001.', 'small')

doc = SimpleDocTemplate(str(args.output), title='Лабораторная работа № 2. Pastry и ping-pong',
                        author=args.student or '', pagesize=A4,
                        leftMargin=49, rightMargin=49, topMargin=46, bottomMargin=53)
doc.build(story, onFirstPage=footer, onLaterPages=footer)
