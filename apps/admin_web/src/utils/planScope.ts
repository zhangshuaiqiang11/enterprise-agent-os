import { h } from "vue";
import { ElMessage, ElMessageBox } from "element-plus";
import http from "../api/http";

export type Profile = {
  position: string | null; department: string | null; grade: string | null;
  positions: { name: string; department: string }[]; grades: string[];
  delegated: boolean; review: boolean;
  include: string[]; omit: string[]; tags: string[];
  advice?: Record<string, string>;
};

// 目录与业务校验都在服务端。待补的信息在本次确认中保留原文。
export async function planScope(input: Record<string, unknown>) {
  const payload = { ...input };
  const preview = async () => (await http.post<Profile>("/studio/plan/preview", payload)).data;
  let info = await preview();
  if (!info.position || !info.grade) {
    const position = info.position;
    const grade = info.grade;
    const select = (label: string, name: "position" | "grade", options: string[][]) =>
      h("label", {style:"display:block;margin-top:14px"}, [
        label,
        h("select", {
          style:"display:block;width:100%;padding:10px;margin-top:5px;border:1px solid #a5b8c5;border-radius:8px;background:white;color:#163541",
          onChange: (event: Event) => { payload[name] = (event.target as HTMLSelectElement).value; },
        }, [h("option", {value:""}, "请选择"), ...options.map(([v, t]) => h("option", {value:v}, t))]),
      ]);
    await ElMessageBox.confirm(h("div", [
      h("b", [info.department, position, grade].filter(Boolean).join(" · ") || "还需确认岗位与职级"),
      h("p", "已保留办理范围 · " + ["HR 报到", ...info.include].join("、")),
      info.omit.length ? h("p", "不办理 · " + info.omit.join("、")) : null,
      position ? null : select("新人岗位", "position", info.positions.map(p => [p.name, p.department + " · " + p.name])),
      grade ? null : select("新人职级", "grade", info.grades.map(g => [g,g])),
      h("p", {style:"font-size:12px;color:#607083;margin-top:12px"}, "填写新人的岗位和职级。管理权限需另行核验。"),
    ]), "补充入职信息", {
      confirmButtonText:"下一步", cancelButtonText:"返回修改", closeOnClickModal:false,
      beforeClose(action, box, done) {
        if (action === "confirm") {
          const missing: string[] = [];
          if (!position && !payload.position) missing.push("新人岗位");
          if (!grade && !payload.grade) missing.push("新人职级");
          if (missing.length) {
            box.confirmButtonText = "请补齐后再点";
            ElMessage.warning(`请先选择：${missing.join("、")}`);
            return;
          }
        }
        done();
      },
    });
    info = await preview();
  }
  if (!info.position || !info.grade) throw new Error("岗位或职级尚未确认");
  payload.position = info.position;
  payload.grade = info.grade;
  const lines = [
    [info.department, info.position, info.grade, info.delegated ? "代办" : "本人"].join(" · "),
    "规划范围 · " + ["HR 报到", ...info.include].join("、"),
    info.omit.length ? "不办理 · " + info.omit.join("、") : "",
    info.tags.length ? "条件 · " + info.tags.join("、") : "",
    ...Object.values(info.advice || {}),
    info.review ? "管理范围须通过组织任命和权限审批核验。" : "",
    payload.live ? "将调用真实模型，仅生成建议。" : "离线规划，仅生成建议。",
  ].filter(Boolean);
  await ElMessageBox.confirm(h("div", lines.map(line => h("p", {style:"margin:6px 0"}, line))),
    "核对入职范围", {confirmButtonText:"按此范围生成方案", cancelButtonText:"返回修改", closeOnClickModal:false});
  return payload;
}
