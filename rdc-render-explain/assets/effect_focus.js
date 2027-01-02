// Draw only from exported images and the selected full-size change plane.
const effectFocus=(()=>{
  const bound=n=>n.ops?.find(op=>op.eid===n.eid)?.bound;
  const isDepth=(n,v)=>!!v.rid&&bound(n)?.depth===v.rid;
  const stencil=(pic,ch)=>ch==="G"&&pic.stencil;
  const changeText=v=>v.change.basis==="preview"?
    {label:tr("Preview changes","预览变化"),empty:tr("No visible change in this channel’s preview","当前通道的预览未见变化")}:{label:tr("Changes","本次变化"),empty:tr("Stored values in this channel did not change","当前通道的存储值未变")};
  function main(n){
    const all=(n.views||[]).filter(v=>v.role!=="input");
    const selected=all.find(v=>v.rid===(n.displayRid??n.focusRid));
    if(selected)return selected;
    // Older reports have native counts but no preview ranking.
    const active=all.filter(v=>!v.unwritten);
    for(const ch of ["RGB","A"]){
      const count=v=>v.change?.planes?.[ch]?.[1]||0;
      const colors=active.filter(v=>!isDepth(n,v)&&count(v));
      if(colors.length)return colors.reduce((a,b)=>count(a)>=count(b)?a:b);
    }
    return active.find(v=>Object.values(v.change?.planes||{}).some(p=>p[1]>0))||active[0]||all[0];
  }
  const initial=n=>(n.focusRid||n.displayRid||n.story?main(n):null)||n.views?.[0];

  function layout(n,v,pics){
    const fmt=(bound(n)?.depth_meta?.fmt||pics[v.key]?.fmt||"").toUpperCase().replace(/^DXGI_FORMAT_/,"");
    if(/^(?:D(?:24|32)(?:_UNORM_|_FLOAT_)?S8|R24G8|R32G8X24)/.test(fmt))return "DS";
    if(/^[DR](?:16|32)(?:_|$)/.test(fmt))return "D";
    if(/^S8(?:_|$)/.test(fmt))return "S";
    return "";
  }
  function label(n,v,ch,pics=images){
    if(pics[v.key]?.depthGray)return ch==="G"?tr("Stencil regions","模板分区"):tr("Grayscale depth","深度灰度");
    if(!isDepth(n,v))return ch;
    const kind=layout(n,v,pics);
    if(ch==="RGB")return {DS:tr("Depth / stencil","深度 / 模板"),D:tr("Depth","深度"),S:tr("Stencil","模板")}[kind]||tr("Depth / stencil attachment","深度 / 模板附件");
    if(ch==="R"&&kind.includes("D"))return tr("Depth","深度");
    if(ch==="G"&&kind==="DS"||ch==="R"&&kind==="S")return tr("Stencil","模板");
    return tr("Attachment component ","附件分量 ")+ch;
  }
  function channel(n,v,pics=images){
    const p=v.change?.planes;
    if(pics[v.key]?.depthGray)return pics[v.key].stencil&&p?.G?.[1]?"G":"R";
    if(!isDepth(n,v))return !p?.RGB?.[1]&&p?.A?.[1]?"A":"RGB";
    const kind=layout(n,v,pics);
    if(kind==="DS"&&p?.G?.[1])return "G";
    return kind&&p?.R?.[1]?"R":"RGB";
  }

  function legend(box,v,mark){
    box.replaceChildren();
    const pair=v.change?.transition;
    const values={...images[v.previous]?.stencilValues,...images[v.key].stencilValues};
    const chip=value=>{
      const item=el("span",value,"stencilValue");
      item.style.setProperty("--chip",values[value]);
      return item;
    };
    if(pair&&pair.every(value=>values[value])){
      box.append(tr("Stencil change","本次模板"),chip(pair[0]),"→",chip(pair[1]));
      const rest=Object.keys(values).filter(value=>!pair.includes(Number(value)));
      if(rest.length)box.append(tr("Other regions","其他分区"),...rest.map(chip));
    }else{
      box.append(tr("Stencil values","模板值"),...Object.keys(values).map(chip));
    }
    if(mark)box.append(el("span",tr("Orange marks changes in this draw","橙色为本次变化"),"stencilMark"));
  }

  function draw(container,base,mask,pic,box,flip,location,count){
    const {width:w,height:h}=pic,[l,t,r,b]=box,cw=r-l,ch=b-t;
    const scale=Math.min(1600/Math.max(cw,ch),Math.max(1,1000/cw));
    const W=Math.max(1,Math.round(cw*scale)),H=Math.max(1,Math.round(ch*scale));
    const layers=[];
    function layer(){
      const canvas=el("canvas","");
      canvas.width=W;canvas.height=H;
      layers.push(canvas);
      const g=canvas.getContext("2d");
      if(flip){g.translate(0,H);g.scale(1,-1)}
      return g;
    }
    const image=layer(),sx=base.naturalWidth/w,sy=base.naturalHeight/h;
    image.imageSmoothingQuality="high";
    if(pic.stencil)image.imageSmoothingEnabled=false;
    image.drawImage(base,l*sx,t*sy,cw*sx,ch*sy,0,0,W,H);
    const tint=mask&&layer();
    if(tint){
      const area=cw*ch,opacity=count>area*.4 ? .14 : count>area*.14 ? .33 : .86;
      tint.imageSmoothingEnabled=scale<1;
      tint.drawImage(mask,l,t,cw,ch,0,0,W,H);
      tint.globalCompositeOperation="source-in";
      tint.fillStyle="rgba(255,119,12,"+opacity+")";
      tint.fillRect(0,0,W,H);
    }
    // The full-view locator stays above both layers, even with the tint hidden.
    if(location){
      const g=layer(),[x,y,x2,y2]=location;
      g.scale(W/w,H/h);
      g.fillStyle="#08121d66";
      g.beginPath();g.rect(0,0,w,h);g.rect(x,y,x2-x,y2-y);g.fill("evenodd");
      for(const [color,size] of [["#141922",.005],["#fff",.0025]]){
        g.lineWidth=w*size;g.strokeStyle=color;
        g.strokeRect(x,y,x2-x,y2-y);
      }
    }
    container.replaceChildren(...layers);
    return tint?.canvas;
  }

  async function prepare(container,n,v,ch,pics,matte){
    const pic=pics[v.key];
    if(!pic?.rgb)throw Error(tr("No output preview available","没有可用的输出预览"));
    const {width:w,height:h}=pic,depth=isDepth(n,v),name=label(n,v,ch,pics);
    // A color attachment supplies spatial context only. Use the same native coordinates
    // even if its own viewer thumbnail is smaller or uses another display flip.
    const contextRid=n.contextRid||Object.values(bound(n)?.rt_slots||{})[0];
    const other=depth&&contextRid&&n.views?.find(a=>a.role!=="input"&&a.rid===contextRid);
    const rt=other&&pics[other.key];
    const partition=stencil(pic,ch);
    const context=!partition&&rt?.rgb&&rt.width===w&&rt.height===h;
    const alpha=!depth&&ch==="A"&&pic.alpha;
    const url=context?rt.rgb:partition||alpha||pic.rgb;
    const source=context?tr("Color from the same draw for context","用同一笔的颜色画面定位"):partition?name:depth?tr("Attachment preview","附件预览"):alpha?tr("Alpha background","A 通道底图"):tr("Color background","颜色底图");
    const caption=[n.title,source].filter(Boolean).join(" · ");
    const [base,mask]=await Promise.all([loadImage(url),matte&&loadImage(matte).catch(()=>null)]);
    const canMark=mask?.naturalWidth===w&&mask.naturalHeight===h;
    container.setAttribute("role","img");
    let overlay;
    function frame(box,location){
      overlay=draw(container,base,canMark?mask:null,pic,box,!!v.flipY,location,v.change?.planes?.[ch]?.[1]);
    }
    function mark(on){
      if(overlay)overlay.hidden=!on;
      container.setAttribute("aria-label",on&&overlay?caption+tr(` · Orange marks changes in ${name}`,` · 橙色：${name}的变化位置`):caption);
    }
    return {frame,mark,canMark,partition};
  }
  return {isDepth,label,channel,prepare,main,initial,legend,stencil,changeText};
})();
