import React, { useEffect, useState } from "react";
import { api } from "../api";
import { busyJogZh, formatResult, stateZh } from "../format";

export default function Jog() {
  const [axes, setAxes] = useState([]);
  const [policy, setPolicy] = useState(null);
  const [axisId, setAxisId] = useState("J1");
  const [delta, setDelta] = useState(10);
  const [target, setTarget] = useState(40);
  const [speed, setSpeed] = useState("");
  const [msg, setMsg] = useState("");
  const [bad, setBad] = useState(false);
  const load = () => {
    api.axes().then((a) => { setAxes(a); if (a[0] && !axisId) setAxisId(a[0].id); });
    api.policy().then(setPolicy);
  };
  useEffect(load, []);
  // 忙轴：轴态 moving 且后端有半截停在中点（后端 _axis_busy 同口径）
  const movingIds = new Set(axes.filter((a) => a.state === "moving").map((a) => a.id));
  const isBusy = (id) => movingIds.has(id);
  const run = async (fn) => {
    try {
      const r = await fn();
      setMsg(formatResult(r));
      const head = String(r.结果 || "");
      setBad(head.includes("拒") || head.includes("失败"));
      load();
    } catch (e) {
      setMsg(String(e.message || e));
      setBad(true);
    }
  };
  return (
    <div className="page">
      <h2>点动手</h2>
      <p className="sub">
        相对点动或绝对到位。越软限、超限速、急停或互锁开，都会用人话回绝。
        {policy && <> 忙轴插令口当前为<b>「{busyJogZh(policy.busy_jog)}」</b>：半截挂起的忙轴上再点动，按此口排队或当场拒发。</>}
      </p>
      <div className="panel">
        <div className="row">
          <label>轴</label>
          <select value={axisId} onChange={(e) => setAxisId(e.target.value)}>
            {axes.map((a) => (
              <option key={a.id} value={a.id}>
                {a.id} {a.name}{isBusy(a.id) ? `（忙·${stateZh(a.state)}）` : `（${stateZh(a.state)}）`}
              </option>
            ))}
          </select>
          <label>点动增量</label>
          <input value={delta} onChange={(e) => setDelta(e.target.value)} />
          <label>到位角</label>
          <input value={target} onChange={(e) => setTarget(e.target.value)} />
          <label>速度(可空)</label>
          <input value={speed} onChange={(e) => setSpeed(e.target.value)} placeholder="默认轴限" />
        </div>
        <div className="row">
          <button type="button" onClick={() => run(() => api.jog({ axis_id: axisId, delta: Number(delta), speed: speed === "" ? null : Number(speed) }))}>点动</button>
          <button type="button" className="ghost" onClick={() => run(() => api.goto({ axis_id: axisId, target: Number(target), speed: speed === "" ? null : Number(speed) }))}>到位</button>
          {isBusy(axisId) && policy && (
            <span className={"tag" + (policy.busy_jog === "reject" ? " danger" : "")}>
              该轴忙：{busyJogZh(policy.busy_jog)}
            </span>
          )}
        </div>
        {msg && <div className={"flash" + (bad ? " bad" : "")}>{msg}</div>}
      </div>
    </div>
  );
}
