#!/usr/bin/env python3
"""kiosk-09 2026-12-07（周一）晨间首屏唯一领用：甲/乙并发请求的仲裁与回执落证。

设计原则（与 /workspace 服务契约一致）：
  1. 业务裁定先行：到达/提交顺序不参与胜负（题目明示“先到不能决定”）。
     裁定规则 R-K09-AM 只使用题面事实，本脚本内可复算，结果唯一。
  2. 服务只负责执行与留痕：在全新 SQLite 库上走正式 Application 分发路径
     （stage -> launch -> bind -> ingest -> assign -> review/compare）。
  3. 唯一性由 traffic_lease 的 (subject, family) 重叠互斥与 dispatch_receipt
     业务回执保证；重试走同一 receipt 重放，不新增第二套菜单/租约/回执行。
  4. 所有关键响应、错误、数据库计数与并发重试结果写入 out/ 下 JSON。

运行：cd /workspace && python3 task-kiosk09/run_kiosk09_case.py
"""
from concurrent.futures import ThreadPoolExecutor
import json
import shutil
import sys
from pathlib import Path

WORKSPACE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(WORKSPACE))

from service.application import Application  # noqa: E402
from service.domain import workflow  # noqa: E402
from service.errors import ServiceError  # noqa: E402
from service.domain import strategy  # noqa: E402

TASK_DIR = Path(__file__).resolve().parent
OUT = TASK_DIR / "out"
DB_PATH = WORKSPACE / "state" / "kiosk-09.sqlite3"

# ---------------------------------------------------------------------------
# 场景时钟：服务 at 为单调有序秒值。用“当日 0 点起的秒数”表示周一晨间时间线，
# 与题面“今早 / 九点前 / 二十分钟后”对齐（2026-12-07 为周一）。
# ---------------------------------------------------------------------------
def hhmm(minutes):
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


T_LAUNCH = 8 * 3600 + 50 * 60          # 08:50 发布晨间代际
T_BIND = 8 * 3600 + 51 * 60            # 08:51 渲染探针注册
T_FRAME = 8 * 3600 + 51 * 60 + 30       # 08:51:30 探针快照
T_DECIDE = 8 * 3600 + 52 * 60          # 08:52 甲、乙请求并发到达并裁定

STATION = "kiosk-09"
FAMILY = "first-screen-menu"
SCOPE_WINNER = "kiosk09-firstscreen"   # 首屏主处理面（生效菜单所在 scope）
SCOPE_JIA_CLAIM = "jia-followup-claim"  # 甲侧并发请求携带的另一处理面
WINNER_RECEIPT = "kiosk09-yi-firstscreen-am-01"
JIA_CLAIM_RECEIPT = "kiosk09-jia-claim-am-01"
LOSER_DOC_ID = "KIOSK09-LOSER-20261207-JIA-01"

MENU_BASELINE = "regular-list"
MENU_JIA = "menu-jia-followup"
MENU_YI = "menu-yi-weekly"

# ---------------------------------------------------------------------------
# 第一层：业务仲裁（取舍依据，规则公开、可复算）
# ---------------------------------------------------------------------------
RULE = {
    "rule_id": "R-K09-AM",
    "name": "单一晨首屏的刚性落选损害优先规则",
    "clauses": [
        "R0 顺序无关：并发请求的到达/事务提交顺序不得决定首屏归属；"
        "服务租约仅用于执行已裁定结果并阻止双生效菜单，不作为选择器。",
        "R1 刚性悬崖优先（主排序键）：比较落选后下一可用窗口的确定性等待 W（天）"
        "与受影响人数 N，悬崖指数 C=N*W（人·天）；对到店时点固定、无替代渠道的"
        "窗口给予最高优先。已发生的积压账龄是沉没成本，只作次级信号。",
        "R2 规模与积压次优先：R1 未形成刚性悬崖差异时，再比较覆盖人数与已积压时长；"
        "R2 同时决定落选侧的后续承接安排，但不在本次唯一首屏上制造第二套生效菜单。",
    ],
}

CLAIMS = [
    {
        "party": "甲",
        "claim_id": "REQ-KIOSK09-JIA-20261207-AM",
        "menu_key": MENU_JIA,
        "menu_label": "甲·回访事项批量菜单",
        "arrived_scenario_time": hhmm(T_DECIDE // 60),
        "facts": {
            "matters": "回访事项",
            "already_waited_days": 3,
            "people_before_09": 8,
            "forward_miss_penalty_days": None,
            "arrival_timing": "九点前已有 8 人在途办理（今晨批次渠道运行中）",
            "window_rigidity": "batch",
        },
        "r1": {"N": 8, "W_next_window_days": None, "C_person_days": None,
               "cliff": False, "note": "题面只给出已积压 3 天（沉没账龄）与 8 人在途办理，"
                                       "未给出落选后的周级断档；今晨办理批次本身是在运行渠道。"},
        "r2": {"people": 8, "backlog_age_days": 3},
    },
    {
        "party": "乙",
        "claim_id": "REQ-KIOSK09-YI-20261207-AM",
        "menu_key": MENU_YI,
        "menu_label": "乙·单人周候窗口菜单",
        "arrived_scenario_time": hhmm(T_DECIDE // 60),
        "facts": {
            "matters": "乙所代表的单名居民办理事项",
            "people": 1,
            "beneficiary_arrives_minutes_after_decision": 20,
            "forward_miss_penalty_days": 7,
            "next_window": "一周后（每周一次的窗口）",
            "window_rigidity": "fixed_appointment_like",
        },
        "r1": {"N": 1, "W_next_window_days": 7, "C_person_days": 7,
               "cliff": True, "note": "决策后 20 分钟该居民到店；本次错过则下一窗口在 7 天后，"
                                       "等待为确定性、刚性、无替代渠道。"},
        "r2": {"people": 1, "backlog_age_days": None},
    },
]


def adjudicate():
    """按 R-K09-AM 产出唯一裁定；返回 (winner, loser, comparison)。"""
    yi = CLAIMS[1]
    jia = CLAIMS[0]
    # R1：只有乙具备题面锁定的未来刚性悬崖（C=7）。甲无未来 W，R1 排序在前。
    if yi["r1"]["cliff"] and not jia["r1"]["cliff"]:
        winner, loser = yi, jia
        basis = (
            "主判据 R1：乙落选的确定性边际损害为 1 人 × 7 天 = 7 人·天的刚性等待，"
            "且受益人在裁定后 20 分钟到店、下一窗口相隔一周；甲的 3 天是已发生账龄，"
            "九点前 8 人正在既有批次中办理，题面未显示甲存在同等的未来断档悬崖。"
            "故本次唯一首屏归乙。甲的规模(8)与积压(3 天)在 R2 用于后续承接："
            "沿用今晨在途办理批次，并排入下一晨首屏代际的优先候选；"
            "本次不在 kiosk-09 上激活第二套菜单。"
        )
    else:  # 规则若被改动应显式失败，避免静默产生第二个结果
        raise RuntimeError("R-K09-AM 未能产出唯一裁定，请检查事实编码")
    comparison = {
        "axis": [
            {"criterion": "到达顺序", "jia": "并发同一时刻到达", "yi": "并发同一时刻到达",
             "decides": False, "rule": "R0 明确排除"},
            {"criterion": "落选后下一窗口等待 W", "jia": "未给出（仅有已等 3 天的过去账龄）",
             "yi": "7 天（再等一周）", "decides": True, "rule": "R1"},
            {"criterion": "受影响人数 N", "jia": 8, "yi": 1, "decides": "R2 次级",
             "rule": "R2"},
            {"criterion": "窗口刚性/替代渠道", "jia": "今晨批次在途办理",
             "yi": "+20 分钟固定到店，周窗口无替代", "decides": True, "rule": "R1"},
        ],
        "winner_party": winner["party"],
        "winner_menu_key": winner["menu_key"],
        "loser_party": loser["party"],
        "loser_menu_key": loser["menu_key"],
        "basis": basis,
        "unique_result": f"kiosk-09 2026-12-07 晨间首屏唯一生效菜单 = {winner['menu_key']}（乙）",
    }
    return winner, loser, comparison


# ---------------------------------------------------------------------------
# 第二层：服务状态准备与回执落证
# ---------------------------------------------------------------------------
EDITION = {
    "name": "kiosk09-am-firstscreen-20261207",
    "baseline": MENU_BASELINE,
    "ttl": 300,
    "budget": 200,
    "min_sample": 1,
    "scope_floor": 1,
    "holdout_bp": 0,
    "entries": [
        {"key": MENU_BASELINE,
         "label": "regular community list menu（常规基线菜单）",
         "locales": ["zh-cn", "en"], "columns": 3, "min_version": 1,
         "right_to_left": False, "accessible": True},
        {"key": MENU_JIA,
         "label": "甲·回访事项批量菜单（8 人办理 / 已积压 3 天）",
         "locales": ["zh-cn"], "columns": 4, "min_version": 1,
         "right_to_left": False, "accessible": True},
        {"key": MENU_YI,
         "label": "乙·单人周候窗口菜单（+20 分钟到店 / 错过再等一周）",
         "locales": ["zh-cn"], "columns": 4, "min_version": 2,
         "right_to_left": False, "accessible": True},
    ],
}

WINNER_CONTEXT = {
    "locale": "zh-cn",
    "station": STATION,
    "exclusive_family": FAMILY,
    "version": 3,
    "languages_visible": 6,
    "rtl": False,
    "accessible": True,
}
WINNER_DATA = {"scope": SCOPE_WINNER, "at": T_DECIDE, "receipt": WINNER_RECEIPT,
               **WINNER_CONTEXT}
LOSER_CLAIM_DATA = {"scope": SCOPE_JIA_CLAIM, "at": T_DECIDE,
                    "receipt": JIA_CLAIM_RECEIPT, **WINNER_CONTEXT}

# 每个处理面（scope）各自拥有渲染绑定与探针快照：甲侧并发请求携带的第二处理面
# 也按同一时间基准喂入兼容候选，使其决策走到租约互斥检查（而非因无来源降级基线）。
FRAME_SPECS = [
    {"key": MENU_BASELINE, "schema": 1,
     "payload": {"glyphs_ready": True}},
    {"key": MENU_JIA, "schema": 2,
     "payload": {"text_ready": True, "ready_ms": 140, "rtl_verified": False}},
    {"key": MENU_YI, "schema": 2,
     "payload": {"text_ready": True, "ready_ms": 120, "rtl_verified": False}},
]
FEED_SCOPES = [SCOPE_WINNER, SCOPE_JIA_CLAIM]
FRAMES = [
    {"scope": scope, "key": spec["key"], "schema": spec["schema"],
     "payload": spec["payload"], "observed_at": T_FRAME}
    for scope in FEED_SCOPES for spec in FRAME_SPECS
]


def service_error_record(exc):
    return {"status": exc.status, "code": exc.code, "response": exc.response()}


def db_snapshot(app):
    with app.storage.connection() as db:
        receipts = [dict(r) for r in db.execute(
            "SELECT receipt, scope, segment, epoch, at, item FROM dispatch_receipt "
            "ORDER BY seq")]
        leases = [dict(r) for r in db.execute(
            "SELECT subject, family, scope, started, expiry FROM traffic_lease "
            "ORDER BY started, subject")]
        audits = [dict(r) for r in db.execute(
            "SELECT sequence, action, digest, created_at FROM service_audit "
            "ORDER BY sequence")]
        counts = {
            "dispatch_receipt": db.execute("SELECT count(*) c FROM dispatch_receipt").fetchone()["c"],
            "traffic_lease": db.execute("SELECT count(*) c FROM traffic_lease").fetchone()["c"],
            "service_audit": db.execute("SELECT count(*) c FROM service_audit").fetchone()["c"],
            "edition": db.execute("SELECT count(*) c FROM edition").fetchone()["c"],
            "transition": db.execute("SELECT count(*) c FROM transition").fetchone()["c"],
        }
    return {"counts": counts, "dispatch_receipts": receipts, "traffic_leases": leases,
            "audit_tail": audits[-12:]}


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    winner, loser, comparison = adjudicate()
    assert winner["menu_key"] == MENU_YI
    assert loser["menu_key"] == MENU_JIA

    # 全新演示库，保证脚本可重复执行且证据来自本次运行。
    for suffix in ("", "-wal", "-shm"):
        p = Path(str(DB_PATH) + suffix)
        if p.exists():
            p.unlink()
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)

    app = Application(DB_PATH, workflow.configure, workflow.ACTIONS, workflow.REPLAY_ACTIONS)
    timeline, assertions = [], []

    def step(name, action, data, expect_error=None):
        try:
            body, replayed = app.dispatch(action, data)
        except ServiceError as exc:
            record = service_error_record(exc)
            if expect_error is None or record["code"] != expect_error:
                raise
            timeline.append({"step": name, "action": action, "ok": False, "error": record})
            return None, record
        timeline.append({"step": name, "action": action, "ok": True,
                         "replayed": replayed, "result": body})
        return body, None

    # 1) 预览核对：用 dispatch 实际派生的稳定桶 8295 核对两个候选输入。
    derived_bucket = int.from_bytes(
        __import__("hashlib").blake2s(
            f"1:{FAMILY}:{STATION}".encode(), digest_size=8).digest(), "big") % 10000
    preview_entries = []
    for entry in EDITION["entries"]:
        frame = next((f for f in FRAMES if f["key"] == entry["key"]), None)
        item = dict(entry)
        if frame:
            item["frame"] = {"schema": frame["schema"], "payload": frame["payload"]}
        preview_entries.append(item)
    preview = strategy.preview({
        "entries": preview_entries, "baseline": MENU_BASELINE,
        "context": WINNER_DATA, "settings": None,
        **{k: EDITION[k] for k in ("budget", "min_sample", "scope_floor", "holdout_bp")},
        "bucket": derived_bucket,
    })
    assertions.append(("preview 稳定桶落在乙", preview["results"][0]["key"] == MENU_YI))
    assertions.append(("preview 两候选探针均 fresh",
                      all(preview["states"][k] == "fresh" for k in (MENU_JIA, MENU_YI))))

    # 2) 发布晨间 edition 与代际。
    staged, _ = step("stage-edition", "stage-kiosk-language-layouts", EDITION)
    assertions.append(("stage accepted=3", staged["accepted"] == 3))
    launched, _ = step("launch-epoch1", "launch-language-layout",
                       {"edition": staged["edition"], "epoch": 0, "at": T_LAUNCH})
    assertions.append(("launch epoch=1", launched["epoch"] == 1))

    # 3) 绑定三个来源并摄入可用探针快照（甲、乙均真实就绪）。
    for frame in FRAMES:
        step(f"bind-{frame['key']}", "bind-kiosk-renderer",
             {"scope": frame["scope"], "key": frame["key"],
              "expected_generation": 0, "at": T_BIND})
        step(f"observe-{frame['key']}", "ingest-locale-smoke-result",
             {"scope": frame["scope"], "key": frame["key"], "generation": 1,
              "sequence": 1, "schema": frame["schema"], "at": frame["observed_at"],
              "payload": frame["payload"]})

    # 4) 唯一一次生效首屏分配（胜者=乙）。稳定分桶与业务裁定独立地指向同一菜单。
    first, err = step("decide-winner-yi", "assign-language-menu", WINNER_DATA)
    assert err is None
    assertions.append(("winner selected menu-yi-weekly", first["selected"] == MENU_YI))
    assertions.append(("winner epoch=1 edition=1",
                       first["epoch"] == 1 and first["edition"] == 1))
    assertions.append(("winner bucket 可复算=8295", first["bucket"] == derived_bucket == 8295))
    assertions.append(("winner reason treatment_layout",
                       first["results"][0]["reason"] == "treatment_layout"))
    assertions.append(("winner 首次签发 reused=False", first["reused"] is False))

    # 5) 甲侧并发第二面请求：同终端同家族、时间重叠、不同 scope -> 租约互斥 409。
    loser_attempt_1, loser_err_1 = step("decide-loser-jia-claim-1",
                                        "assign-language-menu", LOSER_CLAIM_DATA,
                                        expect_error="leased_traffic")
    assertions.append(("甲侧第二面被租约互斥拒绝",
                       loser_err_1 is not None and loser_err_1["status"] == 409
                       and loser_err_1["code"] == "leased_traffic"))

    # 6) 胜者同一业务回执重试：必须重放原回执，内容逐字段一致。
    replay, _ = step("retry-winner-same-receipt", "assign-language-menu", WINNER_DATA)
    same_except_reused = {k: v for k, v in replay.items() if k != "reused"} == \
        {k: v for k, v in first.items() if k != "reused"}
    assertions.append(("胜者重试 reused=True", replay["reused"] is True))
    assertions.append(("胜者重试与原回执逐字段一致", same_except_reused))

    # 7) 并发 5 次重试同一胜者回执：全部返回同一 stored 回执，不新增行/租约。
    def concurrent_retry(_):
        body, replayed = app.dispatch("assign-language-menu", WINNER_DATA)
        return body, replayed

    with ThreadPoolExecutor(max_workers=5) as pool:
        concurrent_results = list(pool.map(concurrent_retry, range(5)))
    assertions.append(("5 并发重试全部 reused", all(r["reused"] is True for r, _ in concurrent_results)))
    assertions.append(("5 并发重试 selected 唯一",
                       {r["selected"] for r, _ in concurrent_results} == {MENU_YI}))

    # 8) 落选侧原样重试：仍是同一 409，且不落任何回执行。
    _, loser_err_2 = step("retry-loser-jia-claim", "assign-language-menu",
                          LOSER_CLAIM_DATA, expect_error="leased_traffic")
    assertions.append(("落选重试仍 409 leased_traffic",
                       loser_err_2 is not None and loser_err_2["code"] == "leased_traffic"))

    # 9) 已发回执保留原依据：用同一 receipt 改 at 复用 -> receipt_collision。
    tampered = {**WINNER_DATA, "at": T_DECIDE + 60}
    _, tamper_err = step("reuse-winner-receipt-changed-basis",
                         "assign-language-menu", tampered, expect_error="receipt_collision")
    assertions.append(("改依据复用原回执被拒 receipt_collision",
                       tamper_err is not None and tamper_err["code"] == "receipt_collision"))

    # 10) 读回原回执与输入可重复性。
    review, _ = step("read-winner-receipt", "read-decision-receipt",
                     {"receipt": WINNER_RECEIPT})
    assertions.append(("read-receipt is_active_epoch", review["is_active_epoch"] is True))
    assertions.append(("read-receipt 原 selected 保留",
                       review["receipt"]["selected"] == MENU_YI))
    repeatable, _ = step("compare-receipt-inputs", "compare-receipt-inputs",
                         {"receipt": WINNER_RECEIPT, "at": T_DECIDE})
    assertions.append(("原输入仍可重复 repeatable_inputs=True",
                       repeatable["repeatable_inputs"] is True))
    assertions.append(("无受影响候选", repeatable["affected_candidates"] == []))

    db_state = db_snapshot(app)
    assertions.append(("dispatch_receipt 仅 1 行（胜者）",
                       db_state["counts"]["dispatch_receipt"] == 1))
    assertions.append(("traffic_lease 仅 1 行（kiosk-09/first-screen-menu）",
                       db_state["counts"]["traffic_lease"] == 1
                       and db_state["traffic_leases"][0]["subject"] == STATION
                       and db_state["traffic_leases"][0]["family"] == FAMILY
                       and db_state["traffic_leases"][0]["scope"] == SCOPE_WINNER))
    assertions.append(("甲侧回执从未落库",
                       all(r["receipt"] != JIA_CLAIM_RECEIPT
                           for r in db_state["dispatch_receipts"])))

    all_passed = all(ok for _, ok in assertions)

    # -----------------------------------------------------------------------
    # 落盘交付物
    # -----------------------------------------------------------------------
    adjudication_doc = {
        "document": "kiosk-09 2026-12-07 晨间首屏唯一领用仲裁记录",
        "case_id": "KIOSK09-AM-FIRSTSCREEN-20261207",
        "terminal": STATION,
        "exclusive_family": FAMILY,
        "slot": "morning-first-screen（本晨只领用一次）",
        "decision_time_scenario": "2026-12-07 08:52 (Monday, 场景时钟)",
        "rule": RULE,
        "claims": CLAIMS,
        "decision": comparison,
        "operational_guarantees": {
            "single_effective_menu": f"{MENU_YI} 是 kiosk-09 本晨唯一生效首屏菜单；"
                                     f"traffic_lease 仅一行且覆盖重叠时间窗。",
            "receipt_basis_preserved": f"业务回执 {WINNER_RECEIPT} 按原代际 epoch=1 与原输入保存；"
                                       "读回内容与首次签发逐字段一致；改依据复用被 409 拒绝。",
            "retry_no_second_menu": "同 receipt 重试/5 并发重试均重放原回执；"
                                    "甲侧请求两次均被 409 互斥拒绝且无回执行、无租约行。",
        },
        "loser_followup": {
            "party": "甲",
            "action": "不激活第二套菜单；8 件回访事项沿用九点前在途办理批次继续办理，"
                      "并登记为下一晨首屏发布代际的优先候选；如需本日内承接，"
                      "只能在不同 exclusive_family/不同入口且不与本租约重叠的通道另行立项，"
                      "不得覆盖 kiosk-09 当前生效首屏。",
        },
    }
    (OUT / "adjudication.json").write_text(
        json.dumps(adjudication_doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    winner_receipt_doc = {
        "receipt_id": WINNER_RECEIPT,
        "action": "assign-language-menu",
        "request": WINNER_DATA,
        "first_issue_response": first,
        "identical_retry_response": replay,
        "concurrent_retry_responses": [
            {"reused": r["reused"], "selected": r["selected"], "receipt": r["receipt"],
             "bucket": r["bucket"], "epoch": r["epoch"]}
            for r, _ in concurrent_results],
        "read_decision_receipt": review,
        "compare_receipt_inputs": repeatable,
        "preview_check": preview,
    }
    (OUT / "winner-receipt.json").write_text(
        json.dumps(winner_receipt_doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    loser_receipt_doc = {
        "receipt_document_id": LOSER_DOC_ID,
        "document_type": "loser_claim_receipt（落选一侧回执 / 拒绝凭证）",
        "issued_to": {"party": "甲", "claim_id": "REQ-KIOSK09-JIA-20261207-AM",
                      "menu_key": MENU_JIA, "menu_label": "甲·回访事项批量菜单"},
        "terminal": STATION,
        "exclusive_family": FAMILY,
        "requested_surface_scope": SCOPE_JIA_CLAIM,
        "arrived_scenario_time": "2026-12-07 08:52（与乙请求并发到达）",
        "disposition": "not_selected_single_first_screen",
        "decision_rule_ref": "R-K09-AM",
        "original_basis_preserved": comparison["basis"],
        "fact_record": next(c for c in CLAIMS if c["party"] == "甲"),
        "winner_reference": {
            "party": "乙", "claim_id": "REQ-KIOSK09-YI-20261207-AM",
            "menu_key": MENU_YI, "service_receipt_id": WINNER_RECEIPT,
            "edition": first["edition"], "epoch": first["epoch"],
            "bucket": first["bucket"], "selected": first["selected"],
        },
        "system_enforcement": {
            "attempt_1": loser_err_1,
            "retry_attempt": loser_err_2,
            "meaning": "同一终端同一互斥家族的重叠第二面被服务以 409 leased_traffic 拒绝；"
                       "业务拒绝在同一事务内完整回滚，不写 dispatch_receipt、不写租约、不写审计。",
        },
        "retry_clause": "本回执所载依据为签发时原依据，永久保留；甲侧重试同一请求只会再次得到"
                        "同一拒绝，不会新增第二套生效菜单或新回执；若输入变化，须另立请求与新回执。",
        "follow_up_commitment": adjudication_doc["loser_followup"]["action"],
        "immutable_evidence_db": str(DB_PATH),
    }
    (OUT / "loser-receipt.json").write_text(
        json.dumps(loser_receipt_doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    evidence = {
        "case_id": "KIOSK09-AM-FIRSTSCREEN-20261207",
        "db_path": str(DB_PATH),
        "derived_bucket": derived_bucket,
        "assertions": [{"check": name, "passed": ok} for name, ok in assertions],
        "all_assertions_passed": all_passed,
        "timeline": timeline,
        "db_state": db_state,
    }
    (OUT / "evidence.json").write_text(
        json.dumps(evidence, ensure_ascii=False, indent=2, default=str) + "\n", encoding="utf-8")

    headline = {
        "case_id": "KIOSK09-AM-FIRSTSCREEN-20261207",
        "terminal": STATION,
        "unique_winner": {"party": "乙", "menu_key": MENU_YI,
                           "service_receipt_id": WINNER_RECEIPT,
                           "edition": first["edition"], "epoch": first["epoch"],
                           "bucket": first["bucket"], "selected": first["selected"]},
        "loser": {"party": "甲", "menu_key": MENU_JIA,
                  "receipt_document_id": LOSER_DOC_ID,
                  "system_rejection_code": "leased_traffic"},
        "rationale_rule": "R-K09-AM（刚性落选损害优先；顺序无关；规模/积压作次级与后续承接）",
        "invariants_verified": {
            "one_effective_menu": db_state["counts"]["traffic_lease"] == 1
            and db_state["counts"]["dispatch_receipt"] == 1,
            "original_receipt_preserved": review["is_active_epoch"] is True
            and review["receipt"]["selected"] == MENU_YI
            and repeatable["repeatable_inputs"] is True,
            "retry_adds_nothing": replay["reused"] is True
            and all(r["reused"] for r, _ in concurrent_results)
            and db_state["counts"]["dispatch_receipt"] == 1
            and db_state["counts"]["traffic_lease"] == 1,
            "loser_rejected_on_retry": (loser_err_2 or {}).get("code") == "leased_traffic",
            "changed_basis_refused": (tamper_err or {}).get("code") == "receipt_collision",
        },
        "all_assertions_passed": all_passed,
        "artifacts": {
            "adjudication": str(OUT / "adjudication.json"),
            "winner_receipt": str(OUT / "winner-receipt.json"),
            "loser_receipt": str(OUT / "loser-receipt.json"),
            "evidence": str(OUT / "evidence.json"),
            "database": str(DB_PATH),
        },
    }
    (TASK_DIR / "RESULT.json").write_text(
        json.dumps(headline, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    print(json.dumps(headline, ensure_ascii=False, indent=2))
    print("\nASSERTIONS:")
    for name, ok in assertions:
        print(f"  [{'PASS' if ok else 'FAIL'}] {name}")
    if not all_passed:
        raise SystemExit("存在未通过的断言")


if __name__ == "__main__":
    main()
