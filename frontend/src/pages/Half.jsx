import React, { useEffect, useState } from "react";
import { api } from "../api";
import { formatResult, stateZh } from "../format";

export default function Half() {
  const [axes, setAxes] = useState([]);
  const [axisId, setAxisId] = useState("J2");
  const [target, setTarget] = useState(100);
  const [list, setList] = useState([]);
  const [msg, setMsg] = useState("");
  const [bad, setBad] = useState(false);
  const load = () => {
    api.halfList().then(setList);
    api.axes().then(setAxes);
  };
  useEffect(() => { api.axes().then((a) => setAxes(a)); load(); }, []);
  const act = async (fn) => {
    try {
      const r = await fn();
      setMsg(formatResult(r));
      setBad(String(r.结果 || "").includes("拒") || String(r.结果 || "").includes("失败"));
    } catch (e) {
      setMsg(String(e.message || e));
      setBad(true);
    }
    load();
  };
  return (
    <div className="page">
      <h2>半截令</h2>
      <p className="sub">运动走到中点挂起。收口继续到位于同一拍唤醒该轴排队点动；回退则中止，排队点动不补跑。半截号与第二笔（点动）号分开记。</p>
      <div className="panel">
        <div className="row">
          <label>轴</label>
          <select value={axisId} onChange={(e) => setAxisId(e.target.value)}>
            {axes.map((a) => <option key={a.id} value={a.id}>{a.id} {a.name}（{stateZh(a.state)}）</option>)}
          </select>
          <label>目标</label>
          <input value={target} onChange={(e) => setTarget(e.target.value)} />
          <button type="button" onClick={() => act(() => api.halfStart({ axis_id: axisId, target: Number(target) }))}>起半截</button>
          <button type="button" className="ghost" onClick={() => act(() => api.halfFinish(true))}>收口</button>
          <button type="button" className="danger" onClick={() => act(() => api.halfFinish(false))}>回退</button>
        </div>
        <table>
          <thead><tr><th>半截/点动号</th><th>关联指令</th><th>阶段</th><th>说明</th></tr></thead>
          <tbody>
            {list.map((h) => (
              <tr key={h.id}><td>{h.id}</td><td>{h.command_id}</td><td>{stateZh(h.phase)}</td><td>{h.note}</td></tr>
            ))}
          </tbody>
        </table>
        <p className="sub" style={{ marginTop: 12 }}>
          轴角：{axes.map((a) => `${a.id}=${Number(a.pos).toFixed(1)}°（${stateZh(a.state)}）`).join(" ｜ ")}
        </p>
        {msg && <div className={"flash" + (bad ? " bad" : "")}>{msg}</div>}
      </div>
    </div>
  );
}
