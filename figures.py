"""Draw the report figures from data/summary.json into figures/*.png."""
from argparse import ArgumentParser
from pathlib import Path
import json

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.lines import Line2D
from matplotlib.patches import Patch


ROOT = Path(__file__).resolve().parent
SCENARIOS = ('stable', 'churn', 'shock')
SCENARIO_NAMES = {'stable': 'Стабильная', 'churn': 'Отказы (6%)', 'shock': 'Массовый сбой'}
ALGORITHMS = ('Pastry', 'ping-pong')
COLORS = {'Pastry': '#205B85', 'ping-pong': '#AA5024'}
LIGHT = {'Pastry': '#86ABC4', 'ping-pong': '#DDA079'}
SHADE = '#FBEEE5'
OVERVIEW = (
    ('hops', 'Среднее число хопов', 'linear', (0, 5.5), 2),
    ('latency_ms', 'Средняя задержка, мс', 'linear', (0, 50), 2),
    ('messages', 'Сообщений на поиск (лог. шкала)', 'log', (1, 10000), 0),
    ('success', 'Доля успешных поисков, %', 'linear', (90, 102), 2),
    ('state', 'Записей на узел (стабильная сеть)', 'linear', (0, 50), 1),
    ('maintenance', 'Служебных, сообщ./мин на узел', 'linear', (0, 40), 1),
)
TIMELINE = (
    ('hops', 'Среднее число хопов', (2.0, 4.6)),
    ('latency_ms', 'Средняя задержка, мс', (10, 36)),
    ('messages', 'Сообщений на поиск', (1, 10000)),
    ('success', 'Доля успешных поисков, %', (80, 100.5)),
    ('state', 'Записей на узел', (0, 50)),
    ('maintenance', 'Служебных, сообщ./мин на узел', (0, 40)),
)

plt.rcParams.update({
    'font.family': 'DejaVu Sans', 'font.size': 9, 'axes.titlesize': 10,
    'axes.edgecolor': '#475569', 'axes.spines.top': False, 'axes.spines.right': False,
    'axes.grid': True, 'grid.color': '#D6DEE5', 'grid.linewidth': 0.6, 'axes.axisbelow': True,
})


def comma(value, places):
    return f'{value:.{places}f}'.replace('.', ',')


def overview(S, path):
    fig, axes = plt.subplots(3, 2, figsize=(6.4, 7.6))
    for ax, (metric, title, scale, ylim, places) in zip(axes.flat, OVERVIEW):
        groups = ('stable',) if metric == 'state' else SCENARIOS
        for g, scenario in enumerate(groups):
            for a, algorithm in enumerate(ALGORITHMS):
                stat = S[f'{scenario}/{algorithm}'][metric]
                mean, sd = (stat['mean'], stat['sd']) if isinstance(stat, dict) else (stat, 0)
                x = g + (a - 0.5) * 0.36
                ax.bar(x, mean, 0.36, color=COLORS[algorithm], yerr=sd or None, capsize=2,
                       error_kw={'ecolor': '#1D272F', 'linewidth': 0.7})
                label_places = places if metric != 'messages' or mean >= 100 else 2
                ax.annotate(comma(mean, label_places), (x, mean + sd), xytext=(0, 2),
                            textcoords='offset points', ha='center', fontsize=7)
        ax.set_yscale(scale)
        ax.set_ylim(*ylim)
        ax.set_xticks(range(len(groups)))
        ax.set_xticklabels([SCENARIO_NAMES[s] for s in groups], fontsize=7.5)
        ax.set_title(title)
        ax.grid(axis='x', visible=False)
    handles = [Patch(color=COLORS[a], label=a) for a in ALGORITHMS]
    fig.legend(handles=handles, loc='upper center', ncol=2, frameon=False, bbox_to_anchor=(0.5, 0.955))
    fig.suptitle('Сравнение характеристик Pastry и ping-pong по сценариям', fontweight='bold')
    fig.tight_layout(rect=(0, 0, 1, 0.93))
    fig.savefig(path, dpi=200)
    plt.close(fig)


def recovery(D, path):
    events = D['recovery']
    seeds = [e['seed'] for e in events['Pastry']]
    bars = (
        ('Pastry', 'seconds', 'Pastry, −2 п.п.', COLORS['Pastry']),
        ('Pastry', 'seconds_strict', 'Pastry, −0,5 п.п.', LIGHT['Pastry']),
        ('ping-pong', 'seconds', 'ping-pong, −2 п.п.', COLORS['ping-pong']),
        ('ping-pong', 'seconds_strict', 'ping-pong, −0,5 п.п.', LIGHT['ping-pong']),
    )
    fig, ax = plt.subplots(figsize=(6.4, 3.8))
    width = 0.2
    for i, (algorithm, key, label, color) in enumerate(bars):
        xs = [j + (i - 1.5) * width for j in range(len(seeds))]
        values = [e[key] for e in events[algorithm]]
        ax.bar(xs, values, width, color=color, label=label)
        for x, value in zip(xs, values):
            ax.annotate(f'{value:.0f}', (x, value), xytext=(0, 2), textcoords='offset points',
                        ha='center', fontsize=7.5)
    ax.set_xticks(range(len(seeds)))
    ax.set_xticklabels([f'Прогон {j + 1} (seed {seed})' for j, seed in enumerate(seeds)])
    ax.set_ylim(0, 650)
    ax.set_ylabel('Время восстановления, с')
    ax.set_title('Время восстановления после массового сбоя', fontweight='bold')
    ax.legend(ncol=2, fontsize=7.5, frameon=False, loc='upper center')
    ax.grid(axis='x', visible=False)
    fig.tight_layout()
    fig.savefig(path, dpi=200)
    plt.close(fig)


def hops(D, path):
    fig, axes = plt.subplots(3, 2, figsize=(6.4, 6.6), sharey=True)
    for row, scenario in enumerate(SCENARIOS):
        for col, algorithm in enumerate(ALGORITHMS):
            ax = axes[row, col]
            counts = {int(k): v for k, v in D['histograms'][f'{scenario}/{algorithm}'].items()}
            total = sum(counts.values())
            xs = list(range(7))
            shares = [100 * counts.get(x, 0) / total for x in xs]
            ax.bar(xs, shares, 0.75, color=COLORS[algorithm])
            for x, share in zip(xs, shares):
                if share >= 0.05:
                    ax.annotate(comma(share, 1), (x, share), xytext=(0, 2), textcoords='offset points',
                                ha='center', fontsize=7)
            ax.set_title(f'{SCENARIO_NAMES[scenario]} · {algorithm}')
            ax.set_xticks(xs)
            ax.set_ylim(0, 65)
            ax.grid(axis='x', visible=False)
    for ax in axes[-1]:
        ax.set_xlabel('Число хопов')
    for ax in axes[:, 0]:
        ax.set_ylabel('Доля успешных поисков, %')
    fig.suptitle('Распределение числа хопов по успешным поискам', fontweight='bold')
    fig.tight_layout(rect=(0, 0, 1, 0.97))
    fig.savefig(path, dpi=200)
    plt.close(fig)


def timelines(D, C, path):
    fig, axes = plt.subplots(3, 2, figsize=(6.4, 7.8))
    styles = (('stable', ':'), ('churn', '--'), ('shock', '-'))
    for ax, (metric, title, ylim) in zip(axes.flat, TIMELINE):
        ax.axvspan(C['shock_start_s'] / 60, C['duration_s'] / 60, color=SHADE, linewidth=0, zorder=0)
        for algorithm in ALGORITHMS:
            for scenario, style in styles:
                sequence = D['series'][f'{scenario}/{algorithm}']
                x = [(w['window'] + 0.5) * C['window_s'] / 60 for w in sequence]
                y = [w[metric] for w in sequence]
                ax.plot(x, y, color=COLORS[algorithm], linestyle=style,
                        linewidth=0.9 if scenario == 'shock' else 0.8)
        ax.set_yscale('log' if metric == 'messages' else 'linear')
        ax.set_ylim(*ylim)
        ax.set_xlim(0, C['duration_s'] / 60)
        ax.set_xticks([0, 10, 20, 30])
        ax.set_xlabel('Время моделирования, мин')
        ax.set_title(title)
    handles = [Patch(color=COLORS[a], label=a) for a in ALGORITHMS]
    handles += [Line2D([0], [0], color='#1D272F', linestyle=style, label=SCENARIO_NAMES[scenario])
                for scenario, style in styles]
    fig.legend(handles=handles, loc='upper center', ncol=5, frameon=False, fontsize=8,
               bbox_to_anchor=(0.5, 0.955))
    fig.suptitle('Метрики Pastry и ping-pong во времени (окна по 30 с)', fontweight='bold')
    fig.tight_layout(rect=(0, 0, 1, 0.93))
    fig.savefig(path, dpi=200)
    plt.close(fig)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--data', type=Path, default=ROOT / 'data' / 'summary.json')
    parser.add_argument('--config', type=Path, default=ROOT / 'config.json')
    parser.add_argument('--output', type=Path, default=ROOT / 'figures')
    args = parser.parse_args()
    D = json.loads(args.data.read_text(encoding='utf-8'))
    C = json.loads(args.config.read_text(encoding='utf-8'))
    args.output.mkdir(parents=True, exist_ok=True)
    overview(D['summary'], args.output / 'overview.png')
    recovery(D, args.output / 'recovery.png')
    hops(D, args.output / 'hops_histogram.png')
    timelines(D, C, args.output / 'timelines.png')
    print('figures written to', args.output)
