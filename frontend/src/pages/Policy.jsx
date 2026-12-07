import React, { useEffect, useState } from "react";
import { api } from "../api";
import { busyJogZh, formatResult } from "../format";

export default function Policy() {
  const [p, setP] = useState(null);
  const [msg, setMsg] = useState("");
  const load = () => api.policy().then(setP);
  useEffect(() => { load(); }, []);
  if (!p) return <div className="page"><h2>限幅钉</h2></div>;
  const save = async () => {
    const r = await api.setPolicy({
      soft_limit: p.soft_limit,
      speed_cap: p.speed_cap,
      estop_clears_queue: !!p.estop_clears_queue,
      require_interlock: !!p.require_interlock,
      busy_jog: p.busy_jog === "reject" ? "reject" : "queue",
    });
    setMsg(formatResult(r));
    load();
  };
  return (
    <div className="page">
      <h2>限幅钉</h2>
      <p className="sub">软限越界怎么处置、速度超帽听谁、急停是否清队、动前是否强制互锁合上，以及忙轴（半截挂起）上点动手新插的小令怎么落。</p>
      <div className="panel">
        <div className="row">
          <label>软限</label>
          <select value={p.soft_limit} onChange={(e) => setP({ ...p, soft_limit: e.target.value })}>
            <option value="clamp">夹到边界</option>
            <option value="reject">越界拒发</option>
          </select>
          <label>限速</label>
          <select value={p.speed_cap} onChange={(e) => setP({ ...p, speed_cap: e.target.value })}>
            <option value="cap">超速封顶</option>
            <option value="reject">超速拒发</option>
          </select>
          <label>忙轴插令口</label>
          <select value={p.busy_jog === "reject" ? "reject" : "queue"} onChange={(e) => setP({ ...p, busy_jog: e.target.value })}>
            <option value="queue">忙则排队（收口后补跑）</option>
            <option value="reject">忙则拒发（当场失败不补跑）</option>
          </select>
          <span className="tag">当前：{busyJogZh(p.busy_jog)}</span>
        </div>
        <div className="row">
          <label><input type="checkbox" checked={!!p.estop_clears_queue} onChange={(e) => setP({ ...p, estop_clears_queue: e.target.checked ? 1 : 0 })} /> 急停清队</label>
          <label><input type="checkbox" checked={!!p.require_interlock} onChange={(e) => setP({ ...p, require_interlock: e.target.checked ? 1 : 0 })} /> 动前要互锁合</label>
          <button type="button" onClick={save}>保存限幅钉</button>
        </div>
        {msg && <div className="flash">{msg}</div>}
      </div>
    </div>
  );
}
