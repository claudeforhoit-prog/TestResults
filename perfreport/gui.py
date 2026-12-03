"""창 화면: 케이스 정보 파일과 데이터 폴더를 고르고, 탭 1 에서 만들 케이스 · 설명 · 기준선을 정한 뒤 [리포트 생성] 을 누르면 docx · html 을 만든다."""
import os
import queue
import subprocess
import sys
import threading

import pandas as pd
import tkinter as tk
from tkinter import filedialog, messagebox, scrolledtext, simpledialog, ttk

from . import compare as CMP
from . import palette as P
from . import profiles as PF
from . import runwin as RW
from . import settings as settings_mod
from . import summary as SM
from . import basedata as BD
from . import roles as R
from .metrics import ROLE_DESC

CORE_PROFILE = 'profiles/analysis/vm_core.yaml'
GUIDE = ('문서와 HTML 에는 핵심 성능 지표, 원인 분석 지표, 세부 분석 지표, 상충 지표, 측정 조건 확인 항목 순서로 나오고, '
         '같은 역할 안에서는 순서 번호대로 나옵니다. 역할을 하나도 지정하지 않으면 기본 리포트 양식으로 만듭니다.')


def role_editor(root, names, roles, on_ok):
    """지표 역할 지정 창. [확인] 을 누르면 on_ok(역할) 을 부른다. [취소] 나 창 닫기는 바꾼 내용을 버린다.
    반환: 창 요소와 동작 함수(창 없이 시험할 때 쓴다)."""
    model = R.RoleModel(names, roles)
    win = tk.Toplevel(root)
    win.title('지표 역할 지정')
    win.geometry('1000x660')
    win.transient(root)

    top = tk.Frame(win, padx=10, pady=8)
    top.pack(fill='x')
    tk.Label(top, text='지표 검색').pack(side='left')
    query = tk.StringVar()
    tk.Entry(top, textvariable=query, width=40).pack(side='left', padx=6)
    count = tk.Label(top, fg='#55544f')
    count.pack(side='left', padx=10)

    tk.Label(win, anchor='w', padx=10, fg='#55544f',
             text='지표 줄을 누르면 체크(☑)가 바뀝니다. 역할 버튼을 누르면 체크한 지표에 그 역할이 지정되고 체크가 풀립니다.'
             ).pack(fill='x')

    desc = tk.Label(win, anchor='w', justify='left', padx=10, pady=4, wraplength=960, text=GUIDE)
    desc.pack(side='bottom', fill='x')
    note = tk.Label(win, anchor='w', justify='left', padx=10, fg='#9a3412', wraplength=960)
    note.pack(side='bottom', fill='x')
    mid = tk.Frame(win, padx=10, pady=6)
    mid.pack(fill='both', expand=True)
    cols = ('선택', '지표', '분류', '역할', '순서')
    tree = ttk.Treeview(mid, columns=cols, show='headings', selectmode='none')
    for c, w, anchor in zip(cols, (50, 430, 110, 170, 50), ('center', 'w', 'w', 'w', 'center')):
        tree.heading(c, text=c)
        tree.column(c, width=w, anchor=anchor, stretch=(c == '지표'))
    sb = ttk.Scrollbar(mid, orient='vertical', command=tree.yview)
    tree.configure(yscrollcommand=sb.set)
    tree.pack(side='left', fill='both', expand=True)
    sb.pack(side='left', fill='y')

    side = tk.Frame(mid, padx=10)
    side.pack(side='left', fill='y')

    iids = {}

    def update_count():
        count.config(text=f'체크한 지표 {len(model.checked)}개, 역할을 지정한 지표 {len(model.roles)}개, 전체 지표 {len(model.names)}개')

    def refresh(keep=True):
        y = tree.yview()[0]
        tree.delete(*tree.get_children())
        iids.clear()
        for i, (m, cat, role, order, on) in enumerate(model.rows()):
            iid = f'r{i}'
            iids[iid] = m
            tree.insert('', 'end', iid=iid, values=('☑' if on else '☐', m, cat, role, order))
        if keep:
            tree.yview_moveto(y)
        update_count()

    def toggle(m):
        model.toggle(m)
        for iid, name in iids.items():
            if name == m:
                vals = list(tree.item(iid, 'values'))
                vals[0] = '☑' if m in model.checked else '☐'
                tree.item(iid, values=vals)
        update_count()

    def click(e):
        if tree.identify_region(e.x, e.y) in ('cell', 'tree'):
            iid = tree.identify_row(e.y)
            if iid in iids:
                toggle(iids[iid])

    def search(*_):
        model.query = query.get()
        refresh(keep=False)

    def need_checks():
        if model.checked:
            note.config(text='')
            return True
        note.config(text='먼저 지표를 체크하십시오.')
        return False

    def assign(role):
        if need_checks():
            model.assign(role)
            model.clear_checks()
            refresh()

    def unassign():
        if need_checks():
            model.unassign()
            model.clear_checks()
            refresh()

    def move(delta):
        if not need_checks():
            return
        if not any(m in model.roles for m in model.checked):
            note.config(text='순서는 역할을 지정한 지표만 바꿀 수 있습니다.')
            return
        model.move(delta)
        refresh()

    def clear():
        model.clear_checks()
        note.config(text='')
        refresh()

    def load_path(p):
        try:
            missing = model.load(p)
        except SystemExit as e:
            messagebox.showerror('역할 파일', str(e), parent=win)
            return None
        model.clear_checks()
        refresh(keep=False)
        msg = f'불러왔습니다: {os.path.basename(p)} ({R.summary(model.roles)})'
        if missing:
            msg += (f'\n이번 데이터에 없는 지표 {len(missing)}개는 뺐습니다: ' + ', '.join(missing[:5])
                    + (f' 외 {len(missing) - 5}개' if len(missing) > 5 else ''))
        note.config(text=msg)
        return missing

    def load():
        p = filedialog.askopenfilename(parent=win, title='역할 파일 불러오기',
                                       filetypes=[('역할 파일 (CSV)', '*.csv'), ('모든 파일', '*.*')])
        if p:
            load_path(p)

    def save_path(p):
        model.save(p)
        note.config(text=f'저장했습니다: {p}')

    def save():
        if not model.roles:
            note.config(text='저장할 역할 지정이 없습니다.')
            return
        p = filedialog.asksaveasfilename(parent=win, title='역할 파일 저장', defaultextension='.csv',
                                         initialfile='metric_roles.csv', filetypes=[('역할 파일 (CSV)', '*.csv')])
        if p:
            save_path(p)

    def ok():
        on_ok(R.normalize(model.roles))
        win.destroy()

    def show(text):
        desc.config(text=text)

    tk.Label(side, text='체크한 지표의 역할', anchor='w').pack(fill='x')
    for role in R.ROLES:
        b = tk.Button(side, text=role, width=20, command=lambda r=role: assign(r))
        b.pack(fill='x', pady=2)
        b.bind('<Enter>', lambda e, r=role: show(f'{r}: {ROLE_DESC[r]}'))
        b.bind('<Leave>', lambda e: show(GUIDE))
    ttk.Separator(side).pack(fill='x', pady=8)
    for text, cmd in (('역할 해제', unassign), ('위로', lambda: move(-1)), ('아래로', lambda: move(1)),
                      ('체크 모두 해제', clear)):
        tk.Button(side, text=text, width=20, command=cmd).pack(fill='x', pady=2)
    ttk.Separator(side).pack(fill='x', pady=8)
    for text, cmd in (('불러오기…', load), ('저장…', save)):
        tk.Button(side, text=text, width=20, command=cmd).pack(fill='x', pady=2)
    tk.Button(side, text='취소', width=20, command=win.destroy).pack(side='bottom', fill='x', pady=2)
    tk.Button(side, text='확인', width=20, command=ok).pack(side='bottom', fill='x', pady=2)

    tree.bind('<ButtonRelease-1>', click)
    query.trace_add('write', search)
    refresh(keep=False)
    win.grab_set()
    return {'win': win, 'tree': tree, 'model': model, 'query': query, 'note': note, 'toggle': toggle,
            'assign': assign, 'unassign': unassign, 'move': move, 'clear': clear,
            'load_path': load_path, 'save_path': save_path, 'ok': ok}


COLORS = dict(bg='#f3f5f8', card='#ffffff', line='#d5dbe3', head='#e8edf4', ink='#1f2937', mut='#6b7280',
              blue='#2a6fd6', blue_d='#1f5bb5', green='#1f9d6b', green_d='#17845a', purple='#7a4fbf', purple_d='#6540a3',
              red='#c0392b', red_d='#a93226', case='#edf3fc', sel='#cfe0fb', off='#9aa3af', dark='#2f3a48',
              tab='#e3e8ef', tab_h='#d5dce6', field='#aeb7c2')
NO_BASE = '(기준선 없음)'
NO_REF = '(비교 안 함)'
NO_PCASE = '(없음)'
KINDS = ('BM', 'VM')
FONT = 'Malgun Gothic'


def apply_style(root):
    """테스트 실행 명령 생성기와 같은 모양: clam 테마, 선택한 탭은 파란 바탕 흰 굵은 글씨, 색 버튼."""
    C = COLORS
    st = ttk.Style(root)
    st.theme_use('clam')
    root.configure(bg=C['bg'])
    st.configure('.', font=(FONT, 10), background=C['card'], foreground=C['ink'])
    st.configure('Bg.TFrame', background=C['bg'])
    st.configure('TFrame', background=C['card'])
    st.configure('TLabel', background=C['card'], foreground=C['ink'])
    st.configure('Hint.TLabel', background=C['card'], foreground=C['mut'], font=(FONT, 9))
    st.configure('Head.TLabel', background=C['card'], foreground=C['blue'], font=(FONT, 10, 'bold'))
    st.configure('TCheckbutton', background=C['card'])
    st.configure('TEntry', fieldbackground='#ffffff', bordercolor=C['field'])
    st.configure('TButton', padding=(10, 4), background='#ffffff', bordercolor=C['field'])
    st.map('TButton', background=[('active', C['head'])])
    for name, a, b in (('Green', 'green', 'green_d'), ('Purple', 'purple', 'purple_d'), ('Red', 'red', 'red_d'), ('Blue', 'blue', 'blue_d')):
        st.configure(f'{name}.TButton', background=C[a], foreground='#ffffff', bordercolor=C[b], font=(FONT, 10, 'bold'))
        st.map(f'{name}.TButton', background=[('disabled', C['field']), ('active', C[b])], foreground=[('disabled', '#ffffff')])
    st.configure('TNotebook', background=C['bg'], borderwidth=0, tabmargins=(0, 4, 0, 0))
    st.configure('TNotebook.Tab', padding=(18, 7), background=C['tab'], foreground=C['ink'], font=(FONT, 10))
    st.map('TNotebook.Tab', background=[('selected', C['blue']), ('active', C['tab_h'])], foreground=[('selected', '#ffffff')],
           font=[('selected', (FONT, 10, 'bold'))], padding=[('selected', (18, 7))])
    st.configure('Treeview', rowheight=26, background='#ffffff', fieldbackground='#ffffff', bordercolor=C['line'])
    st.configure('Treeview.Heading', background=C['head'], foreground=C['ink'], font=(FONT, 10, 'bold'), padding=(4, 5))
    st.map('Treeview', background=[('selected', C['sel'])], foreground=[('selected', C['ink'])])
    st.configure('TCombobox', fieldbackground='#ffffff')
    st.map('TCombobox', fieldbackground=[('readonly', '#ffffff')], foreground=[('readonly', C['ink'])],
           selectbackground=[('readonly', '#ffffff')], selectforeground=[('readonly', C['ink'])])


def base_label(b):
    """기준선 목록에 보이는 글: 이름 · TAT (적은 값, 없으면 대표 케이스에서 계산)."""
    try:
        return f'{b["name"]} · {float(str(b.get("tat", "")).replace(",", "")):,.2f} s'
    except (TypeError, ValueError):
        return f'{b["name"]} · ' + ('TAT 대표 케이스에서 계산' if BD.has_data(b) else 'TAT 없음')


BASE_SEP = ' + '
NO_COLORS = '(탭 3 기본)'


def pick_colors(root, current, title, on_ok, allow_default=True):
    """케이스 문서의 VM 색 지정 창: 색 계열을 고르고, 견본을 누른 순서대로 VM 1, VM 2, … 의 색이 된다(VM 순서 = 이름 순서).
    다시 누르면 지정이 풀린다. 아무것도 누르지 않으면 그 계열의 1번 색부터. 확인을 누르면 on_ok(색 지정 글)."""
    C = COLORS
    try:
        pi, picks = P.parse_case_colors(current)
    except ValueError:
        pi, picks = None, []
    names = ([NO_COLORS] if allow_default else []) + [n for n, _ in P.PALETTES]      # allow_default 가 False 면 색 계열을 반드시 고른다(비교 리포트)
    win = tk.Toplevel(root)
    win.title(title)
    win.transient(root)
    win.configure(bg=C['card'])
    f = ttk.Frame(win, padding=14)
    f.pack(fill='both', expand=True)
    top = ttk.Frame(f)
    top.pack(fill='x')
    ttk.Label(top, text='색 계열').pack(side='left')
    fam = tk.StringVar(value=names[0] if pi is None else P.PALETTES[pi][0])
    ttk.Combobox(top, textvariable=fam, values=names, state='readonly', width=22).pack(side='left', padx=8)
    ttk.Label(f, text='견본을 누른 순서대로 VM 1, VM 2, … 의 색이 된다 (VM 순서 = 이름 순서). 다시 누르면 풀린다.\n'
                      '누르지 않은 VM 은 이 계열에서 아직 쓰지 않은 색을 순서대로 받는다.', style='Hint.TLabel', justify='left').pack(anchor='w', pady=(8, 6))
    cv = tk.Canvas(f, width=8 * 62 + 4, height=74, bg=C['card'], highlightthickness=0)
    cv.pack(anchor='w')
    state = {'picks': list(picks)}

    def draw(*_):
        cv.delete('all')
        if fam.get() == NO_COLORS:
            cv.create_text(4, 30, anchor='w', text='탭 3 의 색 계열을 쓴다 (1번 색부터 VM 순서대로)', fill=C['mut'], font=(FONT, 10))
            return
        cols = P.palette_colors(P.palette_index(fam.get()))
        for i, col in enumerate(cols[:8]):
            x = 2 + i * 62
            cv.create_rectangle(x, 22, x + 54, 56, fill=col, outline=C['ink'] if i in state['picks'] else C['mut'], width=3 if i in state['picks'] else 1, tags=(f's{i}',))
            cv.create_text(x + 27, 66, text=f'{i + 1}번', fill=C['mut'], font=(FONT, 9))
            if i in state['picks']:
                cv.create_text(x + 27, 10, text=f'VM {state["picks"].index(i) + 1}', fill=C['ink'], font=(FONT, 10, 'bold'))

    def click(e):
        if fam.get() == NO_COLORS or not 22 <= e.y <= 56:
            return
        i = (e.x - 2) // 62
        if 0 <= i < 8 and (e.x - 2) % 62 <= 54:
            if i in state['picks']:
                state['picks'].remove(i)
            else:
                state['picks'].append(i)
            draw()

    def fam_changed(*_):
        state['picks'] = []
        draw()

    def result():
        return '' if fam.get() == NO_COLORS else P.case_colors_text(P.palette_index(fam.get()), state['picks'])

    def ok():
        txt = result()
        win.destroy()
        on_ok(txt)

    def clear():
        state['picks'] = []
        draw()
    cv.bind('<Button-1>', click)
    fam.trace_add('write', fam_changed)
    bb = ttk.Frame(f)
    bb.pack(fill='x', pady=(12, 0))
    ttk.Button(bb, text='지정 지우기', command=clear).pack(side='left')
    ttk.Button(bb, text='확인', style='Blue.TButton', command=ok).pack(side='right')
    ttk.Button(bb, text='취소', command=win.destroy).pack(side='right', padx=6)
    draw()
    return {'win': win, 'fam': fam, 'state': state, 'click': click, 'ok': ok, 'result': result, 'draw': draw}


def pick_bases(root, baselines, current, title, on_ok):
    """기준선을 여러 개 고르는 창: 탭 2 에 등록한 기준선마다 체크 칸. 확인을 누르면 on_ok(고른 이름 목록, 등록 순서)."""
    C = COLORS
    win = tk.Toplevel(root)
    win.title(title)
    win.transient(root)
    win.configure(bg=C['card'])
    f = ttk.Frame(win, padding=12)
    f.pack(fill='both', expand=True)
    ttk.Label(f, text='기준선을 하나 이상 체크하면 기준선마다 Degradation 을 계산한다. 모두 풀면 기준선 없음.',
              style='Hint.TLabel').pack(anchor='w', pady=(0, 8))
    cur = set(current or [])
    vars_ = []
    if not baselines:
        ttk.Label(f, text='등록한 기준선이 없습니다. 탭 2 기준선에서 먼저 등록하십시오.').pack(anchor='w')
    for b in baselines:
        var = tk.BooleanVar(value=b['name'] in cur)
        ttk.Checkbutton(f, text=base_label(b) + (f' · {b["kind"]}' if b.get('kind') else ''), variable=var).pack(anchor='w', pady=1)
        vars_.append((b['name'], var))

    def ok():
        names = [n for n, var in vars_ if var.get()]
        win.destroy()
        on_ok(names)

    def set_all(val):
        for _, var in vars_:
            var.set(val)
    bb = ttk.Frame(f)
    bb.pack(fill='x', pady=(12, 0))
    ttk.Button(bb, text='전체 체크', command=lambda: set_all(True)).pack(side='left')
    ttk.Button(bb, text='전체 해제', command=lambda: set_all(False)).pack(side='left', padx=(4, 0))
    ttk.Button(bb, text='확인', style='Blue.TButton', command=ok).pack(side='right')
    ttk.Button(bb, text='취소', command=win.destroy).pack(side='right', padx=6)
    return {'win': win, 'vars': vars_, 'ok': ok}


def edit_cell(tree, iid, col, values=None, on_done=None):
    """표의 칸 위에 입력란(values 가 있으면 목록)을 띄워 고친다. Enter · 다른 곳 누름 = 반영, Esc = 취소."""
    box = tree.bbox(iid, col)
    if not box:
        return None
    x, y, w, h = box
    var = tk.StringVar(value=tree.set(iid, col))
    w_ = (ttk.Combobox(tree, textvariable=var, values=list(values), state='readonly') if values is not None
          else ttk.Entry(tree, textvariable=var))
    w_.place(x=x, y=y, width=max(w, 120), height=h)
    w_.focus_set()
    done = {'v': False}

    def commit(_=None):
        if done['v']:
            return
        done['v'] = True
        val = var.get()
        w_.destroy()
        if on_done:
            on_done(iid, col, val)

    def cancel(_=None):
        done['v'] = True
        w_.destroy()

    w_.bind('<Return>', commit)
    w_.bind('<Escape>', cancel)
    w_.bind('<FocusOut>', commit)
    if values is not None:
        w_.bind('<<ComboboxSelected>>', commit)
    else:
        w_.select_range(0, 'end')
    return {'widget': w_, 'var': var, 'commit': commit, 'cancel': cancel}


def profile_bar(parent, kind, hint, get_data, apply_data, default_data):
    """설정 묶음 줄: 목록에서 고르고, 새로 만들기 · 복제 · 이름 바꾸기 · 삭제 · 내보내기 · 가져오기. 값이 바뀌면 save() 로 바로 저장한다.
    get_data(): 지금 화면 값 → dict. apply_data(dict): 묶음 값을 화면에 넣는다. default_data(): 새 묶음의 처음 값.
    반환: 동작 함수 묶음(창 없이 시험할 때는 이름 · 경로를 인자로 준다)."""
    C = COLORS
    key = 'cur_' + kind
    if not PF.names(kind):
        PF.save(kind, PF.DEFAULT_NAME, default_data())
    cur = settings_mod.load().get(key)
    if cur not in PF.names(kind):
        cur = PF.names(kind)[0]
    var = tk.StringVar(value=cur)
    hold = {'loading': False}
    bar = tk.Frame(parent, bg='#f6f8fb', highlightbackground=C['line'], highlightthickness=1, padx=8, pady=5)
    bar.pack(fill='x', pady=(0, 8))
    tk.Label(bar, text=PF.KINDS[kind], bg='#f6f8fb', fg=C['blue'], font=(FONT, 10, 'bold')).pack(side='left', padx=(0, 8))
    cb = ttk.Combobox(bar, textvariable=var, values=PF.names(kind), state='readonly', width=24)
    cb.pack(side='left')

    def save():
        if not hold['loading']:
            PF.save(kind, var.get(), get_data())

    def switch(name):
        hold['loading'] = True
        try:
            var.set(name)
            cb.config(values=PF.names(kind))
            settings_mod.save({key: name})
            apply_data(PF.load(kind, name))
        finally:
            hold['loading'] = False

    def ask(title, init=''):
        return simpledialog.askstring(PF.KINDS[kind], title, initialvalue=init, parent=parent.winfo_toplevel())

    def ok_name(name):
        name = PF.clean_name(name)
        if not name:
            return None
        if name in PF.names(kind):
            messagebox.showwarning(PF.KINDS[kind], f'같은 이름이 이미 있습니다: {name}')
            return None
        return name

    def new(name=None):
        name = ok_name(name if name is not None else ask('새 묶음의 이름'))
        if name:
            PF.save(kind, name, default_data())
            switch(name)
        return name

    def copy(name=None):
        name = ok_name(name if name is not None else ask('복제한 묶음의 이름', var.get() + ' 복사'))
        if name:
            PF.save(kind, name, get_data())
            switch(name)
        return name

    def ren(name=None):
        name = ok_name(name if name is not None else ask('바꿀 이름', var.get()))
        if name and PF.rename(kind, var.get(), name):
            switch(name)
        return name

    def remove(confirm=True):
        if len(PF.names(kind)) <= 1:
            messagebox.showinfo(PF.KINDS[kind], '마지막 하나는 지울 수 없습니다.')
            return False
        if confirm and not messagebox.askyesno(PF.KINDS[kind], f'"{var.get()}" 을 지울까요?'):
            return False
        PF.delete(kind, var.get())
        switch(PF.names(kind)[0])
        return True

    def export(path=None):
        path = path or filedialog.asksaveasfilename(title='내보내기', defaultextension='.json', initialfile=var.get() + '.json',
                                                    filetypes=[('설정 묶음 (JSON)', '*.json')])
        if path:
            save()
            PF.export_to(kind, var.get(), path)
        return path

    def imp(path=None):
        path = path or filedialog.askopenfilename(title='가져오기', filetypes=[('설정 묶음 (JSON)', '*.json'), ('모든 파일', '*.*')])
        if not path:
            return None
        try:
            name = PF.import_from(kind, path)
        except (OSError, ValueError) as e:
            messagebox.showerror(PF.KINDS[kind], f'가져오지 못했습니다: {e}')
            return None
        switch(name)
        return name

    cb.bind('<<ComboboxSelected>>', lambda _e: switch(var.get()))
    for text, cmd, style in (('새로 만들기', new, 'Green.TButton'), ('복제', copy, 'TButton'), ('이름 바꾸기', ren, 'TButton'), ('삭제', remove, 'TButton'),
                             ('내보내기', export, 'Blue.TButton'), ('가져오기', imp, 'Blue.TButton')):
        ttk.Button(bar, text=text, style=style, command=cmd, width=len(text) * 2 + 1).pack(side='left', padx=(6, 0))
    tk.Label(bar, text=hint, bg='#f6f8fb', fg=C['mut'], font=(FONT, 9)).pack(side='left', padx=10)
    return {'var': var, 'save': save, 'switch': switch, 'new': new, 'copy': copy, 'rename': ren, 'remove': remove, 'export': export,
            'import': imp, 'load_current': lambda: switch(var.get()), 'combo': cb}


def build(root):
    """기본 창을 구성한다. 반환: 입력 값과 동작 함수(창 없이 시험할 때 쓴다).
    탭 1 테스트 케이스(생성 선택 · 설명 수정 · 기준선), 탭 2 기준선(사전 정의), 탭 3 케이스 리포트 옵션, 탭 4 생성."""
    from .build import cases_from_csv
    C = COLORS
    from . import __version__
    root.title(f'성능 리포트 생성기 v{__version__}')
    root.geometry('1320x880')
    root.minsize(1180, 740)
    apply_style(root)
    saved = settings_mod.load()
    v = {k: tk.StringVar(value=str(saved.get('path_' + k, ''))) for k in ('cases', 'data', 'out', 'split', 'prev')}
    v.update({k: tk.StringVar() for k in ('title', 'selection')})
    core = tk.BooleanVar(value=False)
    include_un = tk.BooleanVar(value=True)
    role_sum = tk.StringVar(value=R.summary({}))
    pal_var = tk.StringVar(value=P.PALETTES[P.DEFAULT_PALETTE][0])
    width_var = tk.StringVar(value='16.5')
    to_gb = tk.BooleanVar(value=False)      # 단위 변환: 기본은 원래 단위 그대로
    to_gbps = tk.BooleanVar(value=False)
    end_refs = tk.StringVar()               # 종료 기준 VM 기본값 (옵션 프로파일에 저장)
    vm_inc = tk.StringVar()                 # 포함할 VM 기본값 (옵션 프로파일에 저장)
    html_var = tk.BooleanVar(value=True)    # 케이스 리포트의 HTML 도 만들기
    gen_case = tk.BooleanVar(value=bool(saved.get('gen_case', True)))     # 생성 탭: 케이스 리포트 만들기
    gen_cmp = tk.BooleanVar(value=bool(saved.get('gen_cmp', False)))      # 생성 탭: 비교 리포트 만들기
    bulk_var = tk.StringVar(value=NO_BASE)
    vmf_var = tk.StringVar()                # 포함할 VM 일괄 적용 입력 칸
    role_var = tk.StringVar()               # VM 역할 일괄 적용 입력 칸
    count_var = tk.StringVar(value='케이스 정보 파일을 고르면 케이스가 표로 나온다')
    q = queue.Queue()
    last = {}
    ref_bulk = tk.StringVar(value=NO_REF)
    prev_info = tk.StringVar()
    state = {'roles': {}, 'cases': [], 'rows': {}, 'edit': None, 'baselines': [], 'metric_names': [], 'priors': [],
             'cmp_rows': [], 'cmp_metrics': []}
    # 이전 판이 settings.json 에 둔 기준선(또는 더 옛 판의 'TAT 비교 기준')은 기준선 프로파일 '기본' 의 처음 값으로 옮긴다
    legacy = [dict(b) for b in saved.get('baselines', []) if isinstance(b, dict) and b.get('name')]
    if not legacy and str(saved.get('tat_baseline', '')).strip():
        legacy.append({'name': str(saved.get('tat_baseline_note') or '기준선').strip(), 'kind': 'BM', 'cond': '',
                       'tat': str(saved['tat_baseline']).strip(), 'note': '이전 판의 TAT 비교 기준에서 옮김'})

    tk.Label(root, text=f'  성능 리포트 생성기  v{__version__}', bg=C['dark'], fg='#ffffff', font=(FONT, 13, 'bold'), anchor='w', pady=7).pack(fill='x')

    # ── 입력 (경로): 바뀌면 바로 저장
    card = ttk.Frame(root, padding=(12, 8))
    card.pack(fill='x', padx=8, pady=(8, 4))
    for c_ in (1, 4):
        card.columnconfigure(c_, weight=1)
    ttk.Label(card, text='입력', style='Head.TLabel').grid(row=0, column=0, sticky='w')
    ttk.Label(card, text='바뀌면 바로 저장된다. 데이터 폴더는 하위 폴더까지 CSV · 로그 파일을 모두 읽는다', style='Hint.TLabel').grid(row=0, column=1, columnspan=5, sticky='w')

    def path_row(r, c0, label, key, pick):
        ttk.Label(card, text=label).grid(row=r, column=c0, sticky='w', pady=3, padx=(0 if c0 == 0 else 14, 6))
        ttk.Entry(card, textvariable=v[key]).grid(row=r, column=c0 + 1, sticky='we')
        ttk.Button(card, text='찾기', command=pick, width=6).grid(row=r, column=c0 + 2, padx=(6, 0))

    def pick_cases():
        p = filedialog.askopenfilename(title='케이스 정보 파일', filetypes=[('케이스 정보 (CSV · 엑셀)', '*.csv *.xlsx'), ('모든 파일', '*.*')])
        if p:
            v['cases'].set(p)
            if not v['data'].get():
                v['data'].set(os.path.dirname(p))
            if not v['out'].get():
                v['out'].set(os.path.join(os.path.dirname(p), 'out_' + os.path.splitext(os.path.basename(p))[0]))
            load_cases()

    def pick_dir(key, title):
        return lambda: v[key].set(filedialog.askdirectory(title=title) or v[key].get())

    path_row(1, 0, '케이스 정보 파일', 'cases', pick_cases)
    path_row(1, 3, '데이터 폴더', 'data', pick_dir('data', '데이터 폴더'))
    path_row(2, 0, '결과 폴더', 'out', pick_dir('out', '결과 폴더'))
    path_row(2, 3, 'TC별 정리 폴더 (선택)', 'split', pick_dir('split', 'TC별 정리 폴더'))
    # 이전 결과 폴더: 이전에 만든 결과 폴더(case_summary 가 있는 곳). 여러 개는 ; 로 구분. 비교 기준 케이스와 비교 리포트에 쓴다
    ttk.Label(card, text='이전 결과 폴더 (선택)').grid(row=3, column=0, sticky='w', pady=3, padx=(0, 6))
    ttk.Entry(card, textvariable=v['prev']).grid(row=3, column=1, columnspan=3, sticky='we')

    def add_prev():
        d = filedialog.askdirectory(title='이전 결과 폴더 (이전에 만든 결과 폴더)')
        if d:
            cur = [x.strip() for x in v['prev'].get().split(';') if x.strip()]
            if d not in cur:
                v['prev'].set(';'.join(cur + [d]))
    ttk.Button(card, text='폴더 추가', command=add_prev).grid(row=3, column=4, sticky='w', padx=(6, 0))
    ttk.Label(card, textvariable=prev_info, style='Hint.TLabel').grid(row=3, column=4, columnspan=2, sticky='e')

    def scan_prev(*_):
        state['priors'] = SM.scan([x.strip() for x in v['prev'].get().split(';') if x.strip()])
        prev_info.set(f'이전 결과 케이스 {len(state["priors"])}건' if v['prev'].get().strip() else '')
        if 'refresh_cases' in hooks:
            hooks['refresh_cases']()
            hooks['cmp_sync']()

    def save_paths(*_):
        settings_mod.save({'path_' + k: v[k].get() for k in ('cases', 'data', 'out', 'split', 'prev')})
    hooks = {}
    for k in ('cases', 'data', 'out', 'split', 'prev'):
        v[k].trace_add('write', save_paths)
    v['prev'].trace_add('write', scan_prev)
    scan_prev()

    nb = ttk.Notebook(root)
    nb.pack(fill='both', expand=True, padx=8, pady=(4, 8))
    tab1, tab2, tab3, tabc, tab4 = (ttk.Frame(nb, padding=10) for _ in range(5))      # tabc = 비교 리포트, tab4 = 생성
    for t_, name in ((tab1, '1. 테스트 케이스'), (tab2, '2. 기준선'), (tab3, '3. 케이스 리포트 옵션'), (tabc, '4. 비교 리포트'), (tab4, '5. 생성')):
        nb.add(t_, text=name)

    # ── 기준선 (탭 2 에서 정의, 탭 1 에서 케이스마다 선택)
    def base_by_name(name):
        return next((b for b in state['baselines'] if b['name'] == name), None)

    def base_choices():
        return [NO_BASE] + [base_label(b) for b in state['baselines']]

    def name_of_choice(text):
        return '' if text == NO_BASE else text.split(' · ')[0]

    # 기준선은 케이스 · 비교 리포트 · 요약 표마다 여러 개를 고를 수 있다. 이름 목록으로 저장한다(이전 판은 이름 하나: 'base' · 'baseline')
    def row_bases(r):
        return [str(x) for x in (r.get('bases') if isinstance(r.get('bases'), list) else ([r['base']] if r.get('base') else [])) if x]

    def set_row_bases(r, names):
        r['bases'] = [n for n in dict.fromkeys(names) if n]
        r['base'] = r['bases'][0] if r['bases'] else ''          # 이전 판이 읽는 칸

    def names_text(names, label=False):
        """고른 기준선을 화면에 보이는 글. 없는 기준선은 '(없는 기준선)' 을 붙인다."""
        out = []
        for n in names or []:
            b = base_by_name(n)
            out.append((base_label(b) if label else n) if b else f'{n} (없는 기준선)')
        return BASE_SEP.join(out) if out else NO_BASE

    def base_obj(b):
        return {'name': b['name'], 'kind': b.get('kind', ''), 'cond': b.get('cond', ''), 'note': b.get('note', ''),
                'value': str(b.get('tat', '')).replace(',', '') or 0, 'has_data': BD.has_data(b)}

    def set_bulk_bases(names):
        state['bulk_bases'] = list(names)
        bulk_var.set(names_text(names))

    def set_cmp_bases(names):
        state['cmp_bases'] = list(names)
        cmp_base.set(names_text(names))
        cmp_save_state()

    def rename_base(old, new):
        """기준선 이름을 바꾸거나(new) 지웠을 때(new = None): 그 기준선을 고른 곳의 이름 목록을 맞춘다."""
        fix = lambda names: [x for x in ((new if n == old else n) for n in names) if x]
        for r in state['rows'].values():
            set_row_bases(r, fix(row_bases(r)))
        state['bulk_bases'] = fix(state.get('bulk_bases') or [])
        state['cmp_bases'] = fix(state.get('cmp_bases') or [])

    def save_baselines():
        pb_base['save']()
        bulk_var.set(names_text(state.get('bulk_bases')))
        refresh_cases()
        if state['cases']:
            cmp_save_state()             # 이름을 바꾸거나 지운 기준선을 리포트 기준선 저장값에도 반영한 뒤 다시 읽는다
            cmp_sync()

    # ── 탭 1: 테스트 케이스
    bar = ttk.Frame(tab1)
    bar.pack(fill='x', pady=(0, 6))
    bar3 = ttk.Frame(tab1)
    bar3.pack(fill='x', pady=(0, 6))
    bar2 = ttk.Frame(tab1)
    bar2.pack(fill='x', pady=(0, 8))
    COLS = (('gen', '생성', 46, 'center'), ('id', '케이스명', 140, 'w'), ('label', '설명 (수정 가능)', 180, 'w'), ('group', '테스트 그룹', 90, 'w'),
            ('host', '호스트', 80, 'w'), ('start', '잡 시작', 135, 'w'), ('end', '잡 종료', 135, 'w'), ('vms', '포함할 VM (수정 가능)', 150, 'w'),
            ('roles', 'VM 역할 (수정 가능)', 210, 'w'), ('colors', '문서 색 (수정 가능)', 150, 'w'), ('base', '기준선 (TAT)', 170, 'w'), ('ref', '비교 기준 케이스', 190, 'w'))
    wrap = ttk.Frame(tab1)
    wrap.pack(fill='both', expand=True)
    tree = ttk.Treeview(wrap, columns=[c_[0] for c_ in COLS], show='headings', selectmode='extended')
    for key, text, w_, anchor in COLS:
        tree.heading(key, text=text, anchor='w' if anchor == 'w' else 'center')
        tree.column(key, width=w_, anchor=anchor, stretch=key in ('label', 'vms'))
    tree.tag_configure('on', background=C['case'])
    tree.tag_configure('off', background='#ffffff', foreground=C['off'])
    sy = ttk.Scrollbar(wrap, orient='vertical', command=tree.yview)
    sx = ttk.Scrollbar(wrap, orient='horizontal', command=tree.xview)
    tree.configure(yscrollcommand=sy.set, xscrollcommand=sx.set)
    wrap.columnconfigure(0, weight=1)
    wrap.rowconfigure(0, weight=1)
    tree.grid(row=0, column=0, sticky='nsew')
    sy.grid(row=0, column=1, sticky='ns')
    sx.grid(row=1, column=0, sticky='we')
    ttk.Label(tab1, text='생성 칸을 누르면 체크가 바뀐다. 설명 · 잡 종료 · 포함할 VM · VM 역할 · 문서 색 · 기준선 · 비교 기준 케이스 칸은 두 번 눌러 고친다 (잡 종료를 비우면 자동 감지). 체크한 케이스만 리포트를 만든다. '
                         '고친 내용은 자동 저장되고 원본 파일은 바꾸지 않는다.', style='Hint.TLabel').pack(anchor='w', pady=(6, 0))
    ttk.Label(tab1, textvariable=count_var, style='Hint.TLabel').pack(anchor='w')

    def case_key():
        return os.path.abspath(v['cases'].get()) if v['cases'].get() else ''

    def save_cases():
        allst = dict(settings_mod.load().get('case_state', {}))
        allst[case_key()] = {cid: dict(r) for cid, r in state['rows'].items()}
        settings_mod.save({'case_state': allst})

    def refresh_cases():
        tree.delete(*tree.get_children())
        n = 0
        for c_ in state['cases']:
            r = state['rows'][c_['id']]
            btxt = names_text(row_bases(r), label=len(row_bases(r)) == 1)
            n += bool(r['gen'])
            tree.insert('', 'end', iid=c_['id'], tags=('on' if r['gen'] else 'off',), values=(
                '☑' if r['gen'] else '☐', c_['id'], r['label'], c_.get('group') or '', c_.get('host') or '',
                f'{c_["start"]:%Y-%m-%d %H:%M:%S}', (r['end'] + ' (화면)') if r.get('end') else ('자동' if c_.get('end_auto') else f'{c_["end"]:%Y-%m-%d %H:%M:%S}'),
                r['vms'], r.get('roles') or '(자동: 마지막 VM = SUB)', r.get('colors') or NO_COLORS, btxt, ref_text(r.get('ref', ''))))
        if state['cases']:
            count_var.set(f'케이스 {len(state["cases"])}건 중 {n}건 생성 · 기준선 지정 {sum(1 for r in state["rows"].values() if any(base_by_name(n_) for n_ in row_bases(r)))}건')

    def load_cases(show_error=True):
        p = v['cases'].get()
        if not os.path.isfile(p):
            if show_error:
                messagebox.showwarning('입력', '케이스 정보 파일(CSV 또는 엑셀)을 고르십시오.')
            return False
        try:
            cases = cases_from_csv(p)
        except SystemExit as e:
            if show_error:
                messagebox.showerror('케이스 정보 파일', str(e))
            return False
        except Exception as e:  # 화면에 원인을 그대로 보인다
            if show_error:
                messagebox.showerror('케이스 정보 파일', f'{type(e).__name__}: {e}')
            return False
        old = settings_mod.load().get('case_state', {}).get(case_key(), {})
        state['cases'] = cases
        state['rows'] = {}
        for c_ in cases:
            o = old.get(c_['id'], {}) if isinstance(old.get(c_['id']), dict) else {}
            state['rows'][c_['id']] = {'gen': bool(o.get('gen', True)), 'label': str(o.get('label', c_.get('label') or '')),
                                       'base': str(o.get('base', '')), 'vms': str(o.get('vms', c_.get('vms') or '')),
                                       'ref': str(o.get('ref', '')), 'end': str(o.get('end', ''))}
            set_row_bases(state['rows'][c_['id']], row_bases(o))
            # VM 역할: 저장한 값 → 케이스 정보 파일의 VM 역할 열 → 이전 판의 종료 기준 VM 열(MAIN 으로 읽는다)
            # 역할이 없는 파일(이전 판의 명령 생성기 CSV 등)은 자동 지정: VM 열의 마지막 VM = SUB · 그 앞 = MAIN, 종료 기준 VM 이 있으면 그 VM = MAIN · 나머지 = SUB
            refs0 = RW.ref_patterns(c_.get('end_refs') or '')
            auto = RW.roles_text(RW.auto_roles(RW.listed_vms(c_.get('vms')), c_.get('host'), refs0)) or ';'.join(f'{p_}=MAIN' for p_ in refs0)
            state['rows'][c_['id']]['roles'] = str(o['roles']) if 'roles' in o else (c_.get('roles_text') or auto)
            state['rows'][c_['id']]['colors'] = str(o.get('colors', ''))
        refresh_cases()
        cmp_sync()
        return True

    def set_gen(ids, val):
        for cid in ids:
            state['rows'][cid]['gen'] = (not state['rows'][cid]['gen']) if val is None else val
        save_cases()
        refresh_cases()

    def cell_done(iid, col, val):
        key = tree['columns'][int(col[1:]) - 1]
        if key == 'label':
            state['rows'][iid]['label'] = val.strip()
        elif key == 'base':                      # val: 이름 목록, 또는 목록에 보이는 글 하나
            set_row_bases(state['rows'][iid], list(val) if isinstance(val, (list, tuple)) else [name_of_choice(val)])
        elif key == 'vms':
            state['rows'][iid]['vms'] = val.strip()
        elif key == 'roles':
            txt = '' if val.strip().startswith('(자동') else val.strip()
            pairs, bad = RW.parse_roles(txt)
            if bad:
                messagebox.showwarning('VM 역할', 'VM 이름=역할 을 ; 로 이어 적으십시오. 역할은 MAIN · SUB · BM 입니다.\n예: vm01=MAIN;vm02=MAIN;vm03=SUB (서버 단독은 bm01=BM)\n'
                                       f'읽지 못한 부분: {", ".join(bad)}')
                return
            state['rows'][iid]['roles'] = RW.roles_text(pairs)
        elif key == 'colors':                    # 문서 색: '<색 계열 이름>: 2, 3' 또는 빈 글(탭 3 기본)
            txt = '' if val.strip() == NO_COLORS else val.strip()
            try:
                txt = P.case_colors_text(*P.parse_case_colors(txt))
            except ValueError as e:
                messagebox.showwarning('문서 색', f'{e}\n예: 파랑 계열: 2, 3')
                return
            state['rows'][iid]['colors'] = txt
        elif key == 'ref':
            state['rows'][iid]['ref'] = '' if ref_key(val) == iid else ref_key(val)
        elif key == 'end':
            txt = val.replace('(화면)', '').strip()
            if txt in ('', '자동'):
                state['rows'][iid]['end'] = ''
            else:
                try:
                    t_ = pd.Timestamp(txt)
                except (ValueError, TypeError):
                    messagebox.showwarning('잡 종료 시각', '날짜와 시각으로 적으십시오. 예: 2026-01-05 14:00:00 (비우면 자동 감지 · 파일 값)')
                    return
                c_ = next(x for x in state['cases'] if x['id'] == iid)
                if t_ <= c_['start']:
                    messagebox.showwarning('잡 종료 시각', f'잡 시작 시각({c_["start"]:%Y-%m-%d %H:%M:%S})보다 뒤여야 합니다.')
                    return
                state['rows'][iid]['end'] = f'{t_:%Y-%m-%d %H:%M:%S}'
        save_cases()
        refresh_cases()

    def on_click(e):
        if tree.identify_region(e.x, e.y) == 'cell' and tree.identify_column(e.x) == '#1':
            iid = tree.identify_row(e.y)
            if iid:
                set_gen([iid], None)
                return 'break'
        return None

    def on_double(e):
        iid, col = tree.identify_row(e.y), tree.identify_column(e.x)
        if not iid or not col:
            return
        key = tree['columns'][int(col[1:]) - 1]
        if key in ('label', 'vms', 'end', 'roles'):
            state['edit'] = edit_cell(tree, iid, col, None, cell_done)
        elif key == 'ref':
            state['edit'] = edit_cell(tree, iid, col, [x for x in ref_choices() if x != iid], cell_done)
        elif key == 'colors':
            state['pick'] = pick_colors(root, state['rows'][iid].get('colors', ''), f'{iid}: 케이스 문서의 VM 색 지정',
                                        lambda txt: cell_done(iid, col, txt))
        elif key == 'base':
            state['pick'] = pick_bases(root, state['baselines'], row_bases(state['rows'][iid]), f'{iid}: 기준선 고르기 (여러 개 가능)',
                                       lambda names: cell_done(iid, col, names))

    def apply_base(all_rows):
        ids = [c_['id'] for c_ in state['cases']] if all_rows else list(tree.selection())
        if not ids:
            messagebox.showinfo('기준선 일괄 적용', '표에서 적용할 케이스를 먼저 고르십시오. (Shift · Ctrl 로 여러 줄 선택)')
            return
        for cid in ids:
            set_row_bases(state['rows'][cid], state.get('bulk_bases') or [])
        save_cases()
        refresh_cases()
        tree.selection_set([i for i in ids if tree.exists(i)])

    def base_ids():
        """비교 리포트 · 비교 기준 케이스로 고를 수 있는 기준선(대표 케이스 데이터가 있는 것): 'baseline:<이름>'."""
        return [BD.PREFIX + b_['name'] for b_ in state['baselines'] if BD.has_data(b_)]

    def ref_choices():
        """비교 기준 케이스 목록: 비교 안 함 + 이번 파일의 케이스 + 이전 결과 폴더의 케이스(이름 뒤에 결과 날짜)."""
        return [NO_REF] + [c_['id'] for c_ in state['cases']] + [p_['display'] for p_ in state['priors']] \
            + [f'{b_["name"]} (기준선)' for b_ in state['baselines'] if BD.has_data(b_)]

    def ref_key(text):
        if not text or text == NO_REF:
            return ''
        p_ = next((x for x in state['priors'] if x['display'] == text), None)
        b_ = next((x for x in state['baselines'] if f'{x["name"]} (기준선)' == text), None)
        return p_['key'] if p_ else (BD.PREFIX + b_['name']) if b_ else text

    def ref_text(key):
        if not key:
            return NO_REF
        if BD.is_baseline(key):
            nm = key[len(BD.PREFIX):]
            b_ = base_by_name(nm)
            return f'{nm} (기준선)' if b_ and BD.has_data(b_) else f'{nm} (기준선, 대표 케이스 데이터 없음)'
        if SM.is_prior(key):
            p_ = next((x for x in state['priors'] if x['key'] == key), None)
            return p_['display'] if p_ else f'(찾을 수 없는 이전 결과: {os.path.splitext(os.path.basename(key))[0]})'
        return key if any(c_['id'] == key for c_ in state['cases']) else f'{key} (없는 케이스)'

    def apply_ref(all_rows):
        ids = [c_['id'] for c_ in state['cases']] if all_rows else list(tree.selection())
        if not ids:
            messagebox.showinfo('비교 기준 케이스 일괄 적용', '표에서 적용할 케이스를 먼저 고르십시오. (Shift · Ctrl 로 여러 줄 선택)')
            return
        k = ref_key(ref_bulk.get())
        for cid in ids:
            state['rows'][cid]['ref'] = '' if k == cid else k        # 자기 자신은 비교 기준이 될 수 없다
        save_cases()
        refresh_cases()
        tree.selection_set([i for i in ids if tree.exists(i)])

    def apply_roles(all_rows):
        ids = [c_['id'] for c_ in state['cases']] if all_rows else list(tree.selection())
        if not ids:
            messagebox.showinfo('VM 역할 일괄 적용', '표에서 적용할 케이스를 먼저 고르십시오. (Shift · Ctrl 로 여러 줄 선택)')
            return
        pairs, bad = RW.parse_roles(role_var.get())
        if bad:
            messagebox.showwarning('VM 역할', 'VM 이름=역할 을 ; 로 이어 적으십시오. 역할은 MAIN · SUB · BM 입니다.\n예: vm01=MAIN;vm02=MAIN;vm03=SUB\n'
                                   f'읽지 못한 부분: {", ".join(bad)}')
            return
        for cid in ids:
            state['rows'][cid]['roles'] = RW.roles_text(pairs)
        save_cases()
        refresh_cases()
        tree.selection_set([i for i in ids if tree.exists(i)])

    def apply_colors():
        """표에서 고른 케이스에 같은 문서 색 지정을 넣는다."""
        ids = list(tree.selection())
        if not ids:
            messagebox.showinfo('문서 색 일괄 적용', '표에서 적용할 케이스를 먼저 고르십시오. (Shift · Ctrl 로 여러 줄 선택)')
            return

        def done(txt):
            for cid in ids:
                state['rows'][cid]['colors'] = txt
            save_cases()
            refresh_cases()
            tree.selection_set([i for i in ids if tree.exists(i)])
        state['pick'] = pick_colors(root, state['rows'][ids[0]].get('colors', ''), f'선택한 케이스 {len(ids)}건: 케이스 문서의 VM 색 지정', done)

    def apply_vms(all_rows):
        ids = [c_['id'] for c_ in state['cases']] if all_rows else list(tree.selection())
        if not ids:
            messagebox.showinfo('포함할 VM 일괄 적용', '표에서 적용할 케이스를 먼저 고르십시오. (Shift · Ctrl 로 여러 줄 선택)')
            return
        for cid in ids:
            state['rows'][cid]['vms'] = vmf_var.get().strip()
        save_cases()
        refresh_cases()
        tree.selection_set([i for i in ids if tree.exists(i)])

    tree.bind('<Button-1>', on_click)
    tree.bind('<Double-1>', on_double)
    ttk.Button(bar, text='다시 불러오기', style='Green.TButton', command=load_cases).pack(side='left')
    ttk.Button(bar, text='전체 선택', command=lambda: set_gen(list(state['rows']), True)).pack(side='left', padx=(8, 0))
    ttk.Button(bar, text='전체 해제', command=lambda: set_gen(list(state['rows']), False)).pack(side='left', padx=(4, 0))
    ttk.Label(bar, text='기준선 일괄 적용').pack(side='left', padx=(24, 6))
    ttk.Entry(bar, textvariable=bulk_var, state='readonly', width=28).pack(side='left')
    ttk.Button(bar, text='기준선 고르기…', command=lambda: state.update(pick=pick_bases(
        root, state['baselines'], state.get('bulk_bases'), '일괄 적용할 기준선 고르기 (여러 개 가능)', set_bulk_bases))).pack(side='left', padx=(4, 0))
    ttk.Button(bar, text='전체 케이스에 적용', style='Purple.TButton', command=lambda: apply_base(True)).pack(side='left', padx=(6, 0))
    ttk.Button(bar, text='선택한 케이스에 적용', style='Purple.TButton', command=lambda: apply_base(False)).pack(side='left', padx=(4, 0))
    ttk.Label(bar3, text='비교 기준 케이스 일괄 적용').pack(side='left', padx=(0, 6))
    ref_cb = ttk.Combobox(bar3, textvariable=ref_bulk, values=[NO_REF], state='readonly', width=34, postcommand=lambda: ref_cb.config(values=ref_choices()))
    ref_cb.pack(side='left')
    ttk.Button(bar3, text='전체 케이스에 적용', style='Purple.TButton', command=lambda: apply_ref(True)).pack(side='left', padx=(6, 0))
    ttk.Button(bar3, text='선택한 케이스에 적용', style='Purple.TButton', command=lambda: apply_ref(False)).pack(side='left', padx=(4, 0))
    ttk.Label(bar3, text='문서에 기준 케이스 대비 TAT 표와 phase 막대가 들어간다',
              style='Hint.TLabel').pack(side='left', padx=10)
    bar4 = ttk.Frame(tab1)
    bar4.pack(fill='x', pady=(0, 8), before=wrap)
    ttk.Label(bar4, text='VM 역할 일괄 적용').pack(side='left', padx=(0, 6))
    ttk.Entry(bar4, textvariable=role_var, width=34).pack(side='left')
    ttk.Button(bar4, text='전체 케이스에 적용', style='Purple.TButton', command=lambda: apply_roles(True)).pack(side='left', padx=(6, 0))
    ttk.Button(bar4, text='선택한 케이스에 적용', style='Purple.TButton', command=lambda: apply_roles(False)).pack(side='left', padx=(4, 0))
    ttk.Label(bar4, text='예: vm01=MAIN;vm02=MAIN;vm03=SUB (서버 단독은 bm01=BM). MAIN · BM = TAT 측정 VM, SUB = 동시 실행 잡 VM. 이름에 그 글자가 든 VM 에 적용',
              style='Hint.TLabel').pack(side='left', padx=10)
    ttk.Button(bar4, text='선택한 케이스에 문서 색 지정…', command=apply_colors).pack(side='right')
    ttk.Label(bar2, text='포함할 VM 일괄 적용').pack(side='left', padx=(0, 6))
    ttk.Entry(bar2, textvariable=vmf_var, width=30).pack(side='left')
    ttk.Button(bar2, text='전체 케이스에 적용', style='Purple.TButton', command=lambda: apply_vms(True)).pack(side='left', padx=(6, 0))
    ttk.Button(bar2, text='선택한 케이스에 적용', style='Purple.TButton', command=lambda: apply_vms(False)).pack(side='left', padx=(4, 0))
    ttk.Label(bar2, text='이름에 이 글자가 든 VM 만 (쉼표로 여러 개). 비우면 탭 3 기본값, 그것도 비면 전부',
              style='Hint.TLabel').pack(side='left', padx=10)

    # ── 탭 2: 기준선 사전 정의 (기준선 프로파일: 서버마다 하나씩 두고 바꿔 쓴다)
    def apply_bases(d):
        state['baselines'] = [dict(b) for b in d.get('baselines', []) if isinstance(b, dict) and b.get('name')]
        refresh_bases()
        bulk_var.set(names_text(state.get('bulk_bases')))
        refresh_cases()
        if state['cases']:
            cmp_sync()

    pb_base = profile_bar(tab2, 'baselines', '서버마다 하나씩 두고 바꿔 쓴다. 바뀌면 바로 저장',
                          lambda: {'baselines': state['baselines']}, apply_bases, lambda: {'baselines': legacy})
    bbar = ttk.Frame(tab2)
    bbar.pack(fill='x', pady=(0, 8))
    BCOLS = (('name', '기준선 이름', 130), ('kind', '구분 (BM · VM)', 115), ('tat', 'TAT (s)', 85), ('data', '대표 케이스 데이터 (폴더 · 파일)', 250),
             ('host', '호스트 이름', 100), ('start', '잡 시작 시각', 140), ('end', '잡 종료 시각', 140), ('vms', 'VM', 70), ('roles', 'VM 역할', 150),
             ('cond', '조건', 150), ('note', '비고', 130))
    btree = ttk.Treeview(tab2, columns=[c_[0] for c_ in BCOLS], show='headings', selectmode='browse', height=12)
    for key, text, w_ in BCOLS:
        btree.heading(key, text=text, anchor='w')
        btree.column(key, width=w_, anchor='w', stretch=key in ('data', 'cond', 'note'))
    btree.pack(fill='both', expand=True)
    ttk.Label(tab2, text='칸을 두 번 눌러 고친다. 바뀌면 바로 저장된다. 탭 1 에서 케이스마다 기준선을 고르면 리포트에 '
                         'Degradation = (TAT − 기준선 TAT) ÷ 기준선 TAT × 100 을 적는다.\n'
                         'TAT (s): 직접 정한 값(예: 여러 번 측정한 평균). 비우면 대표 케이스의 TAT 로그에서 계산한다.\n'
                         '대표 케이스: 기준선 지표 · phase 를 비교할 케이스. 데이터 경로(폴더 · 파일), 호스트 이름, 잡 시작 시각을 적는다. '
                         '잡 종료 시각을 비우면 자동 감지, VM 을 비우면 호스트의 VM 전부. 지표 파일 없이 TAT 로그 · phase 로그만 있어도 된다(BM). '
                         '대표 케이스가 있으면 케이스 문서에 기준선 대비 지표 표와 기준선 phase 막대가 들어가고, 비교 리포트 케이스와 HTML 차이 기준으로 고를 수 있다.',
              style='Hint.TLabel', wraplength=1150, justify='left').pack(anchor='w', pady=(6, 0))

    def refresh_bases(select=None):
        btree.delete(*btree.get_children())
        for i, b in enumerate(state['baselines']):
            btree.insert('', 'end', iid=str(i), values=tuple(b.get(k_, '') for k_, _, _ in BCOLS))
        if select is not None and btree.exists(str(select)):
            btree.selection_set(str(select))

    def base_done(iid, col, val):
        key = btree['columns'][int(col[1:]) - 1]
        b = state['baselines'][int(iid)]
        val = val.strip()
        if key == 'name':
            if not val or any(o is not b and o['name'] == val for o in state['baselines']):
                messagebox.showwarning('기준선', '기준선 이름은 비울 수 없고 서로 달라야 합니다.')
                return
            rename_base(b['name'], val)              # 이 기준선을 고른 케이스 · 비교 리포트의 이름도 같이 바꾼다
            if state['cases']:
                save_cases()
        if key == 'roles' and val:
            pairs_, bad_ = RW.parse_roles(val)
            if bad_:
                messagebox.showwarning('기준선', 'VM 역할은 VM 이름=역할 을 ; 로 이어 적으십시오. 역할은 MAIN · SUB · BM 입니다. 예: vm01=MAIN;vm02=SUB\n'
                                       f'읽지 못한 부분: {", ".join(bad_)}')
                return
            val = RW.roles_text(pairs_)
        if key == 'tat' and val:
            try:
                if float(val.replace(',', '')) <= 0:
                    raise ValueError
            except ValueError:
                messagebox.showwarning('기준선', 'TAT 는 0 보다 큰 숫자(초)로 적으십시오. 예: 21721.65')
                return
        if key in ('start', 'end') and val:
            try:
                import pandas as pd_
                val = f'{pd_.Timestamp(val):%Y-%m-%d %H:%M:%S}'
            except (ValueError, TypeError):
                messagebox.showwarning('기준선', f'{"잡 시작 시각" if key == "start" else "잡 종료 시각"} 은 날짜와 시각으로 적으십시오. 예: 2026-01-05 10:00:00')
                return
        b[key] = val
        refresh_bases(iid)
        save_baselines()

    def base_double(e):
        iid, col = btree.identify_row(e.y), btree.identify_column(e.x)
        if iid and col:
            key = btree['columns'][int(col[1:]) - 1]
            state['edit'] = edit_cell(btree, iid, col, KINDS if key == 'kind' else None, base_done)

    def base_add():
        n = 1
        while base_by_name(f'기준선{n}'):
            n += 1
        state['baselines'].append({'name': f'기준선{n}', 'kind': 'BM', 'cond': '', 'tat': '', 'note': '',
                                   'data': '', 'host': '', 'start': '', 'end': '', 'vms': '', 'roles': ''})
        refresh_bases(len(state['baselines']) - 1)
        save_baselines()

    def base_del():
        sel = btree.selection()
        if sel and messagebox.askyesno('기준선', f'기준선 "{state["baselines"][int(sel[0])]["name"]}" 을 지울까요? 이 기준선을 쓰는 케이스는 기준선 없음이 됩니다.'):
            name = state['baselines'].pop(int(sel[0]))['name']
            rename_base(name, None)
            if state['cases']:
                save_cases()
            refresh_bases()
            save_baselines()

    def base_move(d):
        sel = btree.selection()
        if not sel:
            return
        i = int(sel[0])
        j = i + d
        if 0 <= j < len(state['baselines']):
            state['baselines'][i], state['baselines'][j] = state['baselines'][j], state['baselines'][i]
            refresh_bases(j)
            save_baselines()

    btree.bind('<Double-1>', base_double)
    ttk.Button(bbar, text='+ 기준선 추가', style='Green.TButton', command=base_add).pack(side='left')
    ttk.Button(bbar, text='삭제', command=base_del).pack(side='left', padx=(8, 0))
    ttk.Button(bbar, text='위로', command=lambda: base_move(-1)).pack(side='left', padx=(4, 0))
    ttk.Button(bbar, text='아래로', command=lambda: base_move(1)).pack(side='left', padx=(4, 0))

    def base_data(kind):
        """고른 기준선의 대표 케이스 데이터 경로: 폴더 지정 · 파일 추가 · 비우기. 여러 개는 ; 로 이어 저장한다."""
        sel = btree.selection()
        if not sel:
            messagebox.showinfo('기준선', '표에서 기준선을 먼저 고르십시오.')
            return
        b = state['baselines'][int(sel[0])]
        if kind == 'dir':
            d = filedialog.askdirectory(title=f'기준선 {b["name"]} 대표 케이스 데이터 폴더')
            if not d:
                return
            b['data'] = d
        elif kind == 'files':
            fs = filedialog.askopenfilenames(title=f'기준선 {b["name"]} 대표 케이스 데이터 파일 (TAT 로그 · phase 로그 · 지표 파일)',
                                             filetypes=[('데이터 파일', '*.csv *.log *.txt'), ('모든 파일', '*.*')])
            if not fs:
                return
            have = [x.strip() for x in str(b.get('data') or '').split(';') if x.strip()]
            b['data'] = ';'.join(dict.fromkeys(have + list(fs)))
        else:
            b['data'] = ''
        refresh_bases(sel[0])
        save_baselines()

    ttk.Button(bbar, text='데이터 폴더 지정…', style='Purple.TButton', command=lambda: base_data('dir')).pack(side='left', padx=(16, 0))
    ttk.Button(bbar, text='데이터 파일 추가…', style='Purple.TButton', command=lambda: base_data('files')).pack(side='left', padx=(4, 0))
    ttk.Button(bbar, text='데이터 경로 비우기', command=lambda: base_data('clear')).pack(side='left', padx=(4, 0))

    # ── 탭 3: 케이스 리포트 옵션
    t3 = ttk.Frame(tab3)                   # 묶음 줄(pack) 아래에 옵션 칸(grid)
    t3.columnconfigure(1, weight=1)

    def opt_label(r, text):
        ttk.Label(t3, text=text, width=20).grid(row=r, column=0, sticky='w', pady=5)

    def hint(r, text):
        ttk.Label(t3, text=text, style='Hint.TLabel', wraplength=980, justify='left').grid(row=r, column=1, sticky='w')

    opt_label(0, 'HTML 제목 (선택)')
    ttk.Entry(t3, textvariable=v['title']).grid(row=0, column=1, sticky='we')
    hint(1, '비우면 테스트 그룹마다 그 그룹의 케이스 이름으로 만든다')
    cf = ttk.Frame(t3)
    cf.grid(row=2, column=1, sticky='w', pady=3)
    ttk.Checkbutton(cf, text='HTML 도 만들기 (테스트 그룹마다 1개, 생성한 케이스를 담는다)', variable=html_var).pack(side='left')
    ttk.Checkbutton(cf, text='VM 핵심 지표만 넣기 (CPU · 메모리 등 8종)', variable=core).pack(side='left', padx=20)
    opt_label(3, '그래프 색 계열')
    pf = ttk.Frame(t3)
    pf.grid(row=3, column=1, sticky='w')
    ttk.Combobox(pf, textvariable=pal_var, values=[n for n, _ in P.PALETTES], state='readonly', width=22).pack(side='left')
    pal_cv = tk.Canvas(pf, width=8 * 34 + 4, height=22, bg=C['card'], highlightthickness=0)     # 고른 색 계열의 실제 색 (VM 순서대로)
    pal_cv.pack(side='left', padx=10)
    ttk.Label(pf, text='왼쪽부터 VM 순서대로 쓰는 색', style='Hint.TLabel').pack(side='left')

    def draw_palette(*_):
        pal_cv.delete('all')
        for i, col in enumerate(P.palette_colors(P.palette_index(pal_var.get()))[:8]):
            pal_cv.create_rectangle(2 + i * 34, 2, 2 + i * 34 + 28, 20, fill=col, outline=C['mut'])
    pal_var.trace_add('write', draw_palette)
    draw_palette()
    opt_label(4, '그래프 폭 (cm)')
    wf = ttk.Frame(t3)
    wf.grid(row=4, column=1, sticky='w')
    ttk.Spinbox(wf, from_=10, to=31.5, increment=0.5, textvariable=width_var, width=6).pack(side='left')
    ttk.Label(wf, text='기본 16.5 (A4 세로). 넓히면 A4 가로, 27.7 을 넘으면 A3 가로. 컨플루언스로 가져올 문서는 31.5 (최대)',
              style='Hint.TLabel').pack(side='left', padx=8)
    opt_label(5, '지표 역할 (선택)')
    rf = ttk.Frame(t3)
    rf.grid(row=5, column=1, sticky='we')
    role_btn = ttk.Button(rf, text='지표 역할 지정…')
    role_btn.pack(side='left')
    ttk.Label(rf, textvariable=role_sum, wraplength=820, justify='left').pack(side='left', padx=8)
    un_chk = ttk.Checkbutton(t3, text='역할을 지정하지 않은 지표도 넣기 (문서는 Appendix A)', variable=include_un, state='disabled')
    un_chk.grid(row=6, column=1, sticky='w')
    opt_label(7, 'HTML 선택 파일 (선택)')
    sf = ttk.Frame(t3)
    sf.grid(row=7, column=1, sticky='we')
    sf.columnconfigure(0, weight=1)
    ttk.Entry(sf, textvariable=v['selection']).grid(row=0, column=0, sticky='we')
    ttk.Button(sf, text='찾기', width=6, command=lambda: v['selection'].set(
        filedialog.askopenfilename(title='HTML 선택 파일', filetypes=[('HTML 선택 파일 (JSON)', '*.json'), ('모든 파일', '*.*')]) or v['selection'].get())
    ).grid(row=0, column=1, padx=(6, 0))
    hint(8, "HTML 의 '선택 내보내기' 로 저장한 파일. 지정하면 그 케이스 · VM · 지표만으로 만든다")
    opt_label(9, '단위 변환 (선택)')
    uf = ttk.Frame(t3)
    uf.grid(row=9, column=1, sticky='w')
    ttk.Checkbutton(uf, text='크기를 GB 로 (KB · MB · Bytes → GB)', variable=to_gb).pack(side='left')
    ttk.Checkbutton(uf, text='네트워크 속도를 Gbps 로 (KBps · Mbps → Gbps)', variable=to_gbps).pack(side='left', padx=12)
    opt_label(12, '포함할 VM (기본값)')
    ttk.Entry(t3, textvariable=vm_inc, width=40).grid(row=12, column=1, sticky='w')
    hint(13, '탭 1 의 포함할 VM 칸이 빈 케이스에 쓴다. VM 이름에 이 글자가 들어 있는 VM 만 넣는다(쉼표로 여러 개). 비우면 호스트의 VM 전부')
    opt_label(10, 'TAT 측정 VM (MAIN) 기본값')
    ttk.Entry(t3, textvariable=end_refs).grid(row=10, column=1, sticky='we')
    hint(11, '탭 1 의 VM 역할 칸이 빈 케이스에서 이 VM 들을 MAIN(TAT 측정 VM)으로 본다. 이름 · 패턴을 ; 로 구분 (예: *app01;*app02). '
             '비우면 자동 지정: 케이스 시작 때 잡을 시작한 VM 이 하나면 그 VM, 둘 이상이면 이름 순서로 마지막 VM = SUB · 그 앞의 VM = MAIN')

    def get_opts():
        return {'title': v['title'].get(), 'core': core.get(), 'html': html_var.get(), 'palette': pal_var.get(), 'width': width_var.get(),
                'roles': {m: [r, o] for m, (r, o) in state['roles'].items()}, 'include_un': include_un.get(),
                'selection': v['selection'].get(), 'to_gb': to_gb.get(), 'to_gbps': to_gbps.get(),
                'vm_include': vm_inc.get(), 'end_refs': end_refs.get()}

    def apply_opts(d):
        v['title'].set(str(d.get('title', '')))
        core.set(bool(d.get('core', False)))
        html_var.set(bool(d.get('html', True)))
        pal_var.set(d.get('palette') if d.get('palette') in [n for n, _ in P.PALETTES] else P.PALETTES[P.DEFAULT_PALETTE][0])
        width_var.set(str(d.get('width', '16.5')))
        try:
            set_roles({m: (x[0], int(x[1])) for m, x in (d.get('roles') or {}).items() if x and x[0] in R.ROLES})
        except (TypeError, ValueError, IndexError):
            set_roles({})
        include_un.set(bool(d.get('include_un', True)))
        v['selection'].set(str(d.get('selection', '')))
        to_gb.set(bool(d.get('to_gb', False)))
        to_gbps.set(bool(d.get('to_gbps', False)))
        vm_inc.set(str(d.get('vm_include', '')))
        end_refs.set(str(d.get('end_refs', '')))

    pb_opt = profile_bar(tab3, 'case_options', '이 탭의 값 전부. 바뀌면 바로 저장',
                         get_opts, apply_opts, lambda: {'end_refs': str(saved.get('end_ref_vms', ''))})
    t3.pack(fill='both', expand=True)
    for var_ in (v['title'], v['selection'], core, html_var, pal_var, width_var, include_un, to_gb, to_gbps, vm_inc, end_refs):
        var_.trace_add('write', lambda *_: pb_opt['save']())

    # ── 탭 4: 비교 리포트 (만들 때만 쓴다. 생성 탭에서 '비교 리포트' 를 체크하지 않으면 이 탭의 값은 보지 않는다)
    cmp_title = tk.StringVar()
    cmp_dash = tk.StringVar()               # 비교 리포트 시계열에서 점선으로 그릴 VM (이름에 든 글자, 쉼표로 여러 개)
    cmp_dash_sub = tk.BooleanVar(value=False)   # 비교 리포트 시계열에서 SUB(동시 실행 잡 VM)의 선을 점선으로
    cmp_base = tk.StringVar(value=NO_BASE)
    cmp_phase = tk.BooleanVar(value=False)
    cmp_pcase = tk.StringVar(value=NO_PCASE)
    cmp_word = tk.BooleanVar(value=True)
    cmp_html = tk.BooleanVar(value=True)
    cmp_add = tk.StringVar(value=CMP.TAT)
    cmp_pal = tk.StringVar(value=P.PALETTES[P.DEFAULT_PALETTE][0])
    hold = {'cmp': False}
    VAL_NAMES = {v_: k for k, v_ in CMP.VALUES.items()}
    CHART_NAMES = {v_: k for k, v_ in CMP.CHARTS.items()}
    PAL_NAMES = [n for n, _ in P.PALETTES]

    def pal_family(text):
        """색 지정 글('초록 계열: 3, 4')의 색 계열 이름."""
        return str(text or '').split(':')[0].strip()

    def cmp_save_preset():
        pb_cmp['save']()

    def apply_preset(d):
        state['cmp_metrics'] = [dict(CMP.normalize(x), on=bool(x.get('on', True))) for x in d.get('metrics', []) if isinstance(x, dict) and x.get('metric')]
        cmp_word.set(bool(d.get('word', True)))
        cmp_html.set(bool(d.get('html', True)))
        cmp_refresh_metrics()

    pb_cmp = profile_bar(tabc, 'compare_presets', '지표 목록과 형식을 묶음으로 저장',
                         lambda: {'metrics': state['cmp_metrics'], 'word': cmp_word.get(), 'html': cmp_html.get()}, apply_preset,
                         lambda: {'metrics': [dict(CMP.default_item(CMP.TAT), on=True), dict(CMP.default_item(CMP.PHASE), on=True)], 'word': True, 'html': True})
    crow = ttk.Frame(tabc)
    crow.pack(fill='x', pady=(0, 6))
    ttk.Label(crow, text='제목').pack(side='left')
    ttk.Entry(crow, textvariable=cmp_title, width=26).pack(side='left', padx=(6, 14))
    ttk.Label(crow, text='리포트 기준선').pack(side='left')
    ttk.Entry(crow, textvariable=cmp_base, state='readonly', width=24).pack(side='left', padx=(6, 4))
    ttk.Button(crow, text='기준선 고르기…', command=lambda: state.update(pick=pick_bases(
        root, state['baselines'], state.get('cmp_bases'), '리포트 기준선 고르기 (여러 개 가능)', set_cmp_bases))).pack(side='left', padx=(0, 14))
    ttk.Label(crow, text='출력').pack(side='left')
    ttk.Checkbutton(crow, text='Word', variable=cmp_word).pack(side='left', padx=(6, 0))
    ttk.Checkbutton(crow, text='HTML (비교하는 케이스를 담은 HTML)', variable=cmp_html).pack(side='left', padx=(8, 0))
    crow2 = ttk.Frame(tabc)
    crow2.pack(fill='x', pady=(0, 8))
    crow3 = ttk.Frame(tabc)
    crow3.pack(fill='x', pady=(0, 8))
    ttk.Label(crow3, text='시계열에서 점선으로 그릴 VM').pack(side='left')
    ttk.Entry(crow3, textvariable=cmp_dash, width=22).pack(side='left', padx=(6, 10))
    ttk.Checkbutton(crow3, text='SUB 는 점선', variable=cmp_dash_sub).pack(side='left', padx=(0, 10))
    ttk.Label(crow3, text='이름에 이 글자가 든 VM 의 선을 점선으로 그린다(쉼표로 여러 개, 예: vm02). [SUB 는 점선] 을 체크하면 VM 역할이 SUB 인 VM 도 점선. '
                          '같은 색 계열의 케이스는 TAT 측정 VM(MAIN) 부터 케이스 순서대로 색을 이어서 받는다', style='Hint.TLabel').pack(side='left')
    ttk.Checkbutton(crow2, text='시계열 그래프 배경에 phase 구간 표시 · 기준 케이스', variable=cmp_phase).pack(side='left')
    cmp_pcase_cb = ttk.Combobox(crow2, textvariable=cmp_pcase, values=[NO_PCASE], state='readonly', width=24)
    cmp_pcase_cb.pack(side='left', padx=(6, 14))
    ttk.Label(crow2, text='리포트 기준선(여러 개 가능): TAT 막대에 기준선 TAT 점선. Degradation 은 넣을 지표의 Degradation 항목(막대 · 표)으로 싣는다',
              style='Hint.TLabel').pack(side='left')
    cpw = ttk.Frame(tabc)
    cpw.pack(fill='both', expand=True)
    cpw.columnconfigure(0, weight=5, uniform='cmp')
    cpw.columnconfigure(1, weight=6, uniform='cmp')
    cpw.rowconfigure(0, weight=1)
    cl = ttk.Frame(cpw)
    cl.grid(row=0, column=0, sticky='nsew', padx=(0, 6))
    cr = ttk.Frame(cpw)
    cr.grid(row=0, column=1, sticky='nsew', padx=(6, 0))
    # 왼쪽: 비교할 케이스
    lb = ttk.Frame(cl)
    lb.pack(fill='x', pady=(0, 4))
    lb2 = ttk.Frame(cl)
    lb2.pack(fill='x', pady=(0, 4))
    lb3 = ttk.Frame(cl)
    lb3.pack(fill='x', pady=(0, 6))
    ttk.Label(lb, text='비교할 테스트 케이스', style='Head.TLabel').pack(side='left', padx=(0, 10))
    ctree = ttk.Treeview(cl, columns=('sel', 'ord', 'id', 'name', 'pal'), show='headings', selectmode='browse', height=8)
    for key, text, w_, anchor in (('sel', '선택', 46, 'center'), ('ord', '순서', 46, 'center'), ('id', '케이스명', 170, 'w'),
                                  ('name', '표시 이름', 150, 'w'), ('pal', '색 계열 (두 번 눌러 VM 색 지정)', 190, 'w')):
        ctree.heading(key, text=text, anchor='w' if anchor == 'w' else 'center')
        ctree.column(key, width=w_, anchor=anchor, stretch=key in ('id', 'name'))
    ctree.tag_configure('on', background=C['case'])
    ctree.tag_configure('off', foreground=C['off'])
    ctree.pack(fill='both', expand=True)
    ttk.Label(cl, text='선택 칸을 누르면 체크가 바뀐다. 순서 = 막대그래프 가로축 순서(위로 · 아래로). 표시 이름은 두 번 눌러 고친다.\n'
                       '색: 표에서 케이스를 고르고 위의 색 계열 목록에서 바꾼다. VM 은 그 계열의 색을 왼쪽부터 순서대로 받는다. '
                       '색 계열 칸을 두 번 누르면 VM 1, VM 2 가 쓸 색을 고른다(같은 계열을 쓰는 케이스끼리 다른 색을 줄 때).',
              style='Hint.TLabel', justify='left').pack(anchor='w', pady=(4, 2))
    cmp_cv = tk.Canvas(cl, height=120, bg=C['card'], highlightthickness=0)       # 선택한 케이스의 실제 색
    cmp_cv.pack(fill='x')
    # 오른쪽: 지표
    rb = ttk.Frame(cr)
    rb.pack(fill='x', pady=(0, 4))
    rb2 = ttk.Frame(cr)
    rb2.pack(fill='x', pady=(0, 6))
    ttk.Label(rb, text='넣을 지표', style='Head.TLabel').pack(side='left', padx=(0, 10))
    cmp_add_cb = ttk.Combobox(rb, textvariable=cmp_add, values=[CMP.SUMMARY] + list(CMP.JOB_ITEMS), width=30)
    cmp_add_cb.pack(side='left')
    mtree = ttk.Treeview(cr, columns=('on', 'ord', 'metric', 'value', 'chart', 'vms'), show='headings', selectmode='browse', height=8)
    for key, text, w_, anchor in (('on', '넣기', 46, 'center'), ('ord', '순서', 46, 'center'), ('metric', '지표', 220, 'w'),
                                  ('value', '값', 100, 'w'), ('chart', '그래프 형식', 100, 'w'), ('vms', '포함할 VM', 130, 'w')):
        mtree.heading(key, text=text, anchor='w' if anchor == 'w' else 'center')
        mtree.column(key, width=w_, anchor=anchor, stretch=key == 'metric')
    mtree.tag_configure('off', foreground=C['off'])
    mtree.pack(fill='both', expand=True)
    ttk.Label(cr, text='넣기 칸을 누르면 체크가 바뀐다. 순서 = 리포트에 싣는 순서. 값 · 그래프 형식 · 포함할 VM 은 두 번 눌러 고친다.\n'
                       '막대: 케이스(와 VM)마다 막대. 누적 막대: phase 소요 시간. 꺾은선: 시계열(가로축 elapsed time, 케이스 · VM 마다 선 1개).\n'
                       '포함할 VM: 이름에 그 글자가 든 VM 만 그 그래프에 넣는다(쉼표로 여러 개). 비우면 VM 전부.',
              style='Hint.TLabel', justify='left').pack(anchor='w', pady=(4, 0))

    def cmp_key():
        return case_key()

    def pcase_id():
        """phase 배경 기준 케이스. (없음) 이면 빈 글(배경을 그리지 않는다)."""
        return '' if cmp_pcase.get() in ('', NO_PCASE) else cmp_pcase.get()

    def cmp_save_state():
        if hold['cmp'] or not cmp_key():
            return
        allst = dict(settings_mod.load().get('compare_state', {}))
        allst[cmp_key()] = {'title': cmp_title.get(), 'baselines': list(state.get('cmp_bases') or []),
                            'baseline': (state.get('cmp_bases') or [''])[0], 'phase_bg': cmp_phase.get(),
                            'phase_case': pcase_id(), 'dash_vms': cmp_dash.get().strip(), 'dash_sub': bool(cmp_dash_sub.get()), 'rows': state['cmp_rows']}
        settings_mod.save({'compare_state': allst})

    def cmp_selected():
        return [r for r in state['cmp_rows'] if r['sel']]

    def cmp_draw_colors():
        cmp_cv.delete('all')
        for k, r in enumerate(cmp_selected()[:5]):
            y = 4 + k * 23
            cmp_cv.create_text(4, y + 9, text=(r['name'] or r['id'])[:26], anchor='w', font=(FONT, 9), fill=C['ink'])
            for i, col in enumerate(P.case_colors(*P.parse_case_colors(r['palette']))[:8]):      # VM 1, VM 2, … 가 받는 순서대로 보인다
                cmp_cv.create_rectangle(200 + i * 28, y, 200 + i * 28 + 23, y + 17, fill=col, outline=C['mut'])
        if len(cmp_selected()) > 5:
            cmp_cv.create_text(440, 100, text=f'외 {len(cmp_selected()) - 5}건', anchor='w', font=(FONT, 9), fill=C['mut'])

    def cmp_refresh_cases(select=None):
        ctree.delete(*ctree.get_children())
        n = 0
        for r in state['cmp_rows']:
            n += bool(r['sel'])
            ctree.insert('', 'end', iid=r['id'], tags=('on' if r['sel'] else 'off',),
                         values=('☑' if r['sel'] else '☐', n if r['sel'] else '', ref_text(r['id']), r['name'], r['palette']))
        if select and ctree.exists(select):
            ctree.selection_set(select)
        ids = [r['id'] for r in state['cmp_rows'] if not SM.is_prior(r['id'])]
        cmp_pcase_cb.config(values=[NO_PCASE] + ids)
        if cmp_pcase.get() not in [NO_PCASE] + ids:
            cmp_pcase.set(NO_PCASE)
        cmp_draw_colors()

    def cmp_sync():
        """케이스 정보 파일을 읽은 뒤: 이 파일에 저장된 비교 설정을 불러오고 케이스 목록에 맞춘다."""
        hold['cmp'] = True
        try:
            old = settings_mod.load().get('compare_state', {}).get(cmp_key(), {})
            have = [c_['id'] for c_ in state['cases']] + [p_['key'] for p_ in state['priors']] + base_ids()
            prev_rows = state['cmp_rows'] if state['cmp_rows'] and state.get('cmp_for') == cmp_key() else old.get('rows', [])
            rows = [dict(r) for r in prev_rows if isinstance(r, dict) and r.get('id') in set(have)]
            known = {r['id'] for r in rows}
            for k_ in have:
                if k_ not in known:
                    rows.append({'id': k_, 'sel': False, 'name': '', 'palette': ''})
            state['cmp_for'] = cmp_key()
            auto = [n for i, n in enumerate(PAL_NAMES) if i not in P.NO_AUTO]
            for i, r in enumerate(rows):
                r['sel'] = bool(r.get('sel'))
                r['name'] = str(r.get('name') or '')
                if pal_family(r.get('palette')) not in PAL_NAMES:
                    r['palette'] = auto[i % len(auto)]
            state['cmp_rows'] = rows
            cmp_title.set(str(old.get('title', '')))
            state['cmp_bases'] = [str(x) for x in (old.get('baselines') if isinstance(old.get('baselines'), list)
                                                    else ([old['baseline']] if old.get('baseline') else [])) if x]
            cmp_base.set(names_text(state['cmp_bases']))
            cmp_phase.set(bool(old.get('phase_bg', False)))
            cmp_dash.set(str(old.get('dash_vms', '')))
            cmp_dash_sub.set(bool(old.get('dash_sub', False)))
            cmp_pcase.set(str(old.get('phase_case', '')) or NO_PCASE)
            cmp_refresh_cases()
        finally:
            hold['cmp'] = False

    def cmp_toggle(cid):
        r = next(x for x in state['cmp_rows'] if x['id'] == cid)
        r['sel'] = not r['sel']
        cmp_save_state()
        cmp_refresh_cases(cid)

    def cmp_case_done(iid, col, val):
        key = ctree['columns'][int(col[1:]) - 1]
        r = next(x for x in state['cmp_rows'] if x['id'] == iid)
        if key == 'name':
            r['name'] = val.strip()
        elif key == 'pal' and pal_family(val) in PAL_NAMES:       # '초록 계열' 또는 '초록 계열: 3, 4'(VM 1, VM 2 의 색 번호)
            try:
                r['palette'] = P.case_colors_text(*P.parse_case_colors(val))
            except ValueError as e:
                messagebox.showwarning('색 지정', f'{e}\n예: 초록 계열: 3, 4')
                return
        cmp_save_state()
        cmp_refresh_cases(iid)

    def cmp_case_move(d):
        sel = ctree.selection()
        if not sel:
            return
        i = next(k for k, x in enumerate(state['cmp_rows']) if x['id'] == sel[0])
        j = i + d
        if 0 <= j < len(state['cmp_rows']):
            state['cmp_rows'][i], state['cmp_rows'][j] = state['cmp_rows'][j], state['cmp_rows'][i]
            cmp_save_state()
            cmp_refresh_cases(sel[0])

    def cmp_auto_colors():
        auto = [n for i, n in enumerate(PAL_NAMES) if i not in P.NO_AUTO]
        for i, r in enumerate(cmp_selected()):
            r['palette'] = auto[i % len(auto)]
        cmp_save_state()
        cmp_refresh_cases()

    def ctree_click(e):
        if ctree.identify_region(e.x, e.y) == 'cell' and ctree.identify_column(e.x) == '#1':
            iid = ctree.identify_row(e.y)
            if iid:
                cmp_toggle(iid)
                return 'break'
        return None

    def ctree_double(e):
        iid, col = ctree.identify_row(e.y), ctree.identify_column(e.x)
        if iid and col:
            key = ctree['columns'][int(col[1:]) - 1]
            if key == 'name':
                state['edit'] = edit_cell(ctree, iid, col, None, cmp_case_done)
            elif key == 'pal':                  # 색 지정 창: 색 계열과, 그 계열에서 VM 1, VM 2, … 가 쓸 색
                r_ = next(x for x in state['cmp_rows'] if x['id'] == iid)
                state['pick'] = pick_colors(root, r_.get('palette', ''), f'{ref_text(iid)}: 비교 리포트의 VM 색 지정',
                                            lambda txt: cmp_case_done(iid, col, txt), allow_default=False)

    def cmp_refresh_metrics(select=None):
        mtree.delete(*mtree.get_children())
        n = 0
        for i, it in enumerate(state['cmp_metrics']):
            n += bool(it.get('on', True))
            mtree.insert('', 'end', iid=str(i), tags=('' if it.get('on', True) else 'off',),
                         values=('☑' if it.get('on', True) else '☐', n if it.get('on', True) else '', it['metric'],
                                 (f'항목 {len(it.get("items") or [])}개' + (f' · 기준선 {", ".join(CMP.normalize(it)["baselines"])}' if CMP.normalize(it)['baselines'] else '')) if it['metric'] == CMP.SUMMARY else
                                 '평균 · 최소 · 최대' if it.get('chart') == 'table' and it['metric'] != CMP.DEG else
                                 CMP.VALUES[it['value']] if it['metric'] not in CMP.JOB_ITEMS else ('잡 평균' if it['metric'] == CMP.TAT else '단계 self 시간' if it['metric'] == CMP.PHASE
                                                                                                else ('기준선 ' + ', '.join(it['baselines']) if it.get('baselines') else '리포트 기준선 전부') if it['metric'] == CMP.DEG else '세트 평균'),
                                 CMP.CHARTS[it['chart']], it.get('vms', '')))
        if select is not None and mtree.exists(str(select)):
            mtree.selection_set(str(select))

    def cmp_metric_add(name=None):
        name = (name if name is not None else cmp_add.get()).strip()
        if not name:
            return
        state['cmp_metrics'].append(dict(CMP.default_item(name), on=True))
        cmp_save_preset()
        cmp_refresh_metrics(len(state['cmp_metrics']) - 1)
        if name == CMP.SUMMARY and not state.get('no_dialog'):
            summary_dialog(len(state['cmp_metrics']) - 1)

    def cmp_metric_del():
        sel = mtree.selection()
        if sel:
            state['cmp_metrics'].pop(int(sel[0]))
            cmp_save_preset()
            cmp_refresh_metrics()

    def cmp_metric_move(d):
        sel = mtree.selection()
        if not sel:
            return
        i = int(sel[0])
        j = i + d
        if 0 <= j < len(state['cmp_metrics']):
            state['cmp_metrics'][i], state['cmp_metrics'][j] = state['cmp_metrics'][j], state['cmp_metrics'][i]
            cmp_save_preset()
            cmp_refresh_metrics(j)

    def cmp_metric_done(iid, col, val):
        key = mtree['columns'][int(col[1:]) - 1]
        it = state['cmp_metrics'][int(iid)]
        if key == 'value' and val in VAL_NAMES:
            it['value'] = VAL_NAMES[val]
            it['chart'] = 'line' if it['value'] == 'series' else ('bar' if it['chart'] == 'line' else it['chart'])
        elif key == 'chart' and val in CHART_NAMES:
            it['chart'] = CHART_NAMES[val]
            it['value'] = 'series' if it['chart'] == 'line' else 'mean' if it['chart'] == 'table' or it['value'] == 'series' else it['value']
        elif key == 'vms':
            it['vms'] = val.strip()
        state['cmp_metrics'][int(iid)] = dict(CMP.normalize(it), on=it.get('on', True))
        cmp_save_preset()
        cmp_refresh_metrics(iid)

    def mtree_click(e):
        if mtree.identify_region(e.x, e.y) == 'cell' and mtree.identify_column(e.x) == '#1':
            iid = mtree.identify_row(e.y)
            if iid:
                it = state['cmp_metrics'][int(iid)]
                it['on'] = not it.get('on', True)
                cmp_save_preset()
                cmp_refresh_metrics(iid)
                return 'break'
        return None

    def mtree_double(e):
        iid, col = mtree.identify_row(e.y), mtree.identify_column(e.x)
        if not iid or not col:
            return
        key = mtree['columns'][int(col[1:]) - 1]
        it = state['cmp_metrics'][int(iid)]
        if it['metric'] == CMP.SUMMARY:
            summary_dialog(int(iid))
            return
        job_item = it['metric'] in CMP.JOB_ITEMS
        if key == 'value' and it['metric'] == CMP.DEG:      # Degradation 항목: 리포트 기준선 가운데 쓸 기준선을 고른다 (모두 풀면 전부)
            rb_ = [b_ for b_ in state['baselines'] if b_['name'] in (state.get('cmp_bases') or [])]
            if not rb_:
                messagebox.showinfo('Degradation', '리포트 기준선을 먼저 고르십시오. (탭 4 위쪽의 [기준선 고르기…])')
                return
            state['pick'] = pick_bases(root, rb_, it.get('baselines') or [], 'Degradation 에 쓸 기준선 (모두 풀면 리포트 기준선 전부)',
                                       lambda names, i_=int(iid): cmp_deg_bases(i_, names))
        elif key == 'value' and not job_item and it['chart'] not in ('table', 'stack'):
            state['edit'] = edit_cell(mtree, iid, col, list(CMP.VALUES.values()), cmp_metric_done)
        elif key == 'chart' and len(CMP.chart_choices(it['metric'])) > 1:
            state['edit'] = edit_cell(mtree, iid, col, [CMP.CHARTS[k] for k in CMP.chart_choices(it['metric'])], cmp_metric_done)
        elif key == 'vms' and it['metric'] != CMP.PHASE:
            state['edit'] = edit_cell(mtree, iid, col, None, cmp_metric_done)

    def cmp_deg_bases(idx, names):
        state['cmp_metrics'][idx] = dict(state['cmp_metrics'][idx], baselines=list(names))
        cmp_save_preset()
        cmp_refresh_metrics(idx)

    def summary_dialog(idx, auto_ok=False):
        """요약 표 설정 창: 넣을 항목과 항목마다의 통계(평균 · 최소 · 최대), 행 · 열 방향, Load · Compute, 기준선(TAT Degradation), 포함할 VM."""
        it = CMP.normalize(state['cmp_metrics'][idx])
        win = tk.Toplevel(root)
        win.title('요약 표 설정')
        win.geometry('820x680')
        win.transient(root)
        win.configure(bg=C['card'])
        f = ttk.Frame(win, padding=12)
        f.pack(fill='both', expand=True)
        ttk.Label(f, text='넣을 항목과 항목마다의 통계', style='Head.TLabel').pack(anchor='w')
        ttk.Label(f, text='TAT 는 TAT 로그, phase 는 phase 로그, 그 밖은 지표(잡 실행 구간 통계). 잡별 값은 TAT · phase 만(잡마다 열 1개). 지표 목록은 [지표 목록 읽기]',
                  style='Hint.TLabel').pack(anchor='w')
        names = [CMP.TAT, CMP.PHASE] + [m for m in dict.fromkeys(state['metric_names'] + [x['metric'] for x in state['cmp_metrics']])
                                        if m not in (CMP.SUMMARY, CMP.TAT, CMP.PHASE, CMP.CONC, CMP.DEG)]
        names += [m for m in it['items'] if m not in names]
        box = ttk.Frame(f)
        box.pack(fill='both', expand=True, pady=(6, 8))
        cv = tk.Canvas(box, bg='#ffffff', highlightthickness=1, highlightbackground=C['line'])
        sb = ttk.Scrollbar(box, orient='vertical', command=cv.yview)
        inner = tk.Frame(cv, bg='#ffffff')
        inner.bind('<Configure>', lambda _e: cv.configure(scrollregion=cv.bbox('all')))
        cv.create_window((0, 0), window=inner, anchor='nw')
        cv.configure(yscrollcommand=sb.set)
        cv.pack(side='left', fill='both', expand=True)
        sb.pack(side='right', fill='y')
        for col_, t_ in enumerate(['넣기', '항목', '평균', '최소', '최대', '잡별 값']):
            tk.Label(inner, text=t_, bg=C['head'], font=(FONT, 10, 'bold'), anchor='w', padx=6, pady=3).grid(row=0, column=col_, sticky='we')
        rowv = {}
        for r_, n_ in enumerate(names, 1):
            on = tk.BooleanVar(value=n_ in it['items'])
            st_ = it['item_stats'].get(n_) or ['mean', 'min', 'max']
            sv = {k: tk.BooleanVar(value=k in st_) for k in list(CMP.STATS) + [CMP.JOB_STAT]}
            ttk.Checkbutton(inner, variable=on).grid(row=r_, column=0, padx=6)
            tk.Label(inner, text=n_, bg='#ffffff', anchor='w', padx=6).grid(row=r_, column=1, sticky='w')
            for c_, k in enumerate(CMP.STATS, 2):
                ttk.Checkbutton(inner, variable=sv[k]).grid(row=r_, column=c_, padx=8)
            if n_ in CMP.JOB_STAT_ITEMS:              # 잡별 값: TAT(잡마다의 elapsed), phase(잡마다의 단계 합계)만
                ttk.Checkbutton(inner, variable=sv[CMP.JOB_STAT]).grid(row=r_, column=5, padx=8)
            rowv[n_] = (on, sv)
        inner.columnconfigure(1, minsize=380)
        o = ttk.Frame(f)
        o.pack(fill='x')
        orient = tk.StringVar(value=it['orient'])
        ttk.Label(o, text='행 · 열').grid(row=0, column=0, sticky='w', pady=3)
        oo = ttk.Frame(o)
        oo.grid(row=0, column=1, sticky='w')
        ttk.Radiobutton(oo, text='행 = 케이스 · VM, 열 = 항목 · 통계', variable=orient, value='case_rows').pack(side='left', padx=(0, 14))
        ttk.Radiobutton(oo, text='행 = 항목 · 통계, 열 = 케이스 · VM (항목이 많을 때)', variable=orient, value='item_rows').pack(side='left')
        split = tk.BooleanVar(value=bool(it.get('phase_split')))
        ttk.Checkbutton(o, text='phase 를 Load 와 Compute 로 나눠서도 넣기', variable=split).grid(row=1, column=1, sticky='w', pady=3)
        ttk.Label(o, text='기준선').grid(row=2, column=0, sticky='w', pady=3)
        bf = ttk.Frame(o)
        bf.grid(row=2, column=1, sticky='w')
        bsel = {'names': list(it.get('baselines') or [])}
        bvar = tk.StringVar(value=names_text(bsel['names']))

        def set_sum_bases(names):
            bsel['names'] = list(names)
            bvar.set(names_text(names))
        ttk.Entry(bf, textvariable=bvar, state='readonly', width=44).pack(side='left')
        ttk.Button(bf, text='기준선 고르기…', command=lambda: state.update(pick=pick_bases(
            win, state['baselines'], bsel['names'], '요약 표 기준선 고르기 (여러 개 가능)', set_sum_bases))).pack(side='left', padx=(4, 0))
        ttk.Label(o, text='탭 2 에 등록한 기준선(여러 개 가능). 고르면 TAT 에 기준선마다 Degradation (%) 열을 넣는다. (기준선 없음) 이면 넣지 않는다',
                  style='Hint.TLabel').grid(row=3, column=1, sticky='w')
        vmv = tk.StringVar(value=it.get('vms', ''))
        ttk.Label(o, text='포함할 VM').grid(row=4, column=0, sticky='w', pady=3)
        ttk.Entry(o, textvariable=vmv, width=30).grid(row=4, column=1, sticky='w')

        def ok():
            items = [n_ for n_ in names if rowv[n_][0].get()]
            ist = {n_: [k for k in list(CMP.STATS) + [CMP.JOB_STAT] if rowv[n_][1][k].get() and (k != CMP.JOB_STAT or n_ in CMP.JOB_STAT_ITEMS)]
                   for n_ in items}
            empty = [n_ for n_ in items if not ist[n_]]
            if not items or empty:
                messagebox.showwarning('요약 표 설정', '항목을 하나 이상 고르고, 고른 항목마다 통계를 하나 이상 고르십시오.'
                                       + (f'\n통계가 없는 항목: {", ".join(empty)}' if empty else ''), parent=win)
                return
            state['cmp_metrics'][idx] = dict(CMP.normalize(dict(it, items=items, item_stats=ist, orient=orient.get(), phase_split=split.get(),
                                                                baselines=list(bsel['names']), baseline=(bsel['names'] or [''])[0], vms=vmv.get().strip())),
                                             on=state['cmp_metrics'][idx].get('on', True))
            cmp_save_preset()
            cmp_refresh_metrics(idx)
            win.destroy()
        b = ttk.Frame(f)
        b.pack(fill='x', pady=(10, 0))
        ttk.Button(b, text='확인', style='Blue.TButton', command=ok).pack(side='right')
        ttk.Button(b, text='취소', command=win.destroy).pack(side='right', padx=6)
        return {'win': win, 'rows': rowv, 'orient': orient, 'split': split, 'base': bvar, 'set_bases': set_sum_bases, 'vms': vmv, 'ok': ok, 'names': names}

    def cmp_load_names():
        if not os.path.isfile(v['cases'].get()) or not os.path.isdir(v['data'].get()):
            messagebox.showwarning('입력', '케이스 정보 파일과 데이터 폴더를 먼저 고르십시오.')
            return
        names_btn.config(state='disabled')
        nb.select(tab4)
        log.insert('end', '── 지표 목록 읽기 시작 (비교 리포트)\n')
        threading.Thread(target=list_worker, args=(v['cases'].get(), v['data'].get(), None, to_gb.get(), to_gbps.get(), 'cmp_metrics'),
                         daemon=True).start()

    def summary_spec(it):
        """넣을 지표 1개 → spec. 요약 표의 기준선 이름은 지금 기준선 프로파일의 값으로 바꿔 넣는다(baseline_obj)."""
        x = {k: v_ for k, v_ in it.items() if k != 'on'}
        if x.get('metric') == CMP.SUMMARY:
            names = CMP.normalize(x)['baselines']
            x['baselines'], x['baseline'] = names, (names[0] if names else '')
            if names:
                x['baseline_objs'] = [base_obj(b) for b in map(base_by_name, names) if b]
                x['baseline_obj'] = x['baseline_objs'][0] if x['baseline_objs'] else None
                x['baseline_missing'] = [n for n in names if not base_by_name(n)]
        return x

    def cmp_spec():
        bs = [base_obj(b) for b in map(base_by_name, state.get('cmp_bases') or []) if b]
        return {'title': cmp_title.get().strip(),
                'cases': [{'id': r['id'], 'name': r['name'], 'palette': r['palette'], 'display': ref_text(r['id'])} for r in cmp_selected()],
                'metrics': [summary_spec(it) for it in state['cmp_metrics'] if it.get('on', True)],
                'baselines': bs, 'baseline': bs[0] if bs else None,
                'baseline_missing': [n for n in state.get('cmp_bases') or [] if not base_by_name(n)],
                'phase_bg': bool(cmp_phase.get() and pcase_id()), 'phase_case': pcase_id(), 'dash_vms': cmp_dash.get().strip(), 'dash_sub': bool(cmp_dash_sub.get()),
                'word': cmp_word.get(), 'html': cmp_html.get()}

    ctree.bind('<Button-1>', ctree_click)
    ctree.bind('<Double-1>', ctree_double)
    mtree.bind('<Button-1>', mtree_click)
    mtree.bind('<Double-1>', mtree_double)
    ttk.Button(lb2, text='위로', width=7, command=lambda: cmp_case_move(-1)).pack(side='left')
    ttk.Button(lb2, text='아래로', width=7, command=lambda: cmp_case_move(1)).pack(side='left', padx=(4, 0))
    ttk.Button(lb2, text='색 계열 자동 지정', command=cmp_auto_colors).pack(side='left', padx=(4, 0))
    # 색 고르기: 탭 3 의 그래프 색 계열과 같은 방식(목록 + 실제 색). 표에서 고른 케이스에 적용한다
    ttk.Label(lb3, text='고른 케이스의 색 계열').pack(side='left', padx=(0, 6))
    cmp_pal_cb = ttk.Combobox(lb3, textvariable=cmp_pal, values=PAL_NAMES, state='readonly', width=16)
    cmp_pal_cb.pack(side='left')
    cmp_pal_cv = tk.Canvas(lb3, width=8 * 30 + 4, height=22, bg=C['card'], highlightthickness=0)
    cmp_pal_cv.pack(side='left', padx=8)

    def cmp_pal_draw(*_):
        cmp_pal_cv.delete('all')
        if cmp_pal.get() in PAL_NAMES:
            for i, col in enumerate(P.palette_colors(P.palette_index(cmp_pal.get()))[:8]):
                cmp_pal_cv.create_rectangle(2 + i * 30, 2, 2 + i * 30 + 25, 20, fill=col, outline=C['mut'])

    def cmp_pal_pick(_e=None):
        sel = ctree.selection()
        cmp_pal_draw()
        if sel and cmp_pal.get() in PAL_NAMES:
            r_ = next((x for x in state['cmp_rows'] if x['id'] == sel[0]), None)
            if r_ is None or pal_family(r_.get('palette')) != cmp_pal.get():        # 계열을 바꿀 때만 넣는다(같은 계열이면 VM 색 지정을 지우지 않는다)
                cmp_case_done(sel[0], '#5', cmp_pal.get())

    def cmp_row_selected(_e=None):
        sel = ctree.selection()
        if sel:
            r = next((x for x in state['cmp_rows'] if x['id'] == sel[0]), None)
            if r and cmp_pal.get() != pal_family(r['palette']):
                cmp_pal.set(pal_family(r['palette']))
            cmp_pal_draw()

    cmp_pal_cb.bind('<<ComboboxSelected>>', cmp_pal_pick)
    ctree.bind('<<TreeviewSelect>>', cmp_row_selected)
    cmp_pal_draw()
    ttk.Button(rb, text='+ 지표 추가', style='Green.TButton', command=cmp_metric_add).pack(side='left', padx=(6, 0))
    names_btn = ttk.Button(rb, text='지표 목록 읽기', command=cmp_load_names)
    names_btn.pack(side='left', padx=(6, 0))
    ttk.Button(rb2, text='삭제', width=7, command=cmp_metric_del).pack(side='left')
    ttk.Button(rb2, text='위로', width=7, command=lambda: cmp_metric_move(-1)).pack(side='left', padx=(4, 0))
    ttk.Button(rb2, text='아래로', width=7, command=lambda: cmp_metric_move(1)).pack(side='left', padx=(4, 0))
    ttk.Label(rb2, text='[지표 목록 읽기] 를 누르면 데이터의 지표 이름이 위 목록에 나온다',
              style='Hint.TLabel').pack(side='left', padx=10)
    for var_ in (cmp_title, cmp_phase, cmp_pcase, cmp_dash, cmp_dash_sub):
        var_.trace_add('write', lambda *_: cmp_save_state())
    for var_ in (cmp_word, cmp_html):
        var_.trace_add('write', lambda *_: cmp_save_preset())

    # ── 탭 5: 생성
    gbar = ttk.Frame(tab4)
    gbar.pack(fill='x', pady=(0, 4))
    ttk.Label(gbar, text='만들 것', style='Head.TLabel').pack(side='left', padx=(0, 10))
    ttk.Checkbutton(gbar, text='케이스 리포트 (탭 1 에서 생성을 체크한 케이스)', variable=gen_case).pack(side='left')
    ttk.Checkbutton(gbar, text='비교 리포트 (탭 4 에서 고른 케이스와 지표)', variable=gen_cmp).pack(side='left', padx=(18, 0))
    run_btn = ttk.Button(gbar, text='리포트 생성', style='Red.TButton')
    run_btn.pack(side='left', padx=(24, 0))
    open_btn = ttk.Button(gbar, text='결과 폴더 열기', state='disabled')
    open_btn.pack(side='left', padx=8)
    ttk.Label(tab4, text='체크한 것만 만든다. 비교 리포트를 체크하지 않으면 탭 4 는 설정하지 않아도 된다. '
                         '[리포트 생성] 을 누르면 체크한 것에 필요한 설정을 검사하고, 빠진 것이 있으면 탭별로 알려 준 뒤 만들지 않는다.',
              style='Hint.TLabel').pack(anchor='w', pady=(0, 6))
    log = scrolledtext.ScrolledText(tab4, height=18, font=(FONT, 9), relief='solid', borderwidth=1)
    log.pack(fill='both', expand=True)
    for var_, key_ in ((gen_case, 'gen_case'), (gen_cmp, 'gen_cmp')):
        var_.trace_add('write', lambda *_a, v_=var_, k_=key_: settings_mod.save({k_: v_.get()}))

    def set_roles(r):
        state['roles'] = r
        role_sum.set(R.summary(r))
        un_chk.config(state='normal' if r else 'disabled')
        pb_opt['save']()

    def list_worker(cases, data, analysis, gb=False, gbps=False, kind='metrics'):
        from .build import list_metrics
        try:
            q.put((kind, list_metrics(cases, data, log=lambda m: q.put(('log', m)), analysis=analysis, to_gb=gb, to_gbps=gbps)))
        except SystemExit as e:
            q.put(('merr', str(e)))
        except Exception as e:  # 화면에 원인을 그대로 보인다
            q.put(('merr', f'{type(e).__name__}: {e}'))

    def open_roles():
        if not os.path.isfile(v['cases'].get()) or not os.path.isdir(v['data'].get()):
            messagebox.showwarning('입력', '케이스 정보 파일과 데이터 폴더를 먼저 고르십시오.')
            return
        role_btn.config(state='disabled')
        nb.select(tab4)
        log.insert('end', '── 지표 목록 읽기 시작\n')
        threading.Thread(target=list_worker, args=(v['cases'].get(), v['data'].get(), CORE_PROFILE if core.get() else None,
                                                   to_gb.get(), to_gbps.get()),
                         daemon=True).start()

    def ask_case(cid, msg):
        """생성 중 케이스 하나가 실패했을 때(작업 스레드에서 부른다): 화면에 창을 띄워 답을 받을 때까지 기다린다.
        반환 True = 이 케이스를 건너뛰고 나머지를 계속 만든다, False = 중단."""
        if state.get('skip_all'):
            return True
        box = {'ev': threading.Event(), 'ans': 'stop'}
        q.put(('ask', (cid, msg, box)))
        box['ev'].wait()
        if box['ans'] == 'all':
            state['skip_all'] = True
        return box['ans'] in ('skip', 'all')

    def case_error_dialog(cid, msg, box):
        """케이스 실패 창: [이 케이스 건너뛰고 계속] [이후 실패도 모두 건너뛰기] [중단]. 창을 닫으면 중단."""
        win = tk.Toplevel(root)
        win.title('케이스를 만들지 못함')
        win.transient(root)
        win.configure(bg=C['card'])
        f = ttk.Frame(win, padding=14)
        f.pack(fill='both', expand=True)
        ttk.Label(f, text=f'케이스 {cid} 를 만들지 못했습니다.', style='Head.TLabel').pack(anchor='w')
        ttk.Label(f, text=msg, wraplength=640, justify='left').pack(anchor='w', pady=(8, 10))
        ttk.Label(f, text='이 케이스를 건너뛰고 나머지 케이스를 계속 만들지, 생성을 중단할지 고르십시오.', style='Hint.TLabel').pack(anchor='w')

        def done(ans):
            if not box['ev'].is_set():
                box['ans'] = ans
                box['ev'].set()
            win.destroy()
        bb = ttk.Frame(f)
        bb.pack(fill='x', pady=(14, 0))
        ttk.Button(bb, text='이 케이스 건너뛰고 계속', style='Green.TButton', command=lambda: done('skip')).pack(side='left')
        ttk.Button(bb, text='이후 실패도 모두 건너뛰기', command=lambda: done('all')).pack(side='left', padx=6)
        ttk.Button(bb, text='중단', style='Red.TButton', command=lambda: done('stop')).pack(side='right')
        win.protocol('WM_DELETE_WINDOW', lambda: done('stop'))
        win.grab_set()
        return {'win': win, 'done': done}

    def worker(kw):
        from .build import run_csv
        try:
            state['skip_all'] = False
            rec = run_csv(log=lambda m: q.put(('log', m)), on_case_error=state.get('on_case_error') or ask_case, **kw)
            q.put(('done', rec))
        except SystemExit as e:
            q.put(('err', str(e)))
        except Exception as e:  # 화면에 원인을 그대로 보인다
            q.put(('err', f'{type(e).__name__}: {e}'))

    def check():
        """[리포트 생성] 을 눌렀을 때의 검사. 체크한 것(케이스 리포트 · 비교 리포트)에 필요한 설정만 본다.
        반환: (run_csv 에 넘길 값 또는 None, 빠진 설정 목록 ['[탭 이름] 내용'], 알림 목록(막지 않음))."""
        miss, warn = [], []
        do_case, do_cmp = gen_case.get(), gen_cmp.get()
        if not do_case and not do_cmp:
            miss.append('[탭 5 생성] 케이스 리포트와 비교 리포트 가운데 하나 이상을 체크하십시오.')
        if not os.path.isfile(v['cases'].get()):
            miss.append('[입력] 케이스 정보 파일(CSV 또는 엑셀)을 고르십시오.')
        if not os.path.isdir(v['data'].get()):
            miss.append('[입력] 데이터 폴더를 고르십시오.')
        if os.path.isfile(v['cases'].get()) and not state['cases'] and not load_cases(show_error=False):
            miss.append('[탭 1 테스트 케이스] 케이스 정보 파일을 읽지 못했습니다. [다시 불러오기] 를 눌러 오류를 확인하십시오.')
        width = None
        try:
            width = float(width_var.get())
        except ValueError:
            miss.append('[탭 3 케이스 리포트 옵션] 그래프 폭은 숫자(cm)로 적으십시오. 예: 16.5')
        only, bases = [], {}
        if do_case and state['cases']:
            only = [c_['id'] for c_ in state['cases'] if state['rows'][c_['id']]['gen']]
            if not only:
                miss.append('[탭 1 테스트 케이스] 생성할 케이스를 하나 이상 체크하십시오.')
            for cid in only:
                names = row_bases(state['rows'][cid])
                if not names:
                    warn.append(f'{cid}: 기준선 없음 (Degradation 을 적지 않음)')
                for name in names:               # 고른 기준선마다 검사
                    b = base_by_name(name)
                    if not b:
                        miss.append(f'[탭 1 테스트 케이스] {cid}: 기준선 "{name}" 이 지금 기준선 프로파일({pb_base["var"].get()})에 없습니다. 기준선을 다시 고르십시오.')
                    elif BD.problems(b):
                        miss.append(f'[탭 2 기준선] 기준선 {b["name"]}: ' + ' '.join(BD.problems(b)) + f' ({cid} 에서 사용)')
                    elif not str(b.get('tat', '')).strip() and not BD.has_data(b):
                        miss.append(f'[탭 2 기준선] 기준선 {b["name"]} 의 TAT 또는 대표 케이스 데이터(데이터 경로 · 호스트 이름 · 잡 시작 시각)를 적으십시오. ({cid} 에서 사용)')
            miss[:] = list(dict.fromkeys(miss))
        refs = {}
        for cid in only:
            k = state['rows'][cid].get('ref', '')
            if not k:
                continue
            if (SM.is_prior(k) and not any(p_['key'] == k for p_ in state['priors'])) or (BD.is_baseline(k) and k not in base_ids()) \
                    or (not SM.is_prior(k) and not BD.is_baseline(k) and k not in state['rows']):
                miss.append(f'[탭 1 테스트 케이스] {cid}: 비교 기준 케이스 {ref_text(k)} 를 찾을 수 없습니다. 이전 결과 폴더를 확인하거나 다시 고르십시오.')
            else:
                refs[cid] = k
        for c_ in state['cases']:
            bl = [dict(b, value=BD.typed_tat(b) or 0) for b in map(base_by_name, row_bases(state['rows'][c_['id']]))
                  if b and (str(b.get('tat', '')).strip() or BD.has_data(b))]
            if bl:
                bases[c_['id']] = bl
        spec = None
        if do_cmp:
            spec = cmp_spec()
            if not state['cases']:
                miss.append('[탭 4 비교 리포트] 케이스 정보 파일을 먼저 불러오십시오.')
            for n_ in spec.pop('baseline_missing', []):
                miss.append(f'[탭 4 비교 리포트] 리포트 기준선 "{n_}" 이 지금 기준선 프로파일({pb_base["var"].get()})에 없습니다. 리포트 기준선을 다시 고르십시오.')
            for x in spec['metrics']:
                for n_ in x.pop('baseline_missing', []):
                    miss.append(f'[탭 4 비교 리포트] 요약 표의 기준선 "{n_}" 이 지금 기준선 프로파일({pb_base["var"].get()})에 없습니다. 요약 표 설정에서 다시 고르십시오.')
                for bo in x.get('baseline_objs') or []:
                    if not float(bo['value'] or 0) and not bo.get('has_data'):
                        miss.append(f'[탭 2 기준선] 기준선 {bo["name"]} 의 TAT 가 비어 있습니다. (요약 표에서 사용)')
            miss += ['[탭 4 비교 리포트] ' + m for m in CMP.validate(spec, ([c_['id'] for c_ in state['cases']] + [p_['key'] for p_ in state['priors']] + base_ids())
                                                                    if state['cases'] else None)]
            if not spec['title']:
                spec['title'] = os.path.splitext(os.path.basename(v['cases'].get()))[0] + ' 비교'
            if spec['phase_bg'] and spec['phase_case'] not in [c['id'] for c in spec['cases']]:
                warn.append(f'비교 리포트: phase 배경의 기준 케이스 {spec["phase_case"] or "(없음)"} 가 비교할 케이스에 없어 배경을 그리지 않음')
                spec['phase_bg'] = False
        if miss:
            return None, miss, warn
        kw = dict(cases_csv=v['cases'].get(), data_dir=v['data'].get(), out_dir=v['out'].get() or None,
                  title=v['title'].get() or None, analysis=CORE_PROFILE if core.get() else None, split_dir=v['split'].get() or None,
                  roles=dict(state['roles']) or None, include_unassigned=include_un.get(),
                  palette=pal_var.get(), chart_width_cm=width, selection=v['selection'].get() or None,
                  to_gb=to_gb.get(), to_gbps=to_gbps.get(), end_ref_vms=end_refs.get().strip(),
                  only=only, case_desc={cid: r['label'] for cid, r in state['rows'].items()}, case_baselines=bases,
                  case_roles={cid: r.get('roles', '') for cid, r in state['rows'].items()},
                  case_colors={cid: r['colors'] for cid, r in state['rows'].items() if r.get('colors')},
                  case_vms={c_['id']: state['rows'][c_['id']]['vms'] for c_ in state['cases']      # 화면에서 고친 케이스만 (그대로면 파일의 VM 열 규칙)
                            if state['rows'][c_['id']]['vms'] and state['rows'][c_['id']]['vms'] != (c_.get('vms') or '')},
                  case_ends={cid: r['end'] for cid, r in state['rows'].items() if r.get('end')},
                  vm_filter=vm_inc.get().strip() or None, make_docs=do_case, make_html=html_var.get(), compare=spec,
                  case_refs=refs, prior_dirs=[x.strip() for x in v['prev'].get().split(';') if x.strip()],
                  baselines=[dict(b_) for b_ in state['baselines']])
        return kw, [], warn

    def run_args():
        """(run_csv 에 넘길 값, 빠진 설정 글). 창 없이 시험할 때 쓴다."""
        kw, miss, _ = check()
        return kw, '\n'.join(miss)

    def start():
        kw, miss, warn = check()
        nb.select(tab4)
        if kw is None:
            text = '빠진 설정이 있어 만들지 않았습니다.\n\n' + '\n'.join(miss)
            log.insert('end', '── ' + text.replace('\n\n', '\n') + '\n── 설정을 고친 뒤 [리포트 생성] 을 다시 누르십시오\n')
            log.see('end')
            messagebox.showwarning('빠진 설정', text + '\n\n설정을 고친 뒤 [리포트 생성] 을 다시 누르십시오.')
            return
        run_btn.config(state='disabled')
        what = ([f'케이스 리포트 {len(kw["only"])}건' + (' + HTML' if kw['make_html'] else '')] if kw['make_docs'] else []) \
            + ([f'비교 리포트 (케이스 {len(kw["compare"]["cases"])}건 · 지표 {len(kw["compare"]["metrics"])}개)'] if kw['compare'] else [])
        log.insert('end', f'── 시작: {kw["cases_csv"]}\n── 만들 것: {" · ".join(what)}\n'
                          f'── 기준선 프로파일 {pb_base["var"].get()} · 옵션 프로파일 {pb_opt["var"].get()}'
                          + (f' · 비교 리포트 양식 {pb_cmp["var"].get()}' if kw['compare'] else '') + '\n'
                          + ''.join(f'── 알림: {w}\n' for w in warn))
        threading.Thread(target=worker, args=(kw,), daemon=True).start()

    def poll():
        while not q.empty():
            kind, val = q.get()
            if kind == 'log':
                log.insert('end', val + '\n')
            elif kind == 'ask':
                log.insert('end', f'── 케이스 {val[0]} 실패: {val[1]}\n')
                log.see('end')
                state['case_dialog'] = case_error_dialog(*val)
            elif kind == 'done':
                last['dir'] = val.get('outdir') or (os.path.dirname(val['outputs'][0]) if val.get('outputs') else '')
                open_btn.config(state='normal')
                run_btn.config(state='normal')
                sk = val.get('skipped') or []
                log.insert('end', '── 완료' + (f' (건너뛴 케이스 {len(sk)}건: {", ".join(x[0] for x in sk)})' if sk else '') + '\n')
                if sk:
                    messagebox.showwarning('건너뛴 케이스', f'건너뛴 케이스 {len(sk)}건은 만들지 않았습니다.\n\n' + '\n\n'.join(x[1] for x in sk))
            elif kind == 'metrics':
                role_btn.config(state='normal')
                if val:
                    log.insert('end', f'── 지표 {len(val)}개를 읽었습니다\n')
                    role_editor(root, val, state['roles'], set_roles)
                else:
                    messagebox.showwarning('지표 역할', '케이스에 해당하는 데이터 파일에서 지표를 찾지 못했습니다.')
            elif kind == 'cmp_metrics':
                names_btn.config(state='normal')
                state['metric_names'] = list(val or [])
                cmp_add_cb.config(values=[CMP.SUMMARY] + list(CMP.JOB_ITEMS) + state['metric_names'])
                log.insert('end', f'── 지표 {len(state["metric_names"])}개를 읽었습니다. 탭 4 의 넣을 지표 목록에서 고를 수 있습니다\n')
                nb.select(tabc)
            elif kind == 'merr':
                role_btn.config(state='normal')
                names_btn.config(state='normal')
                log.insert('end', f'── 지표 목록 읽기 실패: {val}\n')
                messagebox.showerror('지표 목록', val)
            else:
                run_btn.config(state='normal')
                log.insert('end', f'── 실패: {val}\n')
                messagebox.showerror('실패', val)
            log.see('end')
        root.after(200, poll)

    def open_dir():
        d = last.get('dir')
        if not d:
            return
        if sys.platform.startswith('win'):
            os.startfile(d)
        elif sys.platform == 'darwin':
            subprocess.run(['open', d])
        else:
            subprocess.run(['xdg-open', d])

    hooks.update(refresh_cases=refresh_cases, cmp_sync=cmp_sync)
    run_btn.config(command=start)
    open_btn.config(command=open_dir)
    role_btn.config(command=open_roles)
    pb_base['load_current']()                 # 저장된 묶음 값을 화면에 넣는다
    pb_opt['load_current']()
    pb_cmp['load_current']()
    if os.path.isfile(v['cases'].get()):
        load_cases(show_error=False)
    root.after(200, poll)
    return {'v': v, 'log': log, 'core': core, 'include_un': include_un, 'role_sum': role_sum, 'state': state, 'start': start,
            'open_roles': open_roles, 'set_roles': set_roles, 'run_btn': run_btn, 'role_btn': role_btn, 'un_chk': un_chk,
            'pal_var': pal_var, 'width_var': width_var, 'to_gb': to_gb, 'to_gbps': to_gbps, 'end_refs': end_refs, 'vm_inc': vm_inc,
            'html_var': html_var, 'gen_case': gen_case, 'gen_cmp': gen_cmp,
            'nb': nb, 'tabs': (tab1, tab2, tab3, tabc, tab4), 'tree': tree, 'btree': btree, 'ctree': ctree, 'mtree': mtree, 'bulk_var': bulk_var, 'set_bulk_bases': set_bulk_bases, 'set_cmp_bases': set_cmp_bases,
            'load_cases': load_cases, 'set_gen': set_gen, 'apply_base': apply_base, 'apply_vms': apply_vms, 'apply_roles': apply_roles, 'role_var': role_var, 'apply_colors': apply_colors, 'vmf_var': vmf_var, 'cell_done': cell_done,
            'base_add': base_add, 'base_done': base_done, 'base_del': base_del, 'run_args': run_args, 'check': check,
            'refresh_cases': refresh_cases, 'count_var': count_var, 'apply_ref': apply_ref, 'ref_bulk': ref_bulk, 'ref_choices': ref_choices, 'pb_base': pb_base, 'pb_opt': pb_opt, 'pb_cmp': pb_cmp,
            'cmp': {'pal': cmp_pal, 'pal_pick': cmp_pal_pick, 'title': cmp_title, 'base': cmp_base, 'phase': cmp_phase, 'pcase': cmp_pcase, 'dash': cmp_dash, 'dash_sub': cmp_dash_sub, 'word': cmp_word, 'html': cmp_html,
                    'toggle': cmp_toggle, 'case_done': cmp_case_done, 'case_move': cmp_case_move, 'auto_colors': cmp_auto_colors,
                    'metric_add': cmp_metric_add, 'metric_del': cmp_metric_del, 'metric_move': cmp_metric_move,
                    'metric_done': cmp_metric_done, 'spec': cmp_spec, 'sync': cmp_sync, 'summary_dialog': summary_dialog, 'deg_bases': cmp_deg_bases},
            'ask_case': ask_case, 'case_error_dialog': case_error_dialog}


def main():
    root = tk.Tk()
    build(root)
    root.mainloop()
