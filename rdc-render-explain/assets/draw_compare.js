// The algorithm can be shared. Compare each draw's own values and images.
function constantNotes(n){
  const notes=el("details","");
  notes.append(el("summary","E"+n.eid+tr(" · Missing constant values: "," · 常量取值缺口 ")+n.constantGaps.length));
  for(const reason of n.constantGaps)notes.append(el("p",reason));
  return notes;
}
function drawPeers(op,program){
  if(op.eid!==node.eid||op.type!=="Draw"||!op.bound?.shaders)return [];
  const programs=op.bound.shaders;
  const peers=[];
  for(const n of nodes){
    if(n.eid===node.eid)continue;
    const b=n.ops?.find(o=>o.eid===n.eid&&o.type==="Draw")?.bound;
    if(b?.shaders?.[program.stage]!==program.sid)continue;
    const stages=Array.from(new Set([...Object.keys(programs),...Object.keys(b.shaders)]));
    const common=stages.filter(s=>programs[s]&&programs[s]===b.shaders[s]);
    const exact=stages.every(s=>(programs[s]||null)===(b.shaders[s]||null));
    peers.push({n,b,common,exact});
  }
  return peers.sort((a,b)=>Number(b.exact)-Number(a.exact)||a.n.eid-b.n.eid);
}

function setupDrawCompare(op,program,list,select,compareOnly){
  const button=$("shaderCompare"),panel=$("shaderDiff"),pane=$("shaderPane");
  pane.hidden=false;panel.hidden=true;panel.replaceChildren();
  button.hidden=true;button.onclick=null;
  const peers=drawPeers(op,program);
  if(!peers.length)return;
  const current={n:node,b:op.bound};
  const tools=["shaderMap","shaderCopy","shaderSave","shaderMessage","shaderSections"].map(id=>[$(id),$(id).hidden]);
  const toggle=show=>{
    pane.hidden=show;panel.hidden=!show;
    button.textContent=show?(program.readable?tr("Back to code","返回代码"):tr("Back to parameters","返回参数")):tr("Compare draws · ","绘制对比 · ")+peers.length;
    button.setAttribute("aria-expanded",String(show));
    for(const [tool,hidden] of tools)tool.hidden=show||hidden;
    if(show&&!panel.childElementCount)drawCompare(panel,peers,current,item=>{
      const target=list.find(p=>p.stage===item.stage&&p.sid===item.sid);
      const section=shaderSection(target,item.line);
      if(section)return ()=>{
        select(target,section);
        $("shaderText").focus({preventScroll:true});
      };
    });
  };
  button.hidden=compareOnly;button.onclick=()=>toggle(panel.hidden);toggle(compareOnly);
}

function drawCompare(panel,peers,current,jump){
  const picker=el("select",""),bar=el("div","","flex pair"),body=el("div","","diffBody");
  picker.setAttribute("aria-label",tr("Select reference draw","选择参考绘制"));
  for(const p of peers){
    const tag=p.exact?tr("All programs match","整组相同"):tr("Only ","仅 ")+p.common.join(" + ").toUpperCase()+tr(" matches"," 相同");
    picker.append(el("option","E"+p.n.eid+" · "+p.n.title+" ｜ "+tag));
  }
  bar.append(el("span",tr("Reference draw","参考绘制"),"sub"),picker,el("span",tr("Current E","当前  E")+current.n.eid+" · "+current.n.title));
  panel.append(bar,body);
  picker.onchange=()=>{
    const peer=peers[picker.selectedIndex];
    const table=el("div","");
    const head=el("div","","tri colHeads");
    head.append(el("span",tr("Changed item","变化项")),el("span",tr("Reference E","参考  E")+peer.n.eid),el("span",tr("Current E","当前  E")+current.n.eid));
    table.append(head);
    body.classList.remove("largeMasks");
    body.replaceChildren(compareMasks(peer,current,body),table);
    const stages=peer.common.join(" + ").toUpperCase();
    table.append(el("p",(peer.exact?stages+tr(" programs match"," 程序相同"):tr("Only ","仅 ")+stages+tr(" programs match"," 程序相同"))+tr(". Only constants and textures from matching programs are aligned.","，只对齐同程序的常量和纹理。"),"sub"));
    compareBindings(table,peer,current,jump);
    panel.scrollTop=0;
  };
  picker.onchange();
}

function outputMasks({n,b}){
  const choices=new Map();
  for(const v of n.views||[]){
    if(!v.change||v.role==="input")continue;
    const add=(label,ch)=>{
      const plane=v.change.planes[ch];
      if(plane)choices.set(label,{v,index:plane[0],count:plane[1]});
    };
    if(v.slot!=null){
      add("RT"+v.slot+" · RGB","RGB");
      add("RT"+v.slot+" · Alpha","A");
    }else if(v.rid===b.depth){
      add(tr("Depth","深度"),"R");add(tr("Stencil","模板"),"G");
    }
  }
  return choices;
}
function compareMasks(a,b,body){
  const side=el("div",""),pair=el("div","","figures"),picker=el("select","");
  const left=outputMasks(a),right=outputMasks(b);
  const common=Array.from(left.keys()).filter(k=>right.has(k));
  picker.setAttribute("aria-label",tr("Output channel to compare","对照输出通道"));
  for(const k of common)picker.append(el("option",k));
  const chosen=common.find(k=>left.get(k).count||right.get(k).count)||common[0];
  if(chosen)picker.value=chosen;
  function mask({n},outputs){
    const fig=el("figure",""),box=el("div","","matte");
    const label=chosen?picker.value:outputs.keys().next().value,change=outputs.get(label);
    if(!change){
      box.textContent=tr("No per-draw difference available","未取得单次差分");
      fig.append(box,el("figcaption","E"+n.eid));return fig;
    }
    const {v,index,count}=change;
    const legend=el("figcaption","");
    const text=effectFocus.changeText(v);
    legend.append(el("b","E"+n.eid+" · "+text.label+" "+quantity(count,"pixel"," 像素")),
      el("div",label+" "+short(v.rid)+tr(" · Since E"," · 相对 E")+(v.deltaFrom??v.before),"sub"));
    fig.append(box,legend);
    if(!count)box.textContent=text.empty;
    else loadImage(data.masks[index]).then(img=>{
      if(!box.isConnected)return;
      const c=el("canvas",""),g=c.getContext("2d");
      c.width=img.naturalWidth;c.height=img.naturalHeight;
      if(v.flipY)c.style.transform="scaleY(-1)";
      g.drawImage(img,0,0);
      g.globalCompositeOperation="source-in";g.fillStyle="#ff9562";g.fillRect(0,0,c.width,c.height);
      box.append(c);
    }).catch(()=>{box.textContent=tr("Change mask unavailable","变化范围图不可用")});
    return fig;
  }
  picker.onchange=()=>pair.replaceChildren(mask(a,left),mask(b,right));
  const title=el("div","","flex");
  title.append(el("strong",tr("Changed regions","变化区域")));
  if(common.length)title.append(picker);
  if(left.size||right.size){
    const zoom=btn(tr("Zoom in","放大"),()=>{
      const enlarged=body.classList.toggle("largeMasks");
      zoom.textContent=enlarged?tr("Zoom out","缩小"):tr("Zoom in","放大");
      pressed(zoom,enlarged);
    });
    zoom.className="zoomMasks";title.append(zoom);
  }
  side.append(title,pair,el("p",tr("Orange shows changes since each draw’s preceding action, not the difference between these images.","橙色是各自相对前一动作的变化，不是两张图相减。"),"sub"));
  picker.onchange();
  return side;
}

function compareBindings(table,a,b,jump){
  const cell=(text,note)=>{
    const c=el("div",text);
    if(note)c.append(el("small",note));
    return c;
  };
  const row=(key,x,y)=>{
    const r=el("div","","tri");
    r.append(key,x,y);table.append(r);
  };
  const section=(name,changed,compared,remark)=>{
    table.append(el("h4",name+" · "+(compared?changed+tr(" different / "," 项不同 / 已比 ")+compared+tr(" compared"," 项"):tr("No comparable data","无可比数据"))));
    if(remark)table.append(el("p",remark,"sub"));
  };
  const union=(x,y)=>new Set([...x.keys(),...y.keys()]);
  const lanes=({n,b})=>new Map((n.registers||[])
    .filter(r=>r.bits&&a.common.includes(r.stage)&&r.sid===b.shaders[r.stage])
    .map(r=>[r.stage.toUpperCase()+" "+r.binding,r]));
  const l=lanes(a),r=lanes(b),delta=[];
  let compared=0,single=0;
  for(const key of union(l,r)){
    const x=l.get(key),y=r.get(key);
    if(!x||!y){single++;continue}
    compared++;
    if(x.bits!==y.bits)delta.push([key,x,y]);
  }
  section(tr("Constants","常量"),delta.length,compared,(single?tr("Only one draw has data for ","另有 ")+quantity(single,"additional component"," 个分量仅单侧取到")+tr(". ","。"):"")+
    (compared?tr("Only raw bits available for both draws are compared.","只比较双方取得的原始位。"):tr("No components are available for both draws, so equality cannot be determined.","缺少双方都取到的分量，不能判断常量是否相同。")));
  for(const [key,x,y] of delta){
    const label=el("div","");
    const go=jump(y);
    label.append(go?btn(key+" ↗",go):key);
    if(y.inference)label.append(el("small",tr("Inferred · ","推断 · ")+y.inference));
    const value=t=>cell(t.value,t.format+" · 0x"+t.bits);
    row(label,value(x),value(y));
  }
  for(const {n} of [a,b])if(n.constantGaps?.length)table.append(constantNotes(n));

  const textures=[],unknown=[];
  compared=0;
  for(const stage of a.common){
    const x=a.n.textureSlots?.[stage],y=b.n.textureSlots?.[stage];
    if(!x||!y){unknown.push(stage.toUpperCase());continue}
    for(const k of new Set([...Object.keys(x),...Object.keys(y)])){
      compared++;
      if(x[k]?.rid!==y[k]?.rid)textures.push([stage.toUpperCase()+" "+k,x[k],y[k]]);
    }
  }
  if(!compared&&!unknown.length)table.append(el("h4",tr("Texture bindings · Neither draw has texture slot records","纹理绑定 · 双方均无纹理槽记录")));
  else section(tr("Texture bindings","纹理绑定"),textures.length,compared,
    (unknown.length?unknown.join(listSeparator)+tr(" skipped due to incomplete slots. "," 槽位不完整，已跳过。"):"")+
    (compared?tr("Only resource IDs are compared. Matching IDs do not guarantee identical contents.","只比较资源 ID，不代表纹理内容相同。"):""));
  const texture=({n},t)=>{
    if(!t)return cell(tr("Unbound","未绑定"));
    const c=cell(short(t.rid),t.name);
    const v=n.views?.find(v=>v.role==="input"&&v.rid===t.rid);
    if(v&&images[v.key])c.prepend(textureThumb(v));
    return c;
  };
  for(const [key,x,y] of textures)row(cell(key),texture(a,x),texture(b,y));

  const first=drawFields(a.b),second=drawFields(b.b),changes=[];
  compared=0;single=0;
  for(const key of union(first,second)){
    if(!first.has(key)||!second.has(key)){single++;continue}
    compared++;
    if(first.get(key)!==second.get(key))changes.push(key);
  }
  section(tr("Pipeline and draw parameters","管线与提交参数"),changes.length,compared,single?tr("Only one draw has data for ","另有 ")+quantity(single,"additional field"," 项仅单侧有记录")+tr(".","。"):"");
  for(const k of changes)row(cell(k),cell(first.get(k)),cell(second.get(k)));
}

function drawFields(b){
  const fields=new Map();
  const add=(key,v)=>{
    if(v!=null)fields.set(key,typeof v==="boolean"?(v?tr("On","开启"):tr("Off","关闭")):String(v));
  };
  for(const [stage,id] of Object.entries(b.shaders))if(id)add(stage.toUpperCase()+tr(" program"," 程序"),short(id));
  add(tr("Topology","拓扑"),b.topology?.replace("Topology.",""));add(tr("Count · idx","提交量 · idx"),b.counts?.idx);add(tr("Instances · inst","实例 · inst"),b.counts?.inst);
  add(tr("Fill","填充"),b.rasterizer?.fill);add(tr("Cull","剔除"),b.rasterizer?.cull);add(tr("Counterclockwise front","逆时针正面"),b.rasterizer?.front_ccw);
  for(const [slot,rid] of Object.entries(b.rt_slots||{}))if(rid)add("RT"+slot,short(rid));
  if(b.depth)add(tr("Depth / stencil attachment","深度 / 模板附件"),short(b.depth));
  add(tr("Depth test","深度测试"),b.depth_state?.enabled);add(tr("Depth comparison","深度比较"),b.depth_state?.func);add(tr("Depth write","写深度"),b.depth_state?.write);
  add(tr("Stencil test","模板测试"),b.stencil_state?.enabled);
  for(const side of ["front","back"]){
    const keys={compareMask:tr("Read mask","读掩码"),writeMask:tr("Write mask","写掩码"),reference:tr("Reference","参考值"),function:tr("Comparison","比较"),
      depthFailOperation:tr("Depth fail","深度失败"),failOperation:tr("Stencil fail","模板失败"),passOperation:tr("Pass operation","通过操作")};
    for(const [k,label] of Object.entries(keys))
      add((side==="front"?tr("Front","正面"):tr("Back","背面"))+tr(" stencil · ","模板 · ")+label,b.stencil_state?.[side]?.[k]);
  }
  add(tr("Independent blending","独立混合"),b.independent_blend);
  for(const t of b.color_state||[]){
    const rt="RT"+t.slot+" · ";
    add(rt+tr("Blend","混合"),t.enabled);add(rt+tr("Write mask","写掩码"),t.write_mask);
    add(rt+tr("Logic operation","逻辑运算"),t.logic_enabled);add(rt+tr("Logic mode","逻辑模式"),t.logic_op);
    for(const [channel,tag] of [["color","RGB"],["alpha","Alpha"]]){
      const blend=t[channel];
      if(blend&&[blend.src,blend.op,blend.dst].every(v=>v!=null))
        add(rt+tag,[blend.src,blend.op,blend.dst].join(" "));
    }
  }
  return fields;
}
