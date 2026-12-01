"""기준선의 대표 케이스: 기준선에 데이터 경로(폴더 · 파일)와 호스트 이름 · 잡 시작 시각을 등록하면,
그 데이터로 케이스 요약(summary.py 와 같은 파일)을 만들어 두고 케이스 문서 · 비교 리포트 · HTML 에서 기준선 값으로 쓴다.

- 저장 위치: <데이터 폴더(profiles.data_dir)>\\baseline_cache\\<기준선 이름>\\case_summary\\<기준선 이름>.json
- 데이터 파일(경로 · 크기 · 수정 시각)과 등록 값(호스트 · 시각 · VM · 단위 변환)이 같으면 저장한 요약을 다시 쓴다. 달라지면 다시 계산한다.
- 대표 케이스 데이터에 지표 파일이 없어도 된다(BM 처럼 TAT 로그 · phase 로그만 있는 경우).
- TAT: 기준선에 TAT 값을 적었으면 그 값, 비어 있으면 대표 케이스의 TAT(TAT 측정 잡 평균, VM 이 여럿이면 VM 평균)를 쓴다.
"""
import csv
import hashlib
import json
import os

from . import profiles as profiles_mod
from . import summary as summary_mod

PREFIX = 'baseline:'          # 비교 리포트 · 비교 기준 케이스 목록에서 기준선을 가리키는 id (baseline:<이름>)
FIELDS = ('data', 'host', 'start', 'end', 'vms', 'roles')      # roles: 대표 케이스의 VM 역할 (vm01=MAIN;vm02=SUB)


def has_data(b):
    """대표 케이스 데이터가 등록된 기준선인지 (데이터 경로 · 호스트 이름 · 잡 시작 시각이 모두 있음)."""
    return bool(b) and all(str(b.get(k) or '').strip() for k in ('data', 'host', 'start'))


def problems(b):
    """대표 케이스 등록 값의 문제를 화면 칸 이름으로 적은 글 목록 (데이터 경로를 적었을 때만 본다). 비어 있으면 문제 없음."""
    if not b or not str(b.get('data') or '').strip():
        return []
    names = {'host': '호스트 이름', 'start': '잡 시작 시각'}
    empty = [names[k] for k in names if not str(b.get(k) or '').strip()]
    out = [', '.join(empty) + ' 칸을 채우십시오.'] if empty else []
    from .build import data_paths
    gone = [p for p in data_paths(b['data']) if not os.path.exists(p)]
    if gone:
        out.append('대표 케이스 데이터 칸의 경로가 없습니다: ' + ', '.join(gone) + '. [데이터 폴더 지정…] 이나 [데이터 파일 추가…] 로 다시 지정하십시오.')
    return out


def is_baseline(key):
    return str(key or '').startswith(PREFIX)


def typed_tat(b):
    try:
        v = float(str((b or {}).get('tat') or (b or {}).get('value') or '').replace(',', ''))
        return v if v > 0 else None
    except ValueError:
        return None


def _cache_dir(name):
    return os.path.join(profiles_mod.data_dir(), 'baseline_cache', profiles_mod.clean_name(name) or 'baseline')


def _fingerprint(b, opts):
    from . import __version__
    from .build import data_files
    files = []
    for f, _ in data_files(b['data']):
        st = os.stat(f)
        files.append([os.path.abspath(f), st.st_size, int(st.st_mtime)])
    key = {'files': files, 'fields': {k: str(b.get(k) or '').strip() for k in FIELDS}, 'opts': opts, 'version': __version__}
    return hashlib.sha1(json.dumps(key, sort_keys=True, ensure_ascii=False).encode('utf-8')).hexdigest()


def rep_tat(sm):
    """대표 케이스 요약의 TAT: TAT 측정 잡 평균 (VM 이 여럿이면 VM 마다의 TAT 평균)."""
    mains = ((sm or {}).get('jobs') or {}).get('mains') or []
    vals = [float(m['tat']) for m in mains if m.get('tat')]
    return sum(vals) / len(vals) if vals else None


def ensure(b, log=print, to_gb=False, to_gbps=False, end_ref_vms=''):
    """기준선 b 의 대표 케이스 요약을 만든다(저장한 것이 그대로면 다시 쓴다).
    반환: {'name', 'key'('prior:<요약 경로>'), 'sm'(요약), 'tat'(대표 케이스 TAT 또는 None), 'cached'}."""
    name = str(b['name'])
    lack = problems(b)
    if lack:
        raise SystemExit(f'기준선 {name} (탭 2 기준선): ' + ' '.join(lack))
    opts = {'to_gb': bool(to_gb), 'to_gbps': bool(to_gbps), 'end_ref_vms': str(end_ref_vms or '')}
    d = _cache_dir(name)
    fp = _fingerprint(b, opts)
    spath = os.path.join(d, summary_mod.DIRNAME, summary_mod._safe(name) + '.json')
    mpath = os.path.join(d, 'baseline.json')
    try:
        same = json.load(open(mpath, encoding='utf-8')).get('fingerprint') == fp and (os.path.isfile(spath) or os.path.isfile(spath + summary_mod.PENDING))
    except (OSError, ValueError):
        same = False
    if not same:
        os.makedirs(d, exist_ok=True)
        cpath = os.path.join(d, 'baseline_case.csv')
        with open(cpath, 'w', encoding='utf-8-sig', newline='') as f:
            w = csv.writer(f)
            w.writerow(['케이스명', '설명', '호스트 이름', '잡 시작 시각', '잡 종료 시각', 'VM', 'VM 역할'])
            w.writerow([name, f'기준선 {name} 대표 케이스', b['host'], b['start'], b.get('end') or '', b.get('vms') or '', b.get('roles') or ''])
        from .build import run_csv
        keep = []
        try:
            run_csv(cpath, b['data'], out_dir=d, log=keep.append, make_html=False, summary_only=True,
                    to_gb=to_gb, to_gbps=to_gbps, end_ref_vms=end_ref_vms, workers=1)
        except SystemExit as e:
            raise SystemExit(f'기준선 {name}: 대표 케이스 데이터로 요약을 만들지 못함 ({e}). '
                             f'탭 2 기준선의 데이터 경로 · 호스트 이름 · 잡 시작 시각 · 잡 종료 시각 · VM 역할을 확인하십시오.')
        for m in keep:
            if m.startswith(('[종료 감지]', '[잡]', '[phase]', '[읽기]')):
                log(f'[기준선 {name}] {m}')
        json.dump({'fingerprint': fp, 'baseline': {k: b.get(k) for k in ('name',) + FIELDS}}, open(mpath, 'w', encoding='utf-8'),
                  ensure_ascii=False, indent=1)
    sm = summary_mod.load(spath)
    tat = rep_tat(sm)
    log(f'[기준선] {name}: 대표 케이스 요약 ' + ('저장한 것 사용' if same else '새로 계산')
        + f' · 지표 {len({x["metric"] for x in sm.get("stats") or []})}개'
        + (f' · TAT {tat:,.2f} s' if tat else ' · TAT 없음') + (' · phase 있음' if sm.get('phase') else ''))
    return {'name': name, 'key': summary_mod.PREFIX + os.path.abspath(spath), 'sm': sm, 'tat': tat, 'cached': same}


def resolve_tat(b, info):
    """(Degradation 에 쓸 기준선 TAT, 출처 글). 적은 TAT 값이 먼저, 없으면 대표 케이스 TAT."""
    v = typed_tat(b)
    if v:
        extra = f', 대표 케이스 TAT {info["tat"]:,.2f} s' if info and info.get('tat') else ''
        return v, f'입력값{extra}'
    if info and info.get('tat'):
        n = sum(len(m.get('jobs') or []) for m in ((info['sm'].get('jobs') or {}).get('mains') or []))
        return info['tat'], f'대표 케이스 TAT 로그, 잡 {n}개 평균'
    return None, ''
