import http from "../api/http";
import type { InterruptOption } from "../types/studio";

export type Profile = {
  position: string | null; department: string | null; grade: string | null;
  positions: { name: string; department: string }[]; grades: string[];
  delegated: boolean; review: boolean;
  include: string[]; omit: string[]; tags: string[];
  advice?: Record<string, string>;
};

// 在聊天里提问并在输入框上方给出选项，返回所选 value；用户放弃时返回 null
export type ChatAsk = (body: string, options: InterruptOption[]) => Promise<string | null>;

const cancel: InterruptOption = { label: "返回修改", value: "cancel" };

// 目录与业务校验都在服务端。待补的信息在本次确认中保留原文。
export async function planScope(input: Record<string, unknown>, ask: ChatAsk) {
  const payload = { ...input };
  const preview = async () => (await http.post<Profile>("/studio/plan/preview", payload)).data;
  const pick = async (body: string, options: InterruptOption[]) => {
    const value = await ask(body, [...options, cancel]);
    if (!value || value === "cancel") throw "cancel";
    return value;
  };
  let info = await preview();
  // 首次预览抽取出的办理范围固定下来，后续预览与提交都沿用，避免范围漂移
  payload.include = info.include;
  payload.tags = info.tags;
  const scopeLine = "办理范围：" + ["HR 报到", ...info.include].join("、") +
    (info.omit.length ? "；不办理：" + info.omit.join("、") : "");
  if (!info.position) {
    payload.position = await pick(
      `请确认新人岗位。\n${scopeLine}`,
      info.positions.map(p => ({ label: `${p.department} · ${p.name}`, value: p.name })),
    );
    info = await preview();
  }
  if (!info.grade) {
    payload.grade = await pick(
      `请确认新人职级（管理权限需另行核验）。\n${[info.department, info.position].filter(Boolean).join(" · ")}\n${scopeLine}`,
      info.grades.map(g => ({ label: g, value: g })),
    );
    info = await preview();
  }
  if (!info.position || !info.grade) throw new Error("岗位或职级尚未确认");
  payload.position = info.position;
  payload.grade = info.grade;
  const lines = [
    "请核对入职范围：",
    [info.department, info.position, info.grade, info.delegated ? "代办" : "本人"].join(" · "),
    "规划范围 · " + ["HR 报到", ...info.include].join("、"),
    info.omit.length ? "不办理 · " + info.omit.join("、") : "",
    info.tags.length ? "条件 · " + info.tags.join("、") : "",
    ...Object.values(info.advice || {}),
    info.review ? "管理范围须通过组织任命和权限审批核验。" : "",
    payload.live ? "将调用真实模型，仅生成建议。" : "离线规划，仅生成建议。",
  ].filter(Boolean);
  await pick(lines.join("\n"), [{ label: "按此范围生成方案", value: "confirm" }]);
  return payload;
}
