"""자동 시험: 견본 데이터로 리포트를 만들어 DEVELOPER.md 3절의 설계 규칙을 검사한다.
사용: python tests/check_release.py   (패키지 폴더 어디서 실행해도 된다. 결과는 임시 폴더에 만들고 지운다)"""
import csv
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
FAIL = []


def check(name, ok, detail=''):
    print(('통과  ' if ok else '실패  ') + name + (f'  ({detail})' if detail and not ok else ''))
    if not ok:
        FAIL.append(name)


def body_items(doc):
    """문서 본문을 순서대로: ('p', 문단) · ('t', 표)."""
    from docx.table import Table
    from docx.text.paragraph import Paragraph
    out = []
    for el in doc.element.body.iterchildren():
        if el.tag.endswith('}p'):
            out.append(('p', Paragraph(el, doc)))
        elif el.tag.endswith('}tbl'):
            out.append(('t', Table(el, doc)))
    return out


def check_docx(path, terms):
    import docx
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    d = docx.Document(path)
    name = os.path.basename(path)
    items = body_items(d)
    h1 = [p.text for k, p in items if k == 'p' and p.style.name == 'Heading 1']
    body = [re.sub(r'^\d+\. ', '', h) for h in h1 if not h.startswith('Appendix')]
    want = ['케이스 식별', '요약', 'TAT', 'phase 소요 시간', '동시 실행 잡']
    seen = [h for h in body if h in want]
    check(f'{name}: 절 순서', seen == [w for w in want if w in seen] and body[:2] == want[:2], str(body))
    nums = [int(h.split('.')[0]) for h in h1 if not h.startswith('Appendix')]
    check(f'{name}: 절 번호 연속', nums == list(range(1, len(nums) + 1)))
    appx = [h.split('. ', 1)[1] for h in h1 if h.startswith('Appendix')]
    tail = ['데이터 출처', '지표별 표본 수', '데이터 가용성']
    check(f'{name}: Appendix 구성', appx[-3:] == tail and [h[9] for h in h1 if h.startswith('Appendix')] == list('ABCDEF'[:len(appx)]), str(appx))
    has_jobs = any(h in seen for h in want[2:])
    check(f'{name}: 잡 결과 표는 Appendix', ('잡 결과 표' in appx) == has_jobs)
    # 본문 TAT · phase · 동시 실행 잡 절에는 표가 없어야 한다
    cur, bad = '', 0
    for k, x in items:
        if k == 'p' and x.style.name == 'Heading 1':
            cur = re.sub(r'^\d+\. ', '', x.text)
        elif k == 't' and cur in want[2:]:
            deg = cur == 'TAT' and x.rows[0].cells[-1].text == 'Degradation (%)'      # 기준선 대비 표만 본문에 둔다
            bad += not deg
    check(f'{name}: TAT · phase · 동시 실행 잡 본문에 잡 결과 표 없음 (기준선 대비 표 제외)', bad == 0)
    if 'TAT' in seen:
        check(f'{name}: 기준선을 주면 TAT 절에 Degradation 표', any(t.rows[0].cells[-1].text == 'Degradation (%)' for t in d.tables))
    # 표 제목: 모든 표 바로 위, 왼쪽 정렬, '표. ' 로 시작
    bad = []
    for i, (k, x) in enumerate(items):
        if k == 't':
            prev = items[i - 1][1] if i and items[i - 1][0] == 'p' else None
            if prev is None or not prev.text.startswith('표. ') or prev.alignment not in (None, WD_ALIGN_PARAGRAPH.LEFT):
                bad.append(prev.text[:30] if prev is not None else '제목 없음')
    check(f'{name}: 표 제목은 표 위 · 왼쪽', not bad, str(bad[:3]))
    # 그림 제목: 그림 문단 바로 아래
    bad = 0
    pars = [x for k, x in items if k == 'p']
    for i, p in enumerate(pars):
        if p._element.xpath('.//w:drawing'):
            nxt = pars[i + 1].text if i + 1 < len(pars) else ''
            bad += not nxt.startswith('그림. ')
        if p.text.startswith('그림. ') and not (i and pars[i - 1]._element.xpath('.//w:drawing')):
            bad += 1
    check(f'{name}: 그림 제목은 그림 아래', bad == 0)
    cells = [c.text for t in d.tables for r in t.rows for c in r.cells]
    text = '\n'.join([p.text for p in d.paragraphs] + cells)
    check(f'{name}: 문서에 | 없음', '|' not in text)
    check(f'{name}: 값 없는 칸은 빈 칸(- 없음)', not any(c.strip() == '-' for c in cells))
    merged = len(d.element.body.xpath('.//w:gridSpan | .//w:vMerge'))
    check(f'{name}: 병합 칸 없음', merged == 0)
    check(f'{name}: 원 데이터 표기 없음', '원 데이터' not in text)
    hit = sorted({t.get('show', t['ban']) for t in terms if re.search(t['ban'], text)})
    check(f'{name}: 통제 용어 0건', not hit, str(hit))
    s = d.sections[0]
    w, h = round(s.page_width / 360000, 1), round(s.page_height / 360000, 1)
    check(f'{name}: A4 세로 용지', (w, h) == (21.0, 29.7), f'{w} x {h}')
    # 지표 소제목: 지표 절의 그림마다 같은 이름의 제목 2
    h2 = {p.text for p in d.paragraphs if p.style.name in ('Heading 2', 'Heading 3')}
    figs = [p.text[4:] for p in d.paragraphs if p.text.startswith('그림. ')]
    miss = [f for f in figs if not any(f == x or f.startswith(x + ' (') for x in h2)]
    check(f'{name}: 그림마다 소제목', not miss, str(miss[:3]))
    return h1


def unit_checks(tmp):
    import pandas as pd
    from perfreport import jobs, phase, runwin, units, report_case, docx_base

    # 열 이름 자동 인식 CSV: 수집기 로컬 CSV(호스트 열 없음, 파일 이름에 호스트)와 열 이름이 다른 CSV
    from perfreport import ingest
    from perfreport.build import load_profiles, APP_DIR
    profs = load_profiles(os.path.join(APP_DIR, 'profiles', 'inputs'))
    a1 = os.path.join(tmp, 'ops_metric_bm01_20260105-095000_001.csv')
    open(a1, 'w', encoding='utf-8').write('Timestamp,EpochSec,IPC_Ratio,THP_Coverage_Pct\n2026-01-05 10:00:00,1767574800,1.1,50\n2026-01-05 10:00:30,1767574830,1.2,51\n')
    a2 = os.path.join(tmp, 'perf_custom.csv')
    open(a2, 'w', encoding='utf-8').write('date_time,server,perf cycles\n2026/01/05 10:00:00,bm01,1000\n2026/01/05 10:00:30,bm01,1100\n')
    d1 = ingest.load_source({'path': a1, 'profile': ingest.detect_profile(a1, profs)}, profs[ingest.detect_profile(a1, profs)])
    d2 = ingest.load_source({'path': a2, 'profile': ingest.detect_profile(a2, profs)}, profs[ingest.detect_profile(a2, profs)])
    check('자동 인식 CSV: 파일 이름의 호스트 · EpochSec 제외', set(d1['entity']) == {'bm01'} and sorted(set(d1['metric'])) == ['IPC_Ratio', 'THP_Coverage_Pct'],
          str(sorted(set(d1['metric']))))
    check('자동 인식 CSV: 시각 · 대상 열 이름이 다른 파일', set(d2['entity']) == {'bm01'} and list(set(d2['metric'])) == ['perf cycles'] and d2['t'].notna().all())
    tpl = open(os.path.join(APP_DIR, 'perfreport', 'template.html'), encoding='utf-8').read()
    check('HTML: 지표 표시 형식(시계열 · 막대 · 표)과 막대의 값 선택', all(k in tpl for k in ('id="formSeg"', 'id="valSeg"', 'function drawStat', 'function formRow')))
    check('HTML: 첫 번째 선 대비 차이 열 없음, 차이 기준 기본 비교 안 함', '첫 번째 선' not in tpl and '(비교 안 함)' in tpl)
    from perfreport import palette as _P
    pi_, pk_ = _P.parse_case_colors('파랑 계열: 2, 3')
    cc_ = _P.case_colors(pi_, pk_)
    bad_ = False
    try:
        _P.parse_case_colors('파랑 계열: 9')
    except ValueError:
        bad_ = True
    check('문서 색 지정: 고른 색이 VM 1, VM 2 순서로 먼저, 남은 VM 은 그 계열의 쓰지 않은 색',
          cc_[:3] == [_P.PALETTES[0][1][1], _P.PALETTES[0][1][2], _P.PALETTES[0][1][0]] and len(set(cc_)) == 8
          and _P.case_colors_text(pi_, pk_) == '파랑 계열: 2, 3' and _P.parse_case_colors('') == (None, []) and bad_, str(cc_[:3]))
    from perfreport import compare as _C
    src_ = open(os.path.join(APP_DIR, 'perfreport', 'compare.py'), encoding='utf-8').read()
    check('비교 리포트: 케이스의 색 지정 글(색 계열: 색 번호)을 VM 색으로 씀',
          'P.case_colors(pi_, picks_)' in src_
          and _P.case_colors(*_P.parse_case_colors('초록 계열: 3, 4'))[:2] == [_P.PALETTES[3][1][2], _P.PALETTES[3][1][3]]
          and _P.case_colors(*_P.parse_case_colors('초록 계열')) == _P.PALETTES[3][1])
    g_ = _P.PALETTES[3][1]
    dfc_ = pd.DataFrame([{'case': c, 'entity': e} for c, es in (('A', ['h-vm01', 'h-vm02', 'h-vm04']), ('B', ['h-vm01', 'h-vm02', 'h-vm03'])) for e in es])
    sel_ = [{'id': 'A', 'colors': g_, 'case': {'roles': [('vm01', 'MAIN'), ('vm02', 'SUB')]}},
            {'id': 'B', 'colors': g_, 'case': {'roles': [('vm01', 'MAIN'), ('vm03', 'MAIN'), ('vm02', 'SUB')]}},
            {'id': 'C', 'colors': _P.case_colors(3, [6, 7]), 'picked': True, 'case': {}}]
    dfc_ = pd.concat([dfc_, pd.DataFrame([{'case': 'C', 'entity': 'h-vm01'}, {'case': 'C', 'entity': 'h-vm02'}])], ignore_index=True)
    _C.assign_vm_colors(sel_, dfc_)
    num_ = [{k: g_.index(v) + 1 for k, v in c['vm_colors'].items()} for c in sel_]
    check('비교 리포트: 같은 색 계열의 케이스는 MAIN → SUB → 역할 없음 순서로 케이스 순서대로 색을 이어서 받음, 직접 고른 케이스는 고른 색',
          num_[0] == {'h-vm01': 1, 'h-vm02': 4, 'h-vm04': 6} and num_[1] == {'h-vm01': 2, 'h-vm03': 3, 'h-vm02': 5} and num_[2] == {'h-vm01': 7, 'h-vm02': 8}, str(num_))
    check('비교 리포트: 시계열에서 점선으로 그릴 VM 지정 (이름, SUB 역할)',
          "spec.get('dash_vms')" in src_ and "spec.get('dash_sub')" in src_ and 'linestyle=(0, (5, 3)) if dash and dash[0]' in src_)
    check('HTML: 선 색은 그 케이스의 색 계열 8색에서 고름 (자유 색상표 없음)',
          'type="color"' not in tpl and all(k in tpl for k in ('function openSwatches', 'class="swbtn"', 'button.auto')))
    check('HTML: 잡 결과 그래프에 Degradation 막대그래프(기준선마다 1장 · 한 장에 나란히)',
          all(k in tpl for k in ('id="optDeg"', 'id="degForm"', 'function drawDeg', 'id="degbox"', "st.degForm === 'group'")))

    # 요약 파일 저장: 다른 프로그램(백신 · DRM)이 파일을 잡고 있어 바꿔치기가 실패하는 경우
    from perfreport import summary as SMm
    real = os.replace
    fails = {'n': 0}

    def flaky(a, b):
        if fails['n'] > 0 and str(b).endswith('.json'):
            fails['n'] -= 1
            raise PermissionError(32, '다른 프로세스가 파일을 사용 중')
        return real(a, b)
    sd = os.path.join(tmp, 'sm_retry')
    case = {'id': 'R-1', 'label': '', 'host': 'h'}
    meta = {'start': pd.Timestamp('2026-01-05 10:00'), 'end': pd.Timestamp('2026-01-05 11:00')}
    empty = pd.DataFrame(columns=['case', 'metric', 'entity', 'sec', 'value', 'unit'])
    est = pd.DataFrame(columns=['case', 'metric', 'entity', 'unit', 'role', 'host', 'n', 'mean', 'p95', 'max', 'min'])
    os.replace = flaky
    try:
        SMm.WAITS = (0.01, 0.01)
        fails['n'] = 2
        p1, ok1 = SMm.write(sd, case, meta, empty, est)
        fails['n'] = 99
        p2, ok2 = SMm.write(sd, dict(case, id='R-2'), meta, empty, est)
        found = sorted(x['id'] for x in SMm.scan([sd]))          # 아직 잠겨 있어도 .retry 를 이전 결과로 읽는다
        fails['n'] = 0
        done, left = SMm.flush_pending(sd, waits=(0.01,))
    finally:
        os.replace = real
        SMm.WAITS = (0.2, 0.5, 1.0, 1.5, 2.0)
    check('요약 저장: 잠깐 잠긴 파일은 재시도로 저장', ok1 and p1.endswith('R-1.json'))
    check('요약 저장: 계속 잠기면 .retry 로 남기고 이전 결과로 읽음, 나중에 .json 으로 바꿈',
          (not ok2) and p2.endswith('.json.retry') and found == ['R-1', 'R-2'] and len(done) == 1 and not left
          and os.path.isfile(os.path.join(sd, 'case_summary', 'R-2.json')), f'{p2} {found} {done} {left}')

    # phase: 열이 알파벳순이고 VM 이름이 '…Phase-Hostname' 열에 있는 파일(로그 수집 시스템에서 내보낸 형식)
    stages = phase.STAGE_ORDER
    cols = sorted(f'{s}_{k}' for s in stages for k in ('self', 'total'))
    p = os.path.join(tmp, 'phase_export.csv')
    with open(p, 'w', encoding='utf-8-sig', newline='') as f:
        w = csv.writer(f)
        w.writerow(['text', 'hostname', 'JobStart_KST', 'Job-Phase-Hostname', 'TotalElapsed_Sec'] + cols)
        acc = {s: (i + 1) * 100 for i, s in enumerate(stages)}
        w.writerow(['x', 'sender01', '2026-01-05T10-00-02', 'esx01-vm01', acc[stages[-1]]]
                   + [100 if c.endswith('_self') else acc[c[:-6]] for c in cols])
    js = phase.read_jobs(p)
    check('phase: 열이 알파벳순이어도 실행 순서', js and js[0]['order'] == stages, str(js[0]['order'][:4]) if js else '읽지 못함')
    check('phase: VM 은 …Phase-Hostname 열', js and js[0]['host'] == 'esx01-vm01', js[0]['host'] if js else '')

    from perfreport import compare as CMP, profiles as PF
    it = CMP.normalize({'metric': 'CPU|Usage (%)', 'value': 'mean', 'chart': 'line'})
    check('비교 리포트: 꺾은선은 시계열', (it['value'], it['chart']) == ('series', 'line') and CMP.normalize({'metric': CMP.PHASE, 'chart': 'bar'})['chart'] == 'stack')
    check('비교 리포트: 포함할 VM 은 포함 검색, 빈 값은 전부', CMP.vm_match('esx01-vm01', CMP.vm_tokens('vm01,vm03')) and not CMP.vm_match('esx01-vm02', CMP.vm_tokens('vm01'))
          and CMP.vm_match('anything', CMP.vm_tokens('')))
    miss = CMP.validate({'cases': [{'id': 'A'}], 'metrics': [], 'word': False, 'html': False})
    check('비교 리포트: 빠진 설정 검사', len(miss) == 3 and not CMP.validate({'cases': [{'id': 'A'}, {'id': 'B'}], 'metrics': [{'metric': 'TAT'}], 'word': True}))
    os.environ['PERFREPORT_DATA'] = os.path.join(tmp, 'pdata')
    PF.save('baselines', '서버 A', {'baselines': [{'name': 'BM-A', 'tat': '100'}]})
    PF.save('baselines', '서버 B', PF.load('baselines', '서버 A'))
    ok = PF.names('baselines') == ['서버 A', '서버 B'] and PF.rename('baselines', '서버 B', '서버 C') and not PF.rename('baselines', '서버 A', '서버 C')
    exp = PF.export_to('baselines', '서버 A', os.path.join(tmp, '서버 A.json'))
    check('설정 묶음: 저장 · 복제 · 이름 바꾸기 · 내보내기 · 가져오기',
          ok and PF.import_from('baselines', exp) == '서버 A (2)' and PF.load('baselines', '서버 A (2)')['baselines'][0]['name'] == 'BM-A' and PF.names('case_options') == [])
    from perfreport.build import vm_filter_patterns as vf
    check('VM 필터: 낱말은 포함 검색, 빈 값은 전부', [vf(x) for x in ('vm01', 'vm01, vm02', '', 'app-*')] == ['*vm01*', '*vm01*;*vm02*', '', 'app-*'])

    # 잡 구분: TAT 측정 잡과 같은 종류의 다른 실행은 동시 실행 잡이 아니다
    t0 = pd.Timestamp('2026-01-05 10:00:00')
    rows = []
    def add(host, code, start, sec, n=4):
        for j in range(n):
            s = start + pd.Timedelta(seconds=j)
            rows.append({'host': host, 'code': code, 'info': f'{code}_{j + 1}_of_{n}', 'start': s,
                         'end': s + pd.Timedelta(seconds=sec), 'elapsed': float(sec), 'row': {}})
    add('vm01', 'sim', t0, 12000)
    add('vm01', 'sim', t0 + pd.Timedelta(seconds=12300), 9000)       # 같은 종류의 다음 실행
    for k in range(4):
        add('vm02', 'load', t0 + pd.Timedelta(seconds=5 + 3000 * k), 2900)
    c = jobs.classify({'id': 'T', 'start': t0, 'end': t0 + pd.Timedelta(seconds=12600), 'tat_vms': ['vm01'], 'sub_refs': ['vm02']}, rows)
    cn = jobs.classify({'id': 'T', 'start': t0, 'end': t0 + pd.Timedelta(seconds=12600)}, rows)
    check('잡: VM 역할이 없고 VM 이 둘 이상이면 마지막 VM = SUB, 그 앞의 VM = MAIN 으로 자동 지정',
          cn.get('auto_roles') == [('vm01', 'MAIN'), ('vm02', 'SUB')] and [m['hosts'] for m in cn['mains']] == [['vm01']] and [g['host'] for g in cn['conc']] == ['vm02'], str(cn.get('auto_roles')))
    check('VM 역할 자동 지정: VM 열 순서의 마지막 = SUB, 하나면 MAIN, 호스트 이름과 같으면 BM, 종료 기준 VM 이 있으면 그 VM = MAIN',
          runwin.auto_roles(['h1vm01', 'h1vm02', 'h1vm03']) == [('h1vm01', 'MAIN'), ('h1vm02', 'MAIN'), ('h1vm03', 'SUB')]
          and runwin.auto_roles(['h1vm01']) == [('h1vm01', 'MAIN')] and runwin.auto_roles(['bm01'], 'bm01') == [('bm01', 'BM')]
          and runwin.auto_roles(['a1', 'a2', 'a3'], '', ['a3']) == [('a1', 'SUB'), ('a2', 'SUB'), ('a3', 'MAIN')] and runwin.listed_vms('app-*;db') == [])
    # SUB 의 TAT: MAIN 잡 시작(10초 전 포함) ~ MAIN 잡 종료 사이에 시작한 세트의 세트 평균을 다시 평균. MAIN 종료 뒤 시작한 세트는 뺀다
    sv = [dict(j) for j in rows if j['host'] == 'vm01' and j['start'] < t0 + pd.Timedelta(seconds=100)]
    for k, (st_, m_) in enumerate([(-5, 1000), (3000, 1100), (6000, 1200), (12100, 9000)]):
        sv += [{'host': 'vm03', 'code': 'reg', 'info': f'reg_{q + 1}_of_4', 'start': t0 + pd.Timedelta(seconds=st_ + q), 'end': t0 + pd.Timedelta(seconds=st_ + q + m_),
                'elapsed': float(m_ + 10 * q), 'row': {}} for q in range(4)]
    cs_ = jobs.classify({'id': 'S', 'start': t0, 'end': t0 + pd.Timedelta(hours=8), 'tat_vms': ['vm01'], 'sub_refs': ['vm03']}, sv)
    g_ = cs_['conc'][0]
    check('잡: SUB TAT 는 MAIN 잡 구간 중 시작한 세트의 세트 평균을 평균 (구간 밖 세트 제외)', g_['tat_sets'] == 3 and g_['sets'] == 4 and g_['mean'] == 1115.0, str({k: g_[k] for k in ('mean', 'tat_sets', 'sets')}))
    so = jobs.classify({'id': 'O', 'start': t0, 'end': t0 + pd.Timedelta(hours=8), 'tat_vms': ['vm03']}, [j for j in sv if j['host'] == 'vm03'])
    check('잡: SUB 만 실행한 케이스는 케이스 시작 때 시작한 첫 세트가 TAT', len(so['mains']) == 1 and so['mains'][0]['tat'] == 1015.0 and not so['conc'], str(so['mains'])[:200])
    # TAT 측정 잡 판정은 기록만: 케이스 종료 시각이 훨씬 뒤여도(실행 구간의 절반에 못 미쳐도) 케이스 시작 때 시작한 세트는 TAT 측정 잡
    quick = [{'host': 'vm09', 'code': 'sim', 'info': f'sim_{k + 1}_of_4', 'start': t0 + pd.Timedelta(seconds=k), 'end': t0 + pd.Timedelta(seconds=900 + k),
              'elapsed': 900.0 + k, 'row': {}} for k in range(4)]
    cq = jobs.classify({'id': 'Q', 'start': t0, 'end': t0 + pd.Timedelta(hours=10)}, quick)
    check('잡: 빨리 끝난 세트도 TAT 측정 잡 (케이스 종료 시각을 판정에 쓰지 않음)',
          bool(cq) and len(cq['mains']) == 1 and cq['mains'][0]['tat'] == 901.5, str(cq and cq['mains']))
    two = quick + [dict(j, info=f'simb_{k + 1}_of_4', start=j['start'] + pd.Timedelta(seconds=60), end=j['start'] + pd.Timedelta(seconds=60 + 5000), elapsed=5000.0)
                   for k, j in enumerate(quick)]
    c2 = jobs.classify({'id': 'Q2', 'start': t0, 'end': t0 + pd.Timedelta(hours=10)}, two)
    check('잡: 세트가 2개 이상이면 첫 세트로 TAT (길이로 고르지 않음)', bool(c2) and c2['mains'][0]['tat'] == 901.5 and c2['mains'][0]['other_sets'] == 1, str(c2 and c2['mains']))
    late = [dict(j, start=j['start'] + pd.Timedelta(minutes=30), end=j['end'] + pd.Timedelta(minutes=30)) for j in quick]
    cl = jobs.classify({'id': 'L', 'start': t0, 'end': t0 + pd.Timedelta(hours=10)}, late)
    check('잡: 케이스 시작 ±2분 밖에서 시작한 세트는 TAT 측정 잡이 아님 (시작 기준 유지)', not (cl and cl['mains']), str(cl and cl['mains']))
    check('잡: TAT 측정 잡 판정', len(c['mains']) == 1 and c['mains'][0]['code'] == 'sim' and abs(c['mains'][0]['tat'] - 12000) < 1)
    check('잡: 같은 종류의 다른 실행은 동시 실행 잡에서 제외', [g['code'] for g in c['conc']] == ['load'] and c['mains'][0]['other_sets'] == 1)

    # 종료 시각: 기준 VM 의 TAT 원장 종료가 1순위, 없으면 CPU 10분 유휴
    recs = []
    for k in range(-5, 200):
        t = t0 + pd.Timedelta(minutes=k)
        for vm, until in (('vm01', 100), ('vm02', 150)):
            recs.append({'entity': vm, 't': t, 'metric': 'CPU|Usage (%)', 'value': 70.0 if 0 <= k < until else 1.0})
    df = pd.DataFrame(recs)
    end, why, _, _ = runwin.detect_end(df, t0, refs=['vm01'])
    check('종료 시각: 기준 VM 의 CPU 유휴 시작', end is not None and abs((end - t0).total_seconds() - 6000) <= 300, str(end))
    tj = [{'host': 'vm01', 'code': 'sim', 'start': t0 + pd.Timedelta(seconds=k), 'end': t0 + pd.Timedelta(minutes=99 + k), 'elapsed': 5940.0 + 59 * k}
          for k in range(4)]
    end, why, vme, tv = runwin.detect_end(df, t0, refs=['vm01'], tat_jobs=tj)
    check('종료 시각: TAT 원장(세트 마지막 잡 종료)이 1순위', end == t0 + pd.Timedelta(minutes=102), str(end))
    # 다른 VM 의 긴 잡이 늦게 끝나도 종료 기준 VM 을 정하지 않았으면 가장 긴 세트(TAT 측정 세트)의 VM 만 본다
    tj2 = tj + [{'host': 'vm02', 'code': 'load', 'start': t0 + pd.Timedelta(seconds=5), 'end': t0 + pd.Timedelta(minutes=50), 'elapsed': 2995.0},
                {'host': 'vm02', 'code': 'load', 'start': t0 + pd.Timedelta(minutes=51), 'end': t0 + pd.Timedelta(minutes=150), 'elapsed': 5940.0}]
    end, why, vme, tv = runwin.detect_end(df, t0, tat_jobs=tj2)
    check('종료 시각: TAT 측정 VM 을 정하지 않으면 케이스 시작 때 잡을 시작한 VM 전부 (길이로 추정하지 않음)', end == t0 + pd.Timedelta(minutes=102) and tv == ['vm01', 'vm02'], f'{end} {tv}')
    end, why, vme, tv = runwin.detect_end(df, t0, refs=['vm01'], tat_jobs=tj2)
    check('종료 시각: TAT 측정 VM(MAIN)을 정하면 그 VM 의 세트 종료', end == t0 + pd.Timedelta(minutes=102) and tv == ['vm01'], f'{end} {tv}')
    tj3 = tj + [{'host': 'vm02', 'code': 'sim', 'start': t0 + pd.Timedelta(seconds=k), 'end': t0 + pd.Timedelta(minutes=120 + k), 'elapsed': 7200.0 + 60 * k}
                for k in range(4)]
    end, why, vme, tv = runwin.detect_end(df, t0, refs=['vm01', 'vm02'], tat_jobs=tj3)
    check('종료 시각: 종료 기준 VM 여러 대면 VM 별 종료와 가장 늦은 종료', len(vme) == 2 and end == t0 + pd.Timedelta(minutes=123)
          and vme['vm01'].endswith('11:42:00') and tv == ['vm01', 'vm02'], f'{end} {vme}')
    c2 = jobs.classify({'id': 'T', 'start': t0, 'end': t0 + pd.Timedelta(minutes=103), 'tat_vms': ['vm01']},
                       [dict(j, info=f'{j["code"]}_{i}', row={}) for i, j in enumerate(tj2)])
    check('잡: TAT 측정 VM 이 정해지면 그 VM 만 TAT 측정 잡', [m['hosts'] for m in c2['mains']] == [['vm01']] and [g['code'] for g in c2['conc']] == ['load'])

    # THP Coverage: 케이스 · VM 단위로 판단
    recs = []
    for case, has in (('A', True), ('B', False)):
        for m, v in (('AnonHugePages_MB', 50.0), ('AnonPages_MB', 100.0)) + ((('THP_Coverage_Pct', 40.0),) if has else ()):
            recs.append({'case': case, 'entity': 'vm01', 't': t0, 'metric': m, 'value': v, 'unit': ''})
    d = units.derive_thp(pd.DataFrame(recs))
    got = d[d['metric'] == units.THP_COVERAGE]
    check('THP Coverage: coverage 지표가 없는 케이스에만 계산', list(got['case']) == ['B'] and abs(got['value'].iloc[0] - 50.0) < 1e-6)

    # 계산 지표 정의 파일: 값 = 분자 ÷ 분모 × 배수, 평균은 잡 실행 구간의 합계끼리 나눈 값
    defs = units.load_calc(os.path.join(ROOT, units.CALC_FILE))
    recs = []
    for i, (ins, miss) in enumerate([(1000.0, 10.0), (9000.0, 10.0), (5000.0, 0.0)]):
        for m, v in (('Guest Perf Generic|Instructions', ins), ('Guest Perf Generic|DTLB_Load_Miss', miss)):
            recs.append({'case': 'K', 'entity': 'vm01', 'host': 'h', 'role': 'vm', 't': t0 + pd.Timedelta(minutes=i), 'metric': m, 'value': v, 'unit': '', 'in_run': i < 2})
    d, made = units.derive_calc(pd.DataFrame(recs), defs)
    nm = 'Guest Perf Generic|DTLB_Load_Miss_PTI'
    got = d[d['metric'] == nm].sort_values('t')
    from perfreport import analyze as _an
    stc = _an.stats_table(d)
    row = stc[stc['metric'] == nm]
    check('계산 지표: 정의 파일의 PTI 지표 계산(시각마다 값, 앞부분 유지)', [n for n, _ in made] == [nm] and [round(v, 3) for v in got['value']] == [10.0, 1.111, 0.0], str(made))
    check('계산 지표: 평균은 잡 실행 구간의 분자 합계 ÷ 분모 합계', len(row) == 1 and abs(row['mean'].iloc[0] - 2.0) < 1e-9 and abs(row['max'].iloc[0] - 10.0) < 1e-9, str(row[['mean', 'max']].values))
    check('계산 지표: 지표 목록에 계산 지표 이름 추가, 이미 있는 이름은 만들지 않음',
          units.calc_names(['Instructions', 'Cache_Miss'], defs) == ['Instructions', 'Cache_Miss', 'Cache_Miss_PTI']
          and units.calc_names(['Instructions', 'Cache_Miss', 'Cache_Miss_PTI'], defs) == ['Instructions', 'Cache_Miss', 'Cache_Miss_PTI'])

    # 용지: A4 세로 → A4 가로 → A3 가로
    sizes = []
    for wcm in (16.5, 25, 31.5):
        doc = docx_base.new_document()
        report_case._page_for(doc, wcm)
        s = doc.sections[0]
        sizes.append((round(s.page_width / 360000, 1), round(s.page_height / 360000, 1)))
    check('용지: A4 세로 · A4 가로 · A3 가로', sizes == [(21.0, 29.7), (29.7, 21.0), (42.0, 29.7)], str(sizes))


def main():
    tmp = tempfile.mkdtemp(prefix='perfreport_check_')
    env = dict(os.environ, HOME=tmp, USERPROFILE=tmp, APPDATA=tmp, MPLBACKEND='Agg')      # 색인 · 설정 파일을 사용자 폴더에 남기지 않는다
    try:
        out, split = os.path.join(tmp, 'out'), os.path.join(tmp, 'split')
        r = subprocess.run([sys.executable, '-m', 'perfreport', 'run', 'samples/sample_cases.csv', 'samples/sample_data',
                            '--out', out, '--split', split, '--workers', '1', '--tat-baseline', '13800', '--tat-baseline-note', 'sample'],
                           cwd=ROOT, env=env, capture_output=True, text=True, encoding='utf-8', errors='replace')
        log = r.stdout + r.stderr
        check('견본 실행 종료 코드 0', r.returncode == 0, log[-400:])
        check('실행 로그에 오류 없음', 'Traceback' not in log)
        for tag in ('잡 TAT 원장 CSV', 'phase 소요 시간 CSV', '[phase]', '[잡]'):
            check(f'실행 로그: {tag}', tag in log)
        terms = json.load(open(os.path.join(ROOT, 'rules', 'terms.json'), encoding='utf-8'))['terms']
        docs = sorted(glob.glob(os.path.join(out, '*.docx')))
        check('케이스마다 문서 1개', len(docs) == 3, str(len(docs)))
        heads = {os.path.basename(p): check_docx(p, terms) for p in docs}
        b = [re.sub(r'^\d+\. ', '', h) for h in heads.get('CASE-B.docx', [])]
        import docx as _docx
        dB = _docx.Document(os.path.join(out, 'CASE-B.docx'))
        ts = next((t for t in dB.tables if t.rows[0].cells[0].text == '항목' and len(t.rows) >= 4 and t.rows[1].cells[0].text.startswith('TAT')), None)
        check('요약: TAT 평균 · 최소 · 최대 행', ts is not None and [r.cells[0].text[:2] for r in ts.rows[1:4]] == ['TA', '최소', '최대']
              and ts.rows[1].cells[1].text == '13,185.00' and len(ts.rows[0].cells) == 3)
        ta = next((t for t in dB.tables if [c.text for c in t.rows[0].cells] == ['VM', '잡 종류', '잡', '시작', '종료', 'elapsed (s)', '분류']), None)
        cls = [r.cells[6].text for r in ta.rows[1:]] if ta else []
        check('Appendix: TAT 로그 전체 기록 표 (잡 28건, 분류. 실행 구간 앞뒤 2분 밖에서 시작한 세트는 제외)', len(cls) == 28 and cls.count('TAT 측정 잡') == 8 and cls.count('동시 실행 잡') == 20, f'{len(cls)} {cls.count("TAT 측정 잡")} {cls.count("동시 실행 잡")}')
        check('Appendix: 소제목에 로그 출처', {'TAT 측정 잡 (TAT 로그 기준)', 'phase 소요 시간 (phase 로그 기준)', '동시 실행 잡 (TAT 로그 기준)'}
              <= {p.text for p in dB.paragraphs if p.style.name.startswith('Heading')})
        check('Appendix: phase 잡별 표의 합계 행 이름', any(r.cells[0].text == '단계 합계 (phase 로그)' for t in dB.tables for r in t.rows))
        check('Appendix: phase 잡별 self 시간 표', any(t.rows[0].cells[-1].text == '잡 평균' and len(t.rows[0].cells) >= 4 for t in dB.tables))
        check('Appendix: TAT 측정 잡 잡별 elapsed 표', sum(1 for p in dB.paragraphs if p.text.startswith('표. ') and '잡별 elapsed' in p.text and 'bench_sim' in p.text) == 2)
        check('CASE-B: TAT · phase · 동시 실행 잡 절 있음', b[2:5] == ['TAT', 'phase 소요 시간', '동시 실행 잡'], str(b[:6]))
        htmls = sorted(glob.glob(os.path.join(out, '*.html')))
        check('그룹마다 HTML 1개', len(htmls) == 2, str(len(htmls)))
        for h in htmls:
            s = open(h, encoding='utf-8').read()
            name = os.path.basename(h)
            ext = re.findall(r'<(?:script|link|img|iframe)\b[^>]*?(?:src|href)\s*=\s*["\'](https?://[^"\']+)', s)
            check(f'{name}: 외부 요청 없음', not ext, str(ext[:2]))
            check(f'{name}: 잡 결과 그래프 줄', all(k in s for k in ('optTat', 'optConc', 'optSets', 'phaseBand')))
        tun = open(os.path.join(out, 'tuning.html'), encoding='utf-8').read() if os.path.exists(os.path.join(out, 'tuning.html')) else ''
        check('tuning.html: phase · 잡 데이터 포함', '"phases"' in tun and '"jobs"' in tun and 'transient' in tun)
        names = sorted(os.listdir(os.path.join(split, 'CASE-B'))) if os.path.isdir(os.path.join(split, 'CASE-B')) else []
        pat = re.compile(r'^CASE-B-(ops|tat|phase)(-\d+)?-\d{8}\.csv$|^CASE-B-etc-\d+-\d{8}\.\w+$|^(case\.txt|manifest\.csv)$')
        check('TC 정리 파일 이름', bool(names) and all(pat.match(n) for n in names) and any('-tat-' in n for n in names) and any('-phase-' in n for n in names), str(names))
        r2 = subprocess.run([sys.executable, '-m', 'perfreport', 'run', 'samples/sample_cases.csv', 'samples/sample_data',
                             '--out', os.path.join(tmp, 'out_only'), '--workers', '1', '--only', 'CASE-B'],
                            cwd=ROOT, env=env, capture_output=True, text=True, encoding='utf-8', errors='replace')
        only_docs = sorted(os.path.basename(p) for p in glob.glob(os.path.join(tmp, 'out_only', '*.docx')))
        check('--only: 고른 케이스만 생성', r2.returncode == 0 and only_docs == ['CASE-B.docx'], str(only_docs))
        if only_docs:
            import docx
            d2 = docx.Document(os.path.join(tmp, 'out_only', only_docs[0]))
            check('기준선이 없으면 Degradation 표 없음', not any(t.rows[0].cells[-1].text == 'Degradation (%)' for t in d2.tables))
        r3 = subprocess.run([sys.executable, '-m', 'perfreport', 'run', 'samples/sample_cases.csv', 'samples/sample_data',
                             '--out', os.path.join(tmp, 'out_only'), '--workers', '1', '--only', 'CASE-B'],
                            cwd=ROOT, env=env, capture_output=True, text=True, encoding='utf-8', errors='replace')
        again = sorted(os.path.basename(p) for p in glob.glob(os.path.join(tmp, 'out_only', '*.*')) if p.endswith(('.docx', '.html')))
        check('같은 이름이 있으면 버전을 붙여 저장', r3.returncode == 0 and again == ['CASE-B.docx', 'CASE-B_v2.docx', 'tuning.html', 'tuning_v2.html'], str(again))
        # 비교 리포트: 케이스 리포트 없이 비교 문서와 비교 HTML 만
        code = ("import json,sys\n"
                "from perfreport.build import run_csv\n"
                "spec={'title':'cmp check','cases':[{'id':'CASE-A','name':'tA','palette':'파랑 계열'},{'id':'CASE-B','name':'tB','palette':'주황·빨강 계열'}],"
                "'metrics':[{'metric':'요약 표','items':['TAT','phase 소요 시간','CPU|Usage (%)'],'item_stats':{'TAT':['mean','min','max','jobs'],'phase 소요 시간':['mean'],'CPU|Usage (%)':['max']},'vms':'vm01','baseline':'BM-A','baseline_obj':{'name':'BM-A','value':13800},'phase_split':True},{'metric':'TAT'},{'metric':'phase 소요 시간'},{'metric':'Memory|Usage (%)','chart':'table'},{'metric':'CPU|Usage (%)','value':'mean_max','chart':'bar','vms':'vm01,vm02'},"
                "{'metric':'CPU|Usage (%)','value':'series','chart':'line','vms':'vm01'}],"
                "'baseline':{'name':'BM-A','kind':'BM','value':13800},'phase_bg':True,'phase_case':'CASE-A','word':True,'html':True}\n"
                "if __name__=='__main__':\n"
                "    rec=run_csv('samples/sample_cases.csv','samples/sample_data',out_dir=sys.argv[1],log=lambda m:None,workers=1,make_docs=False,compare=spec)\n"
                "    print(json.dumps([o.replace(chr(92),'/').split('/')[-1] for o in rec['outputs']]))\n")
        r4 = subprocess.run([sys.executable, '-c', code, os.path.join(tmp, 'out_cmp')], cwd=ROOT, env=env, capture_output=True, text=True,
                            encoding='utf-8', errors='replace')
        outs = json.loads(r4.stdout.strip().splitlines()[-1]) if r4.returncode == 0 and r4.stdout.strip() else []
        check('비교 리포트: 비교 문서와 비교 HTML 만 생성 (케이스 문서 없음)', outs == ['cmp check.docx', 'cmp check.html'], str(outs) + r4.stderr[-300:])
        if outs:
            hc = open(os.path.join(tmp, 'out_cmp', 'cmp check.html'), encoding='utf-8').read()
            hcases = sorted(set(re.findall(r'\{"case":\s*"([^"]+)"', hc)))
            check('비교 리포트 HTML: 케이스명 대신 표시 이름 (설명 뒤에 원래 케이스명)', hcases == ['tA', 'tB'] and '케이스명 CASE-A' in hc, str(hcases))
        if outs:
            import docx
            from docx.enum.text import WD_ALIGN_PARAGRAPH
            d4 = docx.Document(os.path.join(tmp, 'out_cmp', 'cmp check.docx'))
            h2 = [p.text for p in d4.paragraphs if p.style.name == 'Heading 2']
            st_ = next((t for t in d4.tables if [c.text for c in t.rows[0].cells][:3] == ['케이스', 'VM', 'TAT (s) 평균']), None)
            hd = [c.text for c in st_.rows[0].cells] if st_ else []
            check('비교 리포트: 요약 표 (항목마다 통계, Load · Compute, 기준선 대비 Degradation)',
                  st_ is not None and len(st_.rows) == 3
                  and hd == ['케이스', 'VM', 'TAT (s) 평균', 'TAT (s) 최소', 'TAT (s) 최대', 'TAT (s) Degradation (%)', 'TAT (s) 잡 1', 'TAT (s) 잡 2',
                             'TAT (s) 잡 3', 'TAT (s) 잡 4', 'phase 합계 (s) 평균',
                             'Load (s) 평균', 'Compute (s) 평균', 'CPU > Usage (%) 최대']
                  and st_.rows[1].cells[5].text == '+4.00' and st_.rows[2].cells[5].text == '-4.46', str(hd))
            mt = next((t for t in d4.tables if [c.text for c in t.rows[0].cells][:3] == ['케이스', 'VM', 'Memory > Usage (%) 평균']), None)
            check('비교 리포트: 지표 그래프 형식 표 (평균 · 최소 · 최대)', mt is not None and len(mt.rows[0].cells) == 5 and len(mt.rows) == 9)
            h2 = [x for x in h2 if x not in ('요약 표', 'Memory > Usage (%) · 표')]
            check('비교 리포트: 지표 순서대로 소제목', h2 == ['TAT', 'phase 소요 시간', 'CPU > Usage (%) · 평균과 최대', 'CPU > Usage (%) · 시계열'], str(h2))
            tat = next((t for t in d4.tables if [c.text for c in t.rows[0].cells] == ['케이스', '설명', 'VM', 'TAT (s)']), None)
            check('비교 리포트: TAT 표는 TAT 만 (Degradation 은 전용 항목)', tat is not None and len(tat.rows) >= 3)
            cells = [c.text for t in d4.tables for r in t.rows for c in r.cells]
            txt = '\n'.join([p.text for p in d4.paragraphs] + cells)
            check('비교 리포트: 문서에 | 없음 · 통제 용어 0건', '|' not in txt and not [t for t in terms if re.search(t['ban'], txt)])
            items = body_items(d4)
            bad = [1 for i, (k, x) in enumerate(items) if k == 't' and not (i and items[i - 1][0] == 'p' and items[i - 1][1].text.startswith('표. ')
                                                                     and items[i - 1][1].alignment in (None, WD_ALIGN_PARAGRAPH.LEFT))]
            check('비교 리포트: 표 제목은 표 위 · 왼쪽', not bad)
        # 이전 결과: 첫 실행이 남긴 케이스 요약을 다음 실행의 비교 기준 케이스와 비교 리포트 케이스로 쓴다
        code5 = ("import json,sys,docx\n"
                 "from perfreport.build import run_csv\n"
                 "from perfreport import summary\n"
                 "if __name__=='__main__':\n"
                 "    old,new=sys.argv[1],sys.argv[2]\n"
                 "    run_csv('samples/sample_cases.csv','samples/sample_data',out_dir=old,log=lambda m:None,workers=1,only=['CASE-A'],make_html=False)\n"
                 "    p=summary.scan([old]); k=p[0]['key']\n"
                 "    spec={'title':'prior check','cases':[{'id':k,'display':p[0]['display']},{'id':'CASE-B','name':'tB'}],'metrics':[{'metric':'TAT'},{'metric':'CPU|Usage (%)','value':'mean','chart':'bar','vms':'vm01'}],'word':True,'html':True}\n"
                 "    rec=run_csv('samples/sample_cases.csv','samples/sample_data',out_dir=new,log=lambda m:None,workers=1,only=['CASE-B'],make_html=False,case_refs={'CASE-B':k},compare=spec)\n"
                 "    d=docx.Document(new+'/CASE-B.docx'); t=[x for x in d.tables if x.rows[0].cells[-1].text=='차이 (%)']\n"
                 "    c=docx.Document(new+'/prior check.docx'); cpu=[[z.text for z in r.cells] for x in c.tables if x.rows[0].cells[0].text=='케이스' and len(x.rows[0].cells)==5 for r in x.rows[1:]]\n"
                 "    print(json.dumps({'n':len(p),'id':p[0]['id'],'ref_rows':len(t[0].rows)-1 if t else 0,'ref':t[0].rows[1].cells[2].text if t else '','cpu':cpu}))\n")
        r5 = subprocess.run([sys.executable, '-c', code5, os.path.join(tmp, 'out_old'), os.path.join(tmp, 'out_new')], cwd=ROOT, env=env,
                            capture_output=True, text=True, encoding='utf-8', errors='replace')
        res = json.loads(r5.stdout.strip().splitlines()[-1]) if r5.returncode == 0 and r5.stdout.strip() else {}
        check('이전 결과: 케이스 요약 저장과 찾기', res.get('n') == 1 and res.get('id') == 'CASE-A', str(res) + r5.stderr[-300:])
        check('이전 결과: 비교 기준 케이스 대비 TAT 표', res.get('ref_rows') == 2 and res.get('ref') == 'CASE-A', str(res))
        check('이전 결과: 비교 리포트에 이전 결과 케이스의 지표 통계', len(res.get('cpu') or []) == 2 and res['cpu'][0][2] == '65.20', str(res.get('cpu')))
        # 지표 데이터 없이 TAT 로그와 phase 로그만 있는 케이스 (BM 등)
        code6 = ("import json,sys,os,csv,docx\n"
                 "import pandas as pd\n"
                 "from perfreport.build import run_csv\n"
                 "if __name__=='__main__':\n"
                 "    base=sys.argv[1]; d=os.path.join(base,'data'); os.makedirs(d)\n"
                 "    t0=pd.Timestamp('2026-01-05 10:00:00')\n"
                 "    pd.DataFrame([{'hostname':'bm01','Job_code':'bench_sim','job_info':f'bench_sim_{j}_of_4','PSStartTime':f'{t0+pd.Timedelta(seconds=j):%Y-%m-%d_%H:%M:%S}',"
                 "'PSEndTime':f'{t0+pd.Timedelta(seconds=12000+40*j):%Y-%m-%d_%H:%M:%S}','Job_elapse':12000+39*j} for j in range(1,5)]).to_csv(os.path.join(d,'bm_tat.csv'),index=False)\n"
                 "    rows=list(csv.DictReader(open('samples/sample_data/phase/sample_phase_times.csv',encoding='utf-8-sig')))\n"
                 "    with open(os.path.join(d,'bm_phase.csv'),'w',encoding='utf-8-sig',newline='') as f:\n"
                 "        w=csv.DictWriter(f,fieldnames=list(rows[0].keys())); w.writeheader(); w.writerows([dict(r,Hostname='bm01',JobStart_KST='2026-01-05T10-00-01') for r in rows[:4]])\n"
                 "    cs=os.path.join(base,'cases.csv'); open(cs,'w',encoding='utf-8-sig').write('케이스명,설명,호스트 이름,잡 시작 시각,잡 종료 시각,VM\\nBM-1,BM 기준,bm01,2026-01-05 10:00:00,,\\n')\n"
                 "    rec=run_csv(cs,d,out_dir=os.path.join(base,'out'),log=lambda m:None,workers=1)\n"
                 "    doc=docx.Document(os.path.join(base,'out','BM-1.docx')); txt=[p.text for p in doc.paragraphs]\n"
                 "    print(json.dumps({'outs':sorted(os.path.basename(o) for o in rec['outputs']),'nodata':any(x.startswith('지표 데이터: 없음') for x in txt),"
                 "'tat':any(x=='표. TAT 요약 (s)' for x in txt),'phase':any(x=='4. phase 소요 시간' for x in txt),'samples':any('지표별 표본 수' in x for x in txt)}))\n")
        r6 = subprocess.run([sys.executable, '-c', code6, os.path.join(tmp, 'bm')], cwd=ROOT, env=env,
                            capture_output=True, text=True, encoding='utf-8', errors='replace')
        res = json.loads(r6.stdout.strip().splitlines()[-1]) if r6.returncode == 0 and r6.stdout.strip() else {}
        check('지표 데이터 없는 케이스: TAT · phase 로그만으로 문서와 HTML 생성', res.get('outs') == ['BM-1.docx', 'cases.html'], str(res) + r6.stderr[-300:])
        check('지표 데이터 없는 케이스: TAT 요약 · phase 절 수록, 지표 전용 Appendix 제외',
              res.get('nodata') and res.get('tat') and res.get('phase') and not res.get('samples'), str(res))
        # 기준선 대표 케이스: 데이터 경로를 등록한 기준선 (TAT 를 비우면 대표 케이스 TAT, 적으면 적은 값), 비교 리포트 케이스로도 사용
        code7 = ("import json,sys,os,docx\n"
                 "from perfreport.build import run_csv\n"
                 "if __name__=='__main__':\n"
                 "    base=sys.argv[1]; os.makedirs(base); os.environ['PERFREPORT_DATA']=os.path.join(base,'pd')\n"
                 "    b1={'name':'BM-1','kind':'BM','tat':'','data':os.path.join(base,'..','bm','data'),'host':'bm01','start':'2026-01-05 10:00:00'}\n"
                 "    b2={'name':'VM-B','kind':'VM','tat':'13800','data':'samples/sample_data','host':'esx01','start':'2026-01-05 15:00:00','end':'2026-01-05 19:00:00','roles':'vm01=MAIN;vm03=MAIN;vm02=SUB'}\n"
                 "    spec={'title':'bl cmp','cases':[{'id':'baseline:BM-1','name':'BM'},{'id':'CASE-A','name':'tA'}],'metrics':[{'metric':'TAT'}],'baseline':{'name':'BM-1','value':0,'has_data':True},'word':True,'html':False}\n"
                 "    L=[]\n"
                 "    r1=run_csv('samples/sample_cases.csv','samples/sample_data',out_dir=os.path.join(base,'o1'),log=L.append,workers=1,only=['CASE-A','CASE-B'],make_html=False,"
                 "case_baselines={'CASE-A':dict(b1,value=0),'CASE-B':dict(b2,value=13800)},baselines=[b1,b2],compare=spec)\n"
                 "    L2=[]\n"
                 "    run_csv('samples/sample_cases.csv','samples/sample_data',out_dir=os.path.join(base,'o2'),log=L2.append,workers=1,only=['CASE-A'],make_html=False,case_baselines={'CASE-A':dict(b1,value=0)},baselines=[b1])\n"
                 "    ta=[p.text for p in docx.Document(os.path.join(base,'o1','CASE-A.docx')).paragraphs]\n"
                 "    tb=docx.Document(os.path.join(base,'o1','CASE-B.docx')); tbt=[p.text for p in tb.paragraphs]\n"
                 "    hdr=[[c.text for c in t.rows[0].cells] for t in tb.tables]\n"
                 "    cm=docx.Document(os.path.join(base,'o1','bl cmp.docx')); first=[c.text for c in cm.tables[0].rows[1].cells]\n"
                 "    print(json.dumps({'a_src':any('대표 케이스 TAT 로그, 잡 4개 평균' in x for x in ta),'a_phase':any(x.startswith('기준선 BM-1: phase 합계') for x in ta),"
                 "'b_src':any('입력값, 대표 케이스 TAT' in x for x in tbt),'b_metric':['VM','지표','평균','기준선 VM','기준선 평균','차이'] in hdr,"
                 "'cmp':first[:2],'cached':any('저장한 것 사용' in x for x in L2)}))\n")
        r7 = subprocess.run([sys.executable, '-c', code7, os.path.join(tmp, 'bl')], cwd=ROOT, env=env,
                            capture_output=True, text=True, encoding='utf-8', errors='replace')
        res = json.loads(r7.stdout.strip().splitlines()[-1]) if r7.returncode == 0 and r7.stdout.strip() else {}
        check('기준선 대표 케이스: TAT 를 비우면 대표 케이스 TAT 로그로 Degradation, phase 막대에 기준선', res.get('a_src') and res.get('a_phase'), str(res) + r7.stderr[-400:])
        check('기준선 대표 케이스: 적은 TAT 가 먼저, 기준선 대비 지표 표', res.get('b_src') and res.get('b_metric'), str(res))
        check('기준선 대표 케이스: 비교 리포트 케이스로 사용, 두 번째부터 저장한 요약 사용', res.get('cmp') == ['BM', 'BM-1'] and res.get('cached'), str(res))
        # 기준선 여러 개 · Degradation 전용 항목 · 비교 대상 표의 TAT
        code8 = ("import json,sys,os,docx,re\n"
                 "from perfreport.build import run_csv\n"
                 "if __name__=='__main__':\n"
                 "    base=sys.argv[1]; os.makedirs(base); os.environ['PERFREPORT_DATA']=os.path.join(base,'pd')\n"
                 "    b1={'name':'BM-1','kind':'BM','tat':'','data':os.path.join(base,'..','bm','data'),'host':'bm01','start':'2026-01-05 10:00:00'}\n"
                 "    b2={'name':'VM-B','kind':'VM','tat':'13800','data':'samples/sample_data','host':'esx01','start':'2026-01-05 15:00:00','end':'2026-01-05 19:00:00','roles':'vm01=MAIN;vm03=MAIN;vm02=SUB'}\n"
                 "    b3={'name':'NUM','kind':'BM','tat':'12500'}\n"
                 "    bo=lambda b:{'name':b['name'],'kind':b['kind'],'value':b.get('tat') or 0,'has_data':bool(b.get('data'))}\n"
                 "    spec={'title':'multi cmp','cases':[{'id':'CASE-A','name':'tA'},{'id':'CASE-B','name':'tB'}],"
                 "'metrics':[{'metric':'요약 표','items':['TAT'],'item_stats':{'TAT':['mean']},'baselines':['BM-1','NUM'],'baseline_objs':[bo(b1),bo(b3)]},{'metric':'TAT'},"
                 "{'metric':'Degradation'},{'metric':'Degradation','chart':'bar_group','baselines':['BM-1','VM-B']},{'metric':'Degradation','chart':'table','baselines':['NUM']}],"
                 "'baselines':[bo(b1),bo(b2),bo(b3)],'word':True,'html':False}\n"
                 "    rec=run_csv('samples/sample_cases.csv','samples/sample_data',out_dir=os.path.join(base,'o'),log=lambda m:None,workers=1,only=['CASE-A','CASE-B'],make_html=True,"
                 "case_baselines={'CASE-A':[dict(b1,value=0),dict(b2,value=13800),dict(b3,value=12500)],'CASE-B':dict(b2,value=13800)},baselines=[b1,b2,b3],compare=spec)\n"
                 "    D=lambda n:docx.Document(os.path.join(base,'o',n))\n"
                 "    T=lambda n:[[[c.text for c in r.cells] for r in t.rows] for t in D(n).tables]\n"
                 "    ta=T('CASE-A.docx'); tb=T('CASE-B.docx'); tc=T('multi cmp.docx'); pc=[p.text for p in D('multi cmp.docx').paragraphs]\n"
                 "    summ=next(t for t in ta if t[0][0]=='항목' and t[0][1]!='값'); deg=next(t for t in ta if t[0][0]=='VM' and any('Degradation' in h for h in t[0]))\n"
                 "    degb=next(t for t in tb if t[0][0]=='VM' and any('Degradation' in h for h in t[0])); info=next(t for t in tb if t[0]==['항목','값'])\n"
                 "    cs=next(t for t in tc if any('TAT (s) Degradation' in h for h in t[0])); ct=next(t for t in tc if t[0]==['케이스','설명','VM','TAT (s)'])\n"
                 "    dt_=next(t for t in tc if t[0][:3]==['케이스','VM','TAT (s)'] and len(t[0])==4)\n"
                 "    h=open([o for o in rec['outputs'] if o.endswith('.html')][0],encoding='utf-8').read()\n"
                 "    m=re.search(r'\"tatBases\":\\s*\\{\"CASE-A\":\\s*\\[(.*?)\\]',h)\n"
                 "    pics=sorted(os.listdir(os.path.join(base,'o','charts','_compare_multi_cmp')))\n"
                 "    print(json.dumps({'a_rows':[r[0] for r in summ if r[0].startswith('Degradation')],'a_deg':deg[:2],'b_deg':degb[0],"
                 "'b_run':[r for r in info if r[0]=='TAT' or r[0].startswith('실행')],"
                 "'cmp_head':[x for x in cs[0] if 'Degradation' in x],'cmp_tat_rows':len(ct)-1,'first':tc[0][0][-1:]+tc[0][1][-1:]+tc[0][2][-1:],"
                 "'deg_table':dt_[:2],'pics':pics,'pct':any('막대 위 %' in x for x in pc),'html_n':len(re.findall(r'\"name\"',m.group(1))) if m else 0,"
                 "'html_pct':'degs(c.m.tat, b) + (c.bs.length' in h}))\n")
        r8 = subprocess.run([sys.executable, '-c', code8, os.path.join(tmp, 'mb')], cwd=ROOT, env=env,
                            capture_output=True, text=True, encoding='utf-8', errors='replace')
        res = json.loads(r8.stdout.strip().splitlines()[-1]) if r8.returncode == 0 and r8.stdout.strip() else {}
        check('기준선 여러 개: 케이스 문서 TAT 요약에 기준선마다 Degradation 행',
              res.get('a_rows') == ['Degradation (%) · 기준선 BM-1', 'Degradation (%) · 기준선 VM-B', 'Degradation (%) · 기준선 NUM'], str(res) + r8.stderr[-400:])
        check('기준선 여러 개: 케이스 문서 Degradation 표는 VM 한 행에 기준선마다 열, 기준선 하나면 이전과 같은 표',
              res.get('a_deg') == [['VM', 'TAT (s)', 'Degradation (%) · 기준선 BM-1', 'Degradation (%) · 기준선 VM-B', 'Degradation (%) · 기준선 NUM'],
                                   ['esx01-vm01', '14,352.00', '+18.64', '+4.00', '+14.82']]
              and res.get('b_deg') == ['VM', 'TAT (s)', '기준선', '구분', '기준선 TAT (s)', 'Degradation (%)'], str(res.get('a_deg')) + str(res.get('b_deg')))
        check('TAT: 케이스 문서와 비교 대상 표에 TAT 로그의 평균만 (종료 − 시작 값을 적지 않음)',
              res.get('b_run') == [['TAT', '13,264.10 s (TAT 로그의 잡 elapsed 평균, VM 2대 평균)']]
              and res.get('first') == ['TAT (s)', '14,352.00', '13,264.10'], str(res.get('b_run')) + str(res.get('first')))
        check('비교 리포트: TAT 항목에는 Degradation 을 넣지 않음 (표 · 막대 위 글)', res.get('cmp_tat_rows') == 3 and res.get('pct') is False, str(res))
        check('비교 리포트: Degradation 항목 (기준선마다 그래프 1장, 한 장에 나란히, 표), 고른 기준선만',
              res.get('pics') == ['02.png', '03.png', '03_2.png', '03_3.png', '04.png']
              and res.get('deg_table') == [['케이스', 'VM', 'TAT (s)', 'Degradation (%) · 기준선 NUM'], ['tA', 'esx01-vm01', '14,352.00', '+14.82']], str(res))
        check('비교 리포트: 요약 표는 기준선마다 Degradation 열',
              res.get('cmp_head') == ['TAT (s) Degradation (%) · 기준선 BM-1', 'TAT (s) Degradation (%) · 기준선 NUM'], str(res.get('cmp_head')))
        check('HTML: 케이스의 기준선 목록, 막대 위에 Degradation 을 적지 않음', res.get('html_n') == 3 and res.get('html_pct') is False, str(res))
        # BM: TAT 로그의 시각 형식 · Hostname 열 이름 · 도메인 이름, 케이스 실패 시 건너뛰고 계속
        code9 = ("import json,sys,os\n"
                 "import pandas as pd\n"
                 "from perfreport.build import run_csv\n"
                 "if __name__=='__main__':\n"
                 "    base=sys.argv[1]; d=os.path.join(base,'data'); os.makedirs(d)\n"
                 "    t0=pd.Timestamp('2026-01-05 10:00:00'); F='%Y-%m-%dT%H-%M-%S'\n"
                 "    pd.DataFrame([{'Hostname':'bm01','Job_code':'bench_sim','job_info':f'bench_sim_{j}_of_4','PSStartTime':(t0+pd.Timedelta(seconds=j)).strftime(F),"
                 "'PSEndTime':(t0+pd.Timedelta(seconds=12000+40*j)).strftime(F),'Job_elapse':12000+39*j} for j in range(1,5)]).to_csv(os.path.join(d,'bm_tat.csv'),index=False)\n"
                 "    cs=os.path.join(base,'cases.csv'); open(cs,'w',encoding='utf-8-sig').write('케이스명,설명,호스트 이름,잡 시작 시각,잡 종료 시각,VM\\n"
                 "BM-1,ok,bm01.corp.local,2026-01-05 10:00:00,,bm01.corp.local\\nBM-X,no data,bm77,2026-01-05 10:00:00,,\\n')\n"
                 "    asked=[]; L=[]\n"
                 "    rec=run_csv(cs,d,out_dir=os.path.join(base,'out'),log=L.append,workers=1,on_case_error=lambda c,m:(asked.append([c,m]) or True))\n"
                 "    stop=''\n"
                 "    try:\n"
                 "        run_csv(cs,d,out_dir=os.path.join(base,'out2'),log=lambda m:None,workers=1,on_case_error=lambda c,m:False)\n"
                 "    except SystemExit as e:\n"
                 "        stop=str(e)\n"
                 "    print(json.dumps({'outs':sorted(os.path.basename(o) for o in rec['outputs']),'asked':[a[0] for a in asked],'hint':'TAT 로그에서 읽은 hostname: bm01' in asked[0][1] if asked else False,"
                 "'skipped':[x[0] for x in rec['skipped']],'stop':stop[:5]}))\n")
        r9 = subprocess.run([sys.executable, '-c', code9, os.path.join(tmp, 'skip')], cwd=ROOT, env=env,
                            capture_output=True, text=True, encoding='utf-8', errors='replace')
        res = json.loads(r9.stdout.strip().splitlines()[-1]) if r9.returncode == 0 and r9.stdout.strip() else {}
        check('BM: TAT 로그의 T 구분 시각 형식 · Hostname 열 이름 · VM 열의 도메인 이름으로도 생성', 'BM-1.docx' in (res.get('outs') or []), str(res) + r9.stderr[-400:])
        check('케이스 실패: 건너뛰기를 고르면 그 케이스만 빼고 생성, 오류 글에 로그의 hostname',
              res.get('asked') == ['BM-X'] and res.get('skipped') == ['BM-X'] and res.get('hint') and 'BM-X.docx' not in (res.get('outs') or []), str(res))
        check('케이스 실패: 중단을 고르면 생성 중단', res.get('stop') == 'BM-X:', str(res.get('stop')))
        unit_checks(tmp)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print()
    print('전부 통과' if not FAIL else f'실패 {len(FAIL)}건: ' + ' / '.join(FAIL))
    sys.exit(1 if FAIL else 0)


if __name__ == '__main__':
    main()
