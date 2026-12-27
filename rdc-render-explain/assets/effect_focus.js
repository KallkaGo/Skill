// Draw only from exported images and the selected native bit-change plane.
const effectFocus=(()=>{
  const bound=n=>n.ops?.find(op=>op.eid===n.eid)?.bound;
  const isDepth=(n,v)=>!!v.rid&&bound(n)?.depth===v.rid;

  function layout(n,v,pics){
    const fmt=(bound(n)?.depth_meta?.fmt||pics[v.key]?.fmt||"").toUpperCase().replace(/^DXGI_FORMAT_/,"");
    if(/^(?:D(?:24|32)(?:_UNORM_|_FLOAT_)?S8|R24G8|R32G8X24)/.test(fmt))return "DS";
    if(/^[DR](?:16|32)(?:_|$)/.test(fmt))return "D";
    if(/^S8(?:_|$)/.test(fmt))return "S";
    return "";
  }
  function label(n,v,ch,pics=images){
    if(!isDepth(n,v))return ch;
    const kind=layout(n,v,pics);
    if(ch==="RGB")return {DS:"深度 / 模板",D:"深度",S:"模板"}[kind]||"深度 / 模板附件";
    if(ch==="R"&&kind.includes("D"))return "深度";
    if(ch==="G"&&kind==="DS"||ch==="R"&&kind==="S")return "模板";
    return "附件分量 "+ch;
  }
  function channel(n,v,pics=images){
    const p=v.change?.planes;
    if(!isDepth(n,v))return !p?.RGB?.[1]&&p?.A?.[1]?"A":"RGB";
    const kind=layout(n,v,pics);
    if(kind==="DS"&&p?.G?.[1])return "G";
    return kind&&p?.R?.[1]?"R":"RGB";
  }

  function draw(canvas,base,mask,pic,box,flip,location,opacity){
    const {width:w,height:h}=pic,[l,t,r,b]=box,cw=r-l,ch=b-t;
    const scale=Math.min(1600/Math.max(cw,ch),Math.max(1,1000/cw));
    const W=canvas.width=Math.max(1,Math.round(cw*scale));
    const H=canvas.height=Math.max(1,Math.round(ch*scale));
    const g=canvas.getContext("2d");
    g.save();
    if(flip){g.translate(0,H);g.scale(1,-1)}
    if(mask){
      if(mask.naturalWidth!==w||mask.naturalHeight!==h)throw Error("变化图尺寸不匹配");
      // Tint the mask first, then paint the picture behind it. No pixel readback.
      g.imageSmoothingEnabled=scale<1;
      g.drawImage(mask,l,t,cw,ch,0,0,W,H);
      g.globalCompositeOperation="source-in";
      g.fillStyle="rgba(255,119,12,"+opacity+")";
      g.fillRect(0,0,W,H);
      g.globalCompositeOperation="destination-over";
    }
    g.imageSmoothingEnabled=true;
    g.imageSmoothingQuality="high";
    const sx=base.naturalWidth/w,sy=base.naturalHeight/h;
    g.drawImage(base,l*sx,t*sy,cw*sx,ch*sy,0,0,W,H);
    g.restore();
    if(!location)return;
    const [x,y,x2,y2]=location;
    g.scale(W/w,H/h);
    if(flip){g.translate(0,h);g.scale(1,-1)}
    g.fillStyle="#08121d66";
    g.beginPath();g.rect(0,0,w,h);g.rect(x,y,x2-x,y2-y);g.fill("evenodd");
    for(const [color,size] of [["#141922",.005],["#fff",.0025]]){
      g.lineWidth=w*size;g.strokeStyle=color;
      g.strokeRect(x,y,x2-x,y2-y);
    }
  }

  function render(container,n,v,ch,pics,masks,{box,mark,location}){
    const pic=pics[v.key];
    if(!pic?.rgb)return "没有可用的输出预览";
    const {width:w,height:h}=pic,depth=isDepth(n,v),name=label(n,v,ch,pics);
    const [idx,count]=v.change?.planes?.[ch]||[];
    const matte=mark&&count>0&&count<w*h&&idx>=0?masks?.[idx]:null;
    const [l,t,r,b]=box,area=(r-l)*(b-t);
    // RT0 supplies spatial context only. Use the same native coordinates
    // even if its own viewer thumbnail is smaller or uses another display flip.
    const rt0=bound(n)?.rt_slots?.[0];
    const other=depth&&rt0&&n.views?.find(a=>a.role!=="input"&&a.rid===rt0);
    const rt=other&&pics[other.key];
    const context=rt?.rgb&&rt.width===w&&rt.height===h;
    const alpha=!depth&&ch==="A"&&pic.alpha;
    const url=context?rt.rgb:alpha||pic.rgb;
    const source=context?"用同一笔的颜色画面定位":depth?"附件预览":alpha?"A 通道底图":"颜色底图";
    const caption=[n.title,source,matte&&("橙色："+name+"的变化位置")].filter(Boolean).join(" · ");
    const canvas=el("canvas","");
    canvas.setAttribute("role","img");canvas.setAttribute("aria-label",caption);
    container.replaceChildren(canvas);
    const opacity=count>area*.4 ? .14 : count>area*.14 ? .33 : .86;
    Promise.all([loadImage(url),matte&&loadImage(matte)]).then(([base,mask])=>{
      draw(canvas,base,mask,pic,box,!!v.flipY,location,opacity);
    }).catch(()=>canvas.replaceWith(el("span","预览或变化图无法显示")));
    return caption;
  }
  return {isDepth,label,channel,render};
})();
