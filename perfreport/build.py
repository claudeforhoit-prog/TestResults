"""작업 파일(job YAML) 하나 → docx + html + 빌드 기록.

작업 파일 형식은 samples/job_fc_2vm.yaml 참고.
"""
import datetime as dt
import fnmatch
import glob
import json
import os
import re
import sys

import pandas as pd
import yaml

from . import analyze, charts, ingest, report_case, report_docx, report_html, runwin, units
from . import summary as summary_mod
from . import basedata
from . import jobs as jobs_mod
from . import phase as phase_mod
from . import metrics as metrics_mod
from . import palette as palette_mod
from . import roles as roles_mod
from . import palette as P

# 프로그램 폴더 (profiles/ · rules/ 기본 위치). exe 로 묶였으면 exe 가 있는 폴더.
if getattr(sys, 'frozen', False):
    APP_DIR = os.path.dirname(os.path.abspath(sys.executable))
else:
    APP_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _resolve(p, base):
    if os.path.isabs(p):
        return p
    for root in (base, APP_DIR):
        q = os.path.join(root, p)
        if os.path.exists(q):
            return q
    return os.path.join(base, p)


def load_profiles(dirpath):
    out = {}
    for f in sorted(glob.glob(os.path.join(dirpath, '*.yaml'))):
        out[os.path.splitext(os.path.basename(f))[0]] = yaml.safe_load(open(f, encoding='utf-8'))
    return out


def _safe(name):
    return re.sub(r'[^A-Za-z0-9._-]+', '_', name).strip('_')[:60] or 'metric'


def _scan_terms(txt, terms):
    """문서 글자에서 통제 용어를 찾는다. 글자는 저장 전 메모리의 문서에서 받는다(저장한 docx 는 DRM 이 암호화할 수 있다)."""
    return [f'"{m.group(0)}" → {t["use"]}' for t in terms for m in [re.search(t['ban'], txt)] if m]


def run(job_path, log=print):
    """작업 파일(YAML) 방식."""
    base = os.path.dirname(os.path.abspath(job_path))
    job = yaml.safe_load(open(job_path, encoding='utf-8'))
    job.setdefault('name', os.path.splitext(os.path.basename(job_path))[0])
    return run_job(job, base, log)


# 케이스 정보 CSV 의 열 이름. 왼쪽이 기본 이름이고 오른쪽은 같은 뜻으로 받는 이름.
CASE_COLUMNS = {
    'id': ['케이스명', '케이스', 'TC', 'case', 'name'],
    'label': ['설명', 'description', 'desc'],
    'host': ['호스트 이름', '호스트', '호스트명', 'host', 'hostname'],
    'start': ['잡 시작 시각', '시작 시각', '시작', 'start', 'job_start'],
    'end': ['잡 종료 시각', '종료 시각', '종료', 'end', 'job_end'],
    'vms': ['VM', 'VM 이름', '대상 VM', 'vms', 'vm'],          # 선택: VM 이름 또는 패턴 (; 로 구분)
    'group': ['테스트 그룹', '테스트그룹', '그룹', 'group', 'test group'],   # 선택: 그룹마다 HTML 1개
    'roles': ['VM 역할', 'vm 역할', 'VM역할', 'vm_roles', 'vm roles', 'roles'],       # 선택: vm01=MAIN;vm02=MAIN;vm03=SUB (서버 단독은 bm01=BM)
    'end_refs': ['종료 기준 VM', '기준 VM', 'end_ref_vm', 'end ref vm'],     # 선택: 종료 시각을 비웠을 때 판단할 VM (; 로 구분)
}


SHEET_NAMES = ['케이스', '테스트케이스', '테스트 케이스', 'cases', 'Cases']


def _read_table(path):
    if path.lower().endswith(('.xlsx', '.xlsm')):          # 엑셀 시트: '케이스' 시트가 있으면 그 시트, 없으면 첫 시트
        import openpyxl  # noqa: F401  (pandas 가 엑셀을 읽을 때 쓴다 · 실행 파일 묶음에 포함되게 명시)
        try:
            xl = pd.ExcelFile(path)
        except Exception as e:    # DRM 으로 암호화된 엑셀은 zip 형식이 아니어서 열리지 않는다
            raise SystemExit(f'케이스 정보 엑셀 파일을 열지 못함: {path} ({type(e).__name__}: {e}). '
                             'DRM 등으로 암호화된 파일이면 엑셀에서 "CSV UTF-8" 형식으로 저장하고 그 CSV 파일을 고른다.')
        sheet = next((s for s in SHEET_NAMES if s in xl.sheet_names), xl.sheet_names[0])
        t = xl.parse(sheet, dtype=str, keep_default_na=False)
        t = t.loc[:, [c for c in t.columns if not str(c).startswith('Unnamed')]]
        strip = lambda v: str(v).strip()
        return t.map(strip) if hasattr(pd.DataFrame, 'map') else t.applymap(strip)
    for enc in ('utf-8-sig', 'cp949'):          # 엑셀에서 저장한 CSV 는 둘 중 하나
        try:
            return pd.read_csv(path, dtype=str, keep_default_na=False, encoding=enc)
        except UnicodeDecodeError:
            continue
    raise SystemExit(f'케이스 정보 파일의 문자 인코딩을 읽지 못함: {path}')


def _parse_when(v):
    v = str(v).strip()
    m = re.match(r'^(.*?)\s*(오전|오후)\s*(\d{1,2})(:\d{2}(?::\d{2})?)$', v)   # 엑셀 한글 표기: 2026-09-14 오후 3:13:24
    if m:
        h = int(m.group(3)) % 12 + (12 if m.group(2) == '오후' else 0)
        v = f'{m.group(1)} {h:02d}{m.group(4)}'
    v = re.sub(r'^(\d{4}-\d{2}-\d{2})_(\d)', r'\1 \2', v)                     # 2026-08-11_19:00:02
    return pd.to_datetime(v.replace('/', '-').replace('.', '-', 2) if re.match(r'^\d{4}[./]', v) else v, errors='coerce')


def cases_from_csv(path):
    t = _read_table(path)
    norm = {c.strip().lower(): c for c in t.columns}
    col = {}
    for key, names in CASE_COLUMNS.items():
        col[key] = next((norm[n.lower()] for n in names if n.lower() in norm), None)
    miss = [CASE_COLUMNS[k][0] for k in ('id', 'host', 'start', 'end') if not col[k]]
    if miss:
        raise SystemExit(f'케이스 정보 파일에 열이 없음: {", ".join(miss)} (있는 열: {", ".join(t.columns)})')
    cases, errs = [], []
    for i, r in t.iterrows():
        cid = r[col['id']].strip()
        if not cid:
            continue
        raw_end = str(r[col['end']]).strip()
        auto = raw_end in ('', '자동', 'auto', 'AUTO', '-')      # 비우면 CPU 사용률로 종료 시각을 감지한다
        st, en = _parse_when(r[col['start']]), (None if auto else _parse_when(raw_end))
        if pd.isna(st) or (not auto and pd.isna(en)):
            errs.append(f'{i + 2}행 {cid}: 시각을 읽지 못함 ("{r[col["start"]]}", "{raw_end}")')
        elif not auto and st >= en:
            errs.append(f'{i + 2}행 {cid}: 시작 시각이 종료 시각보다 늦음')
        cases.append({'id': cid, 'label': r[col['label']].strip() if col['label'] else '',
                      'host': r[col['host']].strip(), 'start': st, 'end': en, 'end_auto': auto,
                      'vms': r[col['vms']].strip() if col['vms'] else '',
                      'group': r[col['group']].strip() if col['group'] else '',
                      'end_refs': r[col['end_refs']].strip() if col['end_refs'] else '',
                      'roles_text': r[col['roles']].strip() if col.get('roles') else ''})
        bad = runwin.parse_roles(cases[-1]['roles_text'])[1]
        if bad:
            errs.append(f'{i + 2}행 {cid}: VM 역할을 읽지 못함 ({", ".join(bad)}). 예: vm01=MAIN;vm02=MAIN;vm03=SUB (역할은 MAIN · SUB · BM)')
    if errs:
        raise SystemExit('케이스 정보 파일 오류\n  ' + '\n  '.join(errs))
    ids = [c['id'] for c in cases]
    dup = sorted({x for x in ids if ids.count(x) > 1})
    if dup:
        raise SystemExit(f'케이스명이 중복됨: {", ".join(dup)}')
    return cases


DATA_EXT = ('.csv', '.log', '.txt')


INDEX_PATH = os.path.join(os.path.expanduser('~'), '.perfreport', 'file_index.json')


def file_index(srcs, profiles, log=print):
    """데이터 파일마다 들어 있는 VM · 호스트 · 시각 범위. 파일 경로 · 크기 · 수정 시각이 같으면 저장해 둔 값을 쓴다.
    데이터 폴더에 파일이 쌓여도 케이스마다 필요한 파일만 읽게 하는 데 쓴다."""
    try:
        cache = json.load(open(INDEX_PATH, encoding='utf-8'))
    except (OSError, ValueError):
        cache = {}
    out, new = {}, 0
    for s in srcs:
        st = os.stat(s['path'])
        key = f'{os.path.abspath(s["path"])}|{st.st_size}|{int(st.st_mtime)}|{s["profile"]}'
        if key not in cache or 'metrics' not in cache[key]:     # 지표 이름이 없는 예전 색인은 다시 만든다
            df = ingest.load_source(s, profiles[s['profile']])
            cache[key] = {'entities': sorted(df['entity'].astype(str).unique().tolist()),
                          'metrics': list(dict.fromkeys(df['metric'].astype(str))),
                          'hosts': sorted(df['host'].astype(str).unique().tolist()),
                          'tmin': str(df['t'].min()) if len(df) else '', 'tmax': str(df['t'].max()) if len(df) else ''}
            new += 1
        out[s['path']] = cache[key]
    if new:
        os.makedirs(os.path.dirname(INDEX_PATH), exist_ok=True)
        json.dump(cache, open(INDEX_PATH, 'w', encoding='utf-8'), ensure_ascii=False)
        log(f'[색인] 새로 읽은 파일 {new}개 · 저장된 색인 사용 {len(srcs) - new}개')
    return out


def _file_matches(ix, case):
    """케이스의 실행 구간과 시각이 겹치고, 케이스의 VM · 호스트가 들어 있는 파일인지."""
    import fnmatch
    if not ix['tmin']:
        return False
    m = pd.Timedelta(seconds=case.get('margin_s', 0) or 0)
    if pd.Timestamp(ix['tmax']) < pd.Timestamp(case['start']) - m or pd.Timestamp(ix['tmin']) > pd.Timestamp(case['end']) + m:
        return False
    ents = [e.lower() for e in ix['entities']]
    hosts = [h.strip().lower() for h in re.split(r'[;,]', case.get('host') or '') if h.strip()]
    if case.get('vms'):
        pats = [p.strip().lower() for p in re.split(r'[;,]', case['vms']) if p.strip()]
        return (any(fnmatch.fnmatchcase(e, p) for e in ents for p in pats)
                or any(ingest.same_host(e, h) for e in ents for h in hosts))     # ESX 호스트 자신의 기록만 든 파일 (TC 정리용)
    if hosts:
        return any(any(ingest.same_host(x, h) for x in ix['hosts']) or any(ingest.named_after_host(e, h) for e in ents)
                   for h in hosts)
    return True


def vm_filter_patterns(text):
    """VM 이름 필터(예: 'vm01' · 'vm01,vm02')를 케이스 정보의 VM 열 형식으로 바꾼다.
    와일드카드(* ?)가 없는 낱말은 이름에 그 글자가 들어 있는 VM 을 뜻한다(vm01 → *vm01*). 빈 값은 호스트의 VM 전부."""
    toks = [t.strip() for t in re.split(r'[;,]', str(text or '')) if t.strip()]
    return ';'.join(t if any(ch in t for ch in '*?') else f'*{t}*' for t in toks)


def data_paths(data_dir):
    """데이터 경로: 폴더 하나, 또는 폴더 · 파일 여러 개(';' 로 구분한 글이나 목록)."""
    items = data_dir if isinstance(data_dir, (list, tuple)) else str(data_dir or '').split(';')
    return [str(x).strip().strip('"') for x in items if str(x).strip()]


def data_files(data_dir):
    """[(파일, 기준 폴더)]: 폴더는 하위 폴더까지, 파일은 그대로. 기준 폴더는 로그에 짧은 이름을 쓰는 데 쓴다."""
    out, seen = [], set()
    for p in data_paths(data_dir):
        if os.path.isfile(p):
            items = [(p, os.path.dirname(p) or '.')]
        else:
            items = [(os.path.join(r, n), p) for r, _, names in os.walk(p) for n in sorted(names) if n.lower().endswith(DATA_EXT)]
        for f, root in items:
            if os.path.abspath(f) not in seen:
                seen.add(os.path.abspath(f))
                out.append((f, root))
    return out


def scan_sources(cases_csv, data_dir, log=print, phase_out=None, tat_out=None, unknown_out=None):
    """케이스 정보와 데이터 폴더를 읽어 (케이스 목록, 입력 프로파일, 읽을 수 있는 파일, 파일 색인) 을 돌려준다.
    phase 소요 시간 CSV(phase.py)와 잡 TAT 원장 CSV(jobs.py)는 지표 파일이 아니라 phase_out · tat_out 목록에 넣는다.
    형식을 알 수 없는 파일은 리포트에 쓰지 않고 unknown_out 목록에 넣는다(TC 정리에서 시각 · VM 이름으로 잘라 etc 로 저장)."""
    cases = cases_from_csv(cases_csv)
    profiles = load_profiles(os.path.join(APP_DIR, 'profiles', 'inputs'))
    files, roots = [], {}
    for f, root in data_files(data_dir):
        if os.path.abspath(f) != os.path.abspath(cases_csv):
            files.append(f)
            roots[f] = root
    srcs = []
    for f in files:
        if phase_mod.is_phase_csv(f):
            if phase_out is not None:
                phase_out.append(f)
            log(f'[데이터] {os.path.relpath(f, roots[f])} → phase 소요 시간 CSV')
            continue
        if jobs_mod.is_tat_csv(f):
            if tat_out is not None:
                tat_out.append(f)
            log(f'[데이터] {os.path.relpath(f, roots[f])} → 잡 TAT 원장 CSV')
            continue
        prof = ingest.detect_profile(f, profiles)
        if prof:
            srcs.append({'profile': prof, 'path': f})
            how = ingest.sniff_csv(f)['how'] if profiles[prof]['type'] == 'csv_auto' else ''
            log(f'[데이터] {os.path.relpath(f, roots[f])} → {profiles[prof].get("source_system", prof)}' + (f' ({how})' if how else ''))
        else:
            if unknown_out is not None:
                unknown_out.append(f)
            log(f'[건너뜀] {os.path.relpath(f, roots[f])}: 아는 형식이 아님 (리포트에 쓰지 않음, TC 정리에서는 시각 · VM 이름이 있는 줄을 etc 로 저장)')
    if not srcs:
        if (phase_out or tat_out):                # 지표 파일 없이 잡 TAT 원장 · phase 소요 시간 CSV 만 있는 경우(BM 등): 잡 결과만으로 리포트
            log('[데이터] 지표 데이터 파일 없음: 잡 TAT 원장 · phase 소요 시간 CSV 만으로 만든다')
            return cases, profiles, srcs, {}
        raise SystemExit(f'데이터 폴더에서 읽을 수 있는 파일이 없음: {data_dir}')
    return cases, profiles, srcs, file_index(srcs, profiles, log)


EMPTY_COLS = ['t', 'entity', 'metric', 'value', 'unit', 'host', 'role', '_role_given', 'source_system', '_src', 'case', 'sec', 'in_run']


def empty_frame():
    """지표 데이터가 없을 때의 빈 값 표. in_run 을 bool 로 둬야 df[df['in_run']] 가 행 선택으로 동작한다."""
    d = pd.DataFrame({c: pd.Series(dtype='object') for c in EMPTY_COLS})
    return d.astype({'value': 'float64', 'sec': 'float64', 'in_run': 'bool', 't': 'datetime64[ns]'})


def job_hosts(c, tat_jobs, phase_jobs):
    """지표 데이터가 없는 케이스(잡 결과만): 케이스 호스트 이름 · VM 열에 맞는 잡 기록의 호스트 이름(짧은 이름)."""
    pats = [p.strip().lower() for p in re.split(r'[;,]', c.get('vms') or '') if p.strip()]
    hosts = set()
    for h in [j['host'] for j in tat_jobs or []] + [j['host'] for j in phase_jobs or []]:
        n = str(h or '').strip().lower().split('.')[0]
        if not n:
            continue
        if pats:                                   # VM 열에 도메인까지 적었으면(bm01.corp.local) 짧은 이름(bm01)으로도 맞춘다
            if any(fnmatch.fnmatchcase(n, p) or p == n or p.split('.')[0] == n for p in pats):
                hosts.add(n)
        elif any(ingest.named_after_host(n, h.strip()) for h in re.split(r'[;,]', c.get('host') or '') if h.strip()):
            hosts.add(n)                           # 호스트 이름 칸에 서버 여러 대를 ; 로 적은 경우(BM)도 서버마다 맞춘다
    return sorted(hosts)


def job_hint(c, tat_jobs, phase_jobs):
    """케이스에 맞는 잡 기록을 찾지 못했을 때 오류 글에 붙이는 설명: TAT 로그 · phase 로그에서 실제로 읽은 hostname 과
    케이스 잡 시작 시각에 가장 가까운 잡 시작 시각. 어느 값이 케이스 정보와 맞지 않는지 바로 보이게 한다."""
    out = []
    for kind, js in (('TAT 로그', tat_jobs or []), ('phase 로그', phase_jobs or [])):
        if not js:
            continue
        hs = sorted({str(j.get('host') or '').strip() or '(빈 값)' for j in js})
        st = [j['start'] for j in js if j.get('start') is not None]
        near = min(st, key=lambda t: abs((t - pd.Timestamp(c['start'])).total_seconds())) if st else None
        out.append(f'{kind}에서 읽은 hostname: {", ".join(hs[:8])}{" 외" if len(hs) > 8 else ""}'
                   + (f', 케이스 잡 시작({pd.Timestamp(c["start"]):%Y-%m-%d %H:%M:%S})에 가장 가까운 잡 시작 {near:%Y-%m-%d %H:%M:%S}' if near is not None else ''))
    return (' [' + ' / '.join(out) + '. 케이스 정보의 호스트 이름 · VM 은 이 hostname 과 같아야 하고, 잡 시작 시각은 2분 안으로 맞아야 한다]') if out else ''


def list_metrics(cases_csv, data_dir, log=print, analysis=None, to_gb=False, to_gbps=False):
    """창 화면의 지표 역할 지정용 지표 목록: 케이스에 쓰일 데이터 파일에 든 지표 이름(분류 순서). 데이터를 다 읽지 않고 색인을 쓴다.
    THP Coverage (%) 처럼 계산해 만드는 지표와 단위 변환(to_gb · to_gbps)을 리포트와 같게 반영한다."""
    cases, profiles, srcs, index = scan_sources(cases_csv, data_dir, log)
    names = []
    for c in cases:
        probe = dict(c, margin_s=runwin.MARGIN_S)
        if c.get('end_auto'):
            probe['end'] = c['start'] + pd.Timedelta(hours=runwin.AUTO_MAX_H)
        for s in srcs:
            if _file_matches(index[s['path']], probe):
                names += index[s['path']].get('metrics', [])
    names = units.calc_names(units.thp_names(dict.fromkeys(names)), units.load_calc(_resolve(units.CALC_FILE, APP_DIR)))
    names = units.rename_names(names, to_gb, to_gbps)
    if analysis:
        ana = yaml.safe_load(open(_resolve(analysis, APP_DIR), encoding='utf-8'))
        want = ana.get('metrics', 'all')
        if want != 'all':
            pick = units.same_metric(names)
            names = list(dict.fromkeys(filter(None, map(pick, want))))
    return metrics_mod.flat(names)


def load_selection(path):
    """HTML 의 '선택 내보내기' 파일 → {'cases': [케이스], 'vms': {케이스: {VM}}, 'metrics': [지표], 'name': 파일 이름}."""
    try:
        sel = json.load(open(path, encoding='utf-8-sig'))
    except Exception as e:
        raise SystemExit(f'HTML 선택 파일을 읽지 못함: {path} ({type(e).__name__}: {e})')
    if not isinstance(sel, dict) or sel.get('kind') != 'perfreport-selection':
        raise SystemExit(f'HTML 선택 파일이 아님: {path} (HTML 의 "선택 내보내기" 로 저장한 파일을 고른다)')
    vms = {}
    for line in sel.get('lines') or []:
        if line.get('case') and line.get('entity'):
            vms.setdefault(str(line['case']), set()).add(str(line['entity']))
    cases = [str(c) for c in sel.get('cases') or [] if str(c) in vms]
    metrics = list(dict.fromkeys(str(m) for m in sel.get('metrics') or []))
    if not cases or not metrics:
        raise SystemExit(f'HTML 선택 파일에 케이스 · VM · 지표가 없음: {path}')
    return {'cases': cases, 'vms': vms, 'metrics': metrics, 'name': os.path.basename(path)}


def _load(c, profiles):
    """케이스 데이터 읽기. HTML 선택 파일로 VM 을 골랐으면 그 VM 만 남긴다."""
    df, start, end = ingest.load_case(c, profiles)
    if c.get('_only_vms'):
        df = df[df['entity'].isin(c['_only_vms'])]
    return df, start, end


def default_workers():
    """그래프를 나눠 그릴 프로세스 수. 환경 변수 PERFREPORT_WORKERS 가 있으면 그 값, 없으면 CPU 수 - 1 (최대 6)."""
    import multiprocessing
    if multiprocessing.parent_process() is not None:     # 병렬 처리용 프로세스 안에서는 다시 나누지 않는다
        return 1
    v = os.environ.get('PERFREPORT_WORKERS', '').strip()
    if v.isdigit():
        return max(1, int(v))
    return max(1, min(6, (os.cpu_count() or 2) - 1))


def run_csv(cases_csv, data_dir, out_dir=None, title=None, baseline=None, analysis=None, log=print,
            split_dir=None, report=True, margin_s=None, roles=None, include_unassigned=True,
            palette=None, chart_width_cm=None, workers=None, selection=None, to_gb=False, to_gbps=False,
            tat_baseline=None, tat_baseline_note='', end_ref_vms='', on_case_error=None, case_roles=None, case_colors=None, only=None, case_desc=None, case_baselines=None, case_vms=None, vm_filter=None, case_ends=None,
            make_docs=True, make_html=True, compare=None, prior_dirs=None, case_refs=None, write_summary=True,
            baselines=None, summary_only=False):
    """케이스 정보 CSV + 데이터 폴더 방식. 데이터 폴더의 모든 파일을 읽어 케이스마다 호스트·잡 실행 구간으로 잘라 쓴다.
    roles: 지표 역할 {지표: (역할, 순서)} 또는 역할 파일 경로. 없으면 기본 리포트 양식.
    palette: 케이스 문서 그래프의 색상 팔레트(1부터 센 번호 또는 이름, 기본 1 파랑 계열).
    chart_width_cm: 케이스 문서 안 그래프 폭(cm, 기본 16.5). workers: 그래프를 나눠 그릴 프로세스 수(기본 자동).
    selection: HTML '선택 내보내기' 파일. 주면 그 파일의 케이스 · VM · 지표만으로 만든다.
    to_gb · to_gbps: 크기 단위를 GB 로, 네트워크 속도를 Gbps 로 바꾼다(기본은 원래 단위 그대로, units.py).
    tat_baseline · tat_baseline_note: TAT 비교 기준값(초)과 그 설명. 주면 문서 · HTML 에 Degradation을 적는다.
    end_ref_vms: 종료 시각을 비운 케이스에서 종료를 판단할 VM 이름 · 패턴(; 로 구분). 케이스 정보의 '종료 기준 VM' 열이 있으면 그 값이 먼저다.
    only: 리포트를 만들 케이스 이름 목록(없으면 전부). case_desc: {케이스명: 설명} 으로 설명을 바꾼다.
    case_ends: {케이스명: 잡 종료 시각 글} 화면에서 적은 종료 시각. 빈 값이면 파일 값 · 자동 감지를 쓴다.
    case_vms: {케이스명: VM 이름 필터} 케이스마다 리포트에 넣을 VM (예: 'vm01,vm02', vm_filter_patterns). 빈 값은 호스트의 VM 전부.
              이 값이 있는 케이스는 케이스 정보 파일의 VM 열 대신 이 값을 쓴다. vm_filter: VM 열이 빈 케이스에 쓰는 기본 필터.
    make_docs: 케이스 리포트(케이스마다 docx)를 만들지. make_html: 케이스 리포트의 HTML 을 만들지.
    compare: 비교 리포트 설정(compare.py 의 spec: title, cases[{id, name, palette}], metrics[{metric, value, chart, vms}],
             baseline, phase_bg, phase_case, word, html). 주면 그 케이스들도 읽어 비교 문서 · 비교 HTML 을 만든다.
             only 는 케이스 리포트를 만들 케이스이고, 비교 리포트의 케이스는 compare 에서 따로 정한다.
             compare 의 케이스 id 가 'prior:<경로>' 면 이전 결과 폴더의 케이스 요약 파일을 쓴다(summary.py).
    prior_dirs: 이전 결과 폴더 목록(요약 파일을 찾는 곳, 화면 목록용. 실제로는 id 의 경로를 읽는다).
    case_refs: {케이스명: 비교 기준 케이스} 케이스 리포트마다의 비교 기준. 값은 이번 케이스 정보 파일의 케이스명 또는 'prior:<경로>'.
    write_summary: 결과 폴더의 case_summary 에 케이스 요약 파일을 남길지(기본 남김).
    case_baselines: {케이스명: 기준선 또는 기준선 목록} 케이스마다의 TAT 기준선(여러 개면 기준선마다 Degradation 을 적는다). 기준선 = {'name', 'kind'(BM · VM), 'value'(초), 'cond', 'note'}.
                    없는 케이스는 tat_baseline 을 쓴다. 기준선에 대표 케이스(data · host · start · end · vms, basedata.py)가 있으면
                    그 요약을 만들어 TAT(적은 값이 없을 때) · phase · 지표 비교에 쓴다.
    baselines: 등록한 기준선 전부(목록). 비교 리포트 케이스 · 비교 기준 케이스의 'baseline:<이름>' 을 이 목록에서 찾는다.
    summary_only: 문서 · HTML 없이 케이스 요약만 남긴다 (기준선 대표 케이스 계산용).
    case_colors: {케이스명: 색 지정 글} 케이스 문서의 VM 색('<색 계열 이름>: 2, 3' = 그 계열의 2번 색이 VM 1, 3번 색이 VM 2. VM 순서는 이름 순서).
                 없는 케이스는 palette(탭 3 의 색 계열)의 1번 색부터 쓴다.
    case_roles: {케이스명: VM 역할 글} 화면에서 정한 VM 역할(vm01=MAIN;vm03=SUB). 케이스 정보 파일의 VM 역할 열보다 먼저다.
                MAIN · BM = TAT 측정 VM, SUB = 동시 실행 잡 VM. 역할이 없는 케이스는 종료 기준 VM(이전 판의 열 · 옵션)을 MAIN 으로 읽는다.
    on_case_error: 케이스 하나가 실패했을 때(데이터 없음 · 종료 시각 감지 실패 등) 부르는 함수 (케이스명, 오류 글) → True 면 그 케이스를
                   건너뛰고 나머지를 계속 만든다, False 면 중단. 주지 않으면 이전처럼 첫 실패에서 중단한다."""
    from . import __version__
    log(f'[판] 성능 리포트 생성기 v{__version__}')
    phase_files, tat_files, unknown_files = [], [], []
    cases, profiles, srcs, index = scan_sources(cases_csv, data_dir, log, phase_out=phase_files, tat_out=tat_files,
                                                unknown_out=unknown_files)
    for c in cases:
        if case_desc and c['id'] in case_desc:
            c['label'] = str(case_desc[c['id']] or '')
        if case_vms is not None and c['id'] in case_vms:
            c['vms'] = vm_filter_patterns(case_vms[c['id']])
        elif vm_filter and not c.get('vms'):
            c['vms'] = vm_filter_patterns(vm_filter)
        if case_ends and str(case_ends.get(c['id']) or '').strip():      # 화면에서 적은 잡 종료 시각 (파일 값 · 자동 감지보다 먼저)
            try:
                e = pd.Timestamp(str(case_ends[c['id']]).strip())
            except (ValueError, TypeError):
                raise SystemExit(f'{c["id"]}: 화면에서 적은 잡 종료 시각을 읽지 못함 ({case_ends[c["id"]]}). 예: 2026-01-05 14:00:00')
            if e <= c['start']:
                raise SystemExit(f'{c["id"]}: 화면에서 적은 잡 종료 시각({e})이 잡 시작 시각({c["start"]})보다 앞섬')
            c['end'], c['end_auto'] = e, False
    for c in cases:              # VM 역할: 화면 값 → 케이스 정보 파일의 VM 역할 열 → (없으면) 종료 기준 VM 을 MAIN 으로
        txt = (case_roles or {}).get(c['id'])
        txt = c.get('roles_text', '') if txt is None else txt
        pairs, bad = runwin.parse_roles(txt)
        if bad:
            raise SystemExit(f'{c["id"]}: VM 역할을 읽지 못함 ({", ".join(bad)}). 예: vm01=MAIN;vm02=MAIN;vm03=SUB (역할은 MAIN · SUB · BM)')
        if not pairs:            # 자동 지정(처음 값): VM 열에 이름을 적은 케이스는 마지막 VM = SUB · 그 앞 = MAIN, 종료 기준 VM 이 있으면 그 VM = MAIN · 나머지 = SUB
            refs0 = runwin.ref_patterns(c.get('end_refs') or end_ref_vms)
            pairs = runwin.auto_roles(runwin.listed_vms(c.get('vms')), c.get('host'), refs0)
            c['roles_auto'] = bool(pairs)
            if not pairs:
                pairs = [(p, 'MAIN') for p in refs0]
        c['roles'] = pairs
        tat = [p for p, r_ in pairs if r_ in ('MAIN', 'BM')]
        subs = [p for p, r_ in pairs if r_ == 'SUB']
        c['sub_only'] = bool(subs and not tat)
        c['tat_refs'] = subs if c['sub_only'] else tat          # TAT 측정 VM 패턴. SUB 만 정한 케이스는 SUB 의 첫 세트가 TAT
        c['sub_refs'] = [] if c['sub_only'] else subs
    for c in cases:              # 케이스 문서의 VM 색 지정
        try:
            pi, picks = palette_mod.parse_case_colors((case_colors or {}).get(c['id']))
        except ValueError as e:
            raise SystemExit(f'{c["id"]}: 문서 색 지정을 읽지 못함 ({e})')
        if pi is not None:
            c['vm_colors'] = palette_mod.case_colors(pi, picks)
            c['vm_colors_text'] = palette_mod.case_colors_text(pi, picks)
    all_cases = cases            # 종료 시각 감지는 만들지 않는 케이스의 시작 시각도 경계로 쓴다
    priors = {}
    base_info = {}               # 기준선 이름 → 대표 케이스 요약 (basedata.ensure)
    reg = {str(b.get('name')): b for b in (baselines or []) if isinstance(b, dict) and b.get('name')}
    def _blist(v):               # 케이스의 기준선: 하나(dict) 또는 여러 개(목록). 같은 이름은 한 번만
        out, seen = [], set()
        for b in (v if isinstance(v, (list, tuple)) else [v]):
            if isinstance(b, dict) and b.get('name') and str(b['name']) not in seen:
                seen.add(str(b['name']))
                out.append(b)
        return out
    case_baselines = {k: _blist(v) for k, v in (case_baselines or {}).items()}
    for bs in case_baselines.values():
        for b in bs:
            reg.setdefault(str(b['name']), b)

    def base_of(name):
        name = str(name)
        if name not in base_info:
            b = reg.get(name)
            if not b:
                raise SystemExit(f'기준선 {name} 이 등록되어 있지 않음: 탭 2 기준선을 확인하십시오.')
            base_info[name] = basedata.ensure(b, log, to_gb=to_gb, to_gbps=to_gbps, end_ref_vms=end_ref_vms) if basedata.has_data(b) else None
        return base_info[name]

    def base_key(x):             # 'baseline:<이름>' → 대표 케이스 요약 키 'prior:<경로>'
        if not basedata.is_baseline(x):
            return x
        name = x[len(basedata.PREFIX):]
        info = base_of(name)
        if not info:
            raise SystemExit(f'기준선 {name} 에 대표 케이스 데이터가 없어 비교 대상으로 쓸 수 없음: 탭 2 기준선에 데이터 경로 · 호스트 이름 · 잡 시작 시각을 적으십시오.')
        priors[info['key']] = info['sm']
        return info['key']

    if compare:
        compare = dict(compare)
        cc = []
        for x in compare.get('cases') or []:
            if basedata.is_baseline(x['id']):
                nm = x['id'][len(basedata.PREFIX):]
                x = dict(x, id=base_key(x['id']), display=x.get('name') or x.get('display') or f'{nm} (기준선)')
            cc.append(x)
        compare['cases'] = cc
        if compare.get('phase_case') and basedata.is_baseline(compare['phase_case']):
            compare['phase_case'] = base_key(compare['phase_case'])
        def fill(bl):            # 적은 TAT 가 없는 기준선은 대표 케이스의 TAT 로 채운다. 값을 못 구하면 None
            if isinstance(bl, dict) and bl.get('name') and not basedata.typed_tat(bl) and str(bl['name']) in reg:
                v, src = basedata.resolve_tat(reg[str(bl['name'])], base_of(bl['name']))
                return dict(bl, value=v, src=src) if v else None
            return bl
        # 리포트 기준선: 여러 개(baselines). 이전 판의 양식은 하나(baseline)만 있다
        bls = compare.get('baselines') if compare.get('baselines') is not None else [compare.get('baseline')]
        bls = [x for x in (fill(b) for b in bls if b) if x]
        compare['baselines'], compare['baseline'] = bls, (bls[0] if bls else None)
        ms = []
        for x in compare.get('metrics') or []:
            bos = x.get('baseline_objs') if x.get('baseline_objs') is not None else [x.get('baseline_obj')]
            bos = [y for y in (fill(b) for b in bos if b) if y]
            if bos or x.get('baseline_obj') or x.get('baseline_objs'):
                x = dict(x, baseline_objs=bos, baseline_obj=bos[0] if bos else None)
            ms.append(x)
        compare['metrics'] = ms
    if case_refs:
        case_refs = {k: base_key(v) if v else v for k, v in case_refs.items()}
    want_prior = [x['id'] for x in (compare or {}).get('cases') or [] if summary_mod.is_prior(x['id'])] \
        + [r for r in (case_refs or {}).values() if summary_mod.is_prior(r)]
    for key in dict.fromkeys(want_prior):
        if key in priors:
            continue
        try:
            priors[key] = summary_mod.load(key)
        except (OSError, ValueError) as e:
            raise SystemExit(f'이전 결과 파일을 읽지 못함: {key[len(summary_mod.PREFIX):]} ({e})')
    cmp_ids = [x['id'] for x in (compare or {}).get('cases') or [] if not summary_mod.is_prior(x['id'])]
    ref_ids = [r for k, r in (case_refs or {}).items() if r and not summary_mod.is_prior(r)]
    doc_ids = [] if not make_docs else ([c['id'] for c in cases] if only is None else [c['id'] for c in cases if c['id'] in set(only)])
    if compare:
        gone = [i for i in cmp_ids if i not in {c['id'] for c in cases}]
        if gone:
            raise SystemExit('비교 리포트의 케이스가 케이스 정보 파일에 없음: ' + ', '.join(gone))
    gone = [r for r in ref_ids if r not in {c['id'] for c in cases}]
    if gone:
        raise SystemExit('비교 기준 케이스가 케이스 정보 파일에 없음: ' + ', '.join(dict.fromkeys(gone)))
    if only is not None or not make_docs or compare:
        want = set(doc_ids) | set(cmp_ids) | {r for k, r in (case_refs or {}).items() if k in set(doc_ids) and r in set(ref_ids)}
        cases = [c for c in cases if c['id'] in want]
        if not cases:
            raise SystemExit('만들 케이스가 없음: 생성할 케이스를 하나 이상 고른다.')
        log(f'[케이스 선택] 케이스 리포트 {len(doc_ids)}건' + (f' · 비교 리포트 {len(cmp_ids)}건' if compare else '')
            + f' (케이스 정보 {len(all_cases)}건 중 {len(cases)}건 읽음)')
    sel = load_selection(selection) if selection else None
    if sel:
        known = {c['id'] for c in cases}
        gone = [c for c in sel['cases'] if c not in known]
        cases = [c for c in cases if c['id'] in set(sel['cases'])]
        if not cases:
            raise SystemExit(f'HTML 선택 파일의 케이스가 케이스 정보 파일에 없음: {", ".join(sel["cases"])}')
        for c in cases:
            c['_only_vms'] = sel['vms'][c['id']]
        log(f'[HTML 선택] {sel["name"]}: 케이스 {len(cases)}개, VM {sum(len(c["_only_vms"]) for c in cases)}대, 지표 {len(sel["metrics"])}개'
            + (f' · 케이스 정보 파일에 없어 뺀 케이스: {", ".join(gone)}' if gone else ''))
    if isinstance(roles, str) and roles:
        roles = roles_mod.load(roles)
    margin_s = runwin.MARGIN_S if margin_s is None else margin_s
    tat_jobs = jobs_mod.read_all(tat_files) if tat_files else []
    phase_jobs = phase_mod.read_all(phase_files) if phase_files else []
    skipped = []                 # 건너뛴 케이스 [(케이스명, 이유)]

    def case_failed(c, e):
        """케이스 하나의 실패: on_case_error 가 계속(True)을 고르면 건너뛴 목록에 넣고, 아니면 그대로 중단한다."""
        msg = str(e)
        if on_case_error is None or not on_case_error(c['id'], msg):
            raise SystemExit(msg)
        skipped.append((c['id'], msg))
        c['_skip'] = True
        log(f'[건너뜀] {msg}')

    def drop_skipped():
        """건너뛴 케이스를 만들 목록 · 비교 리포트 · 비교 기준에서 뺀다."""
        nonlocal cases, doc_ids, compare, case_refs
        gone = {c['id'] for c in cases if c.get('_skip')}
        if not gone:
            return
        cases = [c for c in cases if not c.get('_skip')]
        if not cases:
            raise SystemExit('만들 케이스가 없음: 모든 케이스를 건너뜀. ' + ' / '.join(m for _, m in skipped))
        doc_ids = [i for i in doc_ids if i not in gone]
        if case_refs:
            for k, r in list(case_refs.items()):
                if k in gone or r in gone:
                    if k not in gone:
                        log(f'[건너뜀] {k}: 비교 기준 케이스 {r} 를 건너뛰어 비교 기준 없이 만든다')
                    case_refs.pop(k)
        if compare:
            left = [x for x in compare.get('cases') or [] if x['id'] not in gone]
            if len(left) < len(compare.get('cases') or []):
                if len(left) < 2:
                    log(f'[건너뜀] 비교 리포트: 건너뛴 케이스를 빼면 비교할 케이스가 {len(left)}건이라 만들지 않는다')
                    compare = None
                else:
                    log('[건너뜀] 비교 리포트: 건너뛴 케이스 ' + ', '.join(sorted(gone & {x["id"] for x in compare["cases"]})) + ' 를 빼고 만든다')
                    compare = dict(compare, cases=left)
                    if compare.get('phase_case') in gone:
                        compare['phase_case'], compare['phase_bg'] = '', False

    for c in cases:
        try:
            c['margin_s'] = margin_s
            if c.get('end_auto'):    # 종료 시각 자동 감지: 잡 시작 후 72시간 또는 같은 호스트 다음 케이스 시작 전까지에서 찾는다
                nxt = [o['start'] for o in all_cases if o is not c and o.get('host') == c.get('host') and o['start'] > c['start']]
                c['end'] = min([c['start'] + pd.Timedelta(hours=runwin.AUTO_MAX_H)] + nxt)
                probe = dict(c, margin_s=0)
                probe['sources'] = [dict(s) for s in srcs if _file_matches(index[s['path']], probe)]
                jh = job_hosts(c, tat_jobs, phase_jobs)
                if not probe['sources'] and not (tat_jobs and jh):
                    raise SystemExit(f'{c["id"]}: 잡 종료 시각 칸에 종료 시각을 입력하십시오. '
                                     f'종료 시각은 TAT 로그나 CPU 사용률 지표로 찾는데, 이 케이스의 호스트 · VM 에 맞는 TAT 로그와 지표 데이터 파일이 없음'
                                         + (' (phase 로그는 종료 시각 판정에 쓰지 않음)' if phase_jobs else '') + job_hint(c, tat_jobs, None))
                pdf = ingest.load_case(probe, profiles)[0] if probe['sources'] else empty_frame()
                refs = c['tat_refs']
                end, why, vm_ends, tat_vms = runwin.detect_end(pdf, c['start'], refs=refs, tat_jobs=tat_jobs, hosts=jh, until=c['end'])
                if end is None:
                    raise SystemExit(f'{c["id"]}: 종료 시각 자동 감지 실패 ({why}). 케이스 정보에 잡 종료 시각을 적는다.'
                                     + (job_hint(c, tat_jobs, phase_jobs) if not probe['sources'] else ''))
                c['end'], c['end_reason'], c['vm_ends'] = end, why, vm_ends
                if tat_vms and refs:
                    c['tat_vms'] = tat_vms
                log(f'[종료 감지] {c["id"]}: {end} ({why})')
                if len(vm_ends) > 1:
                    log(f'[종료 감지] {c["id"]}: VM 별 종료 ' + ' · '.join(f'{k} {v}' for k, v in vm_ends.items()))
            elif tat_jobs:                         # 종료 시각을 적은 케이스: 종료 기준 VM 을 정했으면 그 VM 만 TAT 측정 잡 대상
                refs = c['tat_refs']
                if refs:
                    hs = sorted({j['host'].lower().split('.')[0] for j in tat_jobs if runwin.ref_match(j['host'], refs)})
                    if hs:
                        c['tat_vms'] = hs
            c['sources'] = [dict(s) for s in srcs if _file_matches(index[s['path']], c)]
            log(f'[선택] {c["id"]}: 데이터 파일 {len(c["sources"])}/{len(srcs)}개')
            if not c['sources'] and job_hosts(c, tat_jobs, phase_jobs):      # 지표 없이 잡 결과만 있는 케이스(BM 등)
                c['job_only'] = True
                log(f'[선택] {c["id"]}: 지표 데이터 없음 · 잡 TAT 원장 · phase 소요 시간 CSV 만으로 만든다 (호스트 {", ".join(job_hosts(c, tat_jobs, phase_jobs))})')
            elif not c['sources']:
                raise SystemExit(f'{c["id"]}: 데이터 없음: 호스트 이름({c.get("host", "-")})'
                                 + (f'·VM({c["vms"]})' if c.get('vms') else '')
                                 + f'과 실행 구간({c["start"]} ~ {c["end"]})에 해당하는 데이터 파일이 없다.' + job_hint(c, tat_jobs, phase_jobs))
        except SystemExit as e:
            case_failed(c, e)
    drop_skipped()
    checks = {}
    for c in cases:              # 수집 끊김 점검 (실행 구간 안): 리포트 · TC 정리 모두 실행
        c['_loaded'] = (_load(c, profiles) if not c.get('job_only')         # 리포트 생성에서 다시 쓴다 (같은 케이스를 두 번 읽지 않는다)
                        else (empty_frame(), c['start'], c['end']))
        cdf = c['_loaded'][0]
        if cdf.empty and not c.get('job_only'):
            try:
                raise SystemExit(f'{c["id"]}: 데이터 없음: 호스트 이름({c.get("host", "-")})'
                                 + (f'·VM({c["vms"]})' if c.get('vms') else '')
                                 + f'과 실행 구간({c["start"]} ~ {c["end"]})에 해당하는 기록이 데이터 파일에 없다. '
                                 'VM 이름이 호스트 이름으로 시작하지 않으면 케이스 정보 CSV 의 VM 열에 VM 이름이나 패턴(예: app-*;db01)을 적는다.')
            except SystemExit as e:
                case_failed(c, e)
                continue
        c['_entities'] = sorted(set(cdf['entity'].astype(str)) | set(job_hosts(c, tat_jobs, phase_jobs) if c.get('job_only') else []))   # phase 잡 · TAT 잡 연결용
        c['collection_issues'], checks[c['id']] = (([], f'[수집 점검 {dt.date.today()}] 지표 데이터 없음 (잡 TAT 원장 · phase 소요 시간 CSV 만)')
                                                   if c.get('job_only') else runwin.check_collection(cdf, c))
        c['collection_check'] = checks[c['id']]
        log(f'[수집 점검] {c["id"]}: ' + checks[c['id']].replace('\n', ' / '))
        ents = c['_entities']                  # 인식 결과: 호스트 자신(BM · ESX)의 기록인지 VM 기록인지, 종료 시각 출처
        hn = str(c.get('host') or '').lower().split('.')[0]
        own = [e for e in ents if str(e).lower().split('.')[0] == hn]
        mets = sorted(set(cdf['metric'])) if not cdf.empty else []
        kind = ('BM (잡 기록만)' if c.get('job_only') else 'BM · 호스트 자신 기록만' if own and len(own) == len(ents)
                else f'호스트 기록 {len(own)} · VM {len(ents) - len(own)}' if own else f'VM {len(ents)}')
        src = ('자동: ' + str(c.get('end_reason', '')).split(' · ')[0][:60]) if c.get('end_auto') else '입력값'
        log(f'[인식] {c["id"]}: {kind} · 대상 {", ".join(map(str, ents[:6]))}{" 외" if len(ents) > 6 else ""} · '
            f'지표 {len(mets)}개 · CPU 지표 {"있음" if runwin.cpu_metric(cdf) else "없음"} · 종료 {c["end"]:%Y-%m-%d %H:%M:%S} ({src})')
    drop_skipped()
    if phase_files:              # phase 소요 시간: 잡 시작 시각(과 Hostname)으로 케이스에 연결
        phase_mod.assign(cases, phase_jobs, log)
    if tat_jobs:                 # 잡 TAT 원장: TAT 측정 잡 · 동시 실행 잡을 기록 내용으로 구분해 케이스에 연결
        jobs_mod.assign(cases, tat_jobs, log)
    for c in cases:
        if c.get('_job_error'):                # VM 역할을 정하지 않아 TAT 측정 VM 을 알 수 없는 케이스
            try:
                raise SystemExit(c.pop('_job_error'))
            except SystemExit as e:
                case_failed(c, e)
            continue
        if c.get('job_only') and not c.get('jobs') and not c.get('phase'):
            try:
                raise SystemExit(f'{c["id"]}: 데이터 없음: 지표 데이터 파일이 없고, 잡 TAT 원장 · phase 소요 시간 CSV 에도 이 케이스의 실행 구간에 맞는 잡이 없다.'
                                 + job_hint(c, tat_jobs, phase_jobs))
            except SystemExit as e:
                case_failed(c, e)
    drop_skipped()
    if split_dir:                # TC 별 정리: 원본에서 이 TC 의 VM · 구간(앞뒤 여유 포함) 행만 잘라 종류별 이름으로 저장
        for c in cases:
            runwin.split_case(c, c['sources'], profiles, set(c['_loaded'][0]['entity']), split_dir, data_dir if isinstance(data_dir, str) and os.path.isdir(data_dir) else None, log,
                              extra=[('tat', c.get('_job_rows')), ('phase', c.get('_phase_rows'))], unknown=unknown_files)
    if not report:
        return {'cases': [c['id'] for c in cases], 'checks': checks,
                'windows': {c['id']: [str(c['start']), str(c['end']), bool(c.get('end_auto'))] for c in cases}}
    name = os.path.splitext(os.path.basename(cases_csv))[0]
    for c in cases:              # 케이스마다의 TAT 기준선: 적은 값, 없으면 기준선 대표 케이스의 TAT
        for b in case_baselines.get(c['id']) or []:      # 기준선 여러 개: 고른 순서대로
            info = base_of(b['name']) if basedata.has_data(reg.get(str(b['name'])) or b) else None
            v, src = basedata.resolve_tat(b, info)
            if v:
                c.setdefault('tat_bases', []).append(dict(b, value=float(v), src=src))
            if info:
                c.setdefault('_bases', []).append({'name': str(b['name']), 'sm': info['sm'], 'tat': info['tat']})
    job = {'name': name, 'title': title,       # 비우면 HTML 마다 그 그룹의 케이스 이름으로 만든다
           'cases': cases, 'baseline': baseline or cases[0]['id'],
           'analysis': analysis or 'profiles/analysis/default.yaml',
           'roles': roles or {}, 'include_unassigned': include_unassigned,
           'palette': palette_mod.palette_index(palette), 'chart_width_cm': chart_width_cm, 'workers': workers,
           'selection': sel, 'to_gb': bool(to_gb), 'to_gbps': bool(to_gbps),
           'doc_cases': [] if summary_only else doc_ids, 'make_html': bool(make_html) and not summary_only, 'compare': compare,
           'priors': priors, 'base_keys': [i['key'] for i in base_info.values() if i], 'case_refs': {k: v for k, v in (case_refs or {}).items() if v and k != v}, 'write_summary': write_summary,
           'skipped': skipped,
           'tat_base': ({'value': float(tat_baseline), 'note': (tat_baseline_note or '').strip(), 'name': (tat_baseline_note or '').strip() or '기준선'}
                        if tat_baseline not in (None, '') and float(tat_baseline) > 0 else None),
           'output': out_dir or os.path.join(os.path.dirname(os.path.abspath(cases_csv)), 'out_' + name)}
    return run_job(job, os.path.dirname(os.path.abspath(cases_csv)), log)


def _html_baselines(cases, gmetrics):
    """HTML '차이 기준' 목록에 넣을 기준선: 이 HTML 케이스들이 고른 기준선의 대표 케이스 지표 평균 (HTML 의 지표 이름으로 맞춤)."""
    out, seen = [], set()
    for b in [b for c in cases for b in c.get('_bases') or []]:
        if b['name'] in seen:
            continue
        seen.add(b['name'])
        rows = [r for r in (b['sm'].get('stats') or []) if r.get('mean') == r.get('mean')]
        pick = units.same_metric(list(dict.fromkeys(r['metric'] for r in rows)))
        stats = [{'metric': gm, 'entity': str(r['entity']), 'mean': float(r['mean'])}
                 for gm in gmetrics for r in rows if pick(gm) is not None and r['metric'] == pick(gm)]
        out.append({'name': b['name'], 'stats': stats})
    return out


def _safe_name(cid):
    return summary_mod._safe(cid)


def _write_retry(fn, path, log, waits=summary_mod.WAITS):
    """fn(path) 로 파일을 쓴다. 다른 프로그램(백신 · DRM)이 파일을 잡고 있어 PermissionError 가 나면 재시도하고,
    끝까지 실패하면 경고만 남기고 넘어간다(리포트 생성을 멈추지 않는다)."""
    import time
    for w in (0,) + tuple(waits):
        if w:
            time.sleep(w)
        try:
            fn(path)
            return True
        except PermissionError:
            continue
    log(f'[경고] {os.path.basename(path)} 저장 실패 (다른 프로그램이 사용 중). 리포트 문서와 HTML 은 그대로 남음')
    return False


def versioned_path(path):
    """같은 이름의 파일이 이미 있으면 버전을 붙인 새 이름: CASE-A.docx → CASE-A_v2.docx → CASE-A_v3.docx. 없으면 그대로."""
    if not os.path.exists(path):
        return path
    base, ext = os.path.splitext(path)
    n = 2
    while os.path.exists(f'{base}_v{n}{ext}'):
        n += 1
    return f'{base}_v{n}{ext}'


def _build_docs(cases, meta, df, outdir, date, log, roles, include_unassigned, pal, width_cm, pool, tat_base=None):
    """케이스마다 docx 1개. 반환: [(저장한 경로, 그래프 수, 문서 글자)]."""
    out = []
    for c in cases:
        cm = meta[c['id']]
        cm['group'] = c.get('group', '')
        dpath = versioned_path(os.path.join(outdir, f'{_safe(c["id"])}.docx'))      # 파일 이름 = 케이스 이름. 같은 이름이 있으면 _v2, _v3
        if not dpath.endswith(f'{_safe(c["id"])}.docx'):
            log(f'[문서] {c["id"]}: 같은 이름의 파일이 있어 {os.path.basename(dpath)} 로 저장')
        dpath, k, text = report_case.build_case(dpath, {'id': c['id'], 'label': c.get('label', ''), 'host': c.get('host', ''),
                                              'start': cm['start'], 'end': cm['end'], 'group': c.get('group', ''),
                                              'end_auto': c.get('end_auto'), 'end_reason': c.get('end_reason', ''), 'vm_ends': c.get('vm_ends'),
                                              'margin_s': c.get('margin_s', 0), 'vm_colors': c.get('vm_colors'),
                                              'roles': c.get('roles'), 'roles_auto': c.get('roles_auto'),
                                              'collection_issues': c.get('collection_issues', []),
                                              'collection_check': c.get('collection_check', '')},
                                      df[df['case'] == c['id']], os.path.join(outdir, 'charts', _safe(c['id'])), date, log,
                                      roles=roles, include_unassigned=include_unassigned,
                                      palette=pal, chart_width_cm=width_cm, pool=pool, phase=c.get('phase'),
                                      jobs=c.get('jobs'), tat_base=c.get('tat_bases') or tat_base, ref=c.get('_ref'), base=c.get('_bases'))
        out.append((dpath, k, text))
        log(f'[문서] {c["id"]}: 그래프 {k}장' + (f' · VM 색 {c["vm_colors_text"]}' if c.get('vm_colors_text') else ''))
    return out


def run_job(job, base, log=print):
    profiles = load_profiles(_resolve(job.get('input_profiles', 'profiles/inputs'), base))
    ana = yaml.safe_load(open(_resolve(job.get('analysis', 'profiles/analysis/default.yaml'), base), encoding='utf-8'))
    terms = json.load(open(_resolve('rules/terms.json', base), encoding='utf-8'))['terms']
    outdir = os.path.join(base, job.get('output', 'out'))   # 절대 경로면 join 이 그대로 둔다
    os.makedirs(os.path.join(outdir, 'charts'), exist_ok=True)

    cases = job['cases']
    frames, sources, case_meta, case_start = [], [], [], {}
    for c in cases:
        for s in c['sources']:
            s['path'] = _resolve(s['path'], base)
            if s['profile'] not in profiles:
                raise SystemExit(f'입력 프로파일 없음: {s["profile"]} (TC {c["id"]})')
        df, start, end = c.pop('_loaded', None) or _load(c, profiles)
        if df.empty and c.get('job_only'):     # 잡 결과만 있는 케이스: 지표 절 없이 TAT · phase 로 만든다
            log(f'[읽기] {c["id"]}: 지표 데이터 없음 · 잡 결과(TAT · phase)만 · {c["start"]} ~ {c["end"]}')
            case_start[c['id']] = start
            case_meta.append({'id': c['id'], 'label': c.get('label', ''), 'start': start, 'end': end, 'host': c.get('host', ''),
                              'entities': ', '.join(c.get('_entities') or [])})
            continue
        if df.empty:
            raise SystemExit(f'{c["id"]}: 데이터 없음: 호스트 이름({c.get("host", "-")})'
                             + (f'·VM({c["vms"]})' if c.get('vms') else '')
                             + f'과 실행 구간({c.get("start", "-")} ~ {c.get("end", "-")})에 해당하는 기록이 데이터 파일에 없다. '
                             'VM 이름이 호스트 이름으로 시작하지 않으면 케이스 정보 CSV 의 VM 열에 VM 이름이나 패턴(예: app-*;db01)을 적는다.')
        log(f'[읽기] {c["id"]}: {len(df):,}개 값 · {start} ~ {end}' + (f' · 호스트 {c["host"]}' if c.get('host') else ''))
        frames.append(df)
        case_start[c['id']] = start
        ents = df[['entity', 'host', 'role']].drop_duplicates().sort_values('role')
        case_meta.append({'id': c['id'], 'label': c.get('label', ''), 'start': start, 'end': end, 'host': c.get('host', ''),
                          'entities': ', '.join(r.entity if r.entity.endswith(r.role) else f'{r.entity} ({r.role})'
                                                for r in ents.itertuples())})
        for s in c['sources']:
            n = int(((df['_src'] == s['path']) if '_src' in df else pd.Series(False)).sum())
            if n == 0:
                continue                               # 이 케이스에 쓰이지 않은 파일은 출처 표에 넣지 않는다
            sources.append({'case': c['id'], 'system': profiles[s['profile']].get('source_system', s['profile']),
                            'file': os.path.basename(s['path']), 'n': n})
    df = pd.concat(frames, ignore_index=True) if frames else empty_frame()

    # 계산 지표(THP Coverage, 정의 파일의 지표)와 단위 변환(선택): 문서 · HTML 모두 이 표를 쓴다
    n0 = df['metric'].nunique()
    df = units.derive_thp(df)
    if df['metric'].nunique() > n0:
        log(f'[계산 지표] {units.THP_COVERAGE} = AnonHugePages ÷ AnonPages × 100')
    df, made = units.derive_calc(df, units.load_calc(_resolve(units.CALC_FILE, APP_DIR)))      # 정의 파일의 계산 지표 (PTI 등)
    for name, expr in made:
        log(f'[계산 지표] {name} = {expr}')
    df, renamed = units.convert(df, job.get('to_gb'), job.get('to_gbps'))
    if renamed:
        log(f'[단위] {len(renamed)}개 지표 변환: ' + ', '.join(f'{a} → {b}' for a, b in list(renamed.items())[:6])
            + (' 외' if len(renamed) > 6 else ''))

    # 지표 선택: 분석 프로파일의 metrics 목록 순서. 'all' 이면 데이터에 있는 전부. 단위 표기만 다른 이름은 같은 지표로 본다
    want = ana.get('metrics', 'all')
    present = list(dict.fromkeys(df['metric']))
    pick = units.same_metric(present)
    metrics = present if want == 'all' else list(dict.fromkeys(filter(None, map(pick, want))))
    sel = job.get('selection')
    if sel:                                                   # HTML 선택 파일의 지표만
        lost = [m for m in sel['metrics'] if pick(m) not in set(metrics)]
        chosen = {pick(m) for m in sel['metrics']}
        metrics = [m for m in metrics if m in chosen]
        if lost:
            log(f'[HTML 선택] 데이터에 없어 뺀 지표 {len(lost)}개: ' + ', '.join(lost[:10]))
        if not metrics:
            raise SystemExit('HTML 선택 파일의 지표가 이번 데이터에 없음')
    missing = [] if want == 'all' else [m for m in want if pick(m) is None]
    for m in missing:
        log(f'[주의] 분석 프로파일의 지표가 데이터에 없음: {m}')
    df = df[df['metric'].isin(metrics)]

    # 지표 역할: 데이터에 있는 지표만 남긴다. 하나도 없으면 기본 리포트 양식
    roles, gone = roles_mod.restrict(job.get('roles') or {}, metrics)
    include_unassigned = job.get('include_unassigned', True)
    if gone:
        log(f'[역할] 데이터에 없어 뺀 지표 {len(gone)}개: ' + ', '.join(gone[:10]) + (' 외' if len(gone) > 10 else ''))
    log('[역할] ' + roles_mod.summary(roles) + ('' if not roles else
        (', 역할 미지정 지표는 Appendix A 에 수록' if include_unassigned else ', 역할 미지정 지표는 넣지 않음')))

    case_order = [c['id'] for c in cases]
    role_order = ana.get('role_order') or []
    role_order = [r for r in role_order if r in set(df['role'])] + sorted(set(df['role']) - set(role_order))
    baseline = job.get('baseline', case_order[0])
    stat = ana.get('compare_stat', 'mean')

    stats = analyze.stats_table(df)
    cmp = analyze.compare(stats, baseline, stat)
    cmp['baseline_case'] = baseline

    # 선 색 지정 (선택). HTML 의 '색 설정 내보내기' 파일을 colors_file 로 주거나 colors 에 직접 적는다.
    colors = {}
    if job.get('colors_file'):
        colors.update(json.load(open(_resolve(job['colors_file'], base), encoding='utf-8')))
    colors.update(job.get('colors') or {})

    # 케이스별 문서: 케이스 1건 = docx 1개, 수집 지표 전부를 분류별 그래프로
    date = dt.date.today().isoformat()
    docs, n_charts = [], 0
    meta = {c['id']: c for c in case_meta}
    texts = {}
    pal = job.get('palette', palette_mod.DEFAULT_PALETTE)
    width_cm = job.get('chart_width_cm') or report_case.DEFAULT_WIDTH_CM
    workers = int(job.get('workers') or default_workers()) if default_workers() > 1 else 1
    pool = report_case.ChartPool(workers, log)     # 그래프를 여러 프로세스가 나눠 그린다 (못 쓰면 순서대로)
    log(f'[문서] 그래프 색 계열 {palette_mod.PALETTES[pal][0]} · 그래프 폭 {float(width_cm):g} cm'
        + (f' · 그래프를 {workers}개 프로세스로 나눠 그림' if pool.active else ''))
    try:
        doc_ids = job.get('doc_cases')
        doc_cases = cases if doc_ids is None else [c for c in cases if c['id'] in set(doc_ids)]
        by_id = {c['id']: c for c in cases}
        for c in doc_cases:                    # 비교 기준 케이스: 이번 파일의 케이스 또는 이전 결과 요약
            r = (job.get('case_refs') or {}).get(c['id'])
            if r and summary_mod.is_prior(r) and r in (job.get('priors') or {}):
                sm = job['priors'][r]
                c['_ref'] = {'name': sm['id'], 'note': f'이전 결과 {str(sm.get("built_at", ""))[:10]}', 'jobs': sm.get('jobs'), 'phase': sm.get('phase')}
            elif r and r in by_id:
                c['_ref'] = {'name': r, 'note': '', 'jobs': by_id[r].get('jobs'), 'phase': by_id[r].get('phase')}
            if c.get('_ref'):
                log(f'[비교 기준] {c["id"]}: {c["_ref"]["name"]}' + (f' ({c["_ref"]["note"]})' if c['_ref']['note'] else ''))
        built = _build_docs(doc_cases, meta, df, outdir, date, log, roles, include_unassigned, pal, width_cm, pool, job.get('tat_base'))
    finally:
        pool.close()
    for dpath, k, text in built:
        docs.append(dpath)
        texts[dpath] = text
        n_charts += k
    term_hits = []
    for dpath in docs:
        term_hits += [f'{os.path.basename(dpath)}: {h}' for h in _scan_terms(texts[dpath], terms)]
    for h in term_hits:
        log(f'[검사] 통제 용어 검출: {h}')

    # 반응형 HTML: 테스트 그룹마다 1개 (그룹 열이 없으면 1개)
    groups = list(dict.fromkeys(c.get('group') or '' for c in doc_cases)) if job.get('make_html', True) else []
    htmls = []

    def html_for(ids, g, title, fname, names=None):
        """names: {케이스명: 표시 이름} 을 주면(비교 리포트의 HTML) 케이스 목록 · 범례 · 표에 케이스명 대신 표시 이름을 쓴다.
        표시 이름이 서로 같거나 다른 케이스명과 같으면 뒤에 케이스명을 붙여 구분한다. 케이스 순서는 ids 순서."""
        sub = df[df['case'].isin(ids)]
        nm = {}
        for i in ids:
            n_ = str((names or {}).get(i) or '').strip() or i
            if n_ != i and (n_ in nm.values() or n_ in ids):
                n_ = f'{n_} ({i})'
            nm[i] = n_
        ren = lambda d: {nm.get(k, k): v for k, v in d.items()}
        if names:
            sub = sub.assign(case=sub['case'].map(lambda x: nm.get(x, x)))
        gbase = nm[baseline] if baseline in ids else nm[ids[0]]
        have = set(sub['metric'].unique())
        gmetrics = [m for m in metrics if m in have]
        if roles and not include_unassigned:                    # 역할 미지정 지표를 넣지 않는 옵션이면 HTML 에서도 뺀다
            gmetrics = [m for m in gmetrics if m in roles]
            sub = sub[sub['metric'].isin(gmetrics)]
        gset = set(gmetrics)
        gcmp = analyze.compare(analyze.stats_table(sub), gbase, stat)
        gunits = sub.drop_duplicates('metric').set_index('metric')['unit'].to_dict()
        gtitle = title or job.get('title') or f'성능 비교 리포트 ({", ".join(ids[:4])}{" 외" if len(ids) > 4 else ""})'   # 그 그룹의 케이스만
        gcases = [m for m in case_meta if m['id'] in ids]
        if names:                                              # 표시 이름으로 바꾸고 고른 순서대로. 설명 뒤에 원래 케이스명을 남긴다
            gcases = [dict(m, id=nm[m['id']], label=(m.get('label') or '') + (f' · 케이스명 {m["id"]}' if nm[m['id']] != m['id'] else ''))
                      for m in sorted(gcases, key=lambda m: ids.index(m['id']))]
        ctx = {'title': (f'{g}: ' if g else '') + gtitle, 'date': date, 'baseline': gbase,
               'cases': gcases,
               'metrics': [{'name': m, 'unit': gunits.get(m, '')} for m in gmetrics],
               'role_order': role_order, 'case_start': ren(case_start), 'colors': colors,
               'metric_roles': {m: v for m, v in roles.items() if m in gset},
               'phases': ren({c['id']: c['phase'] for c in cases if c.get('phase') and c['id'] in ids}),
               'jobs': ren({c['id']: c['jobs'] for c in cases if c.get('jobs') and c['id'] in ids}),
               'tat_base': job.get('tat_base'),
               'tat_bases': ren({c['id']: c['tat_bases'] for c in cases if c['id'] in ids and c.get('tat_bases')}),     # 케이스마다 기준선 목록
               'baselines': _html_baselines([c for c in cases if c['id'] in ids], gmetrics)}
        hpath = versioned_path(os.path.join(outdir, f'{fname}.html'))
        if os.path.basename(hpath) != f'{fname}.html':
            log(f'[HTML] 같은 이름의 파일이 있어 {os.path.basename(hpath)} 로 저장')
        return report_html.build(hpath, ctx, sub, gcmp)

    for g in groups:
        ids = [c['id'] for c in doc_cases if (c.get('group') or '') == g]
        htmls.append(html_for(ids, g, None, re.sub(r'[\\/:*?"<>|]+', '_', g).strip() if g else _safe(job.get('name', 'report'))))
        if g:
            log(f'[HTML] 그룹 {g}: 케이스 {len(ids)}건')

    # 비교 리포트 (선택): 고른 케이스를 지표마다 그래프 1장으로 비교한 문서, 그 케이스들을 담은 HTML
    cmp_out = []
    spec = job.get('compare')
    if spec:
        from . import compare as compare_mod
        ctitle = (spec.get('title') or '').strip() or '비교 리포트'
        ids = [x['id'] for x in spec['cases']]
        ccases, cmeta, cdf, cst = list(cases), dict(meta), df, []
        for x in spec['cases']:                # 이전 결과 케이스: 요약 파일의 시계열 · 통계 · 잡 · phase 를 쓴다
            if summary_mod.is_prior(x['id']) and x['id'] in (job.get('priors') or {}):
                pc, pm, pdf_, pst = summary_mod.as_case(x['id'], job['priors'][x['id']], x.get('display'))
                pc['baseline'] = x['id'] in set(job.get('base_keys') or [])
                ccases.append(pc)
                cmeta[x['id']] = pm
                cdf = pd.concat([cdf, pdf_], ignore_index=True)
                cst.append(pst)
        if spec.get('word', True):
            cpath, k, ctext = compare_mod.build(spec, ccases, cmeta, cdf, outdir, date, log, width_cm,
                                                extra_stats=pd.concat(cst, ignore_index=True) if cst else None)
            cmp_out.append(cpath)
            n_charts += k
            for h in _scan_terms(ctext, terms):
                term_hits.append(f'{os.path.basename(cpath)}: {h}')
                log(f'[검사] 통제 용어 검출: {os.path.basename(cpath)}: {h}')
        if spec.get('html'):
            order = {i: n for n, i in enumerate(ids)}
            hids = [i for i in sorted(ids, key=order.get) if not summary_mod.is_prior(i)]
            if len(hids) < len(ids):
                log(f'[비교] HTML 에는 이번 케이스 정보 파일의 케이스만 넣는다 (이전 결과 {len(ids) - len(hids)}건은 Word 에만)')
            if hids:
                cmp_out.append(html_for(hids, '', ctitle, compare_mod.file_title(ctitle),
                                        names={x['id']: x.get('name') for x in spec['cases']}))      # 비교 리포트의 표시 이름을 HTML 에도 쓴다
        log(f'[비교] {ctitle}: 케이스 {len(ids)}건 · 지표 {len(spec.get("metrics") or [])}개')
    if job.get('write_summary', True):        # 케이스 요약: 다음 리포트에서 이 결과 폴더를 '이전 결과 폴더' 로 지정하면 비교 기준으로 쓴다
        built_at = dt.datetime.now().isoformat(timespec='seconds')
        late = []
        for c in cases:
            sp, ok = summary_mod.write(outdir, c, meta[c['id']], df, stats, built_at)
            if not ok:
                late.append(c['id'])
                log(f'[경고] 요약 파일 저장 실패: {_safe_name(c["id"])}.json (다른 프로그램이 사용 중: 백신 · DRM 검사 등). 생성을 마친 뒤 다시 저장한다')
        log(f'[요약 저장] {os.path.join(outdir, summary_mod.DIRNAME)}: 케이스 {len(cases) - len(late)}건'
            + (f' · 다시 저장할 케이스 {len(late)}건' if late else ''))
    summary_left = []
    if os.path.isdir(os.path.join(outdir, summary_mod.DIRNAME)):      # 저장하지 못한 요약(.json.retry)을 .json 으로 다시 바꾼다 (이전 생성분 포함)
        done, summary_left = summary_mod.flush_pending(outdir)
        if done:
            log(f'[요약 저장] 다시 저장 성공 {len(done)}건: ' + ', '.join(os.path.basename(x) for x in done))
        for x in summary_left:
            log(f'[경고] 요약 파일을 아직 저장하지 못함: {os.path.basename(x)}. 내용은 {os.path.basename(x)}{summary_mod.PENDING} 에 있고, '
                '다음 생성이나 이 폴더를 이전 결과 폴더로 지정할 때 자동으로 .json 으로 바꾼다 (그 전에도 이전 결과로 읽힌다)')
    from . import __version__
    rec = {'job': job.get('name'), 'version': __version__, 'built_at': dt.datetime.now().isoformat(timespec='seconds'),
           'cases': case_order, 'baseline': baseline, 'metrics': len(metrics), 'values': int(len(df)),
           'charts': n_charts, 'term_violations': term_hits, 'outputs': docs + htmls + cmp_out, 'outdir': outdir,
           'windows': {c['id']: [str(meta[c['id']]['start']), str(meta[c['id']]['end']), bool(c.get('end_auto'))] for c in cases},
           'checks': {c['id']: c.get('collection_check', '') for c in cases},
           'groups': {g or '-': [c['id'] for c in cases if (c.get('group') or '') == g] for g in groups},
           'roles': roles_mod.summary(roles), 'include_unassigned': include_unassigned,
           'palette': palette_mod.PALETTES[pal][0], 'chart_width_cm': float(width_cm),
           'phase': {c['id']: {'jobs': c['phase']['jobs'], 'stages': len(c['phase']['stages']), 'total_s': c['phase']['total']}
                     for c in cases if c.get('phase')},
           'jobs': {c['id']: {'tat_jobs': [[m['label'], m['tat']] for m in c['jobs']['mains']],
                              'concurrent': [[g['label'], g['sets'], g['sets_in_window']] for g in c['jobs']['conc']]}
                    for c in cases if c.get('jobs')},
           'tat_baseline': job.get('tat_base'),
           'unit_conversion': {'to_gb': bool(job.get('to_gb')), 'to_gbps': bool(job.get('to_gbps')), 'renamed': renamed},
           'selection': (job.get('selection') or {}).get('name', '')}
    if roles:                                                   # 어떤 역할 지정으로 만들었는지 결과 폴더에 남긴다
        roles_mod.save(os.path.join(outdir, 'metric_roles.csv'), roles)
    rec['summary_pending'] = [os.path.basename(x) for x in summary_left]
    rec['skipped'] = [list(x) for x in job.get('skipped') or []]       # 건너뛴 케이스와 이유

    def write_build(path):
        with open(path, 'w', encoding='utf-8') as f:
            json.dump(rec, f, ensure_ascii=False, indent=1)
    _write_retry(write_build, os.path.join(outdir, 'BUILD.json'), log)
    # 수집 끊김 점검 결과: 케이스 정보 엑셀의 비고 열에 옮겨 적을 수 있게 표로도 남긴다
    _write_retry(lambda path: pd.DataFrame([{'케이스명': k, '수집 점검': v} for k, v in rec['checks'].items()])
                 .to_csv(path, index=False, encoding='utf-8-sig'), os.path.join(outdir, 'collection_check.csv'), log)
    for cid, why in rec['skipped']:
        log(f'[건너뛴 케이스] {why}')
    log('[완료] ' + '\n[완료] '.join(rec['outputs']))
    return rec
