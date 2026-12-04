# -*- coding: utf-8 -*-
"""사용자 결정 시험. DEVELOPER.md 0절의 결정마다 그 결정이 지켜지는지 본다.

결정된 기능이 빠지거나 동작이 바뀌면 여기서 실패한다(2026-11-20 사용자 지적 "왜 이렇게 마음대로 기능을 뺴는 현상이 생기는거야?"
에 따른 재발 방지). 실패하면 코드를 고치기 전에 사용자에게 묻는다. 사용자가 결정을 바꿨으면 DEVELOPER.md 0절과 이 시험을 함께 고친다.
시험 이름의 dNN 은 0절의 번호다."""
import datetime as dt
import os
import sys
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)

import tcgen_core as core          # noqa: E402
import test_seq as S               # noqa: E402  (같은 입력 도우미: 명령 목록, 케이스, 설정, 생성)

GP = lambda esx="esx01": [S.vm(esx + "ev01", "job_a", ["guest_perf"])]       # 중지 명령이 있는 VM 모니터링


def lines(res, kind):
    return [x for x in res["plan"].split("\n") if x.startswith(kind + " ")]


def ep(*a):
    return int(time.mktime(dt.datetime(*a).timetuple()))


class MonitoringDecisions(unittest.TestCase):
    """2026-11-09 의 모니터링 결정(업무기록 W-20261109-06, -08, -09)."""

    def test_d01_monitoring_starts_five_minutes_before_the_job(self):
        """"모니터링은 잡보다 5분 먼저 시작 해줘" """
        self.assertEqual(core.DEFAULT_SETTINGS["mon_lead_min"], 5)
        res = S.gen([S.case("a1", seq_start="18:00", vms=GP())])
        self.assertIn("SET MON_LEAD_MIN 5", res["plan"])
        self.assertIn("   모니터링 (잡 시작 5분 전에 시작):", res["plan_view"])

    def test_d02_auto_stop_is_ten_minutes_before_the_next_test(self):
        """"다음테스트 시작하기 10분전에 설정한 모든 모니터링 종료하도록 만들어줘": 자동 중지는 다음 케이스 잡 시작 10분 전이고
        그 케이스의 VM 모니터링과 ESX 모니터링에 같이 쓴다. 다음 케이스가 설정 변경 케이스여도 같다."""
        self.assertEqual(core.DEFAULT_SETTINGS["stop_lead_min"], 10)
        cases = [S.case("a1", seq_start="18:00", vms=GP(), esx_monitors=["host_mon"]),
                 S.case("a2", seq_start="+8", esx_profiles=["numa0"])]
        res = S.gen(cases)
        self.assertEqual(res["errors"], [])
        self.assertIn("MSTOP 001 %d 2026-11-17 01:50" % ep(2026, 11, 17, 1, 50), lines(res, "MSTOP"))
        self.assertTrue(any(x.startswith("MX 001 ") for x in res["plan"].split("\n")), "VM 모니터링 중지 줄")
        self.assertTrue(any(x.startswith("EMX 001 ") for x in res["plan"].split("\n")), "ESX 모니터링 중지 줄")
        self.assertIn("SEG 002 1", res["plan"], "다음 케이스는 설정 변경 케이스")

    def test_d03_each_case_chooses_auto_manual_or_none(self):
        """"중지 없음 옵션도있어야됨", "모니터링 중지시점은 중지 하지 않는 옵션도있어야됨" 와 2026-11-09 의 화면 설계(자동, 시각 직접
        입력, 중지 없음)."""
        nxt = S.case("a2", seq_start="+8")
        none = S.gen([S.case("a1", seq_start="18:00", vms=GP(), stop_mode="none"), nxt])
        self.assertEqual((none["errors"], lines(none, "MSTOP")), ([], []), "중지 없음: 중지 줄 없음")
        self.assertEqual(lines(none, "NOSTOP"), ["NOSTOP 001 none"], "중지 없음: 다음 실행이 중지하지 않도록 tcrun 에 알림(D37)")
        self.assertIn("   모니터링 중지: 중지 없음(모니터링 중지 칸에서 고름)", none["plan_view"])
        man = S.gen([S.case("a1", seq_start="18:00", vms=GP(), stop_mode="manual", stop_time="2026-11-16 21:30:00"), nxt])
        self.assertEqual(man["errors"], [])
        self.assertEqual(lines(man, "MSTOP"), ["MSTOP 001 %d 2026-11-16 21:30" % ep(2026, 11, 16, 21, 30)], "직접 입력: 적은 시각")
        self.assertIn("   모니터링 중지 (11-16 21:30 직접 입력):", man["plan_view"])
        bad = S.gen([S.case("a1", seq_start="18:00", vms=GP(), stop_mode="manual", stop_time="soon"), nxt])
        self.assertEqual(len(bad["errors"]), 1)
        self.assertIn("모니터링 중지 칸의 시각을 고칠 것", bad["errors"][0])
        early = S.gen([S.case("a1", seq_start="18:00", vms=GP(), stop_mode="manual", stop_time="2026-11-16 17:00:00"), nxt])
        self.assertIn("모니터링 중지 칸의 시각을 잡 시작 11-16 18:00 뒤로 고칠 것", early["errors"][0])

    def test_d03_tab4_has_the_stop_column(self):
        """탭 4 의 순서 실행 화면에 모니터링 중지 칸이 있다(v2.12 ~ v2.14 에서 빠졌던 칸). 화면은 gui_smoke.py 가 본다."""
        with open(os.path.join(os.path.dirname(HERE), "tcgen_app.py"), encoding="utf-8") as f:
            src = f.read()
        self.assertIn('dict(key="mon_stop", title="모니터링 중지"', src)
        seq_hide = src.split("SEQ_HIDE = ", 1)[1].split("\n", 1)[0]
        self.assertNotIn('"mon_stop"', seq_hide, "순서 실행에서 숨기는 열에 모니터링 중지가 없어야 함")
        self.assertIn('text="모니터링 중지"', src.split("self.f_seq = ttk.Frame", 1)[1].split("self.row_seq", 1)[0],
                      "설정 영역(잡 시작 기준 줄)에 모니터링 중지 N분 전 칸")


class RunDecisions(unittest.TestCase):
    """2026-11-16 ~ 11-18 의 진행 결정."""

    def test_d12_job_starts_are_five_minutes_apart(self):
        """"모든 잡들은 분단위로 다른시각에 시작되어야하거든? 겹치면 안됨" (W-20261116-16)"""
        self.assertEqual(core.DEFAULT_SETTINGS["seq_start_spacing_min"], 5)
        res = S.gen([S.case("a1", seq_start="18:00"), S.case("b1", esx="esx02", seq_start="18:03")])
        self.assertTrue(res["errors"] and "5분 이상 떨어져 있지 않음" in res["errors"][0], res["errors"])

    def test_d22_start_time_is_used_as_written(self):
        """"시작시간이정의가되어있으면 잡 등록은 시작시간으로 해야해 임의로 바꾸면 안됨" (W-20261118-08 (3))"""
        res = S.gen([S.case("a1", seq_start="2026-11-16 18:07:00")])
        self.assertEqual(lines(res, "START"), ["START 001 %d 2026-11-16 18:07" % ep(2026, 11, 16, 18, 7)])

    def test_d23_plus_interval_counts_from_the_row_above(self):
        """"그냥 헤깔리니까 바로 윗줄로할래" (W-20261118-08 (4)): ESX 호스트가 달라도 바로 윗줄 기준"""
        res = S.gen([S.case("a1", seq_start="18:00"), S.case("b1", esx="esx02", seq_start="+1:30"), S.case("a2", seq_start="+2")])
        self.assertEqual([x.split(" ", 3)[3] for x in lines(res, "START")], ["2026-11-16 18:00", "2026-11-16 19:30", "2026-11-16 21:30"])

    def test_d25_settings_change_is_thirty_minutes_before(self):
        """"60분전에 설정 적용이 아니고 30분으로 바꿔줘" (W-20261118-08 (6))"""
        self.assertEqual(core.DEFAULT_SETTINGS["seq_prep_lead_min"], 30)

    def test_d26_config_snapshot_is_ten_minutes_before(self):
        """"config 스냅샷은 잡 시작전 10분에 해줘 모든 케이스에 대해" (W-20261118-08 (7))"""
        self.assertEqual(core.DEFAULT_SETTINGS["seq_snap_lead_min"], 10)

    def test_d34_s_block_lists_the_cases_for_the_check(self):
        """"생성기 점프 VM 에 복사 붙여넣기 하면 테스트케이스 이름, 호스트 혹은 VM 명, 시작 시간, 실행 명령어 모니터링 목록
        리스트업되고 확인한 다음 실행되도록하고싶어 확인작업필수" (2026-11-20): plan 의 LIST 줄. 묻고 답을 받는 것은 test_tcrun 의
        ConfirmTests 와 test_seq_blocks_shell 이 본다."""
        res = S.gen([S.case("a1", seq_start="18:00", vms=GP(), esx_monitors=["host_mon"]),
                     S.case("b1", esx="", seq_start="20:00", vms=[S.vm("bm01", "job_a")])])
        got = [x[5:] for x in lines(res, "LIST")]
        for want in ("case 1/2  a1   job start 2026-11-16 18:00", "  vm esx01ev01",
                     "    job: /home/tester/bench/run_a.sh >> /home/tester/log/run_a-${TC_HOST}-${TC_START}.log 2>&1",
                     "    monitoring guest_perf: /home/tester/mon/start_mon.sh >> /home/tester/log/mon-${TC_HOST}-${TC_START}.log",
                     "  ESX host esx01", "---- no ESX host: 1 case", "case 2/2  b1   job start 2026-11-16 20:00", "  vm bm01"):
            self.assertIn(want, got)
        with open(os.path.join(os.path.dirname(HERE), "jump", "tcrun.sh"), encoding="ascii") as f:
            sh = f.read()
        self.assertIn("confirm_start", sh.split("cmd_start() {", 1)[1].split("\n}\n", 1)[0], "tcrun start 가 묻는다")

    def test_d35_vm_names_are_green(self):
        """"출력물에서 VM 명은 그린색이나 노란색으로 표기되도록" (2026-11-20): tcrun 의 vm_color. 색은 test_tcrun 이 본다."""
        with open(os.path.join(os.path.dirname(HERE), "jump", "tcrun.sh"), encoding="ascii") as f:
            sh = f.read()
        self.assertIn("[1;32m", sh)



class StopDecisions(unittest.TestCase):
    """2026-11-20 의 stop 결정(업무기록 W-20261120-12)."""

    def test_d36_stop_does_the_work_of_cancel_and_removes_the_run(self):
        """"Stop으로 멈추고 cancle작업까지 둘다 허고 cancle 없애줘", "삭제하면 trunk status에 없어져야지": tcrun stop 이 진행을
        끝내고 줄을 지우고 모니터링을 중지한 뒤 실행 기록을 지운다. tcrun cancel 은 없다. 동작은 test_tcrun 의 StopTests 가 본다."""
        root = os.path.dirname(HERE)
        with open(os.path.join(root, "jump", "tcrun.sh"), encoding="ascii") as f:
            sh = f.read()
        stop = sh.split("cmd_stop() {", 1)[1].split("\n}\n", 1)[0]
        for name in ("stop_chain", "forget_chain", "forget_run"):
            self.assertIn(name, stop, "tcrun stop 이 %s 를 부른다" % name)
        self.assertIn("close_case", sh.split("stop_chain() {", 1)[1].split("\n}\n", 1)[0], "줄 삭제와 모니터링 중지")
        self.assertNotIn("cmd_cancel", sh)
        self.assertIn('cancel) say "tcrun $TCRUN_VERSION has no cancel', sh)
        self.assertNotIn("cancel [esx]", sh)
        res = S.gen([S.case("a1", seq_start="18:00", vms=GP())])
        self.assertNotIn("cancel", res["plan_view"])
        self.assertIn("중지 sh ~/.tcgen/tcrun stop (진행을 끝내고 등록한 crontab 줄을 지우고 시작된 모니터링을 중지함)", res["plan_view"])
        with open(os.path.join(root, "tcgen_app.py"), encoding="utf-8") as f:
            self.assertNotIn("tcrun cancel", f.read())

    def test_d37_no_stop_keeps_the_monitoring_until_tcrun_stop(self):
        """"연속된 잡에서 모니터링 지속할때는 굳이 안끄려고 대신 vm 종료하는경유에는 꺼지겠지 자연스럽게 꺼질거니까 괜찮은데 알림으로
        알려쥬는 형탸라면 좋아 알려만주고 넘어가도록", "Stop해서 끄면 모니터링도꺼줘" (2026-11-23): 중지 없음 케이스의 모니터링은
        같은 ESX 호스트의 다음 실행이 줄을 지울 때 중지하지 않고 알림(NOTE)만 남긴다. tcrun stop 은 중지한다. 동작은 test_tcrun 의
        MonitoringTests 가 본다."""
        res = S.gen([S.case("a1", seq_start="18:00", vms=GP(), stop_mode="none"), S.case("a2", seq_start="+8")])
        self.assertEqual(lines(res, "NOSTOP"), ["NOSTOP 001 none"])
        auto = S.gen([S.case("a1", seq_start="18:00", vms=GP()), S.case("a2", seq_start="+8")])
        self.assertEqual(lines(auto, "NOSTOP"), [], "자동은 NOSTOP 줄이 없음")
        with open(os.path.join(os.path.dirname(HERE), "jump", "tcrun.sh"), encoding="ascii") as f:
            sh = f.read()
        close = sh.split("close_case() {", 1)[1].split("\n}\n", 1)[0]
        self.assertIn('[ -n "$CC_KEEPMON" ] && has NOSTOP', close, "다음 실행(CC_KEEPMON)은 NOSTOP 케이스의 모니터링을 중지하지 않음")
        self.assertIn("CC_KEEPMON=1", sh.split("close_open() {", 1)[1].split("\n}\n", 1)[0])
        chain = sh.split("stop_chain() {", 1)[1].split("\n}\n", 1)[0]
        self.assertIn("CC_KEEPMON=", chain)
        self.assertIn("monleft", chain, "tcrun stop 은 남겨 둔 모니터링을 중지함")


class CatDecisions(unittest.TestCase):
    """2026-11-23 의 CAT 결정(v2.17). 동작은 test_tcrun 의 CatTests, CatOpsTests 와 test_seq 의 CatTests 가 본다."""

    HOSTS = "esx01 w=15 numa=2 sockets=2 cpu=Intel default=0x7fff,0x1fff,0x1fff vm=0/0"

    def cat_case(self, name, cat, roles=("PVM", "SVM"), **kw):
        vms = []
        for k, role in enumerate(roles, 1):
            v = S.vm("esx01ev%02d" % k, "job_a")
            v["cat_role"] = role or ""
            vms.append(v)
        c = S.case(name, vms=vms, **kw)
        c["cat"] = cat
        return c

    def sh(self):
        with open(os.path.join(os.path.dirname(HERE), "jump", "tcrun.sh"), encoding="ascii") as f:
            return f.read()

    def test_d38_profile_name_holds_the_total_ways_of_the_host(self):
        """"프로파일명에 전체way 를 지정해서 적용할까? ... 프로파일명에 전체way 수 도 포함 하자", "우리 h 도 있었지 포함해서 반영":
        이름은 catw<전체 way>p<PVM>s<SVM>[h<n>|e<n>]. 호스트의 way 수와 다르면 생성기가 막고, tcrun 은 바꾸지 않는다."""
        self.assertEqual(core.cat_profile("catw15p15s1h1")[0]["w"], 15)
        self.assertIsNone(core.cat_profile("catp12s1")[0], "way 수가 없는 예전 이름은 받지 않음")
        res = S.gen([self.cat_case("a1", "catw16p15s1", seq_start="18:00")], st=S.settings(cat_hosts=self.HOSTS))
        self.assertTrue(any("16 way 용인데" in e for e in res["errors"]), res["errors"])
        with open(os.path.join(os.path.dirname(HERE), "jump", "tcgen_apply.py"), encoding="ascii") as f:
            self.assertIn("the host has %d L3 ways, the profile is for %d ways: nothing was changed", f.read())

    def test_d39_amd_is_a_warning_only(self):
        """"AMD 막지말고 경고만": AMD 호스트는 오류가 아니라 경고."""
        res = S.gen([self.cat_case("a1", "catw15p15s1", seq_start="18:00")], st=S.settings(cat_hosts="esx01 w=15 cpu=AMD"))
        self.assertEqual(res["errors"], [])
        self.assertTrue(any("AMD CPU" in w for w in res["warnings"]))

    def test_d40_default_uses_the_values_that_the_user_read(self):
        """"cat 을 옵션에서 미적용하면 cat 설정 디폴트로 가게 해저", "이건 너무 위험해 처음일지아닐지 알수가없음 내가
        확인명령어돌리는걸로해여해": 미적용은 [CAT 호스트 정보] 에 사용자가 확인 블록으로 읽어 적은 원복값으로 되돌린다. tcrun 은
        원래 값을 스스로 저장하지 않는다. 확인 블록과 원복 블록은 생성기에서 복사한다."""
        res = S.gen([self.cat_case("a1", "미적용", roles=(None,), seq_start="18:00")], st=S.settings(cat_hosts=self.HOSTS))
        self.assertEqual(lines(res, "CAT"), ["CAT 001 default 15 0x7fff 0x1fff 0x1fff"])
        # 원복값이 없으면(v2.18) 오류가 아니라 되돌리지 않는다. 구성 스냅샷이 상태를 기록한다(D44)
        res = S.gen([self.cat_case("a1", "미적용", roles=(None,), seq_start="18:00")], st=S.settings(cat_hosts=""))
        self.assertEqual((res["errors"], lines(res, "CAT")), ([], []))
        sh = self.sh()
        self.assertNotIn("cat.orig", sh, "tcrun 이 원래 값을 저장하는 파일을 만들지 않음")
        self.assertIn("for tcgen (CAT host info):", core.cat_check_block())
        with open(os.path.join(os.path.dirname(HERE), "tcgen_app.py"), encoding="utf-8") as f:
            app = f.read()
        self.assertIn('text="확인 블록 복사"', app)
        self.assertIn('text="원복 블록 복사"', app)

    def test_d44_empty_cat_is_none_and_is_checked_first(self):
        """"빈칸 미적용을 합쳐줘", "미적용일 때 먼저 적용 조건확인하고 적용돼있으면 미적용으로 에약값 까지 돌려야지", "실험기록에 cat 조건이
        없으면 profile none 으로 표기 및 확인시각 업데이트", "VM을 완전히 껐다가 켰고 cat 미적용이면 ... 재부팅으로 인한 cat 적용 해제인데"
        (2026-11-26, 2026-12-01): 빈 CAT 칸 = 미적용. 원복값이 있으면 default 줄을 만들고 tcrun 은 예약 해제(unreserve)까지 한다.
        VM 을 다시 켜도 이전 CAT 번호를 다시 주지 않는다. 미적용은 Profile none 과 확인 시각을 기록한다."""
        res = S.gen([self.cat_case("a1", "", roles=(None,), seq_start="18:00")], st=S.settings(cat_hosts=self.HOSTS))
        self.assertEqual(lines(res, "CAT"), ["CAT 001 default 15 0x7fff 0x1fff 0x1fff"], "빈 칸도 미적용")
        for old in ("변경 안 함", "default", "-"):
            self.assertEqual(core.cat_value(old), "", "이전 판의 '%s' 도 미적용으로 읽음" % old)
        self.assertEqual(core.cat_label(""), "미적용")
        sh = self.sh()
        self.assertIn('if [ "$(say "$MC_L" | cut -d\' \' -f1)" = default ]; then say "unreserve"', sh)
        self.assertNotIn("cat_keep", sh, "VM 을 다시 켜도 번호를 다시 주지 않음")
        self.assertIn("SR_PROF=none; SR_AT=$(kst_stamp)", sh, "미적용은 Profile none, Applied At = 확인 시각")
        with open(os.path.join(os.path.dirname(HERE), "jump", "tcgen_apply.py"), encoding="ascii") as f:
            self.assertIn('ok, why = vsi_set(path, 0)', f.read(), "예약 해제")

    def test_d41_snapshot_collects_cat_and_writes_it_like_new_configsnapshot(self):
        """"생성기에서 테스트 케이스 돌리기전 1,2,3 도 수집해주고 우리 new-configsnapshot 구조 따라서 Ops 에 수집하도록 만들어줘 VM별로
        cat 적용": 구성 스냅샷이 모든 케이스에서 L3 way 수, closID 마스크, VM 의 rmID/closID 를 읽고, Operations 에는
        Custom Configuration|CAT|<이름> 으로 기록한다(호스트와 VM)."""
        sh = self.sh()
        snap = sh.split("snapshot() {        # snapshot:", 1)[1].split("\n}\n", 1)[0]
        self.assertIn('say "cat"', snap, "스냅샷이 CAT 상태를 읽음")
        self.assertIn("snap_cat_rows", snap)
        ops = sh.split("ops_cat() {", 1)[1].split("\n}\n", 1)[0]
        self.assertIn('"Custom Configuration|CAT"', ops)
        self.assertIn("ops_find VirtualMachine", ops, "VM 객체에도 기록")
        rows = sh.split("snap_cat_rows() {", 1)[1].split("\n}\n", 1)[0]
        for name in ("Profile", "Masks", "LLC Instances", "Tagging", "Applied At"):
            self.assertIn('"%s\\t"' % name, rows, "New-ConfigSnapshot 이 읽는 이름 %s" % name)

    def test_d42_cat_screen_with_roles_numa_and_a_diagram(self):
        """"UI로 쉽게 적용할 수 있게해주고 다이어그램이나 이미지로 적용 확인 하는 이미지도 보여줬으면 해 그리고 VM이 2개 이상일 수 있음
        여러개여도 저장되도록", "이미지로 적용 예시 보여쥬는건 수동으로입력하고 시뮬레이션만 해도 좋아": 탭 4 의 CAT 칸이 CAT 창을 열고,
        창에서 VM 마다 역할과 NUMA 노드, 호스트 NUMA 노드 수를 적으면 노드마다 그림을 그린다. 역할을 정한 VM 이 여러 대여도 모두 plan 에 들어간다."""
        with open(os.path.join(os.path.dirname(HERE), "tcgen_app.py"), encoding="utf-8") as f:
            app = f.read()
        self.assertIn('dict(key="cat", title="CAT", width=120, popup=self.edit_cat)', app)
        self.assertIn("호스트 NUMA 노드 수", app)
        self.assertIn("core.cat_sim(", app)
        res = S.gen([self.cat_case("a1", "catw15p13s2", roles=("PVM", "PVM", "SVM"), seq_start="18:00")],
                    st=S.settings(cat_hosts=self.HOSTS))
        self.assertEqual(lines(res, "CATT"), ["CATT 001 esx01ev01 1 1", "CATT 001 esx01ev02 1 1", "CATT 001 esx01ev03 2 2"])

    def test_d48_one_runner_per_bm_server(self):
        """"BM 테스트할때 BM 종료하려면 noesx 로해야되는거같은데 / BM 여러개면어떻게됨??", "BM 서버마다나눠야지" (2026-12-04):
        ESX 호스트가 없는 케이스는 BM 서버마다 진행 하나. 진행 이름은 서버 이름이고 tcrun stop 이 그 이름을 받는다. 진행이 서버마다
        나뉘는 것은 test_tcrun 의 BmChainTests 가 본다."""
        res = S.gen([S.case("b1", esx="", vms=[S.vm("bm01", "job_a")]), S.case("b2", esx="", vms=[S.vm("bm02", "job_a")])])
        self.assertEqual(lines(res, "CHAIN"), ["CHAIN bm01", "CHAIN bm02"])
        self.assertEqual(lines(res, "BM"), ["BM bm01", "BM bm02"])
        with open(os.path.join(os.path.dirname(HERE), "jump", "tcrun.sh"), encoding="ascii") as f:
            sh = f.read()
        stop = sh.split("cmd_stop() {", 1)[1].split("\n}\n", 1)[0]
        self.assertIn('ch_match "$1" "$CHF"', stop, "tcrun stop <서버 이름>")


    def test_d49_every_vm_key_that_the_generator_can_set_is_in_the_snapshot(self):
        """"vm advanced config 에 halt 설정도 추가해줘", "haltkey 는 테스트실해명령기에서넣는 값 전부 체크" (2026-12-04):
        탭 3 의 모든 VM 프로파일의 키가 plan 의 SNAPK 줄로 들어가고(쓰지 않는 프로파일 포함), tcrun 이 스냅샷 spec 의 key 줄로 넘긴다.
        csv 행과 Operations 기록은 test_tcrun 의 OpsTests 가 본다."""
        prof = S.PROF + core.default_profiles()
        res = S.gen([S.case("c1", vms=[S.vm("esx01ev01", "job_a")])], prof=prof)
        keys = [x.split(" ", 1)[1] for x in lines(res, "SNAPK")]
        for k in ("monitor_control.halt_in_monitor", "monitor.idleLoopSpinBeforeHalt", "monitor.idleLoopMinSpinUS",
                  "monitor_control.disable_pause_loop_exiting", "vmx.buildType", "vpmc.enable"):
            self.assertIn(k, keys)
        with open(os.path.join(os.path.dirname(HERE), "jump", "tcrun.sh"), encoding="ascii") as f:
            sh = f.read()
        self.assertIn("grep '^SNAPK ' \"$PLAN\"", sh)

    def test_d50_host_options_of_every_esx_profile_are_read_and_written(self):
        """"명령생성기에 설정프로파일 의 호스트 대상 에 있는 설정도 읽고 ops 에전송하는 키로 추가하도록해줘" (2026-12-04):
        탭 3 의 모든 ESX 프로파일의 옵션이 SNAPH 줄로 들어가고, tcrun 은 Operations 와 관계없이 읽어 csv 의 서버 Advanced config
        구간에 남긴다. 읽는 시점과 Operations 기록은 test_tcrun 이 본다."""
        res = S.gen([S.case("c1", vms=[S.vm("esx01ev01", "job_a")])], prof=S.PROF + core.default_profiles())
        self.assertEqual(lines(res, "SNAPH"), ["SNAPH /Numa/LocalityWeightActionAffinity", "SNAPH /Cpu/HTWholeCoreThreshold"])
        self.assertIn(("hadv", "서버 Advanced config"), core.SNAPSHOT_LABELS)
        with open(os.path.join(os.path.dirname(HERE), "jump", "tcrun.sh"), encoding="ascii") as f:
            sh = f.read()
        snap = sh.split("\nsnapshot() {", 1)[1].split("\n}\n", 1)[0]
        self.assertIn('sed \'s/^/host /\' "$W/snap.hosts"', snap)
        self.assertNotIn("if ops_on; then clines AH", snap, "Operations 를 적지 않아도 읽음")
        self.assertIn("host hadv basic adv cat guest aff", snap)


if __name__ == "__main__":
    unittest.main()
