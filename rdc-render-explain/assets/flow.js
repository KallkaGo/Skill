// Wires describe local reads and writes. Only verified links can jump to another event.
const flowGraph=(()=>{
  const viewport=$("flowViewport"),world=$("flowWorld"),panel=$("flowPane");
  const pointers=new Map();
  let scale=1,x=0,y=0,moved=false,expanded=new Set(),current;
  let widthAtFit=0,heightAtFit=0;
  const sameSize=()=>widthAtFit===viewport.clientWidth&&heightAtFit===viewport.clientHeight;
  function transform(){
    world.style.transform="translate("+x+"px,"+y+"px) scale("+scale+")";
    const pitch=Math.max(14,20*scale);
    viewport.style.backgroundSize=pitch+"px "+pitch+"px";
    viewport.style.backgroundPosition=x+"px "+y+"px";
    $("flowFit").textContent=Math.round(100*scale)+"%";
  }
  function fit(all=false){
    const w=viewport.clientWidth,h=viewport.clientHeight;
    widthAtFit=w;heightAtFit=h;
    const ratio=Math.min(1.18,(w-30)/world.offsetWidth,(h-132)/world.offsetHeight);
    // The first layout includes both ends. Keep expanded lists readable while panning.
    scale=Math.max(!all&&expanded.size?Math.min(.82,(w-30)/world.offsetWidth):.12,ratio);
    x=(w-world.offsetWidth*scale)/2;y=(h-world.offsetHeight*scale)/2;
    transform();
  }
  function zoom(factor,px=viewport.clientWidth/2,py=viewport.clientHeight/2){
    const next=Math.min(3,Math.max(.12,scale*factor));
    x=px-(px-x)*next/scale;y=py-(py-y)*next/scale;scale=next;transform();
  }
  function open(viewIndex=node.views?.indexOf(view)??0){
    showOverview(false);
    choose(node,Math.max(0,viewIndex));
  }
  function label(){
    const back=panel.hidden&&node===current;
    $("flowMode").querySelector("span").textContent=back?tr("Back to Flow","返回 Flow"):"Flow";
    $("flowMode").setAttribute("aria-label",back?tr("Back to Flow","返回 Flow"):tr("Resource flow canvas","Flow 资源画布"));
  }
  function inspectView(v){
    open(node.views.indexOf(v));
    $("media").scrollIntoView({block:"start"});
  }
  function resources(output,views){
    const rows=new Map();
    const resource=rid=>{
      if(!rows.has(rid))rows.set(rid,{rid,links:[]});
      return rows.get(rid);
    };
    for(const v of views)resource(v.rid).view=v;
    const bound=node.ops?.find(o=>o.eid===node.eid)?.bound;
    if(data.firstLook&&output){
      for(const [slot,rid] of Object.entries(bound?.rt_slots||{})){
        resource(rid).usage="RT "+slot+tr(" · Color attachment"," · 颜色附件");
      }
    }
    const depth=bound?.depth;
    if(depth){
      const state=bound.depth_state,stencil=bound.stencil_state;
      const tests=[state?.enabled&&tr("Depth","深度"),stencil?.enabled&&tr("Stencil","模板")].filter(Boolean);
      const writes=[state?.write&&tr("Depth","深度"),bound.stencil_writable&&tr("Stencil","模板")].filter(Boolean);
      if(!output&&(tests.length||node.reads?.includes(depth)))resource(depth).usage=tests.length?tests.join(" / ")+tr(" test","测试"):tr("Depth / stencil attachment","深度 / 模板附件");
      if(output&&(writes.length||node.writes?.includes(depth)||node.io?.outputs?.[depth]))
        resource(depth).usage=writes.length?writes.join(" / ")+tr(" · Writable"," · 允许写入"):tr("Depth / stencil attachment","深度 / 模板附件");
    }
    if(!output)for(const [stage,packet] of Object.entries(bound?.stages||{})){
      for(const [usage,slot,,rid] of packet.slots){
        if(usage==="srv"&&!node.views?.some(v=>v.rid===rid)){
          resource(rid).usage=stage.toUpperCase()+" "+(slot==null?"SRV":"t"+slot)+(data.firstLook?"":tr(" · No preview"," · 无预览"));
        }
      }
    }
    if(output){
      for(const other of nodes)for(const link of other.links||[]){
        if(link.from===node.eid)resource(link.rid).links.push([other,link.why]);
      }
    }else{
      for(const link of node.links||[])resource(link.rid).links.push([byEid.get(link.from),link.why]);
      for(const check of node.checks||[]){
        const entry=rows.get(check.rid);
        if(entry&&!entry.usage&&check.roles?.length)entry.usage=check.roles.join(" / ");
      }
    }
    for(const rid of (output?node.writes:node.reads)||[])resource(rid);
    for(const [rid,evidence] of Object.entries(node.io?.[output?"outputs":"inputs"]||{})){
      resource(rid).evidence=evidence;
    }
    const result=[...rows.values()];
    if(!output)result.sort((a,b)=>b.links.length-a.links.length);
    if(data===reader.report){
      const rank=r=>outputChanged(r.evidence)||materialName(node,r.rid)?0:r.links.length?1:r.view?2:3;
      result.sort((a,b)=>rank(a)-rank(b));
    }
    return result;
  }
  function column(output,views){
    const rows=resources(output,views),col=el("div","","flowColumn"+(output?" out":""));
    const heading=el("h3",output?tr("Outputs","输出"):tr("Inputs","输入")),noImage=rows.filter(r=>!r.view).length;
    const summary=data.firstLook?quantity(rows.length,"binding"," 项绑定"):
      noImage?quantity(rows.length-noImage,"preview"," 张预览")+" · "+quantity(noImage,"binding"," 项绑定"):String(rows.length);
    heading.append(el("span",summary));col.append(heading);
    const tight=world.classList.contains("compact");
    const limit=Math.max(3,Math.floor((viewport.clientHeight-182)/(tight?68:94))),more=expanded.has(output);
    if(!rows.length)col.append(el("span",node.ops?.every(op=>op.empty)?tr("Zero work","零工作量"):tr("No resources recorded","未收录资源"),"sub"));
    for(const {view:v,rid,links,usage,evidence} of rows.slice(0,more?rows.length:limit)){
      const card=el("div","","flowCard");card.dataset.rid=rid;
      const tone=evidence?evidenceTone(evidence):links.length?"proven":"bound";
      card.dataset.tone=tone;
      const asset=v?btn("",()=>inspectView(v)):el("div","");
      asset.className="flowAsset";
      if(v&&v===view)asset.classList.add("selectedResource");
      if(v)asset.append(textureThumb(v));
      const name=v?bindingName(v):usage||(output?tr("Stage output","阶段输出"):tr("Stage input","阶段输入"));
      const title=v?.slot!=null&&evidence?"RT "+v.slot:
        v?.label.startsWith(tr("Depth","深度"))&&v.label.includes(tr(" · Stencil"," · 模板"))?tr("Depth / stencil","深度 / 模板"):name;
      const alias=!output&&materialName(node,rid);
      const label=el("span",alias||title);
      const meta=el("small",(alias?title+" · ":"")+short(rid));
      if(evidence?.external)meta.append(el("em",tr("External input","外部输入")));
      label.append(meta);asset.append(label);
      if(evidence){
        card.dataset.state=evidence.state;
        const fact=ioFact(evidence);
        if(fact)asset.append(el("strong",fact,"ioBadge "+tone));
      }else if(v)asset.append(icon("picture"));
      asset.title=[v?.label||name,short(rid),v&&images[v.key].fmt].filter(Boolean).join(" · ");
      if(evidence){
        const detail=ioDetail(node,rid,evidence);
        if(detail)asset.title+="\n"+detail;
        if(evidence.state==="code")asset.title+=tr("\nThis read appears in the code. Branches determine which pixels use it.","\n代码中的读取路径，具体像素取决于分支。");
        if(evidence.overwrite)asset.title+=tr("\nWritten channels do not need the previous color for blending.","\n写入的通道不需要旧颜色参与混合。");
        if(evidence.external)asset.title+=tr("\nExternal input: no earlier write was recorded in this frame.","\n外部输入：截至本次使用，帧内没有更早的写入记录。");
      }
      if(v)asset.title+=tr("\nOpen full preview","\n查看大图");
      card.append(asset);
      if(links.length>1){
        const chooser=el("select","","flowLink");
        const direction=output?tr("downstream","下游"):tr("upstream","上游");
        chooser.setAttribute("aria-label",short(rid)+tr(" "," 的")+direction+tr(" draws","绘制"));
        chooser.add(new Option(tr("View ","查看")+direction+" · "+quantity(links.length,"draw"," 笔"),""));
        for(const [stage,why] of links){
          const option=new Option("E"+stage.eid+" · "+stage.title,stage.eid);
          option.title=why;chooser.add(option);
        }
        chooser.onchange=()=>{if(chooser.value)followResources(byEid.get(+chooser.value),[rid])};
        card.append(chooser);
      }else if(links.length){
        const [stage,why]=links[0];
        const link=btn("",()=>followResources(stage,[rid]));link.className="flowLink";
        link.title=why;link.dataset.eid=stage.eid;
        link.append(icon(output?"output":"input"),el("span","E"+stage.eid,"mono"),el("span",stage.title));
        card.append(link);
      }
      col.append(card);
    }
    if(rows.length>limit){
      const toggle=btn(more?tr("Collapse","收起"):tr("Show remaining ","展开其余 ")+quantity((rows.length-limit),"item"," 项"),()=>{
        if(more)expanded.delete(output);else expanded.add(output);
        draw();
      });
      toggle.className="flowMore";col.append(toggle);
    }
    return col;
  }
  function draw(resume=false){
    if(current!==node){current=node;expanded.clear()}
    const tight=viewport.clientWidth<1040||viewport.clientHeight<735;
    world.classList.toggle("compact",tight);
    const i=nodes.indexOf(node);
    $("flowPrev").disabled=i===0;$("flowNext").disabled=i===nodes.length-1;
    $("flowCaption").textContent=[node.chapter,i+1+" / "+nodes.length].filter(Boolean).join("　·　");
    const [outputs,inputs]=viewGroups(node.views||[]);
    const left=column(false,inputs),right=column(true,outputs);
    const center=el("div","","flowCore");
    const count=node.ops?.length?" · "+quantity(node.ops.length,"event"," 个事件"):"";
    center.append(el("span",idLabel(node)+count,"mono"),el("h2",node.title));
    const shown=view?.role==="input"?(outputs.find(v=>!v.unwritten)||view):view;
    if(shown){
      const picture=btn("",()=>inspectView(shown));picture.className="flowPicture";
      picture.append(textureThumb(shown),el("span",shown.label+" · "+short(shown.rid)));
      center.append(picture);
    }
    if(node.story)center.append(el("p",storyText(node.story.slice(1),"　"),"flowPlain"));
    else if(!view)center.append(el("p",node.note));
    const evidence=Object.keys(node.io?.inputs||{}).length||Object.keys(node.io?.outputs||{}).length||
      sourceRelations(node).length;
    const detail=btn(data.firstLook?tr("View bindings","查看绑定"):evidence?tr("View reads and writes","查看读写详情"):tr("View stage details","查看阶段详情"),()=>{
      open();
      if(data.firstLook)$("eventJump").click();
      else if(evidence){$("sources").open=true;$("sources").scrollIntoView({block:"start"})}
    });detail.className="flowOpen";
    detail.append(icon("next"));center.append(detail);
    const ns="http://www.w3.org/2000/svg",wires=document.createElementNS(ns,"svg");
    wires.id="flowWires";wires.setAttribute("aria-hidden","true");
    world.replaceChildren(wires,center,left,right);
    const gap=tight&&viewport.clientWidth<960?30:83,width=2*(gap+left.offsetWidth)+center.offsetWidth;
    const height=Math.max(...[center,left,right].map(c=>c.offsetHeight));
    world.style.width=width+"px";world.style.height=height+"px";
    wires.style.width=width+"px";wires.style.height=height+"px";
    center.style.left=left.offsetWidth+gap+"px";right.style.right="0";
    for(const col of [left,center,right])col.style.top=(height-col.offsetHeight)/2+"px";
    for(const col of [left,right]){
      const cards=col.querySelectorAll(".flowCard"),out=col===right;
      cards.forEach((card,index)=>{
        const px=out?center.offsetLeft+center.offsetWidth:left.offsetWidth;
        const cy=col.offsetTop+card.offsetTop+card.offsetHeight/2;
        const port=height/2+(index-(cards.length-1))*Math.min(13,(center.offsetHeight-44)/(cards.length+1));
        const a=out?port:cy,b=out?cy:port,mid=px+gap*.52;
        const line=document.createElementNS(ns,"path"),end=px+gap-6;
        line.setAttribute("d",`M${px},${a} C${mid},${a} ${mid},${b} ${end},${b} m-6,-4 6,4 -6,4`);
        line.classList.add(card.dataset.tone);
        wires.append(line);
        function highlight(on){
          card.classList.toggle("highlight",on);line.classList.toggle("active",on);
        }
        card.onpointerenter=()=>highlight(true);card.onpointerleave=()=>highlight(false);
        card.addEventListener("focusin",()=>highlight(true));
        card.addEventListener("focusout",()=>highlight(false));
      });
    }
    if(resume)transform();else fit();
  }
  function show(){
    if(!panel.hidden){open();return}
    if(!byEid){
      const effect=reports.frame?.nodes.find(n=>n.eid===reports.focus.nodes[0].eid);
      activate(frameReport,effect);
    }else if(reports.frame&&data!==reports.frame&&data!==reader.report){
      const candidates=quick?reports.frame.nodes.filter(s=>node.events.some(e=>e[0]===s.eid)):[];
      const target=quick?candidates.find(s=>s.eid===reports.focus.nodes[0].eid)||candidates[0]:reports.frame.nodes.find(s=>s.eid===node.eid);
      const rid=view?.rid;
      activate(reports.frame);
      if(target)followResources(target,rid?[rid]:[]);
    }
    showOverview(false);
    panel.hidden=false;document.body.classList.add("flow-open");sidebar(false,true);
    $("scroll").hidden=true;$("miniSteps").hidden=true;$("gotoCode").hidden=true;
    for(const id of ["quickMode","focus","frame"])pressed($(id),false);
    pressed($("flowMode"),true);
    label();
    draw(current===node&&sameSize());
    viewport.focus({preventScroll:true});
  }
  function hide(){
    if(panel.hidden)return;
    panel.hidden=true;pressed($("flowMode"),false);world.replaceChildren();pointers.clear();
    label();
    viewport.classList.remove("panning");
    document.body.classList.remove("flow-open");sidebar(desiredDesktopOpen(),true);
  }
  $("flowMode").onclick=show;
  $("flowPrev").onclick=()=>$("prev").click();$("flowNext").onclick=()=>$("next").click();
  $("flowDetails").onclick=()=>open();
  function center(selector){
    const col=world.querySelector(selector);
    scale=Math.min(1.1,(viewport.clientWidth-32)/col.offsetWidth);
    x=viewport.clientWidth/2-scale*(col.offsetLeft+col.offsetWidth/2);
    y=Math.max(70,(viewport.clientHeight-col.offsetHeight*scale)/2)-scale*col.offsetTop;
    transform();
  }
  $("flowInputs").onclick=()=>center(".flowColumn:not(.out)");
  $("flowOutputs").onclick=()=>center(".flowColumn.out");
  $("flowOut").onclick=()=>zoom(.8);$("flowIn").onclick=()=>zoom(1.25);
  $("flowFit").onclick=()=>fit(true);
  viewport.addEventListener("wheel",e=>{
    e.preventDefault();
    const r=viewport.getBoundingClientRect();
    zoom(Math.exp(-Math.max(-200,Math.min(200,e.deltaY*(e.deltaMode?16:1)))*.0016),e.clientX-r.left,e.clientY-r.top);
  },{passive:false});
  viewport.onpointerdown=e=>{
    if(e.button!==0)return;
    if(!pointers.size)moved=false;
    if(e.target.closest("select"))return;
    pointers.set(e.pointerId,[e.clientX,e.clientY]);
    e.target.setPointerCapture(e.pointerId);
  };
  viewport.onpointermove=e=>{
    const old=pointers.get(e.pointerId);
    if(!old)return;
    const dx=e.clientX-old[0],dy=e.clientY-old[1];
    if(!moved&&Math.hypot(dx,dy)<4)return;
    moved=true;viewport.classList.add("panning");
    pointers.set(e.pointerId,[e.clientX,e.clientY]);
    if(pointers.size===2){
      const [a,b]=[...pointers.values()].find(p=>p!==pointers.get(e.pointerId));
      const r=viewport.getBoundingClientRect();
      zoom(Math.hypot(e.clientX-a,e.clientY-b)/Math.max(1,Math.hypot(old[0]-a,old[1]-b)),a-r.left,b-r.top);
    }else{x+=dx;y+=dy;transform()}
  };
  viewport.onpointerup=viewport.onpointercancel=e=>{
    pointers.delete(e.pointerId);if(!pointers.size)viewport.classList.remove("panning");
  };
  viewport.addEventListener("click",e=>{
    if(moved&&e.detail){e.preventDefault();e.stopPropagation()}
  },true);
  viewport.onkeydown=e=>{
    if(e.target.closest("select"))return;
    const actions={ArrowLeft:()=>x+=60,ArrowRight:()=>x-=60,ArrowUp:()=>y+=60,ArrowDown:()=>y-=60,
      "+":()=>zoom(1.25),"=":()=>zoom(1.25),"-":()=>zoom(.8),"0":()=>fit(true),Escape:()=>open()};
    if(Object.hasOwn(actions,e.key)){e.preventDefault();actions[e.key]();transform()}
  };
  new ResizeObserver(()=>{if(!panel.hidden&&!sameSize())draw()}).observe(viewport);
  return {draw,hide,label};
})();
