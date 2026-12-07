/** 接口结果收人话，禁止页面直接吐原始 JSON。 */
export function formatResult(x) {
  if (x == null) return "";
  if (typeof x === "string") return x;
  if (typeof x !== "object") return String(x);
  if (Array.isArray(x)) return `共 ${x.length} 条`;
  const parts = [];
  if (x.结果) parts.push(String(x.结果));
  if (x.说明) parts.push(String(x.说明));
  if (x.指令号 != null) parts.push(`指令 ${x.指令号}`);
  if (x.中点半截号 != null) parts.push(`在挂半截 ${x.中点半截号}`);
  if (x.半截号 != null) parts.push(`半截号 ${x.半截号}`);
  if (x.中点 != null) parts.push(`中点 ${x.中点}`);
  if (x.补跑笔数 != null) parts.push(`补跑 ${x.补跑笔数} 笔`);
  if (Array.isArray(x.补跑指令号) && x.补跑指令号.length) parts.push(`补跑号 ${x.补跑指令号.join(",")}`);
  if (x.收口后角 != null) parts.push(`收口后角 ${Number(x.收口后角).toFixed(1)}`);
  if (x.排队点动 != null) parts.push(`排队点动 ${x.排队点动}`);
  if (x.对齐 != null) parts.push(x.对齐 ? "合缝" : "撕裂");
  if (x.轴数 != null) parts.push(`轴 ${x.轴数}`);
  if (x.未完指令 != null) parts.push(`未完令 ${x.未完指令}`);
  if (x.急停 != null) parts.push(x.急停 ? "急停中" : "急停松开");
  if (x.soft_limit) parts.push(`软限 ${x.soft_limit}`);
  if (x.speed_cap) parts.push(`限速 ${x.speed_cap}`);
  if (x.engaged != null) parts.push(x.engaged ? `急停·${x.reason || ""}` : "急停松开");
  if (parts.length) return parts.join(" · ");
  return Object.keys(x)
    .map((k) => `${k} ${x[k]}`)
    .join(" · ");
}

export function axisLabel(a) {
  if (!a) return "";
  return `${a.id} ${a.name} · 角 ${Number(a.pos).toFixed(1)} · 软限[${a.soft_min},${a.soft_max}] · 限速 ${a.vel_limit} · ${stateZh(a.state)}`;
}

export function stateZh(s) {
  return ({
    idle: "空闲",
    moving: "运动中",
    held: "冻结",
    estop: "急停切断",
    queued: "排队中",
    running: "在途",
    done: "完成",
    rejected: "已拒发",
    aborted: "已中止",
    cut: "已切断",
  }[s] || s);
}

export function busyJogZh(v) {
  return v === "reject" ? "忙则拒发" : "忙则排队";
}

export function cmdLabel(c) {
  if (!c) return "";
  return `#${c.id} ${c.axis_id} ${c.kind} → ${c.target ?? "-"} @${c.speed ?? "-"} · ${c.status}${c.note ? " · " + c.note : ""}`;
}
