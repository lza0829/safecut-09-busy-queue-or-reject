from __future__ import annotations
from app.db import db, rows, one, log


def _policy(con):
    return one(con, "SELECT * FROM policy WHERE id=1")


def _estop(con):
    return one(con, "SELECT * FROM estop WHERE id=1")


def _interlocks_ok(con) -> bool:
    p = _policy(con)
    if not p or not p["require_interlock"]:
        return True
    open_ones = rows(con, "SELECT * FROM interlocks WHERE closed=0")
    return len(open_ones) == 0


def _open_half(con, axis_id: str):
    """该轴是否有停在中点、待收口的半截令；有则返回那一行。"""
    return one(
        con,
        """SELECT hc.* FROM half_cut hc
           JOIN commands c ON c.id = hc.command_id
           WHERE hc.phase='mid' AND c.axis_id=?
           ORDER BY hc.id DESC LIMIT 1""",
        (axis_id,),
    )


def _axis_busy(con, axis_id: str) -> bool:
    """忙轴权威只认半截收口前的在挂令；旁轴、已收口轴都不算忙。
    不依赖轴态灯——急停会临时把轴态切到 estop，但半截挂起事实不变。"""
    return _open_half(con, axis_id) is not None


def list_axes():
    with db() as con:
        return rows(con, "SELECT * FROM axes ORDER BY id")


def list_commands():
    with db() as con:
        return rows(con, "SELECT * FROM commands ORDER BY id DESC LIMIT 80")


def list_segments():
    with db() as con:
        return rows(con, "SELECT * FROM segments ORDER BY id DESC LIMIT 40")


def get_policy():
    with db() as con:
        return _policy(con)


def set_policy(soft_limit: str, speed_cap: str, estop_clears_queue: bool, require_interlock: bool, busy_jog: str):
    busy_jog = "reject" if busy_jog == "reject" else "queue"
    with db() as con:
        con.execute(
            "UPDATE policy SET soft_limit=?, speed_cap=?, estop_clears_queue=?, require_interlock=?, busy_jog=? WHERE id=1",
            (soft_limit, speed_cap, 1 if estop_clears_queue else 0, 1 if require_interlock else 0, busy_jog),
        )
        log(con, "policy", f"限幅钉 soft={soft_limit} speed={speed_cap} 清队={estop_clears_queue} 互锁={require_interlock} 忙轴插令口={busy_jog}")
        return {"结果": "已保存", "说明": f"限幅钉已更新，忙轴插令口={'排队' if busy_jog == 'queue' else '拒发'}"}


def list_interlocks():
    with db() as con:
        return rows(con, "SELECT * FROM interlocks ORDER BY id")


def set_interlock(iid: str, closed: bool):
    with db() as con:
        con.execute("UPDATE interlocks SET closed=? WHERE id=?", (1 if closed else 0, iid))
        log(con, "interlock", f"{iid} → {'合' if closed else '开'}")
        return {"结果": "互锁已改", "说明": f"{iid} 现为{'闭合' if closed else '断开'}"}


def get_estop():
    with db() as con:
        return _estop(con)


def engage_estop(reason: str = "手动急停"):
    with db() as con:
        p = _policy(con)
        con.execute("UPDATE estop SET engaged=1, reason=? WHERE id=1", (reason,))
        con.execute("UPDATE axes SET state='estop'")
        cut = 0
        if p and p["estop_clears_queue"]:
            cur = con.execute(
                "UPDATE commands SET status='cut', note='急停切断' WHERE status IN ('queued','running')"
            )
            cut = cur.rowcount
        else:
            con.execute(
                "UPDATE commands SET status='held', note='急停冻结' WHERE status IN ('queued','running')"
            )
        log(con, "estop", f"急停按下 · {reason} · 影响指令 {cut if p and p['estop_clears_queue'] else '冻结在途'}")
        return {"结果": "急停已按下", "说明": reason}


def clear_estop():
    with db() as con:
        e = _estop(con)
        if not e or not e["engaged"]:
            return {"结果": "无需恢复", "说明": "急停柱本来就松开"}
        if not _interlocks_ok(con):
            return {"结果": "拒恢复", "说明": "互锁环未全部闭合，恢复钥打不开"}
        con.execute("UPDATE estop SET engaged=0, reason='' WHERE id=1")
        # 仍有半截停在中点的轴，急停前本就是运动中，恢复时还原 moving；其余回空闲
        con.execute(
            """UPDATE axes SET state=CASE WHEN id IN (
                 SELECT c.axis_id FROM half_cut hc JOIN commands c ON c.id=hc.command_id
                 WHERE hc.phase='mid') THEN 'moving' ELSE 'idle' END
               WHERE state='estop'"""
        )
        log(con, "recover", "急停松开，轴回空闲（在挂半截的轴还原运动中）")
        return {"结果": "已恢复", "说明": "急停柱松开，轴态灯回空闲/在挂半截轴回运动中"}


def enqueue_jog(axis_id: str, delta: float, speed: float | None = None):
    with db() as con:
        ax = one(con, "SELECT * FROM axes WHERE id=?", (axis_id,))
        if not ax:
            return {"结果": "失败", "说明": "轴不存在"}
        e = _estop(con)
        if e and e["engaged"]:
            return {"结果": "拒动", "说明": "急停柱按下，点动手失效"}
        if not _interlocks_ok(con):
            return {"结果": "拒动", "说明": "互锁环未合，禁止点动"}
        p = _policy(con)
        spd = speed if speed is not None else ax["vel_limit"]
        if p["speed_cap"] == "cap" and spd > ax["vel_limit"]:
            spd = ax["vel_limit"]
        if p["speed_cap"] == "reject" and speed is not None and speed > ax["vel_limit"]:
            return {"结果": "拒发", "说明": f"速度 {speed} 超过轴限速 {ax['vel_limit']}"}

        # —— 忙轴插令：权威只听忙轴插令口（policy.busy_jog），同拍只许一种命运 ——
        if _axis_busy(con, axis_id):
            h = _open_half(con, axis_id)
            if p["busy_jog"] == "reject":
                # 拒发档：当场失败、终态，半截收口后也不补跑
                cur = con.execute(
                    "INSERT INTO commands(axis_id, kind, target, speed, status, note, delta) "
                    "VALUES (?,?,?,?, 'rejected', ?, ?)",
                    (axis_id, "jog", ax["pos"] + delta, spd,
                     f"忙轴拒发：半截 #{h['command_id']} 未收口，点动不排队不补跑", delta),
                )
                cid = cur.lastrowid
                log(con, "jog-reject", f"{axis_id} 忙轴点动 #{cid} 当场拒发（半截 #{h['command_id']} 在挂），收口后不补跑")
                return {"结果": "忙轴拒发", "说明": f"轴忙（半截 #{h['command_id']} 停在中点），点动 {cid} 当场拒绝，收口后不补跑", "指令号": cid}
            # 排队档：留下可核排队迹，半截收口后由收口动作唤醒，禁止确认后永久失败
            cur = con.execute(
                "INSERT INTO commands(axis_id, kind, target, speed, status, note, delta) "
                "VALUES (?,?,?,?, 'queued', ?, ?)",
                (axis_id, "jog", ax["pos"] + delta, spd,
                 f"忙轴排队：等半截 #{h['command_id']} 收口后补跑，增量 {delta:g}", delta),
            )
            cid = cur.lastrowid
            con.execute(
                "INSERT INTO half_cut(command_id, phase, note) VALUES (?,?,?)",
                (cid, "queued", f"点动排队笔，挂在半截 #{h['command_id']} 之后，待收口唤醒"),
            )
            log(con, "jog-queue", f"{axis_id} 忙轴点动 #{cid} 已排队（半截 #{h['command_id']} 在挂），收口后补跑增量 {delta:g}")
            return {"结果": "忙轴排队", "中点半截号": h["command_id"], "说明": f"轴忙，点动 {cid} 已排队，半截 {h['command_id']} 收口后自动补跑", "指令号": cid}

        # —— 空闲轴：两档都直接成功 ——
        target = ax["pos"] + delta
        note = ""
        if p["soft_limit"] == "reject" and (target < ax["soft_min"] or target > ax["soft_max"]):
            log(con, "reject", f"{axis_id} 点动越软限拒发")
            return {"结果": "拒发", "说明": f"目标 {target:.1f} 越出软限 [{ax['soft_min']},{ax['soft_max']}]"}
        if p["soft_limit"] == "clamp":
            clamped = min(max(target, ax["soft_min"]), ax["soft_max"])
            if clamped != target:
                note = f"软限夹到 {clamped:.1f}"
                target = clamped
        if p["speed_cap"] == "cap" and spd > ax["vel_limit"]:
            note = (note + " · " if note else "") + f"限速帽 {spd}"
        cur = con.execute(
            "INSERT INTO commands(axis_id, kind, target, speed, status, note, delta) VALUES (?,?,?,?, 'running', ?, ?)",
            (axis_id, "jog", target, spd, note, delta),
        )
        cid = cur.lastrowid
        con.execute("UPDATE axes SET pos=?, state='moving' WHERE id=?", (target, axis_id))
        con.execute("UPDATE commands SET status='done' WHERE id=?", (cid,))
        con.execute("UPDATE axes SET state='idle' WHERE id=?", (axis_id,))
        log(con, "jog", f"{axis_id} → {target:.1f} @ {spd}")
        return {"结果": "点动完成", "说明": f"{axis_id} 到 {target:.1f}" + (f"（{note}）" if note else ""), "指令号": cid}


def enqueue_goto(axis_id: str, target: float, speed: float | None = None):
    with db() as con:
        ax = one(con, "SELECT * FROM axes WHERE id=?", (axis_id,))
        if not ax:
            return {"结果": "失败", "说明": "轴不存在"}
        e = _estop(con)
        if e and e["engaged"]:
            return {"结果": "拒动", "说明": "急停柱按下"}
        if not _interlocks_ok(con):
            return {"结果": "拒动", "说明": "互锁环未合"}
        p = _policy(con)
        note = ""
        t = target
        if p["soft_limit"] == "reject" and (t < ax["soft_min"] or t > ax["soft_max"]):
            return {"结果": "拒发", "说明": "到位目标越软限"}
        if p["soft_limit"] == "clamp":
            t = min(max(t, ax["soft_min"]), ax["soft_max"])
            if t != target:
                note = f"软限夹到 {t:.1f}"
        spd = speed if speed is not None else ax["vel_limit"]
        if p["speed_cap"] == "cap" and spd > ax["vel_limit"]:
            spd = ax["vel_limit"]
            note = (note + " · " if note else "") + f"限速帽 {spd}"
        if p["speed_cap"] == "reject" and speed is not None and speed > ax["vel_limit"]:
            return {"结果": "拒发", "说明": "速度超轴限"}
        cur = con.execute(
            "INSERT INTO commands(axis_id, kind, target, speed, status, note) VALUES (?,?,?,?, 'done', ?)",
            (axis_id, "goto", t, spd, note),
        )
        con.execute("UPDATE axes SET pos=?, state='idle' WHERE id=?", (t, axis_id))
        log(con, "goto", f"{axis_id} goto {t:.1f}")
        return {"结果": "到位完成", "说明": f"{axis_id} → {t:.1f}", "指令号": cur.lastrowid}


def start_half(axis_id: str, target: float):
    with db() as con:
        ax = one(con, "SELECT * FROM axes WHERE id=?", (axis_id,))
        if not ax:
            return {"结果": "失败", "说明": "轴不存在"}
        e = _estop(con)
        if e and e["engaged"]:
            return {"结果": "拒动", "说明": "急停中"}
        if not _interlocks_ok(con):
            return {"结果": "拒动", "说明": "互锁未合"}
        mid = (ax["pos"] + target) / 2.0
        cur = con.execute(
            "INSERT INTO commands(axis_id, kind, target, speed, status, note) VALUES (?,?,?,?, 'running', '半截在途')",
            (axis_id, "half", target, ax["vel_limit"]),
        )
        cid = cur.lastrowid
        con.execute("UPDATE axes SET pos=?, state='moving' WHERE id=?", (mid, axis_id))
        con.execute(
            "INSERT INTO half_cut(command_id, phase, note) VALUES (?,?,?)",
            (cid, "mid", f"已到中点 {mid:.1f}，待确认收口或回退"),
        )
        log(con, "half", f"{axis_id} 半截令 #{cid} 停在中点")
        return {"结果": "半截挂起", "说明": f"指令 {cid} 在中点 {mid:.1f}", "指令号": cid, "中点": mid}


def _drain_queued_jogs(con, axis_id: str):
    """收口成功后唤醒该轴全部排队点动：按入队顺序把增量落到轴角。"""
    queued = rows(
        con,
        "SELECT * FROM commands WHERE axis_id=? AND kind='jog' AND status='queued' ORDER BY id",
        (axis_id,),
    )
    if not queued:
        return 0, []
    p = _policy(con)
    done_ids = []
    for c in queued:
        ax = one(con, "SELECT * FROM axes WHERE id=?", (axis_id,))
        delta = c["delta"] if c["delta"] is not None else 0.0
        target = ax["pos"] + delta
        if p["soft_limit"] == "reject" and (target < ax["soft_min"] or target > ax["soft_max"]):
            # 安全软限拒发档：显式终态、可核，绝不静默；常规在限内的排队笔不受影响
            con.execute(
                "UPDATE commands SET status='rejected', note=? WHERE id=?",
                (f"收口补跑越软限 [{ax['soft_min']},{ax['soft_max']}]，安全拒发", c["id"]),
            )
            con.execute("UPDATE half_cut SET phase='aborted' WHERE command_id=? AND phase='queued'", (c["id"],))
            log(con, "jog-reject", f"{axis_id} 排队点动 #{c['id']} 收口补跑越软限，安全拒发")
            continue
        if p["soft_limit"] == "clamp":
            target = min(max(target, ax["soft_min"]), ax["soft_max"])
        con.execute("UPDATE axes SET pos=?, state='moving' WHERE id=?", (target, axis_id))
        con.execute(
            "UPDATE commands SET status='done', target=?, note=? WHERE id=?",
            (target, f"半截收口后补跑完成，增量 {delta:g}", c["id"]),
        )
        con.execute("UPDATE half_cut SET phase='done' WHERE command_id=? AND phase='queued'", (c["id"],))
        log(con, "jog-drain", f"{axis_id} 排队点动 #{c['id']} 收口后补跑 → {target:.1f}")
        done_ids.append(c["id"])
    con.execute("UPDATE axes SET state='idle' WHERE id=?", (axis_id,))
    return len(done_ids), done_ids


def finish_half(commit: bool):
    with db() as con:
        # 权威只认停在中点的半截令本身；排队点动在 half_cut 里是 phase='queued' 的随附行，不能顶替
        h = one(con, "SELECT * FROM half_cut WHERE phase='mid' ORDER BY id DESC LIMIT 1")
        if not h:
            return {"结果": "无半截", "说明": "没有待收口的半截令"}
        cmd = one(con, "SELECT * FROM commands WHERE id=?", (h["command_id"],))
        if not cmd:
            return {"结果": "失败", "说明": "指令丢失"}
        axis_id = cmd["axis_id"]
        ax = one(con, "SELECT * FROM axes WHERE id=?", (axis_id,))
        if commit:
            con.execute("UPDATE axes SET pos=?, state='idle' WHERE id=?", (cmd["target"], axis_id))
            con.execute("UPDATE commands SET status='done', note='半截收口到位' WHERE id=?", (cmd["id"],))
            con.execute("UPDATE half_cut SET phase='committed' WHERE id=?", (h["id"],))
            log(con, "half", f"半截 #{cmd['id']} 收口到 {cmd['target']}")
            # 收口成功才唤醒排队点动；它们必须在这一拍完成并体现在最终角
            n, done_ids = _drain_queued_jogs(con, axis_id)
            ax2 = one(con, "SELECT * FROM axes WHERE id=?", (axis_id,))
            tail = f"；排队点动 {n} 笔已补跑 {done_ids}，最终角 {ax2['pos']:.1f}" if n else "；无排队点动"
            return {
                "结果": "半截收口",
                "说明": f"{axis_id} 到 {cmd['target']}{tail}",
                "半截号": cmd["id"],
                "补跑笔数": n,
                "补跑指令号": done_ids,
                "收口后角": ax2["pos"],
            }
        # 回退：排队点动一律不补跑，转中止终态，轴停在中点
        queued = rows(
            con,
            "SELECT * FROM commands WHERE axis_id=? AND kind='jog' AND status='queued' ORDER BY id",
            (axis_id,),
        )
        for c in queued:
            con.execute(
                "UPDATE commands SET status='aborted', note=? WHERE id=?",
                ("半截回退，排队点动不补跑", c["id"]),
            )
            con.execute("UPDATE half_cut SET phase='aborted' WHERE command_id=? AND phase='queued'", (c["id"],))
            log(con, "jog-abort", f"{axis_id} 排队点动 #{c['id']} 随半截回退中止，不补跑")
        con.execute("UPDATE axes SET state='idle' WHERE id=?", (axis_id,))
        con.execute("UPDATE commands SET status='aborted', note='半截回退' WHERE id=?", (cmd["id"],))
        con.execute("UPDATE half_cut SET phase='aborted' WHERE id=?", (h["id"],))
        log(con, "half", f"半截 #{cmd['id']} 回退，轴停在 {ax['pos'] if ax else '?'}，排队笔 {len(queued)} 支不补跑")
        return {"结果": "半截回退", "说明": f"指令 {cmd['id']} 已中止，轴保持当前角；排队点动 {len(queued)} 支未补跑", "半截号": cmd["id"]}


def add_segment(name: str, axis_id: str, waypoints: str):
    with db() as con:
        con.execute(
            "INSERT INTO segments(name, axis_id, waypoints, status) VALUES (?,?,?, 'draft')",
            (name, axis_id, waypoints),
        )
        log(con, "segment", f"轨迹段 {name} 草稿")
        return {"结果": "已登记", "说明": f"轨迹段 {name}"}


def run_segment(sid: int):
    with db() as con:
        seg = one(con, "SELECT * FROM segments WHERE id=?", (sid,))
        if not seg:
            return {"结果": "失败", "说明": "无此轨迹段"}
        e = _estop(con)
        if e and e["engaged"]:
            return {"结果": "拒跑", "说明": "急停中"}
        if not _interlocks_ok(con):
            return {"结果": "拒跑", "说明": "互锁未合"}
        pts = [float(x.strip()) for x in seg["waypoints"].split(",") if x.strip()]
        if not pts:
            return {"结果": "失败", "说明": "路点空"}
        ax = one(con, "SELECT * FROM axes WHERE id=?", (seg["axis_id"],))
        p = _policy(con)
        last = pts[-1]
        if p["soft_limit"] == "reject" and ax and (last < ax["soft_min"] or last > ax["soft_max"]):
            con.execute("UPDATE segments SET status='rejected' WHERE id=?", (sid,))
            return {"结果": "拒跑", "说明": "末点越软限"}
        if p["soft_limit"] == "clamp" and ax:
            last = min(max(last, ax["soft_min"]), ax["soft_max"])
        con.execute("UPDATE axes SET pos=?, state='idle' WHERE id=?", (last, seg["axis_id"]))
        con.execute("UPDATE segments SET status='done' WHERE id=?", (sid,))
        con.execute(
            "INSERT INTO commands(axis_id, kind, target, speed, status, note) VALUES (?,?,?,?, 'done', ?)",
            (seg["axis_id"], "segment", last, ax["vel_limit"] if ax else 0, seg["name"]),
        )
        log(con, "segment", f"轨迹段 {seg['name']} 跑完 → {last}")
        return {"结果": "轨迹完成", "说明": f"{seg['name']} 末点 {last}"}


def list_events():
    with db() as con:
        return rows(con, "SELECT * FROM events ORDER BY id DESC LIMIT 100")


def list_half():
    with db() as con:
        return rows(con, "SELECT * FROM half_cut ORDER BY id DESC LIMIT 20")


def verify():
    with db() as con:
        axes = rows(con, "SELECT * FROM axes")
        open_cmds = rows(con, "SELECT * FROM commands WHERE status IN ('queued','running','held')")
        e = _estop(con)
        bad = []
        for ax in axes:
            if e and e["engaged"] and ax["state"] != "estop":
                bad.append(f"{ax['id']} 急停中却非 estop 态")
            if (not e or not e["engaged"]) and ax["state"] == "estop":
                bad.append(f"{ax['id']} 急停已松仍为 estop")
            # moving 必须由一挂在中点的半截令支撑，否则轴态账是假的
            if ax["state"] == "moving" and not _open_half(con, ax["id"]):
                bad.append(f"{ax['id']} 呈运动中却无在挂半截令")
        for c in open_cmds:
            if e and e["engaged"] and c["status"] == "running":
                bad.append(f"指令 {c['id']} 急停下仍 running")
            # 排队点动必须挂在一条在挂半截之后；半截收口后不得残留 queued
            if c["status"] == "queued":
                if not _open_half(con, c["axis_id"]):
                    bad.append(f"排队点动 {c['id']} 无在挂半截（收口后未唤醒/未清）")
        ok = len(bad) == 0
        queued_n = len(rows(con, "SELECT id FROM commands WHERE status='queued'"))
        return {
            "结果": "合缝" if ok else "撕裂",
            "说明": "指令册与轴态一致" if ok else "；".join(bad),
            "对齐": ok,
            "轴数": len(axes),
            "未完指令": len(open_cmds),
            "排队点动": queued_n,
            "急停": bool(e and e["engaged"]),
        }
