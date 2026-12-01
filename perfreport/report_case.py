"""케이스별 성능 리포트(docx): 케이스 1건 = 문서 1개. 그 케이스의 실행 구간에 수집된 지표를 전부 그래프로 싣는다.

구성 (기본 양식: 지표 역할 지정이 없을 때)
  §1 케이스 식별
  §2 요약 표 (VM 별 주요 지표: 지표마다 평균 칸과 최대 칸, 데이터에 있는 지표만)
  §3 TAT (잡 TAT 원장이 연결되고 TAT 측정 잡이 있는 케이스만, jobs.py): 잡별 elapsed 표 · 평균 · 최대 − 최소 · Degradation(비교 기준값을 줬을 때)
  §4 phase 소요 시간 (phase 소요 시간 CSV 가 연결된 케이스만, phase.py): 표 + 단계 누적 막대그래프. TAT 가 있으면 둘의 차이를 적는다.
     이 케이스의 시계열 그래프 배경에 phase 구간을 그린다 (번갈아 음영 · 경계선 · 3% 이상 단계만 이름 · Load | Compute 주황 점선)
  §5 동시 실행 잡 (잡 TAT 원장에 동시 실행 잡이 있을 때): 잡 종류 · 호스트마다 잡 요약 · 기준 구간 대비 가동 구간 · 잡별 elapsed 그림 · 세트별 표
  없는 절은 빼고 번호를 당긴다. 그 뒤 지표 절.
  §3~ 분류별 절 (CPU · Memory · Guest · Disk · Network · 기타: 데이터에 있는 분류만)
       지표마다 그래프 1장(선 = VM, 최대 8개, 넘으면 나눔) + 한 줄 설명, 절 끝에 통계 표
  Appendix A 데이터 출처 (분류별 수집 시스템 · 시간대)
  Appendix B 지표별 표본 수 (지표 × VM, 실행 구간 안)
  Appendix C 데이터 가용성 (VM · 수집 시스템별 실행 구간 안 표본 시각 수 · 최대 공백): 문서 끝

구성 (지표 역할 지정이 있을 때)
  §2 요약 표는 핵심 성능 지표, §3~ 는 역할별 절(핵심 성능 지표 → 원인 분석 지표 → 세부 분석 지표 → 상충 지표 →
  측정 조건 확인 항목, 지정된 역할만). 역할 미지정 지표는 옵션에 따라 Appendix A(분류별)에 수록하거나 뺀다.
  그 뒤 데이터 출처, 지표별 표본 수, 데이터 가용성.

그림 안에는 축 · 범례 · 데이터만 둔다(축 라벨 영문). 제목과 설명은 본문 텍스트로 쓴다. 모든 선은 실선이고 색으로 구별한다.
컨플루언스로 가져오기: 문서 글자의 '|' 는 ' > ' 로 바꾸고(docx_base.confluence_safe), 값이 없는 칸은 비우며, 병합 칸은 쓰지 않는다.
"""
import multiprocessing
import os
import re
import sys
import time
from concurrent.futures import ProcessPoolExecutor

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import matplotlib.ticker
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.enum.section import WD_ORIENT
from docx.shared import Cm

from . import analyze, charts, docx_base, metrics, report_docx
from . import jobs as jobs_mod
from . import phase as phase_mod
from . import units as units_mod
from . import palette as P

LINES_PER_CHART = 8
CHART_DPI = 150          # 그래프 해상도: 14 x 7.5 in → 약 2,100 x 1,100 픽셀 (본문 폭 16.5 cm 에서 약 320 ppi)
PNG_LEVEL = 3            # PNG 압축 수준: 기본값 6 보다 빠르고 파일은 조금 크다
DEFAULT_WIDTH_CM = 16.5  # 문서 그래프 폭 기본값 = A4 세로 페이지 본문 폭 (좌우 여백 2.25 cm)
MAX_WIDTH_CM = 31.5      # 컨플루언스 Word 가져오기의 기본 그림 크기 제한(Word 에 보이는 크기 1200 x 900 px) 안의 최대 폭
A4_CM = (21.0, 29.7)             # 기본 용지 (세로). Letter 는 쓰지 않는다
A3_LANDSCAPE_CM = (42.0, 29.7)   # A4 가로 페이지(본문 최대 27.7 cm)보다 넓은 그래프는 A3 가로 페이지에 싣는다
SUMMARY_PRIORITY = [   # 요약 표에 넣는 지표: 기존 성능 리포트의 서버별 요약 표 순서 (데이터에 있는 것만)
    'CPU|Usage (%)', 'Super Metrics|Resource-Utilization (%)', 'CPU|Co-stop (%)', 'CPU|Ready (%)',
    'CPU|Peak vCPU Co-Stop within collection cycle (%)', 'CPU|Peak vCPU Ready within collection cycle (%)',
    'Memory|Usage (%)', units_mod.THP_COVERAGE, 'Guest|Used Memory (GB)', 'Guest|Free Memory (GB)', 'Guest|Remaining Swap Space (GB)',
    'Virtual Disk:Aggregate of all instances|Read Latency (ms)',
    'Virtual Disk:Aggregate of all instances|Write Latency (ms)']


def _natural(t):
    return [int(x) if x.isdigit() else x for x in re.split(r'(\d+)', str(t))]


def safe_name(s):
    return re.sub(r'[^A-Za-z0-9._-]+', '_', str(s)).strip('_')[:60] or 'case'


def _bands(ax, bands, load_end, total):
    """phase 배경 밴드 (이전 케이스 리포트와 같은 규칙): 단계를 번갈아 음영, 단계 시작마다 경계선,
    전체의 3% 이상인 단계만 그림 위쪽 바깥에 이름, Load | Compute 경계는 주황 점선."""
    for i, (nm, s0, s1) in enumerate(bands):
        if s1 <= s0:
            continue
        if i % 2 == 0:
            ax.axvspan(s0, s1, color=phase_mod.BAND, zorder=0)
        ax.axvline(s0, color=phase_mod.BAND_EDGE, lw=0.6, zorder=1)
    if load_end:
        ax.axvline(load_end, color=phase_mod.LOAD_COLOR, lw=1.6, ls='--', zorder=2)
        ax.text(load_end, 0.5, ' Load | Compute ', transform=ax.get_xaxis_transform(), ha='center', va='center', fontsize=12,
                color=phase_mod.LOAD_COLOR, fontweight='bold', rotation=90, bbox=dict(fc='white', ec='none', alpha=0.75, pad=1.5))
    for nm, s0, s1 in bands:
        if total and (s1 - s0) / total >= phase_mod.LABEL_MIN_SHARE:
            ax.text((s0 + s1) / 2, 1.012, nm, transform=ax.get_xaxis_transform(), ha='center', va='bottom', fontsize=12,
                    color=phase_mod.BAND_TEXT)


def _chart(d, ents, metric, unit, path, bin_s, colors=None, run=None, bands=None, load_end=None, phase_total=None):
    """VM 선 그래프 1장. d: 한 케이스·한 지표의 행. bands 를 주면 배경에 phase 구간을 그린다."""
    if bin_s:
        d = d.assign(sec=(d['sec'] // bin_s) * bin_s + bin_s / 2).groupby(['entity', 'sec'], as_index=False)['value'].mean()
    fig, ax = plt.subplots(figsize=(14, 7.5), dpi=CHART_DPI)
    if bands:
        _bands(ax, bands, load_end, phase_total)
    for i, e in enumerate(ents):
        s = d[d['entity'] == e].sort_values('sec')
        ax.plot(s['sec'], s['value'], color=(colors or {}).get(e, P.TC_COLORS_LIGHT[i % 8]), linewidth=2.0, label=e)
    if run:                                     # 잡 시작(0초)과 종료 시각: 앞뒤 여유 구간과 구분하는 세로 점선
        for x in run:
            ax.axvline(x, color='#77766f', linewidth=1.2, linestyle=(0, (4, 3)))
    ax.grid(True, color=P.GRID, linewidth=0.8)
    for side in ('top', 'right'):
        ax.spines[side].set_visible(False)
    ax.tick_params(colors=P.TEXT_SECONDARY, labelsize=13)
    ax.xaxis.set_major_formatter(matplotlib.ticker.FuncFormatter(lambda v, _: f'{v:,.0f}'))
    ax.yaxis.set_major_formatter(matplotlib.ticker.FuncFormatter(lambda v, _: f'{v:,.0f}' if abs(v) >= 1000 else f'{v:g}'))
    ax.set_xlabel('Elapsed time (s)', fontsize=14, color=P.TEXT_SECONDARY)
    ax.set_ylabel(f'{metric}' + (f'' if f'({unit})' in metric or not unit else f' ({unit})'), fontsize=14, color=P.TEXT_SECONDARY)
    ax.legend(loc='upper center', bbox_to_anchor=(0.5, -0.12), ncol=min(4, len(ents)), frameon=False, fontsize=13)
    fig.tight_layout()
    fig.savefig(path, facecolor='white', bbox_inches='tight', pil_kwargs={'compress_level': PNG_LEVEL})
    plt.close(fig)
    return path


def _phase_stack(path, items):
    """phase 누적 막대그래프 (이전 phase 누적 막대그래프와 같은 형식): 케이스마다 막대 1개, 아래부터 실행 순서로 단계 self 시간을 쌓는다.
    items: [(막대 이름, phase 요약)]. 막대 높이의 5% 이상인 단계는 막대 안에 값, 막대 위에 Total."""
    names = []
    for _, ph in items:
        for st_name, _ in ph['stages']:
            if st_name not in names:
                names.append(st_name)
    tot_by = {n: sum(dict(ph['stages']).get(n, 0.0) for _, ph in items) for n in names}
    cmap = phase_mod.colors(names, tot_by)
    rest = set(phase_mod.REST)
    mx = max(ph['total'] for _, ph in items) or 1.0
    fig, ax = plt.subplots(figsize=(14, 7.5), dpi=CHART_DPI)
    bottom = [0.0] * len(items)
    for n in names:
        vals = [dict(ph['stages']).get(n, 0.0) for _, ph in items]
        if max(vals) <= 0:
            continue
        ax.bar(range(len(items)), vals, bottom=bottom, width=0.5, color=cmap[n], edgecolor='white', linewidth=0.6, label=n, zorder=3)
        for i, v in enumerate(vals):
            if v >= mx * 0.05:
                ax.text(i, bottom[i] + v / 2, f'{v:,.0f}', ha='center', va='center', fontsize=12,
                        color=P.TEXT_PRIMARY if cmap[n] in rest else 'white')
        bottom = [b + v for b, v in zip(bottom, vals)]
    for i, b in enumerate(bottom):
        ax.text(i, b + mx * 0.015, f'Total {b:,.0f}s', ha='center', va='bottom', fontsize=13, fontweight='bold', color=P.TEXT_PRIMARY)
    ax.set_xticks(range(len(items)))
    ax.set_xticklabels([lbl for lbl, _ in items], fontsize=13)
    if len(items) == 1:
        ax.set_xlim(-1.0, 1.0)
    ax.set_ylim(0, mx * 1.15)
    ax.set_ylabel('Cumulative phase self time (s)', fontsize=14, color=P.TEXT_SECONDARY)
    ax.yaxis.set_major_formatter(matplotlib.ticker.FuncFormatter(lambda v, _: f'{v:,.0f}'))
    ax.tick_params(colors=P.TEXT_SECONDARY, labelsize=13)
    ax.grid(axis='y', color=P.GRID, linewidth=0.8)
    ax.set_axisbelow(True)
    for side in ('top', 'right'):
        ax.spines[side].set_visible(False)
    h, l = ax.get_legend_handles_labels()
    ax.legend(h[::-1], l[::-1], loc='upper left', bbox_to_anchor=(1.01, 1.0), frameon=False, fontsize=12,
              title='Execution order (top = last)', title_fontsize=12)
    fig.savefig(path, facecolor='white', bbox_inches='tight', pil_kwargs={'compress_level': PNG_LEVEL})
    plt.close(fig)
    return path


def _conc_chart(path, g, color, bands=None, load_end=None, phase_total=None):
    """동시 실행 잡의 잡별 elapsed (이전 리포트의 세트별 elapsed 그림과 같은 형식): 점 = 잡, 선 = 세트 평균, 가로축 = 세트 시작 경과 시간."""
    fig, ax = plt.subplots(figsize=(14, 7.5), dpi=CHART_DPI)
    if bands:
        _bands(ax, bands, load_end, phase_total)
    xs, ys = [p[0] for p in g['points']], [p[1] for p in g['points']]
    ax.plot(xs, ys, 'o', color=color, ms=6, alpha=0.45, mew=0, zorder=3, label='Job (dot)')
    ax.plot([r[0] for r in g['set_rows']], [r[2] for r in g['set_rows']], '-', color=color, lw=2.0, zorder=4, label='Set mean (line)')
    ax.set_ylim(0, max(ys) * 1.22 if ys else 1)
    ax.set_xlim(min(0.0, min(xs, default=0.0)) - g['window_s'] * 0.035, max(g['window_s'], max(xs, default=0.0)) * 1.06)
    for x0, _n, mean, _lo, hi in g['set_rows']:      # 세트마다 평균만 굵게, 세트의 가장 높은 점 위에 (선과 겹치지 않게 흰 바탕)
        ax.annotate(f'{mean:,.0f}', (x0, hi), xytext=(0, 9), textcoords='offset points', ha='center', va='bottom',
                    fontsize=12, fontweight='bold', color=color, bbox=dict(fc='white', ec='none', alpha=0.85, pad=1.5))
    ax.grid(True, color=P.GRID, linewidth=0.8)
    ax.set_axisbelow(True)
    for side in ('top', 'right'):
        ax.spines[side].set_visible(False)
    ax.tick_params(colors=P.TEXT_SECONDARY, labelsize=13)
    ax.xaxis.set_major_formatter(matplotlib.ticker.FuncFormatter(lambda v, _: f'{v:,.0f}'))
    ax.yaxis.set_major_formatter(matplotlib.ticker.FuncFormatter(lambda v, _: f'{v:,.0f}'))
    ax.set_xlabel('Set start elapsed time (s)', fontsize=14, color=P.TEXT_SECONDARY)
    ax.set_ylabel('Job elapsed (s)', fontsize=14, color=P.TEXT_SECONDARY)
    ax.legend(loc='upper center', bbox_to_anchor=(0.5, -0.12), ncol=2, frameon=False, fontsize=13)
    fig.tight_layout()
    fig.savefig(path, facecolor='white', bbox_inches='tight', pil_kwargs={'compress_level': PNG_LEVEL})
    plt.close(fig)
    return path


def _worker_init():
    """병렬 처리용 프로세스 준비.
    - 콘솔 없는 실행 파일(--windowed)에서는 sys.stdout · sys.stderr 가 None 이라 출력하는 순간 멈춘다: 빈 출력으로 바꾼다
      (PyInstaller 문서 'Common Issues and Pitfalls' 의 권장 방법).
    - 우선순위를 낮춰 그래프를 그리는 동안에도 창 화면이 멈추지 않게 한다."""
    if sys.stdout is None:
        sys.stdout = open(os.devnull, 'w')
    if sys.stderr is None:
        sys.stderr = open(os.devnull, 'w')
    try:
        if sys.platform.startswith('win'):
            import ctypes
            k32 = ctypes.windll.kernel32
            k32.SetPriorityClass(k32.GetCurrentProcess(), 0x4000)    # BELOW_NORMAL_PRIORITY_CLASS
        else:
            os.nice(5)
    except Exception:
        pass


class ChartPool:
    """그래프를 여러 프로세스로 나눠 그린다(표준 multiprocessing 의 spawn 방식).
    프로세스를 만들지 못하거나, 시간 안에 답이 없거나, 도중에 깨지면 남은 그래프는 이 프로세스에서 순서대로 그린다.
    환경 변수 PERFREPORT_REQUIRE_POOL=1 이면 병렬 처리를 못 쓸 때 멈춘다(빌드 시험용)."""

    def __init__(self, workers, log=print, timeout=180):
        self.ex, self.broken, self.timeout, self.log = None, False, timeout, log
        if workers <= 1:
            return
        for k in ('OMP_NUM_THREADS', 'OPENBLAS_NUM_THREADS', 'MKL_NUM_THREADS'):
            os.environ.setdefault(k, '1')        # 프로세스마다 계산 스레드를 1개로 묶어 CPU 를 서로 빼앗지 않게 한다
        kw = {'max_workers': workers, 'mp_context': multiprocessing.get_context('spawn'), 'initializer': _worker_init}
        if sys.version_info >= (3, 11):
            kw['max_tasks_per_child'] = 200      # 오래 쓰면 늘어나는 메모리를 비우려고 프로세스를 바꿔 쓴다
        try:
            self.ex = ProcessPoolExecutor(**kw)
        except Exception as e:
            self._stop(f'프로세스를 만들지 못함: {type(e).__name__}: {e}')

    @property
    def active(self):
        return self.ex is not None and not self.broken

    def submit(self, args):
        if not self.active:
            return None
        try:
            return self.ex.submit(_chart, *args)
        except Exception as e:
            self._stop(f'그래프를 맡기지 못함: {type(e).__name__}')
            return None

    def result(self, fut, args):
        if fut is not None and self.active:
            try:
                return fut.result(timeout=self.timeout)
            except Exception as e:               # 시간 초과, 프로세스 고장 등
                self._stop(f'{type(e).__name__}: {e}'[:200])
        return _chart(*args)

    def _stop(self, why):
        if self.broken:
            return
        self.broken = True
        self.log(f'[속도] 병렬 처리를 멈추고 남은 그래프는 순서대로 그린다 ({why})')
        if self.ex is not None:
            try:
                self.ex.shutdown(wait=False, cancel_futures=True)
            except Exception:
                pass
        if os.environ.get('PERFREPORT_REQUIRE_POOL') == '1':
            raise SystemExit(f'병렬 처리를 쓰지 못함: {why}')

    def close(self):
        if self.ex is not None and not self.broken:
            self.ex.shutdown(wait=True)


def _page_for(doc, width_cm):
    """용지는 A4 가 기본이다(사용자 지시 2026-11-11). 그래프 폭이 기본값(16.5 cm) 이하면 A4 세로(좌우 여백 2.25 cm, 본문 16.5 cm),
    더 넓으면 A4 가로로 바꾸고 좌우 여백을 최소 1 cm 까지 줄인다. 그래도 모자라면 A3 가로."""
    sec = doc.sections[0]
    sec.page_width, sec.page_height = Cm(A4_CM[0]), Cm(A4_CM[1])
    sec.left_margin = sec.right_margin = Cm((A4_CM[0] - DEFAULT_WIDTH_CM) / 2)
    if width_cm <= DEFAULT_WIDTH_CM + 0.01:
        return
    sec.orientation = WD_ORIENT.LANDSCAPE
    sec.page_width, sec.page_height = Cm(A4_CM[1]), Cm(A4_CM[0])
    if width_cm > A4_CM[1] - 2.0 + 0.01:
        sec.page_width, sec.page_height = Cm(A3_LANDSCAPE_CM[0]), Cm(A3_LANDSCAPE_CM[1])
    page = sec.page_width / 360000
    sec.left_margin = sec.right_margin = Cm(max(1.0, min(2.25, (page - width_cm) / 2)))


def _save(doc, path, log):
    """문서 저장. 같은 이름의 파일이 Word 에서 열려 있거나 보호(DRM 등)되어 덮어쓸 수 없으면 새 이름으로 저장한다."""
    try:
        doc.save(path)
        return path
    except OSError as e:
        base, ext = os.path.splitext(path)
        alt = f'{base}_{time.strftime("%H%M%S")}{ext}'
        doc.save(alt)
        log(f'[문서] {os.path.basename(path)} 를 덮어쓰지 못해(열려 있거나 보호된 파일) 새 이름으로 저장: '
            f'{os.path.basename(alt)} ({type(e).__name__})')
        return alt


def _bin(d):
    per = d.groupby('entity')['sec'].count().max() if len(d) else 0
    if not per or per <= 400:
        return 0
    return next((b for b in charts.NICE_BINS if b >= d['sec'].max() / 400), 3600)


def _gaps(t):
    t = t.sort_values()
    return float(t.diff().dt.total_seconds().max() or 0) if len(t) > 1 else 0.0


def _tail(h):
    m = re.search(r'([A-Za-z]+\d+)$', str(h))
    return m.group(1).lower() if m else str(h).lower()


def base_lookup(sm):
    """기준선 대표 케이스 요약의 지표 통계로 (지표, VM) → 평균 을 찾는 함수. 지표는 단위 표기만 달라도 같은 지표로 보고,
    VM 은 이름이 같은 것 → 이름 끝(예: vm01)이 같은 것 → 기준선에 VM 이 하나뿐이면(BM 등) 그 값 순서로 고른다."""
    rows = [r for r in (sm or {}).get('stats') or [] if r.get('mean') == r.get('mean')]
    pick = units_mod.same_metric(list(dict.fromkeys(r['metric'] for r in rows)))

    def get(metric, entity):
        bm = pick(metric)
        if bm is None:
            return None
        rs = [r for r in rows if r['metric'] == bm]
        hit = next((r for r in rs if str(r['entity']) == str(entity)), None) \
            or next((r for r in rs if _tail(r['entity']) == _tail(entity)), None) or (rs[0] if len(rs) == 1 else None)
        return (hit['entity'], float(hit['mean'])) if hit else None
    return get


def _signed(x, digits=2):
    t = f'{abs(x):,.{digits}f}'
    return t if float(t.replace(',', '')) == 0 else ('+' if x > 0 else '-') + t


def _base_diff(v, b, unit):
    """기준선 대비 차이 글. % 단위 지표는 두 값의 차(%p), 그 밖에는 기준선 대비 비율(%). 반올림해 0 이면 부호 없이 0."""
    d = v - b
    if unit == '%':
        return _signed(d, 3 if abs(d) < 0.1 else 2) + '%p'
    return _signed(d / abs(b) * 100) + '%' if b else _signed(d)


def build_case(path, case, df, chart_dir, date, log=print, roles=None, include_unassigned=True,
               palette=None, chart_width_cm=None, pool=None, phase=None, jobs=None, tat_base=None, ref=None, base=None):
    """case: {id, label, host, start, end}. df: 이 케이스의 행만 (case 열 = case id).
    roles: {지표: (역할, 순서)}. 이 케이스 데이터에 있는 지표로 역할이 하나라도 있으면 역할 순서로 절을 나눈다.
    include_unassigned: 역할 미지정 지표를 Appendix A 에 넣을지. 역할이 없으면 기본 양식(분류별 절).
    palette: 그래프 색상 팔레트 번호(0부터, 기본 0 = 파랑 계열). VM 은 팔레트 색을 VM 순서대로 받는다.
    chart_width_cm: 문서 안 그래프 폭. 세로 페이지 본문 폭보다 넓으면 가로 방향 페이지로 만든다.
    pool: 그래프를 나눠 그릴 프로세스 풀 (없으면 순서대로 그린다).
    phase: 이 케이스에 연결된 phase 요약(phase.summarize). 있으면 phase 소요 시간 절을 넣고 시계열 그래프 배경에 phase 구간을 그린다.
    jobs: 이 케이스에 연결된 잡 정리(jobs.classify). tat_base: 이 케이스의 TAT 기준선 {'name', 'kind', 'value'(초), 'cond', 'note'} 또는 None.
    ref: 비교 기준 케이스 {'name', 'note', 'jobs', 'phase'} 또는 None. 있으면 TAT 절에 기준 케이스 대비 표, phase 절에 두 케이스의 누적 막대.
    base: 기준선 대표 케이스 {'name', 'sm'(케이스 요약), 'tat'} 또는 None. 있으면 2절에 기준선 대비 주요 지표 표,
          phase 누적 막대에 기준선 막대, Appendix 에 기준선 대비 지표 전체 표.
    반환: (저장한 경로, 그래프 수, 문서 글자)."""
    from . import roles as R
    os.makedirs(chart_dir, exist_ok=True)
    # 기준선은 여러 개일 수 있다: 하나만 주어도(dict) 목록으로 다룬다. 표 · 그림은 고른 순서대로 싣는다
    tat_bases = [b for b in (tat_base if isinstance(tat_base, (list, tuple)) else [tat_base]) if b and b.get('value')]
    bases = [b for b in (base if isinstance(base, (list, tuple)) else [base]) if b]

    def bname(b):
        return b.get('name') or b.get('note') or '기준선'
    doc = docx_base.new_document()       # 디스크의 서식 파일을 쓰지 않는다 (사내 DRM 대책)
    width_cm = min(max(float(chart_width_cm or DEFAULT_WIDTH_CM), 8.0), MAX_WIDTH_CM)
    _page_for(doc, width_cm)             # 표도 이 페이지 폭에 맞춰 만들어지도록 내용보다 먼저 정한다
    report_docx._style(doc)
    cid = case['id']
    ents = sorted(df['entity'].unique(), key=_natural)
    present = list(dict.fromkeys(df['metric']))
    groups = metrics.ordered(present)
    units = df.drop_duplicates('metric').set_index('metric')['unit'].to_dict()
    systems = df.drop_duplicates('metric').set_index('metric')['source_system'].to_dict()
    st = analyze.stats_table(df)
    pal = case.get('vm_colors') or P.palette_colors(P.DEFAULT_PALETTE if palette is None else palette)      # 케이스에 지정한 VM 색이 있으면 그 색(VM 이름 순서)
    vm_color = {e: pal[i % len(pal)] for i, e in enumerate(ents)}       # 문서 안에서 VM 색 고정 (팔레트 색을 VM 순서대로)
    roles = R.restrict(roles or {}, present)[0]
    role_groups = [(r, R.members(roles, r)) for r in R.ROLES if R.members(roles, r)]
    unassigned = [m for m in metrics.flat(present) if m not in roles]
    by_role = bool(role_groups)
    in_doc = present if (not by_role or include_unassigned) else [m for m in present if m in roles]
    dur = (case['end'] - case['start']).total_seconds()
    tats = [float(m['tat']) for m in (jobs or {}).get('mains') or []]      # TAT 는 TAT 로그의 값만. 종료 − 시작(자동 감지 포함) 값은 그래프 · 통계 구간에만 쓴다
    mg = int(case.get('margin_s') or 0)
    nodata = df.empty                  # 지표 데이터 없이 TAT 로그 · phase 로그만 있는 케이스 (BM 등)
    if nodata:
        ents = sorted({h for m in (jobs or {}).get('mains') or [] for h in m['hosts']}
                      | set((phase or {}).get('hosts') or []) | set(case.get('job_hosts') or []), key=_natural)
    state = {'n': 0, 'order': []}      # order: 문서에 실은 지표 순서 (Appendix 표본 수 표에 쓴다)

    # 그래프는 문서를 만들기 전에 모두 맡겨 둔다 (pool 이 있으면 여러 프로세스가 나눠 그린다). 문서에는 아래 순서대로 넣는다.
    by_metric = {m: g for m, g in df.groupby('metric', sort=False)}
    run = (0, dur) if mg else None
    ph_args = (phase['bands'], phase.get('load'), phase['total']) if phase else (None, None, None)
    plan, seq = {}, 0
    for m in in_doc:
        d = by_metric.get(m)
        if d is None:
            continue
        b = _bin(d)
        got = set(d['entity'])
        have = [e for e in ents if e in got]                          # 이 지표에 데이터가 있는 VM 만 선·범례에 넣는다
        items = []
        for i in range(0, len(have), LINES_PER_CHART):
            part = have[i:i + LINES_PER_CHART]
            seq += 1
            args = (d.loc[d['entity'].isin(part), ['entity', 'sec', 'value']], part, m, units.get(m, ''),
                    os.path.join(chart_dir, f'{seq:03d}.png'), b, {e: vm_color[e] for e in part}, run) + ph_args
            items.append((part, pool.submit(args) if pool is not None else None, args))
        plan[m] = (b, have, items)

    D = report_docx                      # 문서 서식 도우미: 소제목 _sub, 표 제목(위 · 왼쪽) _tcaption, 그림 제목(아래) _caption, 글머리표 설명 _notes

    def picture(path_or_fn, caption, notes=None):
        """그림 → 그림 제목(그림 아래) → 그림 설명(작은 글자 글머리표)."""
        doc.add_picture(path_or_fn, width=Cm(width_cm))
        doc.paragraphs[-1].alignment = WD_ALIGN_PARAGRAPH.CENTER
        D._caption(doc, caption)
        if notes:
            D._notes(doc, notes, small=True)

    def table(title, header, rows, **kw):
        D._tcaption(doc, f'표. {title}')
        D._table(doc, header, rows, **kw)

    def metric_block(m, level=2):
        """지표 1개: 소제목(지표 이름) → 그래프(선 = VM, 8대씩 나눔) → 그림 제목 → 설명."""
        b, have, items = plan[m]
        state['order'].append(m)
        D._sub(doc, m, level)
        missing = [e for e in ents if e not in have]
        info = [f'단위: {units.get(m) or "없음"}', f'수집 시스템: {systems[m]}']
        if by_role:
            info.insert(0, f'분류: {metrics.category(m)}')
        if b:
            info.append(f'그래프 값: {b}초 구간 평균')
        if missing:
            info.append(f'데이터 없는 VM: {", ".join(missing)}')
        for k, (part, fut, args) in enumerate(items):
            state['n'] += 1
            who = f' ({part[0]} ~ {part[-1]})' if len(items) > 1 else ''
            picture(pool.result(fut, args) if pool is not None else _chart(*args), f'그림. {m}{who}',
                    [' · '.join(info)] if k == len(items) - 1 else None)

    def stats_block(title, ms, level=2):
        D._sub(doc, f'{title} 통계', level)
        rows = []
        for m in ms:
            for e in ents:
                x = st[(st['entity'] == e) & (st['metric'] == m)]
                if len(x):
                    x = x.iloc[0]
                    rows.append([m, e, analyze.fmt(x['mean']), analyze.fmt(x['p95']), analyze.fmt(x['max']),
                                 units.get(m) or ''])
        table(f'{title} 통계 (잡 실행 구간)', ['지표', 'VM', '평균', 'p95', '최댓값', '단위'], rows)

    doc.add_heading(f'{cid} 성능 리포트', level=0)
    doc.add_paragraph(f'작성일: {date}')

    # 1. 케이스 식별
    doc.add_heading('1. 케이스 식별', level=1)
    end_txt = f'{case["end"]:%Y-%m-%d %H:%M:%S}' + (f' (자동 감지: {case.get("end_reason", "")} · 그래프와 통계 구간에만 사용, TAT 계산에 쓰지 않음)' if case.get('end_auto') else '')
    info = [
        ['케이스명', cid], ['테스트 그룹', case.get('group') or '없음'], ['설명', case.get('label') or '없음'], ['호스트', case.get('host') or ', '.join(sorted(df['host'].unique()))],
        ['잡 시작 시각', f'{case["start"]:%Y-%m-%d %H:%M:%S}'], ['잡 종료 시각', end_txt],
    ] + ([['VM 별 잡 종료 시각', ' · '.join(f'{vm} {t}' for vm, t in case['vm_ends'].items())]] if case.get('vm_ends') else []) + [
    ] + ([['VM 역할', ' · '.join(f'{n} {r_}' for n, r_ in case['roles']) + (' (자동 지정: 마지막 VM = SUB, 그 앞의 VM = MAIN)' if case.get('roles_auto') else '')]] if case.get('roles') else []) + [
    ] + ([['TAT', f'{sum(tats) / len(tats):,.2f} s (TAT 로그의 잡 elapsed 평균' + (f', VM {len(tats)}대 평균)' if len(tats) > 1 else ')')]] if tats else []) + [
        # TAT 는 TAT 로그의 값으로만 적는다. 잡 종료 시각 − 잡 시작 시각(자동 감지 포함)으로 구한 시간은 문서에 적지 않는다
        ['수집 점검', case.get('collection_check', '').split('] ', 1)[-1].split('\n')[0] or '없음'],
    ] + ([] if nodata else [['그래프 표시 구간', f'잡 시작 {mg // 60}분 전 ~ 종료 {mg // 60}분 후' if mg else '잡 실행 구간']]) + [
        ['VM', ', '.join(ents)],
        ['수집 지표', ' · '.join(f'{c} {len(ms)}종' for c, ms in groups) if not nodata else '없음 (TAT 로그 · phase 로그만 사용)'],
    ]
    if by_role:
        info.append(['지표 역할', R.summary(roles) + (f', 역할 미지정 {len(unassigned)}개'
                     + (' (Appendix A 수록)' if include_unassigned else ' (문서 미수록)') if unassigned else '')])
    table('케이스 정보', ['항목', '값'], info)
    if nodata:
        D._notes(doc, ['지표 데이터: 없음. TAT 로그와 phase 로그의 결과만 수록',
                       '수록 항목: ' + ', '.join(x for x in ('TAT' if (jobs or {}).get('mains') else '',
                                                            'phase 소요 시간' if phase else '', 'Appendix 잡 결과 표') if x)])
    else:
        D._notes(doc, ['그래프 가로축: 잡 시작 시각을 0초로 둔 경과 시간(Elapsed time)',
                       '그래프 선: VM 1대당 실선 1개, 색으로 구분',
                       '세로 점선: 잡 시작 · 종료 시각, 점선 바깥은 앞뒤 여유 구간' if mg else '',
                       '통계 기준: 잡 실행 구간(시작~종료 시각)의 수집값'])

    # 2. 요약 표: 역할 지정이 있으면 핵심 성능 지표, 없으면 기존 서버별 요약 표 순서
    doc.add_heading('2. 요약', level=1)
    tmains = (jobs or {}).get('mains') or []
    if tmains:                                   # TAT 요약: 열 = TAT 측정 VM, 행 = 평균(TAT) · 최소 · 최대 (· 기준선 대비)
        rows = [['TAT (잡 평균)'] + [f'{m["tat"]:,.2f}' for m in tmains],
                ['최소 시간 (가장 빨리 끝난 잡)'] + [f'{m["min"]:,.2f}' for m in tmains],
                ['최대 시간 (가장 늦게 끝난 잡)'] + [f'{m["max"]:,.2f}' for m in tmains],
                ['잡 수'] + [str(len(m['jobs'])) for m in tmains]]
        for b in tat_bases:                      # 기준선마다 한 행
            rows.append(['Degradation (%)' + (f' · 기준선 {bname(b)}' if len(tat_bases) > 1 else '')]
                        + [f'{jobs_mod.degradation(m["tat"], float(b["value"])):+.2f}' for m in tmains])
        table('TAT 요약 (s)', ['항목'] + [(', '.join(m['hosts']) or m['label']) + (f' · {m["code"]}' if len({x['code'] for x in tmains}) > 1 else '')
                                        for m in tmains], rows)
        D._notes(doc, ['TAT: VM 마다 TAT 측정 잡(동시에 시작한 잡 세트)의 elapsed 평균 · 최소 · 최대는 그 세트 안의 잡 elapsed',
                       ] + [f'Degradation 기준선: {bname(b)} {float(b["value"]):,.2f} s' + (f' ({b["src"]})' if b.get('src') else '')
                            for b in tat_bases] + ['잡별 값: Appendix 잡 결과 표'])
    core = R.members(roles, R.ROLES[0])
    pick = units_mod.same_metric(present)          # 단위를 GB · Gbps 로 바꿨어도 같은 지표를 찾는다
    summary = list(SUMMARY_PRIORITY)
    if pick(units_mod.THP_COVERAGE) is None:   # 계산한 THP Coverage 가 없으면 데이터에 있는 VM 전체 THP coverage 지표를 요약 표에 넣는다
        cov = next((m for m in present if ' · ' not in m and units_mod._is_coverage(m)), None)
        if cov:
            summary[summary.index(units_mod.THP_COVERAGE)] = cov
    keys = [] if nodata else (core or list(dict.fromkeys(filter(None, map(pick, summary)))) or metrics.flat(present)[:6])
    head = '핵심 성능 지표' if core else '주요 지표'
    rows = []
    for e in ents:
        r = [e]
        for m in keys:
            x = st[(st['entity'] == e) & (st['metric'] == m)]
            edge = 'min' if metrics.is_remaining(m) else 'max'
            r += [analyze.fmt(x['mean'].iloc[0]), analyze.fmt(x[edge].iloc[0])] if len(x) else ['', '']
        rows.append(r)
    # 머리글 두 줄: 윗줄에 지표 이름을 한 번만(평균 칸 위), 아랫줄에 평균 · 최대. 병합 칸은 컨플루언스로 가져올 때 깨질 수 있어 쓰지 않는다
    if not nodata:
        table(f'VM별 {head} 평균 · 최대', ['VM'] + [x for m in keys for x in (m, '')], rows,
              header2=[''] + [x for m in keys for x in ('평균', '최소' if metrics.is_remaining(m) else '최대')])
        D._notes(doc, ['지표별 평균과 최대를 각각 기재',
                       '남은 자원 지표(여유 메모리, 잔여 swap): 최대 대신 최솟값 기재',
                       '미수집 지표: 빈 칸'])
    bgets = [(b, base_lookup(b['sm'])) for b in bases] if not nodata else []
    for base_, bget in bgets:                    # 기준선 대비 주요 지표: 요약 표와 같은 지표의 평균을 기준선 대표 케이스의 평균과 비교 (기준선마다 표 1개)
        rows = []
        for e in ents:
            for m in keys:
                x = st[(st['entity'] == e) & (st['metric'] == m)]
                hit = bget(m, e)
                if len(x) and hit:
                    v = float(x['mean'].iloc[0])
                    rows.append([e, m, analyze.fmt(v), hit[0], analyze.fmt(hit[1]), _base_diff(v, hit[1], units.get(m))])
        if rows:
            table(f'기준선 {base_["name"]} 대비 {head} 평균', ['VM', '지표', '평균', '기준선 VM', '기준선 평균', '차이'], rows)
            D._notes(doc, [f'기준선: {base_["name"]} 대표 케이스의 잡 실행 구간 평균',
                           '차이: (평균 − 기준선 평균) ÷ 기준선 평균 × 100, % 단위 지표는 두 값의 차(%p)',
                           '기준선 VM: 이름이 같은 VM, 없으면 이름 끝(예: vm01)이 같은 VM, 기준선에 VM 이 하나뿐이면 그 VM',
                           '전체 지표 표: Appendix 기준선 대비 지표'])
        else:
            D._notes(doc, [f'기준선 {base_["name"]}: 대표 케이스에 같은 지표가 없어 지표 비교를 하지 않음'])

    no = 3
    mains = (jobs or {}).get('mains') or []
    conc = (jobs or {}).get('conc') or []
    # 잡 결과 표(TAT 잡별 elapsed · phase 별 소요 시간 · 동시 실행 잡 표)는 Appendix 로 모은다. 본문에는 결과와 그림만 둔다.
    appx = []                                   # Appendix 에서 그릴 함수 목록 (본문 순서대로)
    job_letter = 'ABCDEF'[1 if (by_role and include_unassigned and unassigned) else 0]
    job_appx = f'Appendix {job_letter}'

    # TAT (TAT 측정 잡이 있을 때). VM 여러 대에서 돌렸으면 VM 마다 따로 적는다
    if mains:
        doc.add_heading(f'{no}. TAT', level=1)
        no += 1
        D._notes(doc, ['TAT 측정 잡: 케이스 잡 시작 시각 앞뒤 2분 안에 시작한 세트 (VM별 판정, TAT 로그 기록 기준)',
                       'TAT: 해당 세트 잡 elapsed 평균',
                       f'잡별 elapsed 표: {job_appx}'])
        for m in mains:
            form = '개별형' if m['form'] == 'individual' else '일괄형'
            sp = m['max'] - m['min']
            D._sub(doc, m['label'], 2)
            lines = [f'TAT: {m["tat"]:,.2f} s (잡 {len(m["jobs"])}개 평균, {form}, 호스트 {", ".join(m["hosts"]) or "기록 없음"})',
                     f'잡 간 편차(최대 − 최소): {sp:,.2f} s (평균 대비 {sp / m["tat"] * 100:.2f}%)']
            if m['other_sets']:
                lines.append(f'제외한 실행: 같은 VM 의 동일 잡 {m["other_sets"]}건 (시작 {", ".join(m.get("other_starts") or [])}). '
                             '케이스 잡 시작 시각과 불일치로 TAT 산출에서 제외')
            D._notes(doc, lines)
        if tat_bases:                              # 기준선 대비 Degradation 표 (본문): VM × 기준선. 잡별 elapsed 표는 Appendix
            D._sub(doc, 'TAT 와 기준선 대비 Degradation', 2)
            many = len(tat_bases) > 1
            if many:                               # 기준선 여러 개: VM 마다 한 행, 기준선마다 Degradation 열
                table('TAT 와 기준선 대비 Degradation', ['VM', 'TAT (s)'] + [f'Degradation (%) · 기준선 {bname(b)}' for b in tat_bases],
                      [[', '.join(m['hosts']) or m['label'], f'{m["tat"]:,.2f}']
                       + [f'{jobs_mod.degradation(m["tat"], float(b["value"])):+.2f}' for b in tat_bases] for m in mains])
            else:
                b = tat_bases[0]
                table('TAT 와 기준선 대비 Degradation', ['VM', 'TAT (s)', '기준선', '구분', '기준선 TAT (s)', 'Degradation (%)'],
                      [[', '.join(m['hosts']) or m['label'], f'{m["tat"]:,.2f}', bname(b), b.get('kind') or '', f'{float(b["value"]):,.2f}',
                        f'{jobs_mod.degradation(m["tat"], float(b["value"])):+.2f}'] for m in mains])
            notes = ['Degradation = (TAT − 기준선 TAT) ÷ 기준선 TAT × 100, 양수는 기준선 대비 TAT 증가']
            for b in tat_bases:
                pre = f'기준선 {bname(b)} ' if many else '기준선 '
                notes += [(f'기준선 {bname(b)}: TAT {float(b["value"]):,.2f} s' + (f' ({b["kind"]})' if b.get('kind') else '') if many else ''),
                          (f'{pre}TAT 출처: {b["src"]}' if b.get('src') else ''),
                          (f'{pre}조건: {b["cond"]}' if b.get('cond') else ''),
                          (f'{pre}비고: {b["note"]}' if b.get('note') and b.get('note') != bname(b) else '')]
            D._notes(doc, notes)

        rmains = ((ref or {}).get('jobs') or {}).get('mains') or []
        if rmains:                                 # 비교 기준 케이스 대비 (본문). VM 은 이름 끝(예: vm01)이 같은 것끼리 짝짓는다
            def tail(h):
                m_ = re.search(r'([A-Za-z]+\d+)$', str(h))
                return m_.group(1).lower() if m_ else str(h).lower()

            def pair(m):
                same = [r for r in rmains if r['code'] == m['code']] or rmains
                return next((r for r in same if {tail(h) for h in r['hosts']} & {tail(h) for h in m['hosts']}), same[0])
            D._sub(doc, 'TAT 와 비교 기준 케이스 대비', 2)
            rows = []
            for m in mains:
                r = pair(m)
                rows.append([', '.join(m['hosts']) or m['label'], f'{m["tat"]:,.2f}', ref['name'], ', '.join(r['hosts']) or r['label'],
                             f'{r["tat"]:,.2f}', f'{jobs_mod.degradation(m["tat"], r["tat"]):+.2f}'])
            table('TAT 와 비교 기준 케이스 대비', ['VM', 'TAT (s)', '비교 기준 케이스', '기준 케이스 VM', '기준 케이스 TAT (s)', '차이 (%)'], rows)
            D._notes(doc, ['차이 = (TAT − 기준 케이스 TAT) ÷ 기준 케이스 TAT × 100, 양수는 기준 케이스보다 TAT 가 긺',
                           'VM 짝: 이름 끝의 글자와 번호(예: vm01)가 같은 TAT 측정 잡. 없으면 기준 케이스의 첫 TAT 측정 잡',
                           (f'비교 기준 케이스: {ref["name"]} ({ref["note"]})' if ref.get('note') else '')])

        def tat_tables():
            D._sub(doc, 'TAT 측정 잡 (TAT 로그 기준)', 2)
            for m in mains:
                nj = len(m['jobs'])
                sp = m['max'] - m['min']
                D._sub(doc, f'{m["label"]} 잡별 elapsed', 3)
                table(f'{m["label"]} 잡별 elapsed', ['잡', '호스트', '시작', '종료', 'elapsed (s)'],
                      [[n, h, a, z, f'{e:,.2f}'] for n, h, a, z, e in m['jobs']]
                      + [[f'잡 {nj}개 평균 (TAT)', '', '', '', f'{m["tat"]:,.2f}'],
                         ['최대 − 최소', '', '', '', f'{sp:,.2f} (평균 대비 {sp / m["tat"] * 100:.2f}%)']])
        appx.append(tat_tables)

    # phase 소요 시간 (phase 소요 시간 CSV 가 연결된 케이스만)
    if phase:
        doc.add_heading(f'{no}. phase 소요 시간', level=1)
        no += 1
        exp = phase.get('expected')
        D._notes(doc, [f'집계 기준: 잡 {phase["jobs"]}개의 단계별 self 시간 평균'
                       + (f' (동시 실행 {exp}잡 중 {phase["jobs"]}잡 기록)' if exp and exp > phase['jobs'] else ''),
                       'self 시간: 하위 단계를 제외한 해당 단계 자체의 소요 시간',
                       (f'Load: {phase_mod.LOAD_STAGE} 단계 종료까지의 누적 시간({phase_mod.LOAD_STAGE}_total) 평균, Compute: 전체 − Load'
                        if phase.get('load') else ''),
                       f'단계별 시작 · 종료 · self 시간 표: {job_appx}'])
        main = next((m for m in mains if set(m['hosts']) & set(phase.get('hosts') or [])), mains[0] if mains else None)
        if main:
            diff = phase['total'] - main['tat']
            D._notes(doc, [f'phase 합계와 TAT: {phase["total"]:,.2f} s / {main["tat"]:,.2f} s (차이 {diff:+,.2f} s, 비교 대상 {main["label"]})'
                           + (', 두 기록의 잡 수 불일치' if phase['jobs'] != len(main['jobs']) else '')])
        state['n'] += 1
        rph = (ref or {}).get('phase')
        bphs = [(b['name'], (b.get('sm') or {}).get('phase')) for b in bases]
        bphs = [(n, ph) for n, ph in bphs if ph and ph.get('total')]
        D._sub(doc, 'phase별 self 시간 누적', 2)
        D._notes(doc, [f'기준선 {n}: phase 합계 {bph["total"]:,.2f} s, 이 케이스 {phase["total"]:,.2f} s '
                       f'(차이 {(phase["total"] - bph["total"]) / bph["total"] * 100:+.2f}%)' for n, bph in bphs] + [
                       (f'비교 기준 케이스 {ref["name"]}: phase 합계 {rph["total"]:,.2f} s, 이 케이스 {phase["total"]:,.2f} s '
                        f'(차이 {(phase["total"] - rph["total"]) / rph["total"] * 100:+.2f}%)' if rph else '')])
        left = [x for x, ok in (('기준선' + (f' {len(bphs)}개' if len(bphs) > 1 else ''), bphs), ('비교 기준 케이스', rph)) if ok]
        picture(_phase_stack(os.path.join(chart_dir, 'phase_stack.png'), [(f'{n} (기준선)', bph) for n, bph in bphs]
                             + ([(f'{ref["name"]} (기준)', rph)] if rph else []) + [(cid, phase)]),
                '그림. phase별 self 시간 누적' + (f' (왼쪽부터 {", ".join(left)}, 이 케이스)' if left else ''),
                ['막대 구성: 실행 순서대로 아래부터 누적',
                 '' if nodata else '시계열 그래프 배경: phase 구간 (교대 음영, 전체의 3% 이상 단계만 이름 표기'
                 + (', 주황 점선은 Load · Compute 경계)' if phase.get('load') else ')')])

        def phase_tables():
            D._sub(doc, 'phase 소요 시간 (phase 로그 기준)', 2)
            table('phase별 소요 시간 (잡 평균)', ['단계 (phase)', '시작 (s)', '종료 (s)', 'self 시간 (s)', '비율 (%)'],
                  [[n, f'{a:,.0f}', f'{z:,.0f}', f'{v:,.0f}', f'{r:.1f}' if r is not None else '']
                   for n, a, z, v, r in phase_mod.table_rows(phase)])
            pj = phase.get('per_job') or []
            if pj:                                 # 잡별 결과: 행 = 단계, 열 = 잡 + 평균
                D._sub(doc, 'phase 잡별 self 시간', 3)
                table('phase 잡별 self 시간 (s)', ['단계 (phase)'] + [j['name'] for j in pj] + ['잡 평균'],
                      [[st_] + [f'{j["self"][st_]:,.0f}' if j['self'].get(st_) is not None else '' for j in pj] + [f'{avg:,.0f}']
                       for st_, avg in phase['stages']]
                      + [['단계 합계 (phase 로그)'] + [f'{j["total"]:,.0f}' for j in pj] + [f'{phase["total"]:,.0f}']])
                D._notes(doc, ['잡 시작 시각: ' + ' · '.join(f'{j["name"]} {j["start"]}' for j in pj if j.get('start'))])
        appx.append(phase_tables)

    # 동시 실행 잡 (잡 TAT 원장에 TAT 측정 잡과 종류가 다른 잡이 있을 때)
    if conc:
        doc.add_heading(f'{no}. 동시 실행 잡', level=1)
        no += 1
        ref = 'TAT 측정 잡 실행 구간' if mains else '케이스 실행 구간'
        D._notes(doc, ['세트: 동일 잡 종류 · 동일 호스트에서 시작 시각 차이 10초 이내인 잡 묶음',
                       f'기준 구간: {ref} ({jobs["window"][0]} ~ {jobs["window"][1]})',
                       '기준 구간 중 시작한 세트: 기준 구간 시작 10초 전부터 기준 구간 종료까지 시작한 세트',
                       '동시 실행 잡의 TAT: 기준 구간 중 시작한 세트마다 잡 elapsed 평균을 구하고, 그 세트 평균들을 다시 평균한 값',
                       f'잡 요약 · 가동 구간 · 세트별 · 잡별 표: {job_appx}'])
        for g in conc:
            D._sub(doc, g['label'], 2)
            D._notes(doc, [f'기준 구간 중 시작한 세트: {g["sets_in_window"]}회 (총 {g["sets"]}세트 · {g["jobs"]}잡)',
                           (f'TAT: {g["mean"]:,.2f} s (기준 구간 중 시작한 세트 {g["tat_sets"]}회의 세트 평균을 평균, 잡 elapsed 최소 {g["min"]:,.2f} · 최대 {g["max"]:,.2f})'
                            if g.get('tat_sets') else f'잡 elapsed: 세트 평균의 평균 {g["mean"]:,.2f} s (최소 {g["min"]:,.2f} · 최대 {g["max"]:,.2f}, 기준 구간 중 시작한 세트 없음)'),
                           f'기준 구간 대비 가동 구간: {g["coverage_pct"]:.1f}%'])
            state['n'] += 1
            gpath = os.path.join(chart_dir, f'jobs_{state["n"]:03d}.png')
            picture(_conc_chart(gpath, g, jobs_mod.COLORS['dot'], *ph_args), f'그림. {g["label"]} 잡별 elapsed (세트 시작 시각 기준)',
                    ['점: 잡 · 선: 세트 평균 · 숫자: 세트 평균 elapsed',
                     '가로축: 기준 구간 시작부터 세트 시작까지의 경과 시간' + (' · 배경: phase 구간' if phase else '')])

        def conc_tables():
            D._sub(doc, '동시 실행 잡 (TAT 로그 기준)', 2)
            for g in conc:
                D._sub(doc, f'{g["label"]} 잡 요약', 3)
                table(f'{g["label"]} 잡 요약', ['항목', '값'], [
                    [f'{ref} 중 시작한 세트', f'{g["sets_in_window"]}회'],
                    ['총 세트 / 총 잡', f'{g["sets"]}세트 / {g["jobs"]}잡 (세트당 {g["jobs_per_set"]:g}잡)'],
                    ['잡 elapsed 평균 / 최소 / 최대', f'{g["mean"]:,.2f} / {g["min"]:,.2f} / {g["max"]:,.2f} s'],
                    ['첫 세트 시작 / 마지막 세트 종료', f'{g["first_start"]} / {g["last_end"]}']])
                D._sub(doc, f'{g["label"]} 가동 구간', 3)
                table(f'{g["label"]} {ref} 대비 가동 구간', ['항목', '값'], [
                    ['기준 구간', f'{g["window_s"]:,.0f} s'],
                    ['가동 구간 (기준 구간 안, 세트 간 겹침 제거)', f'{g["busy_s"]:,.0f} s (기준 구간의 {g["coverage_pct"]:.1f}%)'],
                    ['기준 구간 밖 가동 시간', f'{g["outside_s"]:,.0f} s'],
                    ['세트 간 겹침으로 중복 제거한 시간', f'{g["overlap_s"]:,.0f} s'],
                    ['최대 공백 (기준 구간 시작 전 · 종료 후 포함)', f'{g["max_gap_s"]:,.0f} s'],
                    ['첫 세트 시작 전 / 마지막 세트 종료 후 공백', f'{g["head_gap_s"]:,.0f} s / {g["tail_gap_s"]:,.0f} s']])
                D._sub(doc, f'{g["label"]} 세트별 실측', 3)
                table(f'{g["label"]} 세트별 실측', ['세트', '세트 시작 (s)', '잡 수', '잡 elapsed 평균 (s)', '최소 (s)', '최대 (s)'],
                      [[i, f'{a:,.0f}', n, f'{m:,.2f}', f'{lo:,.2f}', f'{hi:,.2f}']
                       for i, (a, n, m, lo, hi) in enumerate(g['set_rows'], 1)])
                D._sub(doc, f'{g["label"]} 잡별 elapsed', 3)
                table(f'{g["label"]} 잡별 elapsed', ['세트', '잡', '시작', '종료', 'elapsed (s)'],
                      [[i, n, a, z, f'{e:,.2f}'] for i, js in enumerate(g['set_jobs'], 1) for n, a, z, e in js])
        appx.append(conc_tables)

    # 본문: 역할별 절(역할 지정이 있을 때) 또는 분류별 절(기본 양식). 지표마다 소제목(제목 2)
    body = role_groups if by_role else groups
    for sec_no, (title, ms) in enumerate(body, start=no):
        doc.add_heading(f'{sec_no}. {title}', level=1)
        D._notes(doc, [f'{title}: {metrics.ROLE_DESC[title]}' if by_role else '',
                       f'데이터 출처: {", ".join(sorted({systems[m] for m in ms}))}'])
        for m in ms:
            metric_block(m, 2)
        stats_block(title if by_role else f'{title} 지표', ms, 2)

    # Appendix: 역할 미지정 지표(옵션), 잡 결과 표, 데이터 출처, 지표별 표본 수, 데이터 가용성(문서 끝)
    letters = iter('ABCDEF')
    if by_role and include_unassigned and unassigned:
        doc.add_heading(f'Appendix {next(letters)}. 역할 미지정 지표', level=1)
        D._notes(doc, ['역할을 지정하지 않은 지표의 분류별 그래프와 통계'])
        for cat, ms in metrics.ordered(unassigned):
            D._sub(doc, cat, 2)
            for m in ms:
                metric_block(m, 3)
            stats_block(f'{cat} 지표', ms, 3)

    allrec = (jobs or {}).get('all') or []
    if allrec:                               # TAT 로그 전체 기록: 이 케이스에 연결된 잡 전부를 한 표에 (VM · 시작 시각 순서)
        def all_table():
            D._sub(doc, 'TAT 로그 전체 기록', 2)
            kinds = {}
            for r in allrec:
                kinds[r[6]] = kinds.get(r[6], 0) + 1
            D._notes(doc, ['기록: 이 케이스의 VM · 실행 구간에 연결된 TAT 로그의 잡 전부 (' + ' · '.join(f'{k} {v}건' for k, v in kinds.items()) + ')',
                           '분류: TAT 측정 잡 = TAT 계산에 쓴 세트, 동시 실행 잡 = 다른 잡 종류, TAT 계산에서 제외 = TAT 측정 잡과 같은 잡 종류의 다른 실행'])
            table('TAT 로그 전체 기록', ['VM', '잡 종류', '잡', '시작', '종료', 'elapsed (s)', '분류'],
                  [[h, code, info, a, z, f'{e:,.2f}', cls] for h, code, info, a, z, e, cls in allrec])
        appx.append(all_table)

    if appx:                                 # 잡 결과 표: TAT · phase 소요 시간 · 동시 실행 잡 · TAT 로그 전체 기록 (본문 순서)
        doc.add_heading(f'Appendix {next(letters)}. 잡 결과 표', level=1)
        for fn in appx:
            fn()

    btabs = []                               # 기준선 대비 지표 전체: 문서에 실은 지표 전부 (기준선마다 표 1개)
    for base_, bget in bgets:
        brows = []
        for m in dict.fromkeys(state['order'] or in_doc):
            for e in ents:
                x = st[(st['entity'] == e) & (st['metric'] == m)]
                hit = bget(m, e)
                if len(x) and hit:
                    v = float(x['mean'].iloc[0])
                    brows.append([m, e, analyze.fmt(v), hit[0], analyze.fmt(hit[1]), _base_diff(v, hit[1], units.get(m))])
        if brows:
            btabs.append((base_['name'], brows))
    if btabs:
        doc.add_heading(f'Appendix {next(letters)}. 기준선 대비 지표', level=1)
        D._notes(doc, ['기준선: ' + ', '.join(n for n, _ in btabs) + ' 대표 케이스의 잡 실행 구간 평균',
                       '차이: (평균 − 기준선 평균) ÷ 기준선 평균 × 100, % 단위 지표는 두 값의 차(%p)',
                       '기준선에 없는 지표 · VM: 표에서 제외'])
        for n, brows in btabs:
            if len(btabs) > 1:
                D._sub(doc, f'기준선 {n}', 2)
            table(f'기준선 {n} 대비 지표 평균', ['지표', 'VM', '평균', '기준선 VM', '기준선 평균', '차이'], brows)

    doc.add_heading(f'Appendix {next(letters)}. 데이터 출처', level=1)
    if nodata:
        D._notes(doc, ['지표 데이터 파일: 없음',
                       '사용한 데이터: TAT 로그(잡 TAT 원장)' + (', phase 로그(phase 소요 시간 CSV)' if phase else '')])
        os.makedirs(os.path.dirname(path) or '.', exist_ok=True)
        docx_base.confluence_safe(doc)
        text = docx_base.text_of(doc)
        return _save(doc, path, log), state['n'], text
    rows = []
    for cat, ms in metrics.ordered(in_doc):
        for sysname in sorted({systems[m] for m in ms}):
            k = sum(1 for m in ms if systems[m] == sysname)
            rows.append([cat, f'{k}종', sysname, '데이터 파일의 시각 그대로 (변환 없음)'])
    table('분류별 데이터 출처', ['분류', '지표 수', '수집 시스템', '시간대'], rows)

    doc.add_heading(f'Appendix {next(letters)}. 지표별 표본 수', level=1)
    D._notes(doc, ['집계 범위: 잡 실행 구간(시작~종료 시각)',
                   '판독: 동일 지표에서 VM 간 표본 수가 다르면 해당 VM 의 수집 누락 또는 수집 간격 차이 확인 필요',
                   '미수집: 빈 칸'])
    nmap = {(r.metric, r.entity): int(r.n) for r in st[['metric', 'entity', 'n']].itertuples()}
    rows = [[m] + [f'{nmap[(m, e)]:,}' if (m, e) in nmap else '' for e in ents] for m in dict.fromkeys(state['order'])]
    table('지표별 · VM별 표본 수', ['지표'] + ents, rows)

    doc.add_heading(f'Appendix {next(letters)}. 데이터 가용성', level=1)
    rows = []
    run_df = df[df['in_run']] if 'in_run' in df else df
    for (e, sysname), g in run_df.groupby(['entity', 'source_system']):
        t = g.drop_duplicates('t')['t']
        rows.append([e, sysname, f'{len(t):,}', f'{t.min():%H:%M:%S}', f'{t.max():%H:%M:%S}', f'{_gaps(t):,.0f}'])
    rows.sort(key=lambda r: (_natural(r[0]), r[1]))
    D._sub(doc, 'VM · 수집 시스템별 가용성', 2)
    table('VM · 수집 시스템별 가용성 (잡 실행 구간)', ['VM', '수집 시스템', '표본 시각 수', '첫 표본', '마지막 표본', '최대 공백 (s)'], rows)
    iss = case.get('collection_issues') or []
    D._sub(doc, '수집 끊김 점검', 2)
    D._notes(doc, ['판정 기준: 잡 실행 구간 안에서 정상 표본 간격의 2.5배 또는 정상 간격 + 60초를 넘는 공백'])
    if iss:
        table('수집 끊김 구간', ['VM', '수집 시스템', '종류', '시작', '끝', '길이 (분)', '정상 간격 (s)'],
              [[x['vm'], x['system'], x['kind'], f'{x["from"]:%Y-%m-%d %H:%M:%S}', f'{x["to"]:%Y-%m-%d %H:%M:%S}',
                f'{x["sec"] / 60:.1f}', f'{x["interval"]:g}' if x['interval'] else ''] for x in iss])
    else:
        D._notes(doc, ['결과: 수집 끊김 없음'])

    os.makedirs(os.path.dirname(path) or '.', exist_ok=True)
    docx_base.confluence_safe(doc)       # 컨플루언스 Word 가져오기에서 표가 깨지지 않게 '|' 등을 바꾼다
    text = docx_base.text_of(doc)        # 통제 용어 검사용: 저장한 파일을 다시 열지 않는다 (DRM 대책)
    return _save(doc, path, log), state['n'], text
