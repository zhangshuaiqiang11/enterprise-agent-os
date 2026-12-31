// Node 24+, minimal DOM contract test. No Vue or browser needed.
const {stripTypeScriptTypes}=require('node:module');
const fs=require('node:fs'),assert=require('node:assert/strict'),vm=require('node:vm');
class Elem{
  constructor(name){this.name=name;this.children=[];this.textContent="";}
  append(...els){this.children.push(...els)}
  replaceChildren(...els){this.children=els}
  setAttribute(k,v){this[k]=v}
  get childElementCount(){return this.children.length}
  get flat(){return [this,...this.children.flatMap(e=>e.flat)]}
  showModal(){this.open=true}
  close(){this.open=false}
  find(t){return this.flat.find(e=>e.textContent===t)}
}
const src=stripTypeScriptTypes(fs.readFileSync("apps/admin_web/src/views/trace-studio/day06Panel.ts","utf8"));
const context={document:{createElement:k=>new Elem(k)}};
vm.runInNewContext(src.replace("export function","function"),context);
const tick=()=>new Promise(resolve=>setImmediate(resolve));
(async()=>{
 const dialog=new Elem("dialog");
 const report=JSON.parse(fs.readFileSync(process.argv[2],"utf8"));
 let fail=false;
 const dispose=context.showPanel(dialog,"a/b",async url=>{
    if(fail)throw Error("fail");
    if(url.endsWith("reference"))return report;
    assert(url.endsWith("a%2Fb"));return {checks:{"08":"FAIL"},event_count:4,ordering:"PASS"};
 });
 await tick();
 assert(dialog.find("FAIL")&&dialog.find("UNOBSERVED"));
 dialog.find("第八课对照实验").onclick();await tick();
 const details=()=>dialog.flat.filter(e=>e.name==="details").length;
 assert.equal(details(),43);
 dialog.find("队列").onclick();assert.equal(details(),10);
 dialog.find("文件").onclick();assert.equal(details(),21);
 dialog.find("候选未通过").onclick();assert.equal(details(),0);
 fail=true;dialog.find("当前运行").onclick();await tick();
 assert(dialog.flat.some(e=>e.textContent.includes("读取失败")));
 dialog.find("关闭").onclick();assert(!dialog.open);dispose();
 assert.equal(dialog.childElementCount,0);
 console.log("panel-contract PASS");
})();
