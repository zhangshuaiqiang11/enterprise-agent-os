// 只接受能完整解释的范围。含歧义、未支持条件或冲突时保留草稿。
const tasks = ["设备", "账号", "知识库"];
const roles = /前端|后端|测试|运维|算法|数据|产品|设计|运营|市场|销售|客服|HRBP|HR|财务|法务|行政|采购|专利代理|商标/g;

export function planScope(text: unknown) {
  if (typeof text !== "string" || !text.trim() || text.length > 300) {
    throw new Error("请输入 1 至 300 字的入职需求。");
  }
  let raw = text.toUpperCase().replace(/\s+/g, "");
  const jobs = raw.match(roles) || [];
  if (jobs.length !== 1) throw new Error("请写明一个岗位，例如「前端入职，只要账号，不需要设备」。");
  const tags = ["远程", "重度编译", "出差"].filter(t => raw.includes(t));
  raw = raw.replace(roles, "").replace(/远程|重度编译|出差/g, "");
  const yes = new Set<string>();
  const no = new Set<string>();
  let only: string[] | undefined;
  for (const part of raw.split(/[，,；;。]/)) {
    const words = part.replace(/^(?:我是|请帮我|帮我|请)?(?:岗位|岗|工程师|师)?(?:新人|新员工)?(?:入职)?/, "")
      .replace(/建议$/, "");
    if (!words) continue;
    const group = words.match(/^(不需要|不要|不用|无需|只需要|只要|仅需|需要|给出|申请|安排|办理)?(?:开通|开|申请|办理)?((?:设备|账号|知识库)(?:(?:、|和|及|与)?(?:设备|账号|知识库))*)$/);
    if (!group) throw new Error("有条件无法确认。请把岗位、要办和不办的项目分开写，例如「前端入职，只要账号，不需要设备」。");
    const target = /^(不需要|不要|不用|无需)$/.test(group[1] || "") ? no : yes;
    const items = tasks.filter(task => group[2].includes(task));
    if (/^(只需要|只要|仅需)$/.test(group[1] || "")) {
      if (only) throw new Error("请把仅需的项目写在同一组。");
      only = items;
    }
    for (const task of items) target.add(task);
  }
  if (only && yes.size !== only.length) throw new Error("仅需范围与其他办理项不一致，请修改。");
  if (tasks.some(t => yes.has(t) && no.has(t))) throw new Error("同一项目同时出现在办理和排除项中，请修改。");
  if (!yes.size && (no.size || !raw.includes("入职"))) throw new Error("请明确要办理的项目，可选设备、账号和知识库。");
  const include = tasks.filter(t => yes.has(t));
  const omit = tasks.filter(t => !yes.has(t));
  return {
    text: ["入职", jobs[0], ...tags, ...include].join(" "),
    role: jobs[0], include, omit, tags,
  };
}
