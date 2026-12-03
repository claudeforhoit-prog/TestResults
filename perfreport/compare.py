"""비교 리포트: 고른 케이스들을 지표마다 그래프 1장으로 비교한다 (주간 보고 형식).

지표마다 값과 그래프 형식을 정한다.
  - 막대: 케이스마다 막대(대상 VM 이 여러 대면 VM 마다 막대). 값 = 평균 · 최대 · 평균과 최대. 가로축 = 케이스 순서
  - 누적 막대: phase 소요 시간. 케이스마다 막대 1개에 단계를 실행 순서로 쌓는다
  - 꺾은선: 시계열. 가로축 = 경과 시간, 케이스 · VM 마다 선 1개
색: 케이스마다 색 계열(palette.py) 하나, 그 케이스의 VM 은 계열의 색을 순서대로 받는다.
대상 VM: 지표마다 '포함할 VM'(이름에 그 글자가 든 VM, 쉼표로 여러 개, 빈 값 = 전부).
기준선: 리포트마다 여러 개를 고를 수 있다(없을 수 있다). TAT 막대에는 기준선 TAT 점선만 긋고, Degradation 은 전용 항목(막대 또는 표)으로 싣는다.
"""
import os
import re
import textwrap

from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.shared import Cm

from . import analyze, docx_base, jobs as jobs_mod, palette as P, report_case as RC, report_docx as D

TAT, PHASE, CONC = 'TAT', 'phase 소요 시간', '동시 실행 잡 elapsed'
DEG = 'Degradation'                  # 기준선 대비 TAT Degradation (%): 막대(기준선마다 1장 또는 한 장에 나란히) 또는 표
SUMMARY = '요약 표'
JOB_ITEMS = (TAT, DEG, PHASE, CONC)
STATS = {'mean': '평균', 'min': '최소', 'max': '최대'}
JOB_STAT = 'jobs'                    # 요약 표: 잡별 값(TAT 는 잡마다의 elapsed, phase 는 잡마다의 단계 합계)
JOB_STAT_ITEMS = (TAT, PHASE)
VALUES = {'mean': '평균', 'max': '최대', 'mean_max': '평균과 최대', 'series': '시계열'}
CHARTS = {'bar': '막대', 'stack': '누적 막대', 'line': '꺾은선', 'table': '표',
          'bar_base': '막대 (기준선마다 1장)', 'bar_group': '막대 (기준선 나란히)'}
plt, mticker = RC.plt, RC.matplotlib.ticker


def file_title(title):
    """제목을 파일 이름으로: 파일 이름에 쓸 수 없는 글자만 바꾼다."""
    return re.sub(r'[\\/:*?"<>|]+', '_', str(title)).strip(' .') or 'compare'


def default_item(metric):
    """지표를 처음 넣을 때의 값과 그래프 형식."""
    if metric == SUMMARY:
        return {'metric': SUMMARY, 'value': 'mean', 'chart': 'table', 'vms': '', 'items': [TAT, PHASE], 'stats': ['mean', 'min', 'max'],
                'item_stats': {}, 'orient': 'case_rows', 'baseline': '', 'phase_split': False}
    if metric == PHASE:
        return {'metric': metric, 'value': 'mean', 'chart': 'stack', 'vms': ''}
    if metric == DEG:                # baselines: 쓸 기준선 이름(리포트 기준선 가운데). 비우면 리포트 기준선 전부
        return {'metric': metric, 'value': 'mean', 'chart': 'bar_base', 'vms': '', 'baselines': []}
    return {'metric': metric, 'value': 'mean', 'chart': 'bar', 'vms': ''}


def chart_choices(metric):
    """지표마다 고를 수 있는 그래프 형식(CHARTS 의 키)."""
    if metric == SUMMARY:
        return ['table']
    if metric == PHASE:
        return ['stack', 'table']
    if metric == TAT:
        return ['bar', 'table']
    if metric == CONC:
        return ['bar']
    if metric == DEG:
        return ['bar_base', 'bar_group', 'table']
    return ['bar', 'line', 'table']


def normalize(item):
    """값과 그래프 형식의 짝을 맞춘다. phase 는 누적 막대 또는 표, TAT 는 막대 또는 표, 꺾은선은 시계열, 표는 평균 · 최소 · 최대.
    요약 표는 항목마다 통계(item_stats)를 따로 갖는다. 정하지 않은 항목은 stats 를 쓴다."""
    it = dict(default_item(item.get('metric', '')), **item)
    if it['metric'] == SUMMARY:
        it['chart'], it['value'] = 'table', 'mean'
        it['stats'] = [x for x in STATS if x in (it.get('stats') or [])] or ['mean']
        it['orient'] = it['orient'] if it.get('orient') in ('case_rows', 'item_rows') else 'case_rows'
        it['items'] = [x for x in dict.fromkeys(it.get('items') or []) if x and x not in (SUMMARY, CONC, DEG)]
        old = it.get('item_stats') or {}
        it['item_stats'] = {k: ([x for x in list(STATS) + [JOB_STAT] if x in (old.get(k) or []) and (x != JOB_STAT or k in JOB_STAT_ITEMS)]
                                or list(it['stats'])) for k in it['items']}
        # 기준선 이름 목록(여러 개). 이전 판의 양식은 baseline 에 이름 하나만 있다
        names = it.get('baselines') if isinstance(it.get('baselines'), (list, tuple)) else ([it.get('baseline')] if it.get('baseline') else [])
        it['baselines'] = [str(x) for x in dict.fromkeys(names) if x]
        it['baseline'] = it['baselines'][0] if it['baselines'] else ''
        it.pop('diff', None)
        return it
    if it['metric'] == DEG:
        it['baselines'] = [str(x) for x in dict.fromkeys(it.get('baselines') or []) if x]
    ok = chart_choices(it['metric'])
    if it['chart'] not in ok:
        it['chart'] = ok[0]
    if it['chart'] == 'line' or (it['value'] == 'series' and 'line' in ok):
        it['chart'], it['value'] = 'line', 'series'
    elif it['chart'] in ('table', 'stack') or it['metric'] in (TAT, CONC, DEG):
        it['value'] = 'mean'
    elif it['value'] == 'series':
        it['value'] = 'mean'
    return it


def vm_tokens(text):
    return [t.strip().lower() for t in re.split(r'[;,]', str(text or '')) if t.strip()]


def vm_match(name, tokens):
    """포함할 VM: 낱말이 이름에 들어 있으면 맞다. 낱말이 없으면 전부."""
    n = str(name).lower()
    return not tokens or any(t.strip('*') in n for t in tokens)


def validate(spec, known_cases=None):
    """빠진 설정 목록(글). 비어 있으면 만들 수 있다."""
    out = []
    cs = spec.get('cases') or []
    if len(cs) < 2:
        out.append(f'비교할 케이스를 2건 이상 고르십시오. (지금 {len(cs)}건)')
    if known_cases is not None:
        gone = [c['id'] for c in cs if c['id'] not in set(known_cases)]
        if gone:
            out.append('케이스 정보 파일에 없는 케이스: ' + ', '.join(gone))
    if not spec.get('metrics'):
        out.append('넣을 지표를 하나 이상 고르십시오.')
    for m in spec.get('metrics') or []:
        if m.get('metric') == SUMMARY and not normalize(m)['items']:
            out.append('요약 표에 넣을 항목(TAT, phase, 지표)을 하나 이상 고르십시오. (넣을 지표 목록에서 요약 표를 두 번 누름)')
    if not (spec.get('word') or spec.get('html')):
        out.append('출력(Word, HTML)을 하나 이상 체크하십시오.')
    for b in base_list(spec.get('baselines') if spec.get('baselines') is not None else spec.get('baseline'), valid=False):
        if b.get('has_data'):                             # 대표 케이스 데이터가 있는 기준선은 TAT 를 그 데이터에서 계산한다
            continue
        try:
            if float(b.get('value') or 0) <= 0:
                raise ValueError
        except (TypeError, ValueError):
            out.append(f'리포트 기준선 {b.get("name", "")} 의 TAT 가 비어 있습니다.')
    return out


def _short(name):
    return str(name).strip().lower().split('.')[0]


def assign_vm_colors(sel, df):
    """비교 리포트의 VM 색 자동 배정 (사용자 지시 2026-12-03). 케이스마다 c['vm_colors'] = {VM 짧은 이름: 색} 을 넣는다.
    - 같은 색 계열을 쓰는 케이스끼리 색이 겹치지 않게, 계열의 색을 이어서 준다.
    - 역할별로 묶는다: TAT 측정 VM(MAIN, BM)이 먼저, 동시 실행 잡 VM(SUB)이 다음, 역할이 없는 VM 이 마지막.
      같은 역할 안에서는 케이스 순서, 그다음 VM 이름 순서. 예(케이스 2개, 각각 MAIN vm01 · SUB vm02):
      첫 케이스 vm01 = 1번 색, 둘째 케이스 vm01 = 2번, 첫 케이스 vm02 = 3번, 둘째 케이스 vm02 = 4번.
    - 색 지정 창에서 VM 색을 직접 고른 케이스(c['picked'])는 고른 색을 VM 이름 순서대로 그대로 쓴다."""
    from . import runwin
    groups = {}
    for c in sel:
        ents = set(df.loc[df['case'] == c['id'], 'entity'].astype(str)) if len(df) else set()
        jobs = c['case'].get('jobs') or {}
        ents |= {h for m in jobs.get('mains') or [] for h in m.get('hosts') or []} | {g.get('host') for g in jobs.get('conc') or [] if g.get('host')}
        vms = sorted(ents, key=RC._natural)
        c['vm_colors'] = {}
        if c.get('picked'):
            for i, e in enumerate(vms):
                c['vm_colors'][_short(e)] = c['colors'][i % len(c['colors'])]
            continue
        roles = c['case'].get('roles') or []
        rank = lambda e, roles=roles: {'MAIN': 0, 'BM': 0, 'SUB': 1}.get(runwin.role_of(e, roles), 2)      # roles 를 케이스마다 고정한다
        groups.setdefault(tuple(c['colors']), []).append((c, vms, rank))
    for cols, members in groups.items():
        k = 0
        for r in (0, 1, 2):
            for c, vms, rank in members:
                for e in vms:
                    if rank(e) == r:
                        c['vm_colors'][_short(e)] = cols[k % len(cols)]
                        k += 1


def vm_color(c, entity, index=0):
    """케이스 c 의 VM 색. 배정된 색이 없으면(이름을 모르는 막대 등) 계열의 index 번째 색."""
    return (c.get('vm_colors') or {}).get(_short(entity)) or c['colors'][index % len(c['colors'])]


def case_tat(case):
    """케이스의 TAT 글: TAT 측정 잡의 잡 elapsed 평균. TAT 측정 VM 이 여러 대면 VM 별 TAT 의 평균(기준선 대표 케이스 TAT 와 같은 방식). 없으면 빈 글."""
    ts = [float(m['tat']) for m in ((case.get('jobs') or {}).get('mains') or [])]
    return f'{sum(ts) / len(ts):,.2f}' if ts else ''


def base_list(v, valid=True):
    """기준선 하나(dict) 또는 여러 개(목록) → 목록. valid 면 TAT 값이 0 보다 큰 것만 남기고 value 를 숫자로 바꾼다."""
    out = []
    for b in (v if isinstance(v, (list, tuple)) else [v]):
        if not isinstance(b, dict):
            continue
        if valid:
            try:
                x = float(b.get('value') or 0)
            except (TypeError, ValueError):
                x = 0
            if x <= 0:
                continue
            b = dict(b, value=x)
        out.append(b)
    return out


def _fmt(v):
    return f'{v:,.0f}' if abs(v) >= 1000 else f'{v:,.2f}' if abs(v) < 100 else f'{v:,.1f}'


def _axes(ax, ylabel):
    ax.grid(axis='y', color=P.GRID, linewidth=0.8)
    ax.set_axisbelow(True)
    for side in ('top', 'right'):
        ax.spines[side].set_visible(False)
    ax.tick_params(colors=P.TEXT_SECONDARY, labelsize=13)
    ax.yaxis.set_major_formatter(mticker.FuncFormatter(lambda v, _: f'{v:,.0f}' if abs(v) >= 1000 else f'{v:g}'))
    ax.set_ylabel(ylabel, fontsize=14, color=P.TEXT_SECONDARY)


def _save(fig, path):
    fig.savefig(path, facecolor='white', bbox_inches='tight', pil_kwargs={'compress_level': RC.PNG_LEVEL})
    plt.close(fig)
    return path


def _short_names(names):
    """막대 아래 이름: 한 케이스 안에서 모두 같은 앞부분(호스트 이름 등)은 뺀다. 예: esx01-vm01, esx01-vm02 → vm01, vm02."""
    names = [str(x) for x in names]
    if len(names) < 2:
        return names
    pre = os.path.commonprefix(names)
    cut = max(pre.rfind('-'), pre.rfind('_'), pre.rfind('.')) + 1 or len(re.sub(r'[A-Za-z]+$', '', pre.rstrip('0123456789')))   # 구분자가 없으면 끝의 글자+숫자 묶음은 남긴다
    short = [x[cut:] for x in names]
    return short if all(short) else names


def bar_chart(path, groups, ylabel, base=None, pair=False):
    """groups: [(케이스 표시 이름, [(막대 아래 이름, 값, 색, 막대 위 덧글, 둘째 값)])]. pair 면 막대마다 평균(진한 색)과 최대(빗금)를 나란히.
    base: (값, 이름) 또는 그 목록이면 기준선마다 가로 점선(선 모양으로 구분)."""
    bases = [base] if isinstance(base, tuple) else list(base or [])
    fig, ax = plt.subplots(figsize=(14, 7.5), dpi=RC.CHART_DPI)
    nmax = max(len(g[1]) for g in groups) or 1
    slot = 0.8 / nmax
    bw = slot * (0.42 if pair else 0.8)
    top = max([v for _, bars in groups for b in bars for v in (b[1], b[4] if pair and b[4] is not None else b[1])] + [b[0] for b in bases]) or 1.0
    xt, xl = [], []
    # 가로축 글자 겹침 방지: 막대 아래 이름(VM)은 한 칸에 들어가지 않으면 기울이고, 케이스 이름은 칸 폭에 맞춰 줄을 바꾼다
    short = [_short_names([b[0] for b in bars]) for _, bars in groups]
    slot_in = 11.5 / max(1, len(groups)) * slot                         # 막대 한 칸의 폭(인치, 그림 폭 14 in 기준)
    longest = max([len(x) for subs in short for x in subs] or [0])
    tilt = nmax > 1 and longest * 0.092 > slot_in * 0.95                # 10.5 pt 글자 1자 ≈ 0.092 in
    bw_in = 11.5 / max(1, len(groups)) * bw                             # 막대 하나의 폭(인치)
    vkw = ({'rotation': 90, 'fontsize': 10} if bw_in < 0.42 else {'fontsize': 10.5})      # 막대가 좁으면 막대 위 값을 세로로 적는다
    wrap = max(8, int(11.5 / max(1, len(groups)) / 0.115))              # 케이스 이름 한 줄 글자 수 (13 pt 1자 ≈ 0.115 in)
    for gi, (gname, bars) in enumerate(groups):
        n = len(bars)
        subs = short[gi]
        for bi, (sub, val, color, note, val2) in enumerate(bars):
            x = gi + (bi - (n - 1) / 2) * slot
            if pair:
                ax.bar(x - bw / 2, val, width=bw, color=color, zorder=3)
                ax.bar(x + bw / 2, val2, width=bw, color=color, alpha=0.45, hatch='//', edgecolor='white', zorder=3)
                ax.text(x - bw / 2, val + top * 0.012, _fmt(val), ha='center', va='bottom', color=P.TEXT_PRIMARY, **vkw)
                ax.text(x + bw / 2, val2 + top * 0.012, _fmt(val2), ha='center', va='bottom', color=P.TEXT_PRIMARY, **vkw)
            else:
                ax.bar(x, val, width=bw, color=color, zorder=3)
                ax.text(x, val + top * 0.012, _fmt(val) + (f'\n{note}' if note else ''), ha='center', va='bottom', fontsize=11.5,
                        color=P.TEXT_PRIMARY, linespacing=1.25, zorder=5,
                        bbox=({'facecolor': 'white', 'edgecolor': 'none', 'pad': 1.5} if bases else None))      # 기준선 점선이 값 글자를 지나지 않게 한다
            if sub and nmax > 1:
                if tilt:
                    ax.text(x + bw * 0.25, -top * 0.015, subs[bi][:18], ha='right', va='top', fontsize=10.5, color=P.TEXT_SECONDARY,
                            rotation=35, rotation_mode='anchor')
                else:
                    ax.text(x, -top * 0.02, subs[bi], ha='center', va='top', fontsize=10.5, color=P.TEXT_SECONDARY)
        xt.append(gi)
        xl.append(textwrap.fill(gname, wrap))
    styles = [(0, (5, 4)), (0, (1, 2)), (0, (7, 3, 1, 3)), (0, (10, 3)), (0, (3, 2, 1, 2, 1, 2))]
    placed = []                                    # 오른쪽 바깥 글의 세로 위치: 값이 가까운 기준선끼리 겹치지 않게 벌린다
    for bi, b in enumerate(sorted(bases, key=lambda x: x[0])):
        k = bases.index(b)
        ax.axhline(b[0], color=jobs_mod.COLORS['base'], linewidth=1.6, linestyle=styles[k % len(styles)], zorder=2)
        y = b[0] if not placed else max(b[0], placed[-1] + top * 0.085)
        placed.append(y)
        ax.annotate(f'기준선 {b[1]}\n{b[0]:,.2f}', xy=(1.01, b[0]), xytext=(1.01, y), xycoords=('axes fraction', 'data'),
                    textcoords=('axes fraction', 'data'), ha='left', va='center',
                    fontsize=11.5, color=P.TEXT_SECONDARY, annotation_clip=False)      # 그림 오른쪽 바깥: 막대 · 값과 겹치지 않는다
    ax.set_xticks(xt)
    ax.set_xticklabels(xl, fontsize=13)
    ax.tick_params(axis='x', pad=((16 + min(longest, 18) * 3.7) if tilt else 22) if nmax > 1 else 6, length=0)     # 기울인 이름 아래에 케이스 이름
    ax.set_xlim(-0.6, len(groups) - 0.4)
    nl = max([str(b[3] or '').count('\n') for _, bars in groups for b in bars] or [0])      # 막대 위 덧글이 여러 줄이면 위 여유를 늘린다
    ax.set_ylim(0, top * ((1.2 if not pair else (1.2 if bw_in < 0.42 else 1.13)) + 0.055 * nl))
    _axes(ax, ylabel)
    if pair:
        from matplotlib.patches import Patch
        ax.legend(handles=[Patch(facecolor='#777777', label='Mean'), Patch(facecolor='#777777', alpha=0.45, hatch='//', edgecolor='white', label='Max')],
                  loc='upper left', bbox_to_anchor=(1.01, 1.0), frameon=False, fontsize=12)
    return _save(fig, path)


def deg_chart(path, bars, title='', legend=None):
    """Degradation 막대그래프. 값이 음수(기준선보다 빠름)일 수 있어 0 선을 두고 위아래로 그린다.
    bars: [(가로축 이름, [(값, 색)])]. 한 칸에 막대가 여럿이면(기준선 나란히) legend = [(이름, 색)] 로 구분한다."""
    fig, ax = plt.subplots(figsize=(14, 7.5), dpi=RC.CHART_DPI)
    nmax = max(len(b[1]) for b in bars) or 1
    slot = 0.8 / nmax
    bw = slot * 0.85
    vals = [v for _, vs in bars for v, _ in vs]
    lo, hi = min(vals + [0.0]), max(vals + [0.0])
    span = (hi - lo) or 1.0
    wrap = max(8, int(11.5 / max(1, len(bars)) / 0.115))
    for gi, (_, vs) in enumerate(bars):
        for bi, (v, color) in enumerate(vs):
            x = gi + (bi - (len(vs) - 1) / 2) * slot
            ax.bar(x, v, width=bw, color=color, zorder=3)
            ax.text(x, v + span * (0.015 if v >= 0 else -0.015), f'{v:+.2f}', ha='center', va='bottom' if v >= 0 else 'top',
                    fontsize=11.5, color=P.TEXT_PRIMARY)
    ax.axhline(0, color=P.TEXT_SECONDARY, linewidth=1.0, zorder=4)
    ax.set_xticks(range(len(bars)))
    ax.set_xticklabels([textwrap.fill(n, wrap) for n, _ in bars], fontsize=13)
    ax.tick_params(axis='x', length=0, pad=8)
    ax.set_xlim(-0.6, len(bars) - 0.4)
    ax.set_ylim(lo - span * 0.12, hi + span * 0.12)
    _axes(ax, 'Degradation (%)')
    if title:
        ax.set_title(title, loc='left', fontsize=14, color=P.TEXT_PRIMARY, pad=12)
    if legend:
        from matplotlib.patches import Patch
        ax.legend(handles=[Patch(facecolor=c, label=n) for n, c in legend], loc='upper left', bbox_to_anchor=(1.01, 1.0), frameon=False, fontsize=12)
    return _save(fig, path)


def line_chart(path, series, ylabel, bands=None):
    """series: [(선 이름, 색, sec 값들, value 값들[, 점선 여부])]. bands: (구간들, load 끝, 전체) 면 배경에 phase 구간."""
    fig, ax = plt.subplots(figsize=(14, 7.5), dpi=RC.CHART_DPI)
    if bands:
        RC._bands(ax, *bands)
    for name, color, xs, ys, *dash in series:
        ax.plot(xs, ys, color=color, linewidth=2.0, label=name, linestyle=(0, (5, 3)) if dash and dash[0] else '-')
    ax.grid(True, color=P.GRID, linewidth=0.8)
    _axes(ax, ylabel)
    ax.xaxis.set_major_formatter(mticker.FuncFormatter(lambda v, _: f'{v:,.0f}'))
    ax.set_xlabel('Elapsed time (s)', fontsize=14, color=P.TEXT_SECONDARY)
    ax.legend(loc='upper center', bbox_to_anchor=(0.5, -0.12), ncol=min(4, max(1, len(series))), frameon=False, fontsize=12)
    fig.tight_layout()
    return _save(fig, path)


def _tail(name):
    m = re.search(r'([A-Za-z]+\d+)$', str(name))
    return m.group(1).lower() if m else str(name).lower()


def summary_values(it, sel, st):
    """요약 표의 값: ({(케이스 표시 이름, VM): {(항목, 통계): 값}}, [(항목, 통계)]). 항목마다 고른 통계(item_stats)만.
    항목: TAT(TAT 로그), phase 합계 · Load · Compute(phase 로그), 지표(잡 실행 구간 통계)."""
    toks = vm_tokens(it.get('vms'))
    out, cols = {}, []

    def put(case, vm, item, stat, v):
        if v is None:
            return
        out.setdefault((case, vm), {})[(item, stat)] = float(v)
        if (item, stat) not in cols:
            cols.append((item, stat))
    for item in it['items']:
        stats = it['item_stats'].get(item) or it['stats']
        for c in sel:
            cc = c['case']
            if item == TAT:
                for x in ((cc.get('jobs') or {}).get('mains') or []):
                    if toks and not any(vm_match(h, toks) for h in x['hosts']):
                        continue
                    vm = ', '.join(x['hosts']) or x['label']
                    for s_ in stats:
                        if s_ == JOB_STAT:          # 잡별 elapsed: 잡 이름(job_info) 순서로 잡 1, 잡 2, ...
                            for n, jb in enumerate(sorted(x['jobs'], key=lambda r: str(r[0])), 1):
                                put(c['name'], vm, 'TAT (s)', f'job{n}', jb[4])
                        else:
                            put(c['name'], vm, 'TAT (s)', s_, {'mean': x['tat'], 'min': x['min'], 'max': x['max']}[s_])
            elif item == PHASE:
                ph = cc.get('phase')
                if not ph:
                    continue
                pj = ph.get('per_job') or []
                vm = ', '.join(ph.get('hosts') or []) or ''
                parts = [('phase 합계 (s)', [j['total'] for j in pj], ph['total'])]
                if it.get('phase_split') and ph.get('load') is not None:
                    loads = [j['load'] for j in pj if j.get('load') is not None]
                    comps = [j['total'] - j['load'] for j in pj if j.get('load') is not None]
                    parts += [('Load (s)', loads, ph['load']), ('Compute (s)', comps, ph['total'] - ph['load'])]
                for name, vals, mean in parts:
                    for s_ in stats:
                        if s_ == JOB_STAT:
                            for n, v in enumerate(vals, 1):
                                put(c['name'], vm, name, f'job{n}', v)
                            continue
                        v = mean if s_ == 'mean' else (min(vals) if s_ == 'min' else max(vals)) if vals else None
                        put(c['name'], vm, name, s_, v)
            else:
                if st is None or not len(st):
                    continue
                x = st[(st['case'] == c['id']) & (st['metric'] == item)]
                for _, r in x.iterrows():
                    if toks and not vm_match(r['entity'], toks):
                        continue
                    for s_ in stats:
                        if s_ in STATS:
                            put(c['name'], str(r['entity']), item, s_, r[s_])
    return out, cols


def summary_table(doc, it, sel, st, units, table, D, title='요약 표', base=None):
    """요약 표. 행 · 열 방향과 항목마다의 통계는 설정대로. base = {'name', 'value'} 기준선(또는 그 목록)이면 TAT 에 기준선마다 Degradation (%) 를 붙인다."""
    it = normalize(it)
    vals, cols = summary_values(it, sel, st)
    D._sub(doc, title, 2)
    if not vals:
        D._notes(doc, ['고른 케이스에 이 항목의 값이 없음'])
        return
    keys = [k for c in sel for k in sorted([k for k in vals if k[0] == c['name']], key=lambda k: _tail(k[1]))]
    bl = base_list(base)
    # 같은 항목의 열은 한데 모은다(케이스마다 잡 수가 달라 잡 열이 뒤에 붙는 경우)
    order = list(dict.fromkeys(c_[0] for c_ in cols))
    rank = {k: n for n, k in enumerate(list(STATS))}
    cols = sorted(cols, key=lambda c_: (order.index(c_[0]), rank.get(c_[1], 10), int(c_[1][3:]) if c_[1].startswith('job') else 0))
    deg = bool(bl) and ('TAT (s)', 'mean') in cols
    secs = {'TAT (s)', 'phase 합계 (s)', 'Load (s)', 'Compute (s)'}
    stat_name = dict(STATS)
    if deg:                                                 # 기준선 대비 Degradation: TAT 통계 열 뒤, 기준선마다 한 열
        last = max(n for n, c_ in enumerate(cols) if c_[0] == 'TAT (s)' and not c_[1].startswith('job'))
        for n, b in enumerate(bl):
            key = f'deg{n}'
            cols.insert(last + 1 + n, ('TAT (s)', key))
            stat_name[key] = 'Degradation (%)' + (f' · 기준선 {b.get("name") or n + 1}' if len(bl) > 1 else '')
            for row in vals.values():
                if ('TAT (s)', 'mean') in row:
                    row[('TAT (s)', key)] = (row[('TAT (s)', 'mean')] - b['value']) / b['value'] * 100
    for _, s_ in cols:
        if s_.startswith('job'):
            stat_name[s_] = f'잡 {s_[3:]}'

    def num(i, s_, v):
        return f'{v:+.2f}' if s_.startswith('deg') else (f'{v:,.2f}' if i in secs else analyze.fmt(v))
    unit_of = lambda i: units.get(i) or ''
    label = lambda i: i if (i.endswith(')') or not unit_of(i)) else f'{i} ({unit_of(i)})'
    if it['orient'] == 'case_rows':
        head = ['케이스', 'VM'] + [f'{label(i)} {stat_name[s_]}' for i, s_ in cols]
        rows = [[k[0], k[1]] + [num(i, s_, vals[k][(i, s_)]) if (i, s_) in vals[k] else '' for i, s_ in cols] for k in keys]
    else:
        head = ['항목', '통계'] + [f'{k[0]} · {k[1]}' if k[1] else k[0] for k in keys]
        rows = [[label(i), stat_name[s_]] + [num(i, s_, vals[k][(i, s_)]) if (i, s_) in vals[k] else '' for k in keys] for i, s_ in cols]
    table(title, head, rows)
    D._notes(doc, [('TAT: TAT 로그 기준, VM 마다 TAT 측정 잡의 elapsed (최소 · 최대는 세트 안의 잡' + (', 잡 N = 잡 이름 순서의 N 번째 잡' if any(c_[1].startswith('job') for c_ in cols) else '') + ')'
                    if any(c_[0] == 'TAT (s)' for c_ in cols) else ''),
                   ('phase: phase 로그 기준, 잡별 단계 합계' + (' · Load = init 단계 끝까지 누적, Compute = 합계 − Load' if it.get('phase_split') else '')
                    if any(c_[0] == 'phase 합계 (s)' for c_ in cols) else ''),
                   ('지표: 잡 실행 구간의 VM 별 통계' if any(c_[0] not in secs for c_ in cols) else ''),
                   ('Degradation = (TAT − 기준선 TAT) ÷ 기준선 TAT × 100' if deg else ''),
                   ] + [f'기준선 {b.get("name") or ""}: TAT {b["value"]:,.2f} s' + (f' ({b["src"]})' if b.get('src') else '') for b in (bl if deg else [])] + [
                   (f'포함할 VM: {it["vms"]}' if vm_tokens(it.get('vms')) else '')])


def build(spec, cases, meta, df, outdir, date, log=print, width_cm=None, extra_stats=None):
    """비교 문서(docx)를 만든다. cases: 케이스 dict(jobs · phase · label 포함), meta: {케이스명: {start, end, ...}}, df: 전체 값 표.
    extra_stats: 이전 결과 케이스의 통계 표(summary.as_case). 이전 결과 케이스의 시계열 행은 in_run=False 라 통계에 들어가지 않는다.
    반환: (저장한 경로 또는 None, 그래프 수, 문서 글자)."""
    from .build import versioned_path
    by_id = {c['id']: c for c in cases}
    sel = [dict(c, case=by_id[c['id']]) for c in spec['cases'] if c['id'] in by_id]
    auto = [cols for k, (_, cols) in enumerate(P.PALETTES) if k not in P.NO_AUTO]      # 색 계열을 정하지 않은 케이스: 자동 배정용 계열을 순서대로
    for i, c in enumerate(sel):
        c['name'] = (c.get('name') or '').strip() or c['case'].get('display') or c['id']
        # 색 계열 이름(또는 1부터 센 번호). '초록 계열: 3, 4' 처럼 색 번호를 적으면 그 색이 VM 1, VM 2 의 색(같은 계열을 쓰는 케이스끼리 다른 색을 주는 용도)
        if c.get('palette'):
            try:
                pi_, picks_ = P.parse_case_colors(c['palette'])
                c['picked'] = bool(picks_)             # VM 색을 직접 고른 케이스: 자동 배정에서 뺀다
                c['colors'] = P.case_colors(pi_, picks_)
            except ValueError as e:
                raise SystemExit(f'비교 리포트 케이스 {c["id"]} 의 색 지정을 읽지 못함 ({e})')
        else:
            c['colors'] = auto[i % len(auto)]
    assign_vm_colors(sel, df)
    dash_toks = vm_tokens(spec.get('dash_vms'))            # 시계열에서 점선으로 그릴 VM(이름에 든 글자)
    dash_sub = bool(spec.get('dash_sub'))                  # 동시 실행 잡 VM(역할 SUB)의 선을 점선으로

    def is_dash(c, e):
        from . import runwin
        return (bool(dash_toks) and vm_match(e, dash_toks)) or (dash_sub and runwin.role_of(e, c['case'].get('roles') or []) == 'SUB')
    bl = base_list(spec.get('baselines') if spec.get('baselines') is not None else spec.get('baseline'))     # 리포트 기준선: 여러 개 가능
    for b in bl:
        b['name'] = b.get('name') or '기준선'
    title = (spec.get('title') or '').strip() or '비교 리포트'
    chart_dir = os.path.join(outdir, 'charts', '_compare_' + RC.safe_name(title))
    os.makedirs(chart_dir, exist_ok=True)
    width = min(max(float(width_cm or RC.DEFAULT_WIDTH_CM), 8.0), RC.MAX_WIDTH_CM)
    doc = docx_base.new_document()
    RC._page_for(doc, width)
    D._style(doc)
    units = df.drop_duplicates('metric').set_index('metric')['unit'].to_dict()
    run = df[df['in_run']] if 'in_run' in df else df
    st = analyze.stats_table(run)
    if extra_stats is not None and len(extra_stats):
        st = analyze.pd.concat([st, extra_stats], ignore_index=True)
    n = {'k': 0}

    def table(t, header, rows):
        D._tcaption(doc, f'표. {t}')
        D._table(doc, header, rows)

    def picture(p, caption, notes=None):
        n['k'] += 1
        doc.add_picture(p, width=Cm(width))
        doc.paragraphs[-1].alignment = WD_ALIGN_PARAGRAPH.CENTER
        D._caption(doc, caption)
        if notes:
            D._notes(doc, notes, small=True)

    def ents_of(c, toks):
        e = sorted(set(df.loc[df['case'] == c['id'], 'entity'].astype(str)), key=RC._natural)
        return e, [x for x in e if vm_match(x, toks)]

    doc.add_heading(title, level=0)
    doc.add_paragraph(f'작성일: {date}')
    doc.add_heading('1. 비교 대상', level=1)
    table('비교 대상 케이스', ['표시 이름', '케이스명', '설명', '호스트', '잡 시작', '잡 종료', 'TAT (s)'],
          [[c['name'], c['case'].get('show_id') or c['id'], (c['case'].get('label') or '') + ('' if c['case'].get('baseline') else ' (이전 결과)' if c['case'].get('prior') else ''), c['case'].get('host') or '', f'{meta[c["id"]]["start"]:%Y-%m-%d %H:%M:%S}',
            f'{meta[c["id"]]["end"]:%Y-%m-%d %H:%M:%S}', case_tat(c['case'])] for c in sel])
    D._notes(doc, ['TAT: TAT 측정 잡의 잡 elapsed 평균 (TAT 측정 VM 이 여러 대면 VM 별 TAT 의 평균, TAT 로그가 없는 케이스는 빈 칸)',
                   '그래프 가로축의 케이스 순서와 색: 위 표의 순서, 케이스마다 색 계열 1개(같은 케이스의 VM 은 계열 안의 색으로 구분)',
                   '같은 색 계열의 케이스: 계열의 색을 TAT 측정 VM 부터 케이스 순서대로 이어서 배정' if len({tuple(c['colors']) for c in sel}) < len(sel) else '',
                   ('시계열 그래프의 점선: ' + ' · '.join(([f'이름에 {", ".join(dash_toks)} 가 든 VM'] if dash_toks else [])
                                                    + (['동시 실행 잡 VM(SUB)'] if dash_sub else [])) if dash_toks or dash_sub else ''),
                   '통계 기준: 잡 실행 구간(시작~종료 시각)의 수집값',
                   ] + ([f'기준선: {b["name"]} ({b.get("kind") or "구분 없음"}) TAT {b["value"]:,.2f} s'
                         + (f', 조건 {b["cond"]}' if b.get('cond') else '') + (f' ({b["src"]})' if b.get('src') else '') for b in bl]
                        or ['기준선: 지정 없음']))

    doc.add_heading('2. 지표별 비교', level=1)
    for k, raw in enumerate(spec['metrics'], 1):
        it = normalize(raw)
        m, toks = it['metric'], vm_tokens(it.get('vms'))
        who = f'포함할 VM: {it["vms"]}' if toks else '포함할 VM: 전부'
        png = os.path.join(chart_dir, f'{k:02d}.png')
        if m == SUMMARY:
            summary_table(doc, it, sel, st, units, table, D, '요약 표', it.get('baseline_objs') if it.get('baseline_objs') is not None else it.get('baseline_obj'))
            continue
        if it['chart'] == 'table' and m != DEG:   # 지표 하나를 표로: 평균 · 최소 · 최대 (Degradation 은 전용 항목의 표)
            summary_table(doc, {'metric': SUMMARY, 'items': [m], 'stats': ['mean', 'min', 'max'], 'vms': it.get('vms', ''),
                                'phase_split': m == PHASE}, sel, st, units, table, D, f'{m} · 표', None)
            continue
        if m in (TAT, DEG):
            groups, rows, flat = [], [], []
            for c in sel:
                mains = [x for x in ((c['case'].get('jobs') or {}).get('mains') or []) if not toks or any(vm_match(h, toks) for h in x['hosts'])]
                bars = []
                for i, x in enumerate(mains):
                    host = ', '.join(x['hosts']) or x['label']
                    color = vm_color(c, (x['hosts'] or [host])[0], i)
                    bars.append((host, x['tat'], color, '', None))
                    rows.append([c['name'], c['case'].get('label') or '', host, f'{x["tat"]:,.2f}'])
                    flat.append((c['name'] + (f'\n{_short_names([", ".join(y["hosts"]) or y["label"] for y in mains])[i]}' if len(mains) > 1 else ''),
                                 c['name'], host, x['tat'], color))
                if bars:
                    groups.append((c['name'], bars))
        if m == TAT:                              # 막대와 TAT 값, 기준선 TAT 는 점선. Degradation 은 전용 항목(Degradation)으로 싣는다
            D._sub(doc, 'TAT', 2)
            if not groups:
                D._notes(doc, ['고른 케이스에 TAT 측정 잡이 없음 (잡 TAT 원장 필요)', who])
                continue
            picture(bar_chart(png, groups, 'TAT (s)', [(b['value'], b['name']) for b in bl]), '그림. 케이스별 TAT',
                    ['막대: TAT 측정 잡의 잡 elapsed 평균' + (' · 점선: 기준선 TAT' if bl else ''), who])
            table('케이스별 TAT', ['케이스', '설명', 'VM', 'TAT (s)'], rows)
        elif m == DEG:                            # 기준선 대비 Degradation: 고른 기준선만(비우면 리포트 기준선 전부)
            D._sub(doc, 'Degradation', 2)
            want = it.get('baselines') or []
            use = [b for b in bl if not want or b['name'] in want]
            gone = [w_ for w_ in want if w_ not in [b['name'] for b in bl]]
            if not use or not flat:
                D._notes(doc, ['리포트 기준선이 없어 Degradation 을 계산하지 않음 (탭 4 리포트 기준선 지정 필요)' if not use
                               else '고른 케이스에 TAT 측정 잡이 없음 (잡 TAT 원장 필요)', who])
                continue
            dv = lambda t, b: jobs_mod.degradation(t, b['value'])
            formula = 'Degradation = (TAT − 기준선 TAT) ÷ 기준선 TAT × 100, 양수는 기준선 대비 TAT 증가'
            extra = [f'리포트 기준선에 없어 제외한 기준선: {", ".join(gone)}' if gone else '', who]
            if it['chart'] == 'bar_base':         # 기준선마다 그래프 1장, 막대 색은 케이스 색
                for bi_, b in enumerate(use):
                    path = png if bi_ == 0 else png[:-4] + f'_{bi_ + 1}.png'
                    picture(deg_chart(path, [(lab, [(dv(t, b), col)]) for lab, _, _, t, col in flat], f'기준선 {b["name"]} ({b["value"]:,.2f} s)'),
                            f'그림. 기준선 {b["name"]} 대비 Degradation', [f'기준선 {b["name"]}: TAT {b["value"]:,.2f} s', formula] + extra)
            elif it['chart'] == 'bar_group':      # 그래프 1장, 케이스마다 기준선별 막대를 나란히
                bcol = jobs_mod.COLORS['cases']
                cols = [bcol[(2 + 2 * bi_) % len(bcol)] for bi_ in range(len(use))]
                picture(deg_chart(png, [(lab, [(dv(t, b), cols[bi_]) for bi_, b in enumerate(use)]) for lab, _, _, t, _ in flat],
                                  legend=[(f'기준선 {b["name"]} ({b["value"]:,.2f} s)', cols[bi_]) for bi_, b in enumerate(use)]),
                        '그림. 기준선 대비 Degradation', ['막대: 케이스(VM)마다 기준선별 Degradation', formula] + extra)
            else:                                 # 표: 행 = 케이스 · VM, 열 = TAT 와 기준선별 Degradation
                table('기준선 대비 Degradation', ['케이스', 'VM', 'TAT (s)'] + [f'Degradation (%) · 기준선 {b["name"]}' for b in use],
                      [[cn, host, f'{t:,.2f}'] + [f'{dv(t, b):+.2f}' for b in use] for _, cn, host, t, _ in flat])
                D._notes(doc, [f'기준선 {b["name"]}: TAT {b["value"]:,.2f} s' + (f' ({b["src"]})' if b.get('src') else '') for b in use] + [formula] + extra)
        elif m == PHASE:
            items = [(c['name'], c['case']['phase']) for c in sel if c['case'].get('phase')]
            D._sub(doc, 'phase 소요 시간', 2)
            if not items:
                D._notes(doc, ['고른 케이스에 phase 기록이 없음 (phase 소요 시간 CSV 필요)'])
                continue
            picture(RC._phase_stack(png, items), '그림. 케이스별 phase self 시간 누적', ['막대 구성: 실행 순서대로 아래부터 누적 · 값: 잡 평균'])
            names = []
            for _, ph in items:
                names += [s for s, _ in ph['stages'] if s not in names]
            table('케이스별 phase self 시간 (s)', ['단계 (phase)'] + [nm for nm, _ in items],
                  [[s] + [f'{dict(ph["stages"]).get(s, 0):,.0f}' if s in dict(ph['stages']) else '' for _, ph in items] for s in names]
                  + [['전체'] + [f'{ph["total"]:,.0f}' for _, ph in items]])
        elif m == CONC:
            groups, rows = [], []
            for c in sel:
                conc = [g for g in ((c['case'].get('jobs') or {}).get('conc') or []) if not toks or vm_match(g.get('host') or '', toks)]
                bars = [(g['label'], g['mean'], vm_color(c, g.get('host') or '', i), f'세트 {g["sets_in_window"]}회', None) for i, g in enumerate(conc)]
                rows += [[c['name'], g['label'], g['sets'], g['sets_in_window'], f'{g["mean"]:,.2f}', f'{g["min"]:,.2f}', f'{g["max"]:,.2f}'] for g in conc]
                if bars:
                    groups.append((c['name'], bars))
            D._sub(doc, '동시 실행 잡 elapsed', 2)
            if not groups:
                D._notes(doc, ['고른 케이스에 동시 실행 잡이 없음', who])
                continue
            picture(bar_chart(png, groups, 'Job elapsed (s)'), '그림. 케이스별 동시 실행 잡 TAT', ['막대: 기준 구간 중 시작한 세트의 세트 평균을 평균한 값 · 막대 위: 기준 구간 중 시작한 세트 수', who])
            table('케이스별 동시 실행 잡', ['케이스', '잡 종류', '총 세트', '기준 구간 중 시작한 세트', 'TAT (세트 평균의 평균, s)', '최소 (s)', '최대 (s)'], rows)
        else:
            unit = units.get(m) or ''
            ylabel = m if (not unit or f'({unit})' in m) else f'{m} ({unit})'
            D._sub(doc, f'{m} · {VALUES[it["value"]]}', 2)
            if m not in set(df['metric']):
                D._notes(doc, ['고른 케이스의 데이터에 이 지표가 없음'])
                continue
            rows, miss = [], []
            if it['chart'] == 'line':
                series = []
                for c in sel:
                    allv, ents = ents_of(c, toks)
                    d = df[(df['case'] == c['id']) & (df['metric'] == m) & df['entity'].isin(ents)]
                    if d.empty:
                        miss.append(c['name'])
                        continue
                    b = RC._bin(d)
                    if b:
                        d = d.assign(sec=(d['sec'] // b) * b + b / 2).groupby(['entity', 'sec'], as_index=False)['value'].mean()
                    for e in ents:
                        s = d[d['entity'] == e].sort_values('sec')
                        if len(s):
                            series.append((f'{c["name"]} · {e}', vm_color(c, e, allv.index(e)), list(s['sec']), list(s['value']),
                                           is_dash(c, e)))
                    for e in ents:
                        x = st[(st['case'] == c['id']) & (st['entity'] == e) & (st['metric'] == m)] if 'case' in st else st.iloc[0:0]
                        if len(x):
                            rows.append([c['name'], e, analyze.fmt(x['mean'].iloc[0]), analyze.fmt(x['p95'].iloc[0]), analyze.fmt(x['max'].iloc[0]), unit])
                if not series:
                    D._notes(doc, ['포함할 VM 에 맞는 VM 의 데이터가 없음', who])
                    continue
                bands = None
                pc = by_id.get(spec.get('phase_case') or '')
                if spec.get('phase_bg') and pc and pc.get('phase'):
                    bands = (pc['phase']['bands'], pc['phase'].get('load'), pc['phase']['total'])
                picture(line_chart(png, series, ylabel, bands), f'그림. {m} 시계열',
                        ['가로축: 각 케이스의 잡 시작 시각을 0초로 둔 경과 시간 · 선: 케이스 · VM 마다 1개',
                         (f'배경: 기준 케이스 {pc["id"]} 의 phase 구간' if bands else ''), who,
                         ('데이터 없는 케이스: ' + ', '.join(miss) if miss else '')])
                table(f'{m} 통계 (잡 실행 구간)', ['케이스', 'VM', '평균', 'p95', '최댓값', '단위'], rows)
            else:
                groups = []
                pair = it['value'] == 'mean_max'
                col = 'max' if it['value'] == 'max' else 'mean'
                for c in sel:
                    allv, ents = ents_of(c, toks)
                    bars = []
                    for e in ents:
                        x = st[(st['case'] == c['id']) & (st['entity'] == e) & (st['metric'] == m)] if 'case' in st else st.iloc[0:0]
                        if not len(x):
                            continue
                        bars.append((e, float(x[col].iloc[0]), vm_color(c, e, allv.index(e)), '', float(x['max'].iloc[0]) if pair else None))
                        rows.append([c['name'], e, analyze.fmt(x['mean'].iloc[0]), analyze.fmt(x['max'].iloc[0]), unit])
                    if bars:
                        groups.append((c['name'], bars))
                    else:
                        miss.append(c['name'])
                if not groups:
                    D._notes(doc, ['포함할 VM 에 맞는 VM 의 데이터가 없음', who])
                    continue
                picture(bar_chart(png, groups, ylabel, pair=pair), f'그림. 케이스별 {m} {VALUES[it["value"]]}',
                        [('막대: VM 마다 평균(진한 색)과 최대(빗금)' if pair else f'막대: VM 마다 {VALUES[it["value"]]}'), who,
                         ('데이터 없는 케이스: ' + ', '.join(miss) if miss else '')])
                table(f'케이스별 {m}', ['케이스', 'VM', '평균', '최댓값', '단위'], rows)

    path = versioned_path(os.path.join(outdir, file_title(title) + '.docx'))
    docx_base.confluence_safe(doc)
    text = docx_base.text_of(doc)
    return RC._save(doc, path, log), n['k'], text
