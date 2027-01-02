// Kettu's sandbox blocks form submission before a submit listener can run.
$("eid").onkeydown=e=>{
  if(e.key==="Enter"&&!e.isComposing){e.preventDefault();$("goEid").click()}
};
$("goEid").onclick=()=>{
  const eid=Number($("eid").value.trim().replace(/^e(?:id)?\s*/i,""));
  const report=$("guide").hidden?data:frameReport;
  const n=report.nodes.find(d=>d.eid===eid)||report.nodes.find(d=>report.mode==="overview"?d.events.some(e=>e[0]===eid):
    d.ops?d.ops.some(op=>op.eid===eid):d.range&&d.range[0]<=eid&&eid<=d.range[1]);
  if(!n)return notify(tr("This EID is not in the report","报告未收录这个 EID"));
  if($("guide").hidden)choose(n,undefined,eid);else activate(report,n,eid);
  if(!quick&&!n.ops&&n.eid!==eid)notify(tr("Opened the containing stage. Preview: ","已到所在阶段，预览为 ")+idLabel(n));
};
const picked=new Set();
function quickJumps(){
  const bar=$("quickJumps");bar.hidden=false;bar.replaceChildren();
  const jump=(label,n)=>{
    const b=btn(label,()=>choose(n));
    b.append(el("span",eventRange(n)));bar.append(b);
  };
  for(const kind of ["Draw","Dispatch"]){
    let count=0,best;
    for(const n of nodes){
      const k=n.events.filter(e=>e[1]===kind).length;
      if(k>count){best=n;count=k}
    }
    if(best)jump(kind+tr(" peak · "," 最多 · ")+count,best);
  }
  for(const n of nodes)if(n.events.some(e=>e[2].startsWith("Present(")))jump("Present",n);
}
function pickCount(){
  $("clearEvents").disabled=$("requestEvents").disabled=!picked.size;
  $("eventText").hidden=true;
  const list=[...picked].slice(0,5).map(e=>"E"+e).join(listSeparator);
  $("pickHint").textContent=picked.size?tr("Selected: ","已选 ")+picked.size+tr(" · "," 个 · ")+list+(picked.size>5?"…":""):tr("Select Draw or Dispatch events across groups","勾选 Draw 或 Dispatch，可跨组选择");
}
function eventList(n,target){
  $("pickEvents").hidden=false;
  $("tag").textContent=eventRange(n);
  const list=$("choices");list.replaceChildren();
  let match;
  for(const [eid,kind,name] of n.events){
    const row=el("label",""),box=el("input","");
    box.type="checkbox";box.checked=picked.has(eid);box.setAttribute("aria-label",tr("Inspect EID ","精查 EID ")+eid);
    box.disabled=kind!=="Draw"&&kind!=="Dispatch";
    if(box.disabled)box.style.visibility="hidden";
    box.onchange=()=>{if(box.checked)picked.add(eid);else picked.delete(eid);pickCount()};
    row.append(box,el("span","E"+eid),el("span",kind),el("span",name,"eventName"));
    if(reports.frame){
      const owner=reports.frame.nodes.find(v=>v.eid===eid||v.ops?.some(op=>op.eid===eid));
      const report=owner?reports.frame:reports.focus.nodes.some(v=>v.eid===eid)?reports.focus:null;
      if(report){
        const stage=owner||report.nodes.find(v=>v.eid===eid);
        const link=btn(tr("View details","查看详情"),e=>{e.preventDefault();activate(report,stage,eid)});
        link.title=stage.title;row.append(link);
      }
    }
    if(eid===target){match=row;row.className="match"}
    list.append(row);
  }
  pickCount();
  if(match)match.scrollIntoView({block:"center"});
}
$("clearEvents").onclick=()=>{picked.clear();eventList(node)};

$("requestEvents").onclick=()=>{
  const ids=[...picked].sort((a,b)=>a-b).join(listSeparator);
  copyLocation(data.capture.name+" · EID "+ids,$("eventText"));
};
function opTitle(op){
  if(op.name.startsWith("Present("))return op.name;
  if(op.empty)return op.name.replace(/^\[\d+\] arg\d+: /,"")+tr(" · Zero work"," · 零工作量");
  const b=op.bound, name=b?.names?.cs||b?.names?.ps||b?.names?.vs;
  const out=b?.rt?.length?b.rt:b?.uav?.length?b.uav:b?.depth?[b.depth]:[];
  const title=name&&!/^main(ps|vs|cs)?$/i.test(name)?name:op.name.split("::").at(-1).replace(/\(\)$/,"");
  return title+(out.length?" → "+out.slice(0,3).map(short).join(" ")+(out.length>3?" …":""):"");
}
function opDetails(op){
  const box=el("div","","opDetails"),b=op.bound;
  const line=(label,value)=>{
    if(!value)return;
    const row=el("div","");row.append(el("span",label,"rowKey"),value);box.append(row);
  };
  const hint=s=>box.append(el("div",s,"sub"));
  line(tr("Call","调用"),op.name);
  if(op.empty)hint(tr("An indirect argument was zero. No work ran.","间接参数包含 0，本条没有执行工作。"));
  if(op.name.includes("IndirectDispatchMesh(")){
    hint(tr("Mesh command. The replay snapshot’s CS is not its mesh shader.","这是 Mesh 指令。回放快照中的 CS 不能用作它的 Mesh Shader。"));return box;
  }
  if(shaderPrograms(op).length)box.append(btn(tr("View reconstructed HLSL","查看重构 HLSL"),()=>openShader(op)));
  if(shaderPrograms(op,true).length)box.append(btn(tr("View draw parameters","查看绘制参数"),()=>openShader(op,null,null,true)));
  if(!b){
    if(op.error)hint(tr("Replay returned no bindings for this event.","本次回放没有返回此事件的绑定。"));
    else if(op.type==="Draw"||op.type==="Dispatch")hint(tr("This event has not been inspected yet.","尚未精查这个事件。"));
    else if(!op.name.startsWith("Present("))hint(tr("This resource operation does not inherit the previous draw’s bindings.","这是资源操作，不沿用前一次绘制的绑定。"));
    return box;
  }
  for(const [stage,sid] of Object.entries(b.shaders||{})){
    if(sid)line(stage.toUpperCase(),[short(sid),b.names?.[stage]].filter(Boolean).join("  "));
  }
  if(b.rt?.length){
    const slots=Object.entries(b.rt_slots||{});
    line(tr("Color attachments","颜色附件"),slots.length===b.rt.length?slots.map(([s,id])=>"RT"+s+" "+short(id)).join(" · "):b.rt.map(short).join("  "));
  }
  if(b.rasterizer?.cull)line(tr("Face culling","面剔除"),b.rasterizer.cull+(b.topology?" · "+b.topology.replace("Topology.",""):""));
  if(op.type==="Draw"&&b.counts?.idx!=null)line(tr("Draw parameters","绘制参数"),"idx "+b.counts.idx.toLocaleString()+" · inst "+(b.counts.inst??"—"));
  for(const target of b.color_state||[]){
    const color=target.color;
    const mode=target.logic_enabled?tr("Logic operation ","逻辑运算 ")+target.logic_op:target.enabled&&color?
      [color.src,color.op,color.dst].join(" "):target.enabled===false?tr("No blending","无混合"):tr("Unknown blend state","混合状态未知");
    const mask=target.write_mask==null?tr("Unknown","未知"):Array.from("RGBA").filter((_,i)=>target.write_mask&(1<<i)).join("")||tr("Off","关闭");
    line(b.independent_blend===false?tr("Shared blend","共用混合"):"RT"+target.slot,mode+tr(" · Write mask "," · 写掩码 ")+mask);
  }
  if(b.ps_outputs)line(tr("PS outputs","PS 输出"),b.ps_outputs.join(" · ")||tr("No output semantics","无输出语义"));
  if(b.depth){
    const d=b.depth_state;
    const test=d?.enabled?d.func:d?.enabled===false?tr("Test off","关闭测试"):null;
    const write=d?.write?tr("Depth writes enabled","允许写深度"):d?.write===false?tr("Depth writes disabled","不写深度"):null;
    line(tr("Depth","深度"),[short(b.depth),test,write].filter(Boolean).join(" · "));
  }
  if(b.stencil_state?.enabled!=null)line(tr("Stencil","模板"),b.stencil_label||(b.stencil_state.enabled?tr("Test on","开启测试"):tr("Test off","关闭测试")));
  if(b.uav?.length)line("UAV",b.uav.map(short).join("  "));
  if(b.textures?.length)line(tr("Input summary","输入摘要"),b.textures.map(short).join("  "));
  for(const [stage,packet] of Object.entries(b.stages||{})){
    const slots=packet.slots.map(([usage,s,index,id])=>(usage==="uav"?"u":"t")+(s??"?")+(index?"["+index+"]":"")+" "+short(id));
    if(slots.length)line(stage.toUpperCase()+tr(" textures"," 纹理"),slots.join(" · "));
    if(!packet.complete)hint(stage.toUpperCase()+tr(" texture list is incomplete."," 纹理列表不完整。"));
  }
  if(b.truncated){
    const fields=b.truncated_fields?.map(k=>({in_tex:tr("Inputs","输入"),out_rt:tr("Color attachments","颜色附件"),out_uav:"UAV",out_next:tr("Later use","后续使用")}[k]||k));
    hint(fields?.length?tr("Truncated summary: ","快速摘要截断：")+fields.join(listSeparator)+tr(". ","。")+(b.stages?tr("Texture slots above come from a separate query.","上方纹理槽取自单独查询。"):""):tr("Bindings summary marked as truncated. Affected fields were not recorded.","绑定摘要有截断标记，未记录具体字段。"));
  }
  if(op.eid===node.eid&&node.views?.length){
    box.append(btn(tr("View preview","查看本次预览"),()=>$("media").scrollIntoView({block:"start"})));
  }else if(node.views?.length)hint(tr("The image above shows E","上方图像来自本段的 E")+node.eid+tr(" in this stage, not this event.","，不是此事件的快照。"));
  return box;
}
function stageEvents(n,target){
  const panel=$("eventPanel"),list=$("ops"),filter=$("opFilter"),zero=$("opZero"),jump=$("eventJump");
  const ops=n.ops||[];
  panel.open=false;panel.hidden=jump.hidden=!ops.length;
  list.replaceChildren();panel.ontoggle=null;
  if(!ops.length)return;
  const empty=ops.filter(o=>o.empty).length;
  const counts=["Draw","Dispatch","Copy","Clear"].map(k=>[k,ops.filter(o=>o.type===k).length]);
  const stats=counts.filter(([,v])=>v).map(([k,v])=>k+" "+v);
  if(empty)stats.push(tr("Zero work: ","其中零工作量 ")+empty);
  $("opStats").textContent=stats.join(" · ");
  jump.replaceChildren(data.firstLook?tr("View bindings","查看绑定"):quantity(ops.length,"event"," 个事件"),icon("next"));
  filter.value="";zero.hidden=!empty||empty===ops.length;pressed(zero,false);
  zero.textContent=tr("Hide zero work","隐藏零工作量");
  const rows=[];
  function fill(){
    if(rows.length)return;
    for(const op of ops){
      const row=el("details",""),head=el("summary","");
      row.dataset.eid=op.eid;row.classList.toggle("empty",!!op.empty);
      head.append(icon("next"),el("span","E"+op.eid,"mono"),el("span",op.name.startsWith("Present(")?"Present":op.type,"kind"),el("span",opTitle(op),"opTitle"));
      if(op.eid===n.eid&&n.views?.length)head.append(el("span",tr("Preview","预览"),"opPreview"));
      else if(op.bound?.stages)head.append(el("span",tr("Texture slots","纹理槽"),"opPreview"));
      row.append(head);row.ontoggle=()=>{if(row.open&&!row.lastElementChild.classList.contains("opDetails"))row.append(opDetails(op))};
      list.append(row);rows.push(row);
    }
  }
  function search(){
    const query=filter.value.trim().toLowerCase().replace(/^#|^e(?:id)?\s*(?=\d)/,"");
    let shown=0;
    rows.forEach((row,i)=>{
      const op=ops[i];
      row.hidden=!!(op.empty&&zero.classList.contains("on"))||!!query&&!JSON.stringify(op).toLowerCase().includes(query);
      if(!row.hidden)shown++;
    });
    $("noOps").hidden=!!shown;list.scrollTop=0;
  }
  $("noOps").hidden=true;
  filter.oninput=search;
  zero.onclick=()=>{pressed(zero,!zero.classList.contains("on"));search()};
  panel.ontoggle=()=>{if(panel.open)fill()};
  const open=i=>{
    fill();panel.open=true;
    filter.value="";pressed(zero,false);search();
    const row=rows[Math.max(0,i)];
    row.open=true;
    if(row.lastElementChild.tagName==="SUMMARY")row.append(opDetails(ops[Math.max(0,i)]));
    panel.scrollIntoView({block:"start"});
    list.scrollTop+=row.getBoundingClientRect().top-list.getBoundingClientRect().top;
  };
  jump.onclick=()=>open(ops.findIndex(o=>o.eid===n.eid));
  if(target&&target!==n.eid)open(ops.findIndex(o=>o.eid===target));
}

const outputChanged=item=>item?.state==="written"||item?.state==="preview";
function evidenceTone(item){
  if(["disabled","unchanged","quiet"].includes(item.state))return "muted";
  return outputChanged(item)||["code","tested","verified","observed"].includes(item.state)?"proven":"bound";
}
function ioFact(item){
  if(item.state==="unknown")return "";
  if(item.sampleChannels)return item.sampleChannels+tr(" changed"," 变化");
  if(item.state==="code"){
    const methods=new Set(item.slots.map(s=>s.method));
    if(methods.size===1)return item.slots[0].method;
  }
  return item.label;
}
// The evidence packet also contains replay errors and probe logs. Present only
// facts supported by this specific state, including in hover text and Flow.
function ioDetail(n,rid,item){
  if(!item)return "";
  if(item.state==="unknown")return item.label===tr("Conflicting evidence","证据冲突")?tr("The bindings and image changes disagree. This draw cannot be identified as the cause.","绑定与图像变化不一致，无法归因于本次绘制。"):"";
  if(item.sampleChannels)return tr("Local ","局部")+item.sampleChannels+tr(" values changed","值改变");
  if(["verified","disabled","quiet","preview"].includes(item.state))return item.reason;
  if(item.slots?.length)return item.slots.map(s=>{
    if(s.state==="code")return s.binding+" · "+s.method;
    return s.binding+(s.state==="observed"?tr(" · Accessed"," · 本次有访问"):tr(" · Bound only"," · 仅绑定"));
  }).join(tr("; ","；"));
  if(item.state==="tested"||item.state==="configured"){
    const bound=n.ops?.find(o=>o.eid===n.eid)?.bound;
    if(bound?.depth===rid){
      const d=bound.depth_state,func=String(d?.func).split(".").pop();
      const op={Less:"<",LessEqual:"≤",Greater:">",GreaterEqual:"≥",Equal:"=",NotEqual:"≠"}[func];
      const rule=op?tr("Pass if new depth ","新深度 ")+op+tr(" stored depth"," 原深度时通过"):func==="AlwaysTrue"?tr("Depth test always passes","深度测试总是通过"):
        func==="Never"?tr("Depth test never passes","深度测试总不通过"):tr("Depth test enabled","开启深度测试");
      return [d?.enabled&&rule,bound.stencil_state?.enabled&&tr("Stencil test enabled","开启模板测试")].filter(Boolean).join(" · ");
    }
  }
  if(item.state==="written"||item.state==="unchanged"){
    const v=n.views?.find(v=>v.rid===rid&&v.change);
    if(v){
      const counts=(effectFocus.isDepth(n,v)?["R","G"]:["RGB","A"]).filter(c=>v.change.planes[c])
        .map(c=>effectFocus.label(n,v,c)+" "+v.change.planes[c][1].toLocaleString());
      const previous=v.deltaFrom??v.before;
      return tr("Changed pixels vs. E"+previous+": "+counts.join(" · "),
                "较 E"+previous+"，"+counts.join("、")+" 像素变化");
    }
  }
  return ioFact(item);
}
function viewEvidence(n,v){
  const change=n.io?.outputs?.[v.rid];
  if(change?.sampleChannels)return change;
  return n.io?.[v.role==="input"?"inputs":"outputs"]?.[v.rid];
}
function sourceRelations(n){
  return (n.checks||[]).filter(s=>s.status==="verified"||s.status==="excluded"||
    (s.status==="open"&&(s.explanation||n.sourceScope==="focused")));
}
function sourceChecks(n){
  const box=$("sources"),list=$("sourceList"),checks=sourceRelations(n);
  const inputs=Object.keys(n.io?.inputs||{}).length,outputs=Object.keys(n.io?.outputs||{}).length;
  box.open=false;box.hidden=quick||markingOnly||!(inputs||outputs||checks.length);
  list.replaceChildren();
  if(box.hidden)return;
  const counts=[];
  if(inputs)counts.push(quantity(inputs,"input"," 项输入"));
  if(outputs)counts.push(quantity(outputs,"output target"," 个输出目标"));
  box.querySelector("summary").replaceChildren(idLabel(n)+tr(" · Reads and writes"," · 读写详情"),el("span",counts.join("　")));
  const addRow=(label,rid)=>{
    const row=el("div",""),role=el("span",label,"sourceRole"),body=el("div","","reason");
    if(rid)role.append(el("span",short(rid),"mono"));
    row.append(role,body);list.append(row);return body;
  };
  const depth=n.ops?.find(o=>o.eid===n.eid)?.bound?.depth;
  for(const [side,heading] of [["inputs",tr("Inputs","本次输入")],["outputs",tr("Output targets","输出目标")]]){
    const rows=Object.entries(n.io?.[side]||{});
    if(!rows.length)continue;
    const caption=el("h4",heading),slot=rid=>n.views?.find(v=>v.rid===rid)?.slot??Infinity;
    if(side==="outputs"){
      rows.sort(([a],[b])=>slot(a)-slot(b));
      const overwrite=rows.filter(([,item])=>item.overwrite).map(([rid])=>slot(rid));
      if(overwrite.length)caption.append(el("small",tr(
        "Writes to "+overwrite.map(slot=>"RT"+slot).join(", ")+" do not depend on the previous color.",
        "RT "+overwrite.join("、")+" 的写入通道不依赖旧颜色。")));
    }else if(rows.some(([,item])=>item.slots?.some(s=>s.state==="code"))){
      caption.append(el("small",tr("Sample and Load appear in shader code. Branches determine which path each pixel takes.","Sample 和 Load 来自 Shader 代码，具体像素走哪条路径取决于分支。")));
    }
    list.append(caption);
    for(const [rid,item] of rows){
      const v=n.views?.find(v=>v.rid===rid&&(v.role==="input")===(side==="inputs"));
      const other=n.views?.find(v=>v.rid===rid);
      const name=rid===depth?tr("Depth / stencil","深度 / 模板"):v?bindingName(v):item.slots?.map(s=>s.binding).join(" / ")||
        (other?.slot!=null?"RT "+other.slot+tr(" previous value"," 原值"):heading);
      const body=addRow(name,rid),detail=ioDetail(n,rid,item);
      if(evidenceTone(item)==="muted")body.append(el("span",ioFact(item),"proofState muted"));
      if(rid===depth&&side==="outputs"&&other?.label.startsWith(tr("Depth","深度"))&&item.state!=="disabled")
        body.append(el("span",other.label,"proofState"));
      body.append(detail);
      if(item.external)body.append(el("span",tr("Only reads recorded so far in this frame.","本帧到此只见读取，未见写入。"),"proofRef"));
    }
  }
  if(checks.length)list.append(el("h4",tr("Upstream sources","上游来源")));
  const roles={depth:tr("Depth test","深度测试"),stencil:tr("Stencil test","模板测试"),blend:tr("Color blending","颜色混合"),resource:tr("Texture read","纹理读取"),retained:tr("Retained background","底图留存")};
  for(const s of checks){
    const reason=addRow(roles[s.use]||s.roles.join(" / "),s.rid);
    if(s.source&&s.status==="verified"){
      if(byEid.has(s.source))reason.append(btn("E"+s.source,()=>followResources(byEid.get(s.source),[s.rid])));
      else reason.append(el("span","E"+s.source+tr(" (off chart)","（图外）"),"proofState"));
    }
    if(s.status==="open"){
      const what={depth:tr("depth","深度"),stencil:tr("stencil value","模板值"),blend:tr("previous color","原颜色"),retained:tr("background color","底色"),resource:tr("texture version","纹理版本")}[s.use]||tr("input","输入");
      reason.append(s.source?tr("Unclear whether the ","无法判断本次使用的")+what+tr(" came from E","是否来自 E")+s.source+tr(". ","。"):tr("Cannot identify which draw supplied the ","无法确定哪次绘制提供了")+what+tr(". ","。"));
    }else reason.append(s.status==="verified"&&s.explanation||s.reason);
  }
}
