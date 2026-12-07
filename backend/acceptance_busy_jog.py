"""忙轴插令口端到端验收（主袋）。

把自然语言规格逐条钉成断言。每条打印 PASS/FAIL，任一不过则整体退出非零。
跑法（在 backend 目录）：
    SAFECUT_DB=/tmp/safecut_accept.db ../../.venv/bin/python acceptance_busy_jog.py
"""
from __future__ import annotations
import os
import sqlite3
import sys

from app.db import db, one, rows, connect, DB_PATH
from app.services import motion as m
from app.seed import seed_if_empty

PASS, FAIL = 0, 0


def check(name: str, cond: bool, detail: str = ""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  PASS · {name}")
    else:
        FAIL += 1
        print(f"  FAIL · {name}  {detail}")


def reset():
    with db() as con:
        for t in ("events", "half_cut", "commands", "segments", "interlocks", "estop", "policy", "axes"):
            con.execute(f"DELETE FROM {t}")
    seed_if_empty()


def axis(con, aid):
    return one(con, "SELECT * FROM axes WHERE id=?", (aid,))


def cmd(con, cid):
    return one(con, "SELECT * FROM commands WHERE id=?", (cid,))


def set_busy(mode: str):
    p = m.get_policy()
    m.set_policy(p["soft_limit"], p["speed_cap"], bool(p["estop_clears_queue"]),
                 bool(p["require_interlock"]), mode)


# ---------------------------------------------------------------- 袋0：空闲基线
print("袋0 · 轴空闲直接点动，两档都须成功")
reset()
prev_pos = 0.0
for mode in ("queue", "reject"):
    set_busy(mode)
    r = m.enqueue_jog("J1", 7)
    with db() as con:
        pos = axis(con, "J1")["pos"]
    check(f"空闲点动/{mode} 成功且落角", r["结果"] == "点动完成" and abs(pos - (prev_pos + 7)) < 1e-9, f"r={r} pos={pos}")
    prev_pos = pos

# ---------------------------------------------------------------- 袋A：忙则排队
print("袋A · 拨成忙则排队：留可核排队迹，收口后补跑，角含点动增量")
reset()
set_busy("queue")
with db() as con:
    j2_before = axis(con, "J2")["pos"]
half = m.start_half("J1", 100)          # 0 -> 中点 50 挂起
hid = half["指令号"]
# 旁轴在插令前后各抄一次：忙的是 J1，J2 点动必须照常即时成功
r_side = m.enqueue_jog("J2", 5)
with db() as con:
    j2_after = axis(con, "J2")["pos"]
    j1_mid = axis(con, "J1")["pos"]
    j1_state = axis(con, "J1")["state"]
check("旁轴 J2 不受 J1 忙轴影响、即时成功", r_side["结果"] == "点动完成" and abs(j2_after - (j2_before + 5)) < 1e-9, str(r_side))
check("J1 停在中点 50、呈忙态", abs(j1_mid - 50) < 1e-9 and j1_state == "moving")
# busy-second-jia：忙轴上再插一笔点动增量
q = m.enqueue_jog("J1", 10)
qid = q["指令号"]
check("第二笔回报忙轴排队", q["结果"] == "忙轴排队")
check("半截号与第二笔号分开抄", hid != qid and q.get("中点半截号") == hid, f"half={hid} jog={qid}")
with db() as con:
    qrow = cmd(con, qid)
    hc_q = rows(con, "SELECT * FROM half_cut WHERE command_id=? AND phase='queued'", (qid,))
check("第二笔留下可核排队迹(queued)", qrow["status"] == "queued" and len(hc_q) == 1, str(qrow))
check("排队笔记录点动增量 delta=10", abs(qrow["delta"] - 10) < 1e-9)
# 退出再进（不落收口）：半截号与口档仍可读
with db() as con:
    reopen_half = rows(con, "SELECT * FROM half_cut WHERE phase='mid'")
    reopen_q = cmd(con, qid)
check("半插令退出后再进：半截仍 mid、第二笔仍 queued、号可读",
      len(reopen_half) == 1 and reopen_half[0]["command_id"] == hid and reopen_q["status"] == "queued")
# 收口
fin = m.finish_half(True)
with db() as con:
    final = axis(con, "J1")["pos"]
    qdone = cmd(con, qid)
    leftover_q = rows(con, "SELECT * FROM commands WHERE axis_id='J1' AND status='queued'")
check("收口回报半截号/补跑号/收口后角", fin.get("半截号") == hid and qid in fin.get("补跑指令号", []) and abs(fin["收口后角"] - 110) < 1e-9, str(fin))
check("收口后排队点动已完成", qdone["status"] == "done")
check("收口后角=半截目标100+点动增量10=110", abs(final - 110) < 1e-9, f"final={final}")
check("收口后无残留 queued", leftover_q == [])
v = m.verify()
check("安切合缝（忙轴结束后一致）", v["对齐"] is True and v["结果"] == "合缝", str(v))
ev = m.list_events()
kinds = [e["kind"] for e in ev]
check("事记排队笔与补跑笔分开且都在", "jog-queue" in kinds and "jog-drain" in kinds)

# ---------------------------------------------------------------- 袋B：忙则拒发
print("袋B · 拨成忙则拒发：当场失败、终态，收口后不补跑")
reset()
set_busy("reject")
half = m.start_half("J1", 100)
hid = half["指令号"]
rj = m.enqueue_jog("J1", 10)
rid = rj["指令号"]
check("第二笔当场忙轴拒发", rj["结果"] == "忙轴拒发")
with db() as con:
    rrow = cmd(con, rid)
    hc_q = rows(con, "SELECT * FROM half_cut WHERE command_id=? AND phase='queued'", (rid,))
check("拒发笔是终态 rejected、且无排队迹", rrow["status"] == "rejected" and hc_q == [], str(rrow))
check("拒发笔号与半截号分开", rid != hid)
fin = m.finish_half(True)
with db() as con:
    final = axis(con, "J1")["pos"]
    r_after = cmd(con, rid)
check("收口后拒发笔仍 rejected、未补跑（混种即作废的红线）",
      r_after["status"] == "rejected", str(r_after))
check("收口后角=半截目标100，不含点动增量10", abs(final - 100) < 1e-9, f"final={final}")
check("收口回报补跑笔数为0", fin.get("补跑笔数") == 0)
v = m.verify()
check("拒发档安切仍合缝", v["对齐"] is True, str(v))
ev = m.list_events()
kinds = [e["kind"] for e in ev]
check("事记有拒发笔、无该笔补跑", "jog-reject" in kinds and "jog-drain" not in kinds)

# ---------------------------------------------------------------- 袋C：拨口反转
print("袋C · 同构半截再插一笔，拨到对面命运必须反过来；拨了不变即错")
def one_jog_fate(mode):
    reset()
    set_busy(mode)
    m.start_half("J1", 100)
    r = m.enqueue_jog("J1", 10)
    with db() as con:
        st = cmd(con, r["指令号"])["status"]
    return r["结果"], st
qa, sa = one_jog_fate("queue")
rb, sb = one_jog_fate("reject")
check("排队档给 queued、拒发档给 rejected，命运相反", sa == "queued" and sb == "rejected", f"{sa} vs {sb}")
# 再拨回排队，命运要再翻回来
rc, sc = one_jog_fate("queue")
check("再拨回排队仍给 queued（口不会被一次拨定锁死）", sc == "queued", sc)

# ---------------------------------------------------------------- 袋D：回退不补跑
print("袋D · 排队下回退半截：排队点动转中止、绝不补跑，轴停中点")
reset()
set_busy("queue")
m.start_half("J1", 100)
q = m.enqueue_jog("J1", 10)
qid = q["指令号"]
ab = m.finish_half(False)
with db() as con:
    qrow = cmd(con, qid)
    pos = axis(con, "J1")["pos"]
    st = axis(con, "J1")["state"]
check("回退后排队笔 aborted 不补跑", qrow["status"] == "aborted", str(qrow))
check("轴停在中点50、回空闲", abs(pos - 50) < 1e-9 and st == "idle", f"pos={pos} state={st}")
check("回退说明带未补跑计数", "未补跑" in ab["说明"], str(ab))

# ---------------------------------------------------------------- 袋E：连续两插不混文案/不偷改
print("袋E · 连续两插：排队档两刀都排队、按序补跑；拒发档两刀都拒")
reset()
set_busy("queue")
m.start_half("J1", 100)
q1, q2 = m.enqueue_jog("J1", 10), m.enqueue_jog("J1", 5)
with db() as con:
    s1, s2 = cmd(con, q1["指令号"])["status"], cmd(con, q2["指令号"])["status"]
check("第一刀、第二刀都排队（不许第一刀排队第二刀偷改拒发）", s1 == "queued" and s2 == "queued", f"{s1},{s2}")
m.finish_half(True)
with db() as con:
    pos = axis(con, "J1")["pos"]
    d1, d2 = cmd(con, q1["指令号"])["status"], cmd(con, q2["指令号"])["status"]
check("两笔按序都 done", d1 == "done" and d2 == "done")
check("角=100+10+5=115", abs(pos - 115) < 1e-9, f"pos={pos}")
reset()
set_busy("reject")
m.start_half("J1", 100)
r1, r2 = m.enqueue_jog("J1", 10), m.enqueue_jog("J1", 5)
m.finish_half(True)
with db() as con:
    pos = axis(con, "J1")["pos"]
    st = [cmd(con, r1["指令号"])["status"], cmd(con, r2["指令号"])["status"]]
check("拒发档两刀都 rejected、不混用", st == ["rejected", "rejected"], str(st))
check("拒发档收口后角仍100", abs(pos - 100) < 1e-9, f"pos={pos}")

# ---------------------------------------------------------------- 袋F：急停前置
print("袋F · 急停按下时忙轴点动被急停权威回绝；急停松开后恢复")
reset()
set_busy("queue")
m.start_half("J1", 100)
m.engage_estop("验收急停")
r = m.enqueue_jog("J1", 10)
check("急停中插入点动 -> 拒动（急停权威高于忙轴口）", r["结果"] == "拒动", str(r))
m.clear_estop()
r2 = m.enqueue_jog("J1", 10)
check("急停松开后同构插入 -> 恢复排队", r2["结果"] == "忙轴排队", str(r2))

# ---------------------------------------------------------------- 袋G：软限安全拒发不破坏排队承诺
print("袋G · 排队档但补跑会越软限(安全拒发档)：显式 rejected、不留 queued、仍合缝")
reset()
set_busy("queue")
p = m.get_policy()
m.set_policy("reject", p["speed_cap"], bool(p["estop_clears_queue"]), bool(p["require_interlock"]), "queue")
m.start_half("J1", 160)                  # 中点 80
m.enqueue_jog("J1", 30)                  # 收口到160后再+30=190 > 软限170
m.finish_half(True)
with db() as con:
    pos = axis(con, "J1")["pos"]
    leftover = rows(con, "SELECT * FROM commands WHERE axis_id='J1' AND status='queued'")
    has_rejected = any(c["status"] == "rejected" for c in rows(con, "SELECT * FROM commands WHERE axis_id='J1'"))
check("越限排队笔显式 rejected、不静默、无残留", leftover == [] and has_rejected)
check("轴停在半截目标160，未越软限", abs(pos - 160) < 1e-9, f"pos={pos}")
check("安全拒发后安切仍合缝", m.verify()["对齐"] is True)

# ---------------------------------------------------------------- 袋H：冷加载 + 老库迁移
print("袋H · 冷加载后口还在；老库（无 busy_jog/delta 列）迁移不丢账")
reset()
set_busy("reject")
old_path = "/tmp/safecut_old_schema.db"
if os.path.exists(old_path):
    os.remove(old_path)
# 手工造一个老结构库：policy 无 busy_jog，commands 无 delta
oc = sqlite3.connect(old_path)
oc.executescript("""
CREATE TABLE axes(id TEXT PRIMARY KEY, name TEXT, pos REAL, soft_min REAL, soft_max REAL, vel_limit REAL, state TEXT);
CREATE TABLE commands(id INTEGER PRIMARY KEY AUTOINCREMENT, axis_id TEXT, kind TEXT, target REAL, speed REAL, status TEXT, note TEXT DEFAULT '');
CREATE TABLE policy(id INTEGER PRIMARY KEY CHECK(id=1), soft_limit TEXT, speed_cap TEXT, estop_clears_queue INTEGER, require_interlock INTEGER);
CREATE TABLE estop(id INTEGER PRIMARY KEY CHECK(id=1), engaged INTEGER, reason TEXT DEFAULT '');
CREATE TABLE interlocks(id TEXT PRIMARY KEY, name TEXT, closed INTEGER);
CREATE TABLE half_cut(id INTEGER PRIMARY KEY AUTOINCREMENT, command_id INTEGER, phase TEXT, note TEXT DEFAULT '');
CREATE TABLE segments(id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT, axis_id TEXT, waypoints TEXT, status TEXT);
CREATE TABLE events(id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT DEFAULT (datetime('now')), kind TEXT, detail TEXT);
INSERT INTO axes VALUES('J1','肩转',0,-170,170,40,'idle');
INSERT INTO policy VALUES(1,'clamp','cap',1,1);
INSERT INTO estop VALUES(1,0,'');
""")
oc.commit(); oc.close()
from pathlib import Path
import app.config as cfg
import app.db as dbmod
saved_path = cfg.DB_PATH
try:
    cfg.DB_PATH = Path(old_path)
    dbmod.DB_PATH = Path(old_path)
    con = connect()                       # 触发迁移
    pcols = {r["name"] for r in con.execute("PRAGMA table_info(policy)")}
    ccols = {r["name"] for r in con.execute("PRAGMA table_info(commands)")}
    check("老库长出 busy_jog 列", "busy_jog" in pcols)
    check("老库长出 commands.delta 列", "delta" in ccols)
    pol = one(con, "SELECT * FROM policy WHERE id=1")
    check("迁移默认忙轴口=queue", pol["busy_jog"] == "queue")
    con.close()
    # 冷加载：全新连接读同一库，口档持久
    with db() as c2:
        check("冷加载重读口档仍为 queue", one(c2, "SELECT busy_jog FROM policy WHERE id=1")["busy_jog"] == "queue")
    r = m.enqueue_jog("J1", 3)            # 迁移后功能正常
    check("迁移库空闲点动仍成功", r["结果"] == "点动完成")
finally:
    cfg.DB_PATH = saved_path
    dbmod.DB_PATH = saved_path
# 主库冷加载：reject 档持久
with db() as con:
    check("主库冷加载后拒发口还在", one(con, "SELECT busy_jog FROM policy WHERE id=1")["busy_jog"] == "reject")

# ---------------------------------------------------------------- 袋I：HTTP 路由与五处对窗
print("袋I · HTTP 路由齐备（点动手/半截令/限幅钉/指令槽/事记/合缝）且五处同窗对得上")
from fastapi.testclient import TestClient
from app.main import app
client = TestClient(app)
check("限幅钉口可读 busy_jog", client.get("/api/限幅钉").json().get("busy_jog") == "reject")
check("点动手路由在", client.post("/api/点动手", json={"axis_id": "J2", "delta": 4}).status_code == 200)
check("半截令/起 路由在", client.post("/api/半截令/起", json={"axis_id": "J2", "target": 80}).status_code == 200)
check("半截令列表路由在", client.get("/api/半截令").status_code == 200)
check("指令槽旁读路由在", client.get("/api/指令槽").status_code == 200)
check("事记卷路由在", client.get("/api/事记卷").status_code == 200)
check("安切合缝路由在", client.get("/api/安切合缝").status_code == 200)
# 五处对窗：起半截+排队点动后，指令槽/轴角/half_cut/事记/合缝一次对齐
reset(); set_busy("queue")
h = m.start_half("J1", 100); q = m.enqueue_jog("J1", 10); m.finish_half(True)
with db() as con:
    slot = {c["id"]: c["status"] for c in rows(con, "SELECT id,status FROM commands")}
    angle = axis(con, "J1")["pos"]
    hc = rows(con, "SELECT * FROM half_cut")
evk = {e["kind"] for e in m.list_events()}
check("指令槽：半截done、点动done", slot.get(h["指令号"]) == "done" and slot.get(q["指令号"]) == "done", str(slot))
check("轴角：110 含点动增量", abs(angle - 110) < 1e-9)
check("half_cut：半截committed、排队笔done",
      any(x["phase"] == "committed" and x["command_id"] == h["指令号"] for x in hc) and
      any(x["phase"] == "done" and x["command_id"] == q["指令号"] for x in hc))
check("事记：queue 与 drain 分列", {"jog-queue", "jog-drain"} <= evk)
check("合缝：五处同窗一致", m.verify()["对齐"] is True)

print(f"\n==== 验收结束：PASS {PASS}  FAIL {FAIL} ====")
sys.exit(1 if FAIL else 0)
