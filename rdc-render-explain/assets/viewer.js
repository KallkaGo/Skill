"use strict";
const $ = id => document.getElementById(id);
const chinese=document.documentElement.lang.startsWith("zh");
const tr=(en,zh)=>chinese?zh:en;
const listSeparator=tr(", ","、");
const quantity=(n,noun,zh)=>n.toLocaleString(document.documentElement.lang)+tr(" "+noun+(n===1?"":"s"),zh);
function storyText(parts,zhSeparator=""){
  // An auto-generated result may start with the preceding sentence’s period.
  return parts.reduce((text,part)=>{
    if(!text||!part)return text||part;
    if(/^[.,;:!?。，；：！？]/.test(part))return text.trimEnd()+part;
    return text+tr(" ",zhSeparator)+part;
  },"");
}
if(chinese){
  // Translate only marked template labels, before inserting icons or capture data.
  for(const root of [document,$("bufferArt").content]){
    for(const item of root.querySelectorAll("[data-zh]")){
      const label=[...item.childNodes].find(n=>n.nodeType===Node.TEXT_NODE&&n.textContent.trim());
      label.nodeValue=item.dataset.zh;
    }
    for(const attr of ["title","aria-label","placeholder"]){
      const key="data-zh-"+attr;
      for(const item of root.querySelectorAll("["+key+"]"))item.setAttribute(attr,item.getAttribute(key));
    }
  }
}
const reports={focus:JSON.parse($("report").textContent)};
if($("frameData"))reports.frame=JSON.parse($("frameData").textContent);
if($("quickData"))reports.quick=JSON.parse($("quickData").textContent);
if(typeof rdcTextures!=="undefined"){
  for(const report of Object.values(reports)){
    for(const pic of Object.values(report.images)){
      for(const ch of ["rgb","alpha","stencil"])if(typeof pic[ch]==="number")pic[ch]=rdcTextures[pic[ch]];
    }
    if(report.masks)report.masks=report.masks.map(m=>typeof m==="number"?rdcTextures[m]:m);
  }
}
let data=reports.focus, {nodes,images,selection}=data, byEid;
const markingOnly=data.mode==="mark";
let quick=data.mode==="overview";
const paths={
 layers:"M2.5 7 12 2.5 21.5 7 12 11.5ZM2.5 12l9.5 4.5 9.5-4.5M2.5 17l9.5 4.5 9.5-4.5",
 panel:"M5 3.5h14Q22 3.5 22 7v10q0 3.5-3 3.5H5q-3 0-3-3.5V7q0-3.5 3-3.5ZM9 4v16M5.4 8h.5M5.4 11h.5",
 search:"M17.5 10a7.5 7.5 0 1 1-15 0 7.5 7.5 0 1 1 15 0ZM15.5 15.5 21 21",
 enter:"M20 5v7q0 2-2 2H4m5-5-5 5 5 5",
 target:"M20 12a8 8 0 1 1-16 0 8 8 0 1 1 16 0ZM12 2v4m0 12v4M2 12h4m12 0h4M12 10.5a1.5 1.5 0 1 1 0 3 1.5 1.5 0 1 1 0-3Z",
 flow:"M3 3h7v6H3zM14 15h7v6h-7zM6.5 9v6a3 3 0 0 0 3 3H14M14 3h7v6h-7zM10 6h4",
 picture:"M5 3.5h14q2.5 0 2.5 2.5v12q0 2.5-2.5 2.5H5q-2.5 0-2.5-2.5V6q0-2.5 2.5-2.5ZM3 17l5-5 4 4 5-6 4 4M10 8.5a1.5 1.5 0 1 1-3 0 1.5 1.5 0 1 1 3 0Z",
 prev:"m14.5 6-6 6 6 6",next:"m9 6 6 6-6 6",
 sun:"M17 12a5 5 0 1 1-10 0 5 5 0 1 1 10 0ZM12 1.5v2m0 17v2M1.5 12h2m17 0h2M4.6 4.6 6 6m12 12 1.4 1.4M19.4 4.6 18 6M6 18l-1.4 1.4",
 moon:"M20.8 14.5A9 9 0 0 1 9.5 3.2a9.2 9.2 0 1 0 11.3 11.3Z",
 download:"M12 3v12m-5-5 5 5 5-5M3 15v3q0 2.5 2.5 2.5h13q2.5 0 2.5-2.5v-3",
 compare:"M12 2v20M9 5H5q-2 0-2 2v10q0 2 2 2h4m6-14h4q2 0 2 2v10q0 2-2 2h-4",
 compareArrows:"m8.5 7-5 5 5 5m7-10 5 5-5 5",
 pen:"m4.5 15.5 12-12q1.5-1.5 3.5.5t.5 3.5l-12 12L3 21ZM14.5 5.5l4 4M12.5 21h8.3",
 undo:"M3 5v7h7M3 12l4-4a8 8 0 1 1 .7 11.9",
 trash:"M3 6.5h18m-15.5.5 1 12a2 2 0 0 0 2 2h7a2 2 0 0 0 2-2l1-12M9 6V3h6v3m-5 4v7m4-7v7",
 save:"M9 3H5a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2V8l-5-5ZM8 3v6h8V3M7 21v-8h10v8",
 copy:"M9 8h10q2 0 2 2v9q0 2-2 2h-9q-2 0-2-2V10q0-2 2-2ZM4 16q-1 0-1-2V5q0-2 2-2h9q2 0 2 1",
 code:"m7 7-5 5 5 5m10-10 5 5-5 5M14 4l-4 16",
 point:"M16 12a4 4 0 1 1-8 0 4 4 0 1 1 8 0ZM12 2v3m0 14v3M2 12h3m14 0h3",
 arrow:"M4 20 20 4M10 4h10v10",
 ellipse:"M22 12a10 8 0 1 1-20 0 10 8 0 1 1 20 0Z",
 input:"M19 5v4a3 3 0 0 1-3 3H4m5-5-5 5 5 5",
 output:"M5 19v-4a3 3 0 0 1 3-3h12m-5-5 5 5-5 5"
};
function icon(name){
  const ns="http://www.w3.org/2000/svg",svg=document.createElementNS(ns,"svg"),path=document.createElementNS(ns,"path");
  svg.setAttribute("aria-hidden","true");svg.setAttribute("viewBox","0 0 24 24");path.setAttribute("d",paths[name]);svg.append(path);return svg;
}
for(const item of document.querySelectorAll("[data-icon]"))item.prepend(icon(item.dataset.icon));
function setTheme(dark){
  document.documentElement.dataset.theme=dark?"dark":"light";
  $("theme").replaceChildren(icon(dark?"sun":"moon"));
  $("theme").title=dark?tr("Switch to light mode","切换到浅色"):tr("Switch to dark mode","切换到深色");
  $("theme").setAttribute("aria-label",$("theme").title);
  if(!$("overview").hidden)chart.draw();
}
$("theme").onclick=()=>setTheme(document.documentElement.dataset.theme!=="dark");
const narrow=matchMedia("(max-width:880px)");
let userNavOpen=false;
const drawer=()=>narrow.matches||!$("flowPane").hidden;
function desiredDesktopOpen(){
  return !markingOnly&&!drawer()&&(quick||userNavOpen);
}
function scrollActiveStep(){
  const list=$("timeline"), current=node&&$("step"+node.eid);
  if(!list||!current||!list.clientHeight)return;
  const top=current.offsetTop, bottom=top+current.offsetHeight;
  if(top<list.scrollTop||bottom>list.scrollTop+list.clientHeight)
    list.scrollTop=Math.max(0,top-16);
}
function sidebar(open,silent=false){
  const overlay=drawer();
  document.body.classList.toggle("nav-open",open&&overlay);
  document.body.classList.toggle("nav-closed",!open&&!narrow.matches);
  $("backdrop").hidden=!(open&&overlay);
  if(!silent&&!overlay&&!quick)userNavOpen=open;
}
new ResizeObserver(scrollActiveStep).observe($("timeline"));
$("showNav").onclick=$("position").onclick=()=>sidebar(true);
$("hideNav").onclick=$("backdrop").onclick=()=>sidebar(false);
narrow.onchange=()=>sidebar(desiredDesktopOpen(),true);
document.addEventListener("keydown",e=>{
  if(e.key==="Escape"&&document.body.classList.contains("nav-open")){
    e.stopPropagation();sidebar(false);
  }
},true);
let node=nodes[0], view, picture, channel="RGB", marking=markingOnly, comparing=false, lookMode="all";
let strokes=[], drawing=null, pen="ellipse", timer, revision=0;

const drafts = new Map();
const btn = (label, action) => {
  const b=document.createElement("button"); b.textContent=label; b.type="button"; b.onclick=action; return b;
};
const el = (tag, text, cls="") => {
  const item=document.createElement(tag); item.textContent=text; item.className=cls; return item;
};
function notify(message) {
  $("status").hidden=false; $("status").textContent=message;
  clearTimeout(timer); timer=setTimeout(()=>$("status").hidden=true,3500);
}
function save(blob,name) {
  if(!blob) return notify(tr("Export failed. Try a smaller image.","生成失败，请缩小图片后重试"));
  const link=document.createElement("a");link.href=URL.createObjectURL(blob);
  link.download=name; link.click(); setTimeout(()=>URL.revokeObjectURL(link.href),10000);
}
function toPng(canvas,name) {canvas.toBlob(blob=>save(blob,name+".png"),"image/png")}
const fileStem=data.capture.name.replace(/\.rdc$/i,"");
const idLabel=n=>"EID "+n.eid;
const short=rid=>rid.replace(/^ResourceId::/,"#");
const eventRange=n=>n.range&&n.range[1]!==n.range[0]?"EID "+n.range.join(" – "):idLabel(n);
const isMatch=(s,n,v)=>s&&s.eid===n.eid&&s.rid===v.rid&&s.flipY===!!v.flipY;
const chapterBadge=ch=>{
  if(!ch)return "";
  const m=/^\s*(\d+)\b/.exec(ch);
  return m?tr("Ch. "+m[1],m[1]+"章"):ch.slice(0,6);
};
function followResources(stage,rids){
  for(const rid of rids){
    const index=stage.views?.findIndex(v=>v.rid===rid)??-1;
    if(index>=0)return choose(stage,index);
  }
  choose(stage);
  if(rids.length){
    const names=rids.map(short).join(listSeparator);
    notify(tr(`At E${stage.eid}, no preview for ${names}`,`已到 E${stage.eid}，${names} 在此阶段没有预览`));
  }
}
let chapterList=[], chapterMap=new Map(), hasChapters=false, showAllStages=false, renderedChapter=null;
let relCollapsed=false, relExpanded=new Set();

async function copyLocation(text,box){
  box.hidden=true;
  try{await navigator.clipboard.writeText(text);notify(tr("Location copied","已复制定位"))}
  catch{
    box.textContent=text;box.hidden=false;
    const range=document.createRange();range.selectNodeContents(box);
    const selection=window.getSelection();selection.removeAllRanges();selection.addRange(range);
    box.scrollIntoView({block:"nearest"});notify(tr("Location selected. Copy it manually.","已选中定位信息，请手动复制"));
  }
}

function collectRelations(n){
  const incMap=new Map(), outMap=new Map();
  const push=(map,stage,rid,why)=>{
    if(!stage)return;
    let entry=map.get(stage.eid);
    if(!entry){entry={stage,rids:[],whys:[]};map.set(stage.eid,entry)}
    if(rid&&!entry.rids.includes(rid))entry.rids.push(rid);
    if(why&&!entry.whys.includes(why))entry.whys.push(why);
  };
  for(const l of n.links||[])push(incMap,byEid.get(l.from),l.rid,l.why);
  for(const child of nodes)for(const l of child.links||[])if(l.from===n.eid)push(outMap,child,l.rid,l.why);
  return {incoming:[...incMap.values()],outgoing:[...outMap.values()]};
}
function renderSteps(force=false){
  const list=$("timeline");
  if(markingOnly)return;
  const targetChapter=hasChapters&&!showAllStages?(node.chapter||chapterList[0]):null;
  if(!force&&renderedChapter===targetChapter&&list.children.length)return;
  renderedChapter=targetChapter;
  list.replaceChildren();
  const visible=targetChapter?chapterMap.get(targetChapter)||[]:nodes;
  let lastCh=null;
  for(const n of visible){
    const idx=nodes.indexOf(n);
    if((!hasChapters||showAllStages)&&n.chapter&&n.chapter!==lastCh){
      list.append(el("div",n.chapter,"part"));lastCh=n.chapter;
    }
    const b=btn("",()=>choose(n));b.id="step"+n.eid;b.className="step";
    b.title=n.title+" · "+eventRange(n);
    const thumb=el("span",String(idx+1).padStart(2,"0"),"thumb");
    if(n.views?.length){
      const img=textureThumb(effectFocus.initial(n));img.loading="lazy";
      thumb.replaceChildren(img);
    }
    const label=el("span","");
    const meta=el("span","","stepMeta");
    meta.append(el("small",eventRange(n)));
    label.append(el("strong",n.title),meta);
    if(n.links?.length)b.title+=tr("\nFrom ","\n来自 ")+n.links.map(e=>"E"+e.from+" · "+short(e.rid)).join(" / ");
    b.append(thumb,label);list.append(b);
  }
  if(hasChapters){
    $("navTitleText").textContent=showAllStages?tr("All stages","全部阶段"):tr("This chapter","本章阶段");
    $("count").textContent=quantity(showAllStages?nodes.length:visible.length,"stage"," 段");
    $("scopeToggle").hidden=false;
    $("scopeToggle").textContent=showAllStages?tr("This chapter","仅本章"):tr("All ("+nodes.length+")","全部 "+nodes.length+" 段");
    $("scopeToggle").title=showAllStages?tr("Show this chapter only","切换回只看当前章"):tr("Show all ","展开查看全部 ")+quantity(nodes.length,"stage"," 个阶段");
  }else{
    $("navTitleText").textContent=tr("Frame sequence","渲染流程");
    $("count").textContent=quick?quantity(nodes.length,"group"," 个分组"):quantity(nodes.length,"stage"," 个阶段");
    $("scopeToggle").hidden=true;
  }
}
function renderRelations(n,rels){
  const panel=$("relPanel"), body=$("relBody"), toggle=$("relToggle");
  if(markingOnly||quick||(!rels.incoming.length&&!rels.outgoing.length)){
    panel.hidden=true;body.replaceChildren();return;
  }
  panel.hidden=false;
  const parts=[];
  if(rels.incoming.length)parts.push(tr("From ","来源 ")+rels.incoming.length);
  if(rels.outgoing.length)parts.push(tr("To ","去向 ")+rels.outgoing.length);
  toggle.querySelector(".relSummary").textContent=parts.join("  ·  ");
  toggle.setAttribute("aria-expanded",String(!relCollapsed));
  body.hidden=relCollapsed;
  body.replaceChildren();
  const LIMIT=4;
  const addGroup=(dir,title,items)=>{
    if(!items.length)return;
    const grp=el("div","","relGroup");
    grp.append(el("div",title,"relGroupHead"));
    const key=n.eid+":"+dir, expanded=relExpanded.has(key);
    const shown=expanded?items:items.slice(0,LIMIT);
    for(const {stage,rids,whys} of shown){
      const item=btn("",()=>followResources(stage,rids));
      item.className="relItem "+dir;
      item.dataset.eid=stage.eid;
      const top=el("span","","relTop");
      top.append(icon(dir==="in"?"input":"output"),el("span","E"+stage.eid,"relEid"));
      if(rids.length){
        const ridText=short(rids[0])+(rids.length>1?tr(" · "," 等 ")+quantity(rids.length,"item"," 项"):"");
        top.append(el("span",ridText,"relRid"));
      }
      if(stage.chapter&&stage.chapter!==n.chapter){
        top.append(el("span",chapterBadge(stage.chapter),"relCh"));
      }
      item.append(top,el("span",stage.title,"relName"));
      const tipHead=[dir==="in"?tr("From","来源"):tr("To","去向"),stage.chapter,"E"+stage.eid+" "+stage.title].filter(Boolean).join(" · ");
      const tipDetail=whys.length?"\n"+whys.join(tr("; ","；")):"";
      const tipRids=rids.length>1?tr("\nResources: ","\n资源：")+rids.map(short).join(listSeparator):"";
      item.title=tipHead+tipDetail+tipRids;
      item.setAttribute("aria-label",tipHead+" · "+rids.map(short).join(listSeparator));
      grp.append(item);
    }
    if(items.length>LIMIT){
      const more=btn(expanded?tr("Collapse","收起"):tr("Show remaining ","展开其余 ")+quantity((items.length-LIMIT),"item"," 项"),()=>{
        if(expanded)relExpanded.delete(key);else relExpanded.add(key);
        renderRelations(n,rels);
      });
      more.className="relMore";
      grp.append(more);
    }
    body.append(grp);
  };
  addGroup("in",tr("From","来源"),rels.incoming);
  addGroup("out",tr("To","去向"),rels.outgoing);
}
function syncSidebar(n){
  if(markingOnly)return;
  renderSteps();
  const rels=collectRelations(n);
  const inEids=new Set(rels.incoming.map(r=>r.stage.eid));
  const outEids=new Set(rels.outgoing.map(r=>r.stage.eid));
  for(const b of $("timeline").querySelectorAll(".step")){
    const active=b.id==="step"+n.eid;
    b.classList.toggle("on",active);b.setAttribute("aria-current",String(active));
    const meta=b.querySelector(".stepMeta");
    if(meta){
      for(const old of meta.querySelectorAll(".stepTag"))old.remove();
      const eid=Number(b.id.slice(4));
      if(!active&&inEids.has(eid))meta.append(el("span",tr("From","来源"),"stepTag in"));
      if(!active&&outEids.has(eid))meta.append(el("span",tr("To","去向"),"stepTag out"));
    }
  }
  if(hasChapters){
    const ci=chapterList.indexOf(n.chapter);
    $("chapterPicker").value=n.chapter||"";
    $("chapterPicker").title=n.chapter||"";
    $("prevChapter").disabled=ci<=0;
    $("nextChapter").disabled=ci<0||ci>=chapterList.length-1;
  }
  renderRelations(n,rels);
  $("relBody").scrollTop=0;
  scrollActiveStep();
}
$("scopeToggle").onclick=()=>{
  showAllStages=!showAllStages;
  renderSteps(true);
  syncSidebar(node);
};
$("relToggle").onclick=()=>{
  relCollapsed=!relCollapsed;
  $("relToggle").setAttribute("aria-expanded",String(!relCollapsed));
  $("relBody").hidden=relCollapsed;
};
$("prevChapter").onclick=()=>{
  const ci=chapterList.indexOf(node.chapter);
  if(ci>0)choose(chapterMap.get(chapterList[ci-1])[0]);
};
$("nextChapter").onclick=()=>{
  const ci=chapterList.indexOf(node.chapter);
  if(ci>=0&&ci<chapterList.length-1)choose(chapterMap.get(chapterList[ci+1])[0]);
};
function renderCoverage(){
  const box=$("coverage");
  box.replaceChildren();box.removeAttribute("title");
  const c=data.coverage;
  if(quick){box.textContent=tr("Select events across groups and copy their IDs.","可跨组勾选事件，复制定位");return}
  if(!c){box.textContent=tr("Trace contributions to the region by event.","按事件追踪局部贡献");return}
  const missingBind=c.bindable!=null?Math.max(0,c.bindable-c.bound):0;
  const hasWarn=c.omitted>0||missingBind>0;
  const details=el("details","","footDetails");
  const summary=el("summary","",hasWarn?"warn":"");
  const headline=c.omitted>0
    ?tr("Missing: ","缺 ")+quantity(c.omitted,"action"," 条动作")+" · "+(c.total-c.omitted)+" / "+c.total
    :missingBind>0
      ?tr(`Included: ${c.total} · Missing bindings: ${missingBind}`,`收录 ${c.total} 条 · 缺 ${missingBind} 条绑定`)
      :tr("Statistics · ","查看统计 · ")+quantity(c.total,"action"," 条动作");
  summary.append(el("span",headline),icon("next"));
  const body=el("div","","footBody");
  body.append(el("div",tr("Actions included: ","动作收录：")+(c.total-c.omitted)+" / "+c.total+(c.empty?tr(" (including ","（含 ")+c.empty+tr(" with zero work)"," 条零工作量）"):"")));
  if(c.omitted>0){
    body.append(el("div",tr("Missing EIDs: ","未覆盖 EID：")+(c.examples?.length?c.examples.join(", "):c.omitted+tr(" missing"," 条")),"warnText"));
  }
  if(c.bindable!=null){
    body.append(el("div",tr("Bindings: ","绑定覆盖：")+c.bound+" / "+c.bindable+(c.inspected?tr(" · Texture slots inspected for "," · 精查纹理槽 ")+quantity(c.inspected,"event"," 个事件"):""),missingBind?"warnText":""));
    if(c.truncated)body.append(el("div",tr(`Truncated summaries: ${c.truncated}. Expand events to see the affected fields.`,`${c.truncated} 条原始摘要有截断，展开事件查看受影响的字段。`)));
  }else{
    body.append(el("div",tr("Includes Draw, Dispatch, Clear and Copy","统计范围：Draw、Dispatch、Clear、Copy")));
  }
  details.append(summary,body);
  box.append(details);
}
function timeline(){
  const chapters=$("chapterPicker");
  chapters.replaceChildren();chapters.hidden=true;$("chapterBar").hidden=true;
  chapterList=[];chapterMap=new Map();renderedChapter=null;showAllStages=false;relExpanded.clear();
  if(markingOnly)return;
  for(const n of nodes){
    if(!n.chapter)continue;
    if(!chapterMap.has(n.chapter)){chapterList.push(n.chapter);chapterMap.set(n.chapter,[])}
    chapterMap.get(n.chapter).push(n);
  }
  hasChapters=chapterList.length>=2&&nodes.every(n=>n.chapter);
  if(hasChapters){
    for(const ch of chapterList)chapters.add(new Option(ch,ch));
    chapters.hidden=false;$("chapterBar").hidden=false;
    chapters.onchange=()=>{const first=chapterMap.get(chapters.value)?.[0];if(first)choose(first)};
  }
  renderCoverage();
}

function choose(n,vi,target=null){
  $("status").hidden=true;
  if(!target)$("eid").value="";
  if(!$("overview").hidden||(!$("flowPane").hidden&&target&&n.eid!==target))showOverview(false);
  node=n;
  const i=nodes.indexOf(n);
  $("position").textContent=(i+1)+" / "+nodes.length;
  $("position").title=(n.chapter?n.chapter+" · ":"")+tr("Open index","打开目录");
  $("prev").disabled=i===0;$("next").disabled=i===nodes.length-1;
  $("scroll").scrollTop=0;
  if(!markingOnly){
    syncSidebar(n);
    if(drawer())sidebar(false,true);
  }
  $("chapterTitle").textContent=n.chapter?n.chapter+(eventRange(n)===idLabel(n)?"":"  ·  "+eventRange(n)):"";
  reader.updateDetail(n);
  $("name").textContent=n.title;$("tag").textContent=idLabel(n);$("note").replaceChildren();
  for(const part of n.note.split(/(E(?:ID\s*)?\d+)/g)){
    const target=/^E(?:ID\s*)?(\d+)$/.exec(part);
    const eid=target&&Number(target[1]);
    const next=target&&(byEid.get(eid)||nodes.find(d=>d.ops?.some(op=>op.eid===eid)));
    $("note").append(next&&eid!==n.eid?btn(part,()=>choose(next,undefined,eid)):part);
  }
  $("bindingArea").open=false;
  sourceChecks(n);
  $("links").replaceChildren();
  function connectTo(other,reason,outgoing,rid){
    const link=btn("",()=>followResources(other,[rid]));
    link.append(icon(outgoing?"output":"input"),el("span",idLabel(other),"mono"),el("span",reason));
    link.title=(outgoing?tr("Downstream · ","下游 · "):tr("Upstream · ","上游 · "))+other.title;
    $("links").append(link);
  }
  for(const l of n.links||[])connectTo(byEid.get(l.from),l.why,false,l.rid);
  for(const child of nodes)for(const l of child.links||[])if(l.from===n.eid)connectTo(child,l.why,true,l.rid);
  $("bindings").replaceChildren();
  for(const [label,ids] of [[tr("Reads","读取"),n.reads],[data.firstLook?tr("Output bindings","输出绑定"):tr("Stage outputs","阶段输出"),n.writes]]){
    if(!ids?.length)continue;
    const group=el("div","","group");
    group.append(el("span",label),...ids.map(id=>{
      const v=n.views?.find(v=>v.rid===id);
      if(!v)return el("code",short(id));
      const b=btn(short(id),()=>{if(view!==v)selectView(v,true);$("media").scrollIntoView({block:"start"})});
      b.dataset.rid=id;b.title=tr("View ","查看 ")+v.label;return b;
    }));
    $("bindings").append(group);
  }
  if(quick)eventList(n,target);
  codeBlocks(n);
  if(data===reader.report)reader.sharedReadings(n);
  viewStrip(n.views||[]);
  $("media").hidden=!n.views?.length;
  $("toggleMark").hidden=$("media").hidden;
  selectView(vi===undefined?effectFocus.initial(n):n.views?.[vi]);
  stageEvents(n,target);
  if(!$("flowPane").hidden){
    $("gotoCode").hidden=true;
    flowGraph.draw();
  }else flowGraph.label();
}

const bookmarks=new Map();
function pressed(button,on){
  button.classList.toggle("on",on);
  button.setAttribute("aria-pressed",String(on));
}

// A guide points into the original frame. It never substitutes a chapter's
// thumbnail, bindings or EID for the selected event's evidence.
const frameReport=reports.frame||(reports.focus.mode==="frame"?reports.focus:null);
const chart=!frameReport&&!markingOnly?standaloneChart():null;
const chapters=new Map();
if(frameReport?.nodes.every(n=>n.chapter)){
  for(const n of frameReport.nodes){
    const previous=chapters.get(n.chapter);
    if(!previous||n.guide||(!previous.guide&&!previous.views?.length&&n.views?.length))
      chapters.set(n.chapter,n);
  }
}
const hasGuide=chapters.size>1;

function buildGuide(){
  $("guideFile").textContent=frameReport.capture.name;
  $("guideTitle").textContent=frameReport.title;
  $("guideStory").textContent=frameReport.guideIntro||frameReport.summary||"";
  $("rawEvents").hidden=!reports.quick;
  $("rawEvents").onclick=()=>activate(reports.quick);
  let index=0;
  for(const n of chapters.values()){
    const item=btn("",()=>activate(frameReport,n));
    item.className="guideItem";item.dataset.eid=n.eid;
    const picture=el("span","","guidePicture");
    const v=effectFocus.initial(n);
    if(v){
      const img=textureThumb(v,frameReport.images);
      img.loading="lazy";picture.append(img);
    }else picture.append($("bufferArt").content.cloneNode(true));
    const title=el("strong",n.guide?.title||n.chapter.replace(/^\d+\s+/,""));
    title.prepend(el("span",String(++index).padStart(2,"0"),"index"));
    const body=el("span","");body.append(title,el("small",n.guide?.note||n.title));
    item.append(picture,body,icon("next"));
    $("guideItems").append(item);
  }
}
function showGuide(){
  showOverview(false);
  if(narrow.matches)sidebar(false);
  if(!$("guideItems").childElementCount)buildGuide();
  document.body.classList.add("guided");
  $("scroll").hidden=true;$("guide").hidden=false;$("status").hidden=true;
  $("guideTools").prepend($("jump"));$("eid").value="";
  document.title=frameReport.title+tr(" · FrameTrace"," · 帧迹");
  for(const id of ["quickMode","focus","frame"])pressed($(id),id==="quickMode");
}
function showOverview(show){
  reader.hide();
  if(!$("guide").hidden){
    document.body.classList.remove("guided");
    $("guide").hidden=true;
    $("chapterBar").before($("jump"));
  }
  flowGraph.hide();
  document.body.classList.toggle("graph",show);
  $("overview").hidden=!show;
  $("scroll").hidden=show;
  $("miniSteps").hidden=show;
  $("gotoCode").hidden=show||!node.code.length;
  chart?.toggle(show);
  pressed($("focus"),!show&&data.mode==="region");
  pressed($("frame"),!show&&data.mode==="frame");
  pressed($("quickMode"),!show&&quick&&!hasGuide);
}
const fullLegend=[...$("flowHint").childNodes];
function activate(report,stage=null,target=null){
  if($("timeline").children.length)bookmarks.set(data,{node,index:Math.max(0,node.views?.indexOf(view)??0)});
  data=report;({nodes,images,selection}=data);byEid=new Map(nodes.map(n=>[n.eid,n]));
  quick=data.mode==="overview";
  document.body.classList.toggle("quick",quick);
  document.body.classList.toggle("frame",data.mode==="frame");
  if(data.firstLook)$("flowHint").replaceChildren(el("span",tr("Bindings for this event · Preview shows cumulative results","本次绑定 · 主图为累计结果"),"bound"));
  else $("flowHint").replaceChildren(...fullLegend);
  const lead=data.mode==="frame"||data.firstLook||data===reader.report;
  document.body.classList.toggle("hasReader",data===reader.report);
  if(lead)$("sources").before($("stageIntro"));else $("analysis").prepend($("stageIntro"));
  $("pickEvents").hidden=$("quickJumps").hidden=!quick;
  showOverview(false);
  $("status").hidden=true;$("eid").value=target||"";
  document.title=data.title+tr(" · FrameTrace"," · 帧迹");
  $("title").textContent=data.title;$("summary").textContent=data.summary||"";
  $("timeline").replaceChildren();
  $("coverage").removeAttribute("title");
  $("coverage").hidden=!!selection;
  $("original").hidden=!selection;
  // In a combined report, open the overview at the first analyzed local effect.
  const related=quick&&reports.frame&&nodes.find(n=>n.events.some(e=>e[0]===reports.focus.nodes[0].eid));
  const initial=selection?byEid.get(selection.eid):related||byEid.get(data.start)||nodes.find(n=>n.views?.length)||nodes[0];
  const firstView=selection?initial.views.findIndex(v=>isMatch(selection,initial,v)):undefined;
  $("original").onclick=()=>choose(initial,firstView);
  const last=bookmarks.get(data);
  if(quick)quickJumps();
  timeline();
  if(stage)choose(stage,undefined,target);
  else choose(last?last.node:initial,last?last.index:firstView);
  sidebar(desiredDesktopOpen(),true);
}

// All report controls must be bound before choosing the initial draw.
function startViewer(){
  $("filename").textContent=$("fileAlt").textContent=data.capture.name;
  $("mode").hidden=!markingOnly;$("modes").hidden=markingOnly;
  if(markingOnly)$("mode").replaceChildren(icon("target"),tr("Annotate","画面标记"));
  $("quickMode").hidden=!hasGuide&&!reports.quick&&!quick;
  $("frame").hidden=!frameReport;
  $("flowMode").hidden=markingOnly||quick&&!frameReport;
  $("focus").hidden=reports.focus.mode!=="region";
  if(reports.focus.firstLook)$("focus").querySelector("span").textContent=tr("Quick view","速览");
  $("focus").onclick=()=>!$("reader").hidden?reader.detail():activate(reports.focus);
  $("frame").onclick=()=>activate(frameReport);
  $("quickMode").onclick=hasGuide?showGuide:()=>activate(reports.quick||reports.focus);
  $("prev").onclick=()=>choose(nodes[nodes.indexOf(node)-1]);
  $("next").onclick=()=>choose(nodes[nodes.indexOf(node)+1]);
  document.body.classList.toggle("mark",markingOnly);
  setTheme(matchMedia("(prefers-color-scheme: dark)").matches);
  // Don't build a hidden event list and decode the default event's textures on the guide.
  if(hasGuide&&!frameReport.selection)showGuide();
  else activate(frameReport?.selection?frameReport:reports.quick||reports.focus);
  if(reader.report&&data===reader.report&&!selection&&!frameReport)reader.home();
}
