type Result = {id:string; status:string; actual:Record<string,unknown>; expected:Record<string,unknown>};
type Report = {baseline:{results:Result[]}; candidate:{results:Result[]}};
type Summary = {ordering:string;event_count:number|null;checks:Record<string,string>;details?:Record<string,string>;metrics?:Record<string,number>;facts?:Record<string,string|number|boolean>;origin?:string;score_state?:string;evaluation_id?:string};

export function showPanel(modal:HTMLDialogElement, runId:string|null|undefined, fetchData:(url:string)=>Promise<unknown>){
  let active=true, seq=0;
  const el=(tag:string, text="", style="")=>{
    const n=document.createElement(tag);
    n.textContent=text;
    n.className=style;
    return n;
  };
  const button=(name:string, fn:()=>void)=>{
    const b=document.createElement("button");
    b.type="button"; b.textContent=name; b.onclick=fn;
    return b;
  };
  const head=el("header"), actions=el("nav"), body=el("section");
  body.setAttribute("aria-live","polite");
  head.append(el("h2","评测证据"),button("关闭",()=>modal.close()));
  const real=button("当前运行",()=>load(false)), ref=button("第八课对照实验",()=>load(true));
  real.disabled=!runId;
  actions.append(real,ref);
  modal.replaceChildren(head,actions,body);
  if(!modal.open) modal.showModal();
  const row=(label:string,status:string)=>{
    const line=el("div","","d06-row");
    const badge=el("strong",status);
    if(status==="PASS" || status==="FAIL") badge.className="d06-"+status;
    line.append(el("span",label),badge); body.append(line);
  };
  const display=(r:Summary)=>{
    const scored = r.score_state==="labeled" && r.evaluation_id;
    body.replaceChildren(el("p",(scored?"真实运行 · 已对照冻结标签":"真实运行 · 尚未评分")+" · "+(runId||"")+" · 未执行发布判定"));
    row("事件数",String(r.event_count??"未采集"));
    row("事件序号严格递增",r.ordering);
    if(r.facts && Object.keys(r.facts).length){
      body.append(el("h3","实际运行观测"));
      const fields:Record<string,string>={job_status:"任务状态",attempt:"尝试次数",all_verified:"完整性自检",retry_exhausted:"重试耗尽",error_code:"错误码",job_started_count:"任务开始次数",job_completed_count:"任务完成次数",cleanup_pending_count:"清理事件数",quote_report_selfcheck_passed:"报价报告自检通过项",quote_report_selfcheck_total:"报价报告自检总项",submit_to_draft_ms:"提交至草稿 (ms)",draft_to_decision_ms:"草稿至审批 (ms)"};
      for(const [key,value] of Object.entries(r.facts))row(fields[key]??key,String(value));
    }
    const names:Record<string,string>={"03":"模型与恢复","04":"权限","05":"工具与技能","06":"检索与引用","07":"协作与记忆","08":"基础设施"};
    for(const [key,name] of Object.entries(names)){
      row(key+" "+name,r.checks[key]??"UNOBSERVED");
    }
    if(r.details) {
      body.append(el("h3","已配置的断言"));
      for(const [key,s] of Object.entries(r.details))row(key,s);
      for(const [key,n] of Object.entries(r.metrics??{}))row(key,String(n));
    }
    body.append(el("p","UNOBSERVED 表示缺少对应证据。通过只覆盖已配置的断言。"));
  };
  const samples=(r:Report)=>{
    const after=r.candidate.results, before=r.baseline.results;
    const count=(items:Result[])=>items.filter(x=>x.status==="PASS").length;
    body.replaceChildren(el("p","隔离样例 · 不计入当前业务运行"));
    body.append(el("h3","基线 "+count(before)+"/"+before.length+" → 候选 "+count(after)+"/"+after.length));
    const controls=el("div","","d06-filter"), list=el("div");
    const labels:Record<string,string>={S:"沙箱",F:"文件",Q:"队列",D:"查询"};
    const render=(key:string)=>{
      list.replaceChildren();
      for(const x of after){
        const b=before.find(y=>y.id===x.id);
        if(key==="bad" && x.status==="PASS") continue;
        if(key.length===1 && !x.id.startsWith("08-"+key+"-"))continue;
        const item=document.createElement("details");
        item.append(el("summary",x.id+"　"+(b?.status??"缺失")+" → "+x.status),
          el("pre",JSON.stringify({"预期":x.expected,"基线":b?.actual,"候选":x.actual},null,2)));
        list.append(item);
      }
      if(!list.childElementCount)list.append(el("p","没有符合条件的案例"));
    };
    for(const [key,name] of Object.entries({all:"全部",...labels,bad:"候选未通过"})){
      controls.append(button(name,()=>render(key)));
    }
    body.append(controls,list);render("all");
  };
  async function load(reference:boolean){
    const id=++seq;
    ref.setAttribute("aria-pressed",String(reference));
    real.setAttribute("aria-pressed",String(!reference));
    body.replaceChildren(el("p","正在读取…"));
    try{
      const url="/day06/evidence/"+(reference?"reference":"runs/"+encodeURIComponent(runId||""));
      const data=await fetchData(url);
      if(!active||id!==seq)return;
      if(reference) samples(data as Report); else display(data as Summary);
    }catch{
      if(active&&id===seq)body.replaceChildren(el("p","证据读取失败，请检查运行权限及服务连接。"));
    }
  }
  void load(!runId);
  return ()=>{active=false;modal.replaceChildren();};
}
