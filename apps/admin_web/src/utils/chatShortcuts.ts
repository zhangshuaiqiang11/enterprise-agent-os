import type { Row } from "../types/studio";
import { ago, roleLabel } from "./studioChat.ts";

export type ChatShortcut = { title: string; hint: string } & (
  | { kind: "history"; id: string }
  | { kind: "query"; draft: string }
  | { kind: "catalog"; path: "/catalog/agents" | "/catalog/mcp" | "/catalog/skills" }
);

export type ShortcutResource = { id: string; name: string; kind: "agent" | "kb" | "connector" | "skill" };

export function chatShortcuts(
  query: string,
  threads: Row[],
  active: string,
  permissions: string[],
  resources: ShortcutResource[] = [],
): ChatShortcut[] {
  const term = query.trim().toLowerCase();
  const results: ChatShortcut[] = [];
  const match = (value: string) => value.toLowerCase().includes(term);
  if (permissions.includes("agent:invoke")) {
    const review = /^review-\d+$/.test(term);
    const quote = /^quote-[a-z0-9-]+$/.test(term);
    if (permissions.includes("review:read") && (review || match("审批查询 MCP get_case_review review"))) {
      results.push({ kind: "query", title: "查询审批单", hint: review ? "填入 " + term : "填写单号后发送",
        draft: "查询审批单 " + (review ? term : "review-") });
    }
    if (permissions.includes("quote:read") && (quote || match("报价查询 quote"))) {
      results.push({ kind: "query", title: "查询报价", hint: quote ? "填入 " + term : "填写单号后发送",
        draft: "查询报价 " + (quote ? term : "quote-") });
    }
  }
  if (permissions.includes("agent:invoke") && term && /^(agent|agents|智能体|代理)$/i.test(term)) {
    results.push({kind:"catalog", title:"Agent 目录", hint:"在对话中选择", path:"/catalog/agents"});
  }
  if (permissions.includes("agent:invoke") || permissions.includes("iam:manage")) {
    if (term && match("MCP 工具目录")) results.push({ kind: "catalog", title: "MCP 目录", hint: "查看工具", path: "/catalog/mcp" });
    if (term && match("Skill 技能目录")) results.push({ kind: "catalog", title: "Skill 目录", hint: "查看技能", path: "/catalog/skills" });
  }
  if (permissions.includes("agent:invoke")) {
    for (const resource of resources) {
      if (results.length >= 12) break;
      const label = ({agent:"Agent",kb:"知识库",connector:"MCP 工具",skill:"Skill 技能"})[resource.kind];
      if (match(label+" "+resource.name+" "+resource.id)) {
        results.push({kind:"query",title:resource.name,hint:label+" · 填写任务",
                      draft:resource.kind==="connector" ? "@connector:"+resource.id+" {}" :
                        resource.kind==="skill" && resource.id==="quote-brief" ? "@skill:quote-brief quote-" :
                        "@"+resource.kind+":"+resource.id+" "});
      }
    }
    if(term && match("MCP 工具 公开搜索") && permissions.includes("web:search")){
      results.push({kind:"query",title:"公开网页搜索",hint:"填写公开搜索词",draft:"@tool:public_web_search "});
    }
    if(term && match("Skill 报价答复 quote-brief") && permissions.includes("quote:read")){
      results.push({kind:"query",title:"报价答复草稿",hint:"指定单号",draft:"@skill:quote-brief quote-"});
    }
  }
  const referencing = /^(引用|history)/i.test(term);
  const referenceTerm = term.replace(/^(引用|history)\s*/i,"");
  for (const row of threads) {
    if (row.id === active) continue;
    const title = roleLabel(row.summary || row.name);
    if (referencing && row.mode==="chat" && /^[a-f0-9]{32}$/.test(row.id) &&
        [title,row.name,row.id].join(" ").toLowerCase().includes(referenceTerm)) {
      results.push({kind:"query",title:"引用 "+title,hint:"引用最近回答",draft:"@history:"+row.id});
    } else if (match([title, row.name, row.id, "历史会话"].join(" "))) {
      results.push({ kind: "history", id: row.id, title, hint: "打开会话 " + ago(row.updated) });
    }
    if (results.length >= 12) break;
  }
  return results;
}
