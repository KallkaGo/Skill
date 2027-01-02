function shaderPrograms(op,parameters=false){
  const programs=(op?.shaderRefs||[]).map(i=>data.shaderPrograms[i]);
  // A stage without code or constants can still compare textures, masks and pipeline state.
  return programs.filter(p=>parameters
    ? !p.readable&&(shaderInputs(op,p).some(([,items])=>items.length)||drawPeers(op,p).length)
    : p.readable?.text);
}

// Only offer a link if the evidence points to a single reviewed calculation.
function citedSection(program,ranges){
  if(!program?.readable||!ranges?.length)return;
  const hits=program.readable.sections.filter(s=>s.ranges.some(([a,b])=>ranges.some(([x,y])=>x<=b&&a<=y)));
  if(hits.length===1)return hits[0];
}

function shaderSection(program,line){
  if(line)return citedSection(program,[[line,line]]);
}

function shaderInputs(op,program){
  if(op.eid!==node.eid||!node.io)return [];
  const match=item=>item.stage===program.stage&&item.sid===program.sid;
  const regs=(node.registers||[]).filter(match),textures=[];
  for(const [rid,input] of Object.entries(node.io.inputs||{})){
    for(const t of input.slots||[])if(t.symbol&&match(t))
      textures.push({...t,rid,binding:t.binding.slice(t.stage.length+1)});
  }
  return [[tr("Constant values","本次常量值"),regs.filter(r=>r.value!=null)],[tr("Texture bindings","纹理绑定"),textures],[tr("Constant buffers","常量缓冲区"),regs.filter(r=>r.count)]];
}

function shaderLines(pre,lines){
  const fragment=document.createDocumentFragment();
  const tokens=/\/\/.*|\b(?:precise|float|half|uint|int|bool|void|return|struct|if|else|discard|cbuffer|out|inout)(?:[1-4](?:x[1-4])?)?\b|\b[A-Za-z_]\w*(?=\s*\()/g;
  lines.forEach((text,i)=>{
    const row=el("span","","line");
    let offset=0;
    // Shader text and comments must never become HTML.
    for(const m of text.matchAll(tokens)){
      const end=m.index+m[0].length;
      const cls=m[0].startsWith("//")?"comment":/^\s*\(/.test(text.slice(end))?"function":"keyword";
      row.append(text.slice(offset,m.index),el("span",m[0],cls));
      offset=end;
    }
    row.append(text?text.slice(offset):" ");
    row.dataset.n=i+1;fragment.append(row);
  });
  pre.replaceChildren(fragment);
}

function shaderSymbols(op,program,locate){
  const panel=$("shaderSymbols"),toggle=$("shaderMap");
  panel.replaceChildren();
  if(op.eid===node.eid&&node.constantGaps?.length)panel.append(constantNotes(node));
  const groups=[];
  for(const [title,entries] of shaderInputs(op,program)){
    if(!entries.length)continue;
    const heading=el("h4",title+" · "+entries.length),buttons=[];
    groups.push({heading,buttons,title});panel.append(heading);
    for(const item of entries){
      const section=shaderSection(program,item.line);
      const b=section?btn("",()=>{
        locate(section);
        pressed(b,true);
      }):el("div","","entry");
      const label=el("span","","label"),name=el("b",item.binding);
      if(item.value!=null){
        name.append(el("span"," = "+item.value,"value"));
        if(item.bits)b.title="0x"+item.bits+" · "+(item.auto?tr("Read by reference","按引用取值"):tr("Manual sample","手动取样"));
      }
      label.append(name);
      if(item.count)label.append(el("small","float4 × "+item.count));
      if(item.rid){
        const view=node.views?.find(v=>v.rid===item.rid&&v.role==="input");
        if(view&&images[view.key])b.append(textureThumb(view));
        label.append(el("small",[short(item.rid),item.format||item.resourceName].filter(Boolean).join(" · ")));
      }
      if(item.inference)label.append(el("small",tr("Inferred · ","推断 · ")+item.inference));
      b.append(label);
      if(section)b.append(el("span","L"+section.span[0],"jump"));
      panel.append(b);buttons.push(b);
    }
  }
  if(panel.childElementCount>12){
    const search=el("input",""),empty=el("p",tr("No matches","未找到匹配项"),"sub");
    empty.hidden=true;panel.append(empty);
    search.type="search";search.placeholder=tr("Filter slots, resources or uses","筛选槽位、资源或用途");search.setAttribute("aria-label",search.placeholder);
    search.oninput=()=>{
      const q=search.value.trim().toLowerCase();
      for(const {heading,buttons,title} of groups){
        for(const b of buttons)b.hidden=!b.textContent.toLowerCase().includes(q);
        const count=buttons.filter(b=>!b.hidden).length;
        heading.hidden=!count;
        heading.textContent=title+" · "+count+(q?" / "+buttons.length:"");
      }
      empty.hidden=groups.some(g=>!g.heading.hidden);
    };
    panel.prepend(search);
  }
  toggle.hidden=!program.readable||!panel.childElementCount;
  const show=on=>{panel.hidden=!on;pressed(toggle,on)};
  show(!program.readable);panel.scrollTop=0;
  toggle.onclick=()=>show(panel.hidden);
  return groups.length>0;
}

function openShader(op,stage,section,parameters=false){
  const list=shaderPrograms(op,parameters);
  if(!list.length)return;
  const dialog=$("shaderDialog"),pre=$("shaderText"),tabs=$("shaderTabs"),msg=$("shaderMessage");
  const picker=$("shaderSections"),positions=new Map();
  const select=(program,target)=>{
    for(const b of tabs.children)pressed(b,b.textContent===program.stage.toUpperCase());
    const reading=program.readable,sections=reading?.sections||[],text=reading?.text;
    const lines=text?text.split("\n"):[];
    $("shaderCopy").hidden=$("shaderSave").hidden=pre.hidden=!text;
    $("shaderCopy").textContent=reading?.scope==="key"?tr("Copy excerpt","复制片段"):tr("Copy all","复制全文");
    msg.hidden=true;
    picker.hidden=sections.length<2;
    picker.replaceChildren(...sections.map(s=>el("option",s.title)));
    function locate(s){
      positions.set(program,s);
      picker.selectedIndex=sections.indexOf(s);
      for(const b of $("shaderSymbols").querySelectorAll("button.on"))pressed(b,false);
      const [first,last]=s.span;
      for(const row of pre.children)row.classList.toggle("hit",+row.dataset.n>=first&&+row.dataset.n<=last);
      const top=pre.children[first-1];
      pre.scrollLeft=0;
      pre.scrollTop+=top.getBoundingClientRect().top-pre.getBoundingClientRect().top-34;
    }
    picker.onchange=()=>locate(sections[picker.selectedIndex]);
    shaderLines(pre,lines);
    const hasInputs=shaderSymbols(op,program,locate);
    const kind=reading?(reading.scope==="full"?tr("Full reconstruction","完整重构"):tr("Key calculations","关键计算")):(hasInputs?tr("Draw parameters","本次参数"):tr("Compare draws","绘制对比"));
    $("shaderInfo").textContent=[short(program.sid),kind,program.profile,text&&quantity(lines.length,"line"," 行")].filter(Boolean).join(" · ");
    setupDrawCompare(op,program,list,select,!reading&&!hasInputs);
    if(!text)return;
    locate(target||positions.get(program)||sections[reading.focus-1]);
    $("shaderSave").onclick=()=>save(new Blob([text],{type:"text/plain;charset=utf-8"}),
      "E"+op.eid+"-"+program.stage+".readable.hlsl");
    $("shaderCopy").onclick=async()=>{
      try{await navigator.clipboard.writeText(text);msg.textContent=tr("Code copied","已复制当前代码")}
      catch{
        const selection=window.getSelection(),r=document.createRange();
        r.selectNodeContents(pre);selection.removeAllRanges();selection.addRange(r);
        msg.textContent=tr("Code selected. Copy it manually.","已选中当前代码，请手动复制。");
      }
      msg.hidden=false;
    };
  };
  $("shaderTitle").textContent=idLabel(op)+(parameters?tr(" · Draw details"," · 绘制详情"):" · HLSL");
  tabs.replaceChildren(...list.map(p=>btn(p.stage.toUpperCase(),()=>select(p))));
  dialog.showModal();
  select(list.find(p=>p.stage===stage)||list[0],section);
}
$("shaderClose").onclick=()=>$("shaderDialog").close();

function codeBlocks(n){
  const op=n.ops?.find(o=>o.eid===n.eid);
  const programs=shaderPrograms(op);
  $("showHlsl").hidden=!programs.length;
  $("showHlsl").onclick=()=>openShader(op);
  $("code").replaceChildren();$("gotoCode").hidden=!n.code.length;
  if(!n.code.length)return;
  $("code").append(el("h3",tr("Shader analysis","本次解读")));
  n.code.forEach((c,i)=>{
    const program=programs.find(p=>p.stage===c.stage&&p.sid===c.sid);
    const details=el("details",""),bar=el("div","","flex tools between");
    const part=n.code.length>1?tr("Excerpt ","片段 ")+(i+1)+" · ":"";
    const summary=el("summary",part+c.stage.toUpperCase()+tr(" · Calculation · "," · 计算解读 · ")+short(c.sid));
    bar.append(el("span",c.why,"sub"));
    details.append(summary,bar);
    // A shared program already has code. Keep this draw's facts, not a second listing.
    const pre=program?null:el("pre","");
    function locate([start,end]){
      for(const line of pre.children)line.classList.toggle("hit",+line.dataset.n>=start&&+line.dataset.n<=end);
      pre.querySelector(".hit").scrollIntoView({block:"center"});
    }
    if(pre){
      shaderLines(pre,c.lines.map(line=>line.text));
      pre.children[c.focus-1].classList.add("hit");
      details.append(pre);
      bar.append(btn(tr("Go to L","定位 L")+c.focus,()=>locate([c.focus,c.focus])));
    }else{
      bar.append(btn(tr("View ","查看 ")+c.stage.toUpperCase()+tr(" reconstruction"," 重构"),()=>openShader(op,c.stage)));
    }
    for(const [index,step] of (c.steps||[]).entries()){
      const section=citedSection(program,step.ranges);
      const span=program?section?.span:step.span;
      const row=el("div","","formula");
      const jump=()=>section?openShader(op,c.stage,section):locate(span);
      const link=span?btn("L"+span[0]+(span[0]===span[1]?"":"–"+span[1]),jump)
                     :el("span",tr("Step ","步骤 ")+(index+1));
      row.append(link,el("div",step.fact));
      details.append(row);
    }
    for(const [key,text] of [[tr("Fixed function","固定功能"),c.fixed],[tr("Inferred use","用途推断"),c.inference]]){
      if(!text)continue;
      const row=el("div","","formula");row.append(el("span",key),el("div",text));details.append(row);
    }
    $("code").append(details);
  });
}
$("gotoCode").onclick=()=>{
  const block=$("code").querySelector("details");
  block.open=true;
  (block.querySelector(".hit")||block).scrollIntoView({block:"center"});
};
