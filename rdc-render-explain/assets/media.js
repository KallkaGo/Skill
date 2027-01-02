const changeColor="#fa753b";
const meshPathCache=new WeakMap();
function meshExtent(mesh,flipY){
  const [l,t,r,b]=mesh.extent, h=mesh.height||picture.height;
  return flipY?[l,h-b,r,h-t]:[l,t,r,b];
}
function trianglePath(mesh,flipY){
  let pair=meshPathCache.get(mesh);
  if(!pair){pair={};meshPathCache.set(mesh,pair)}
  const key=flipY?"f":"n";
  if(pair[key])return pair[key];
  const raw=atob(mesh.packed);
  const bytes=new Uint8Array(raw.length);
  for(let i=0;i<raw.length;i++)bytes[i]=raw.charCodeAt(i);
  const words=new Uint16Array(bytes.buffer);
  const [x,y,r,b]=mesh.extent, h=mesh.height||picture.height, pts=new Float32Array(mesh.vertices*2);
  for(let i=0;i<pts.length;i+=2){
    pts[i]=x+words[i]*(r-x)/65535;
    const py=y+words[i+1]*(b-y)/65535;
    pts[i+1]=flipY?h-py:py;
  }
  const path=new Path2D();
  for(let j=pts.length;j+2<words.length;j+=3){
    let a=2*words[j],d=2*words[j+1],c=2*words[j+2];
    if((pts[d]-pts[a])*(pts[c+1]-pts[a+1])<(pts[d+1]-pts[a+1])*(pts[c]-pts[a]))[c,d]=[d,c];
    path.moveTo(pts[a],pts[a+1]);path.lineTo(pts[d],pts[d+1]);path.lineTo(pts[c],pts[c+1]);path.closePath();
  }
  pair[key]=path;
  return path;
}
function fitBox(extent,w,h,pad=0){
  const [l,t,r,b]=extent,s=Math.min((w-pad*2)/Math.max(1,r-l),(h-pad*2)/Math.max(1,b-t));
  return {s,x:(w-s*(r+l))/2,y:(h-s*(t+b))/2};
}
async function renderMesh(n,v,rev,canvas=$("meshCanvas")){
  const mesh=n.mesh, w=mesh.width||picture.width, h=mesh.height||picture.height;
  const under=v.previous&&images[v.previous]?images[v.previous]:images[v.key];
  const backdrop=under?await loadImage(under.rgb):null;
  if(rev!==revision)return;
  const W=canvas.width, H=canvas.height, g=canvas.getContext("2d");
  const [l,t,r,b]=meshExtent(mesh,!!v.flipY);
  const box=[Math.max(-w*.5,Math.min(0,l)),Math.max(-h*.5,Math.min(0,t)),Math.min(w*1.5,Math.max(w,r)),Math.min(h*1.5,Math.max(h,b))];
  const {x,y,s}=fitBox(box,W,H,Math.round(Math.min(W,H)*0.065));
  g.setTransform(1,0,0,1,0,0);
  g.fillStyle="#111216";g.fillRect(0,0,W,H);
  g.fillStyle="#282a31";
  for(let ax=x%42;ax<W;ax+=42)for(let ay=y%42;ay<H;ay+=42)g.fillRect(ax,ay,2,2);
  g.save();
  g.setTransform(s,0,0,s,x,y);
  g.fillStyle="#050506";g.fillRect(0,0,w,h);
  if(backdrop){
    g.save();g.globalAlpha=.48;
    if(v.flipY){g.translate(0,h);g.scale(1,-1)}
    g.drawImage(backdrop,0,0,w,h);
    g.restore();
  }
  const path=trianglePath(mesh,!!v.flipY);
  g.fillStyle=changeColor;g.fill(path);
  g.strokeStyle="#fff3dc73";g.lineWidth=.72/s;g.stroke(path);
  g.lineWidth=2.6/s;g.strokeStyle="#f4f4f6";g.setLineDash([9/s,6/s]);g.strokeRect(0,0,w,h);
  g.restore();
  if(canvas!==$("meshCanvas"))return;
  const outBottom=t>h?Math.round(t-h):0, outTop=b<0?Math.round(-b):0;
  $("meshCaption").textContent=outBottom>0?tr("Below frame: ","画框下方 ")+outBottom+" px":outTop>0?tr("Above frame: ","画框上方 ")+outTop+" px":tr("Orange shows projected geometry","橙色为几何投影");
}

function textureThumb(v,source=images){
  const img=new Image();img.alt="";img.draggable=false;img.src=source[v.key].rgb;
  if(v.flipY)img.style.transform="scaleY(-1)";
  if(v.gain)img.style.filter="brightness("+v.gain+")";
  return img;
}
function uavBinding(v){
  const bound=node.ops?.find(o=>o.eid===node.eid)?.bound;
  for(const [stage,packet] of Object.entries(bound?.stages||{})){
    const slots=packet.slots.filter(([usage,s,,id])=>usage==="uav"&&id===v.rid&&s!=null).map(([,s])=>s);
    if(slots.length)return {slot:slots[0],name:stage.toUpperCase()+" "+slots.map(s=>"u"+s).join(" / ")};
  }
}
function viewGroups(views){
  const order=v=>v.slot??uavBinding(v)?.slot??Infinity;
  const outputs=views.filter(v=>v.role!=="input").sort((a,b)=>order(a)-order(b));
  return [outputs,views.filter(v=>v.role==="input")];
}
function bindingName(v){
  if(v.slot!=null){
    const extra=v.label.match(/ · (Preserved|No output|Not written|保持|未输出|未写入)$/)?.[0]||"";
    return "RT "+v.slot+extra;
  }
  if(v.role!=="input")return uavBinding(v)?.name||v.label;
  const group=v.label.split(" / ").map(s=>/^([A-Z]+) t(\d+)$/.exec(s));
  if(group.length>2&&group.every((m,i)=>m&&m[1]===group[0][1]&&Number(m[2])===Number(group[0][2])+i)){
    return group[0][0]+"–t"+group.at(-1)[2];
  }
  return v.label;
}
function railArrows(strip){
  const arrows=strip.nextElementSibling;
  arrows.firstChild.disabled=strip.scrollLeft<1;
  arrows.lastChild.disabled=strip.scrollLeft+strip.clientWidth>=strip.scrollWidth-1;
}
function revealView(button){
  const strip=button.parentElement, bounds=strip.getBoundingClientRect(), rect=button.getBoundingClientRect();
  if(rect.left<bounds.left||rect.right>bounds.right)strip.scrollLeft+=rect.left-bounds.left;
}
const stripObserver=new ResizeObserver(entries=>entries.forEach(({target:strip})=>{
  if(!strip.clientWidth)return;
  const available=strip.parentElement.getBoundingClientRect().right-strip.getBoundingClientRect().left;
  strip.nextElementSibling.hidden=strip.scrollWidth<=available+1;
  const current=strip.querySelector("button.on");
  if(current)revealView(current);
  railArrows(strip);
}));
function viewStrip(views){
  const list=$("previewList");
  list.replaceChildren();list.hidden=views.length<2;stripObserver.disconnect();
  if(list.hidden)return;
  viewGroups(views).forEach((group,i)=>{
    if(!group.length)return;
    const label=i?tr("Input","输入"):tr("Output","输出"),row=el("div","","ioRow"),title=el("span",label,"ioName");
    title.append(el("strong",String(group.length)));
    const strip=el("div","","viewStrip");strip.id=i?"inputViews":"views";
    strip.setAttribute("role","group");strip.setAttribute("aria-label",label+tr(" textures","纹理"));
    for(const v of group){
      const b=btn("",()=>{if(v!==view)selectView(v,true)});
      const alias=materialName(node,v.rid);
      const binding=bindingName(v);
      const name=el("span",alias||binding);
      if(v.slot!=null&&binding.includes(" · "))b.classList.add("withStatus");
      name.append(el("small",(alias?binding+" · ":"")+short(v.rid)));
      b.append(textureThumb(v),name);b.dataset.index=views.indexOf(v);
      const pic=images[v.key];
      b.title=[node.materials?.[v.rid],v.label,short(v.rid),pic.width+" × "+pic.height,pic.fmt].filter(Boolean).join(" · ");
      const detail=ioDetail(node,v.rid,viewEvidence(node,v));
      if(detail)b.title+="\n"+detail;
      b.setAttribute("aria-label",[label,alias,v.label,short(v.rid)].filter(Boolean).join(" · "));
      strip.append(b);
    }
    strip.onkeydown=e=>{
      const items=[...strip.children],j=items.indexOf(e.target);
      const next={ArrowRight:j+1,ArrowLeft:j-1,Home:0,End:items.length-1}[e.key];
      if(next==null)return;
      e.preventDefault();
      const b=items[(next+items.length)%items.length];b.focus();b.click();
    };
    const arrows=el("div","","railMove");arrows.hidden=true;
    for(const dir of [-1,1]){
      const b=btn("",()=>strip.scrollBy({left:dir*strip.clientWidth*.85,behavior:"smooth"}));
      b.setAttribute("aria-label",(dir<0?tr("Previous group: ","上一组"):tr("Next group: ","下一组"))+label);
      b.append(icon(dir<0?"prev":"next"));arrows.append(b);
    }
    strip.onscroll=()=>railArrows(strip);stripObserver.observe(strip);
    row.append(title,strip,arrows);list.append(row);
  });
}
const depthHint=ch=>ch==="G"?tr("Matching colors indicate equal stencil values","同色表示相同模板值"):tr("Grayscale shows depth, not linear distance","灰度表示深度，不是线性距离");
const colorHints={RGB:tr("Composite color","合成颜色"),R:tr("Red only","仅显示红色"),G:tr("Green only","仅显示绿色"),B:tr("Blue only","仅显示蓝色"),A:tr("Alpha · Black is transparent, white is opaque","透明度 · 黑为透明，白为不透明")};
function selectView(v,keepTools=false) {
  if(view)drafts.set(view,{strokes,channel});
  revision++;drawing=null;view=v;if(!v)return;
  picture=images[v.key];
  $("viewName").textContent=[materialName(node,v.rid),v.label,short(v.rid)].filter(Boolean).join(" · ");
  $("viewCount").textContent=v.role==="input"?tr("Input","输入"):node.views.length>1?tr("Output","输出"):"";
  $("viewSize").textContent=picture.width+" × "+picture.height;
  for(const b of $("previewList").querySelectorAll(".viewStrip button")){
    const item=node.views[b.dataset.index],draft=drafts.get(item);
    const strip=b.parentElement;
    pressed(b,item===v);
    b.tabIndex=item===v||b===strip.firstChild&&(v.role==="input")!==(item.role==="input")?0:-1;
    if(item===v)revealView(b);
    b.classList.toggle("draft",item!==v&&!!draft?.strokes.length);
  }
  for(const b of $("bindings").querySelectorAll("button"))pressed(b,b.dataset.rid===v.rid);
  const saved=drafts.get(v)||(isMatch(selection,node,v)?{strokes:selection.marks.slice(),channel:selection.channel}:null);
  strokes=saved?.strokes||[];
  $("fallback").hidden=true;
  // PNG exports may pad a one-channel/HDR texture with constant G, B or A.
  const format=picture.fmt.split("_")[0];
  const components=/^D\d+S\d+$/.test(format)?"RG":/^(?:[RGBAX]\d+)+$/.test(format)?format.replace(/\d/g,""):"RGBA";
  marking=markingOnly||(keepTools&&marking&&picture.ms<=1);
  comparing=false;channel=saved?.channel||effectFocus.channel(node,v);
  const hasMesh=!!node.mesh&&v.role!=="input";
  lookMode=v.change&&!isMatch(selection,node,v)?"highlight":"all";
  $("delta").hidden=$("highlightMode").hidden=!v.change;
  $("meshMode").hidden=!hasMesh;
  $("changeMode").hidden=!v.change&&!hasMesh;
  $("gain").title=tr("Only the preview brightness changes. Click to toggle the original view.","仅改变预览亮度，点击切换到原始显示");
  pressed($("gain"),v.gain>1);
  const w=picture.previewWidth||picture.width,h=picture.previewHeight||picture.height;
  // Even a thumbnail can have a native-resolution mask. Never resize the mask to the thumbnail.
  for(const id of ["base","before","ink"]){
    $(id).width=v.change?picture.width:w;
    $(id).height=v.change?picture.height:h;
  }
  if(hasMesh){
    const mw=Math.max(1280,w);
    $("meshCanvas").width=mw;$("meshCanvas").height=Math.round(mw*picture.height/picture.width);
  }
  $("surface").style.setProperty("--ratio",picture.width/picture.height);
  $("pictureInfo").title=v.rid;
  const scaled=picture.previewWidth?tr(" · Preview\u00a0"," · 预览\u00a0")+w+"\u00a0×\u00a0"+h:"";
  const highBits=/^R32(G32)?_UINT$/.test(picture.fmt)?tr(" · Top 8 bits"," · 显示高 8 位"):"";
  const reused=v.reusedFrom?tr(" · Not written (reused from E"," · 本次未写入（复用 E")+v.reusedFrom+tr(")","）"):v.unwritten?tr(" · Not written"," · 本次未写入"):"";
  $("pictureInfo").textContent=idLabel(node)+"  ·  "+short(v.rid)+"  ·  "+picture.fmt+scaled+highBits+(v.flipY?tr(" · Y flipped"," · Y 翻转"):"")+(picture.ms>1?" · MSAA "+picture.ms+"×":"")+reused;
  $("toggleMark").disabled=picture.ms>1;
  $("compare").hidden=!v.previous;
  $("channels").replaceChildren();
  const depth=effectFocus.isDepth(node,v),gray=!!picture.depthGray;
  const choices=gray?(picture.stencil?["R","G"]:["R"]):depth?["RGB","R","G"]:Object.keys(colorHints);
  $("channels").classList.toggle("depthView",gray);
  if(!choices.includes(channel))channel=choices[0];
  for(const ch of choices){
    const b=btn(effectFocus.label(node,v,ch),()=>{
      channel=ch;
      if(gray&&lookMode!=="mesh")lookMode="all";
      refresh();
    });b.dataset.channel=ch;
    b.title=gray?depthHint(ch):depth?b.textContent+" · "+ch:colorHints[ch];
    b.disabled=!gray&&ch!=="RGB"&&!components.includes(ch)||ch==="A"&&(!picture.alpha||v.previous&&!images[v.previous].alpha)
      ||!!v.change&&!v.change.planes[ch];
    if(b.disabled)b.title=tr("This channel is unavailable in the texture or export","纹理或当前导出不提供此通道");
    if(b.disabled&&channel===ch)channel=choices[0];
    $("channels").append(b);
  }
  $("coords").textContent="";$("slider").value=500;refresh();
  reader.inputUse(node,v);
}
async function loadImage(url) {
  const img=new Image();img.src=url;await img.decode();return img;
}
async function paint(target,pic,ch,rev) {
  const change=!comparing&&target.id==="base"&&view.change;
  const delta=lookMode==="delta"&&change, highlight=lookMode==="highlight"&&change;
  const index=delta||highlight?change.planes[ch][0]:-1;
  const stencil=effectFocus.stencil(pic,ch);
  const [img,matte]=await Promise.all([loadImage(stencil||(!highlight&&ch==="A"?pic.alpha:pic.rgb)),index<0?null:loadImage(data.masks[index])]);
  if(revision!==rev)return;
  if(matte&&(matte.naturalWidth!==target.width||matte.naturalHeight!==target.height))throw Error(tr("Change mask dimensions do not match","变化图尺寸不匹配"));
  const ctx=target.getContext("2d");
  ctx.clearRect(0,0,target.width,target.height);
  if(delta&&!matte)return;
  ctx.save();
  if(view.flipY){ctx.translate(0,target.height);ctx.scale(1,-1)}
  if(highlight){
    // Tint the exact channel mask first. Only the RGB context underneath is dimmed.
    if(matte){
      ctx.drawImage(matte,0,0);
      ctx.globalCompositeOperation="source-in";
      ctx.fillStyle=changeColor;ctx.fillRect(0,0,target.width,target.height);
    }
    ctx.globalCompositeOperation="destination-over";
    ctx.globalAlpha=.42;
  }
  if(stencil)ctx.imageSmoothingEnabled=false;
  if(!stencil&&view.gain&&$("gain").classList.contains("on")&&ch!=="A")ctx.filter="brightness("+view.gain+")";
  ctx.drawImage(img,0,0,target.width,target.height);
  ctx.filter="none";
  if(highlight){
    ctx.globalAlpha=1;ctx.fillStyle="#050506";ctx.fillRect(0,0,target.width,target.height);
    ctx.restore();return;
  }
  // RGB and alpha are separate opaque images. Mask in the compositor so a
  // sandboxed viewer never needs permission to read pixels back from canvas.
  const mask=!pic.depthGray&&{R:"#ff0000",G:"#00ff00",B:"#0000ff"}[ch];
  if(mask){
    ctx.globalCompositeOperation="multiply";ctx.fillStyle=mask;
    ctx.fillRect(0,0,target.width,target.height);
  }
  if(matte){
    ctx.globalCompositeOperation="destination-in";
    ctx.drawImage(matte,0,0,target.width,target.height);
  }
  ctx.restore();
}
function refresh() {
  const rev=++revision;
  $("status").hidden=true;
  const mesh=lookMode==="mesh"&&!!node.mesh&&view.role!=="input"&&!comparing;
  const delta=lookMode==="delta"&&!!view.change&&!comparing;
  const highlight=lookMode==="highlight"&&!!view.change&&!comparing;
  if(mesh)marking=false;
  for(const b of $("channels").children)pressed(b,b.dataset.channel===channel);
  $("channels").hidden=mesh;
  const legend=$("stencilLegend");
  legend.hidden=mesh||!effectFocus.stencil(picture,channel);
  if(!legend.hidden)effectFocus.legend(legend,view,highlight);
  $("gain").hidden=!(view.gain>1)||!legend.hidden;
  $("gain").textContent=tr("Gain ×","预览亮度 ×")+($("gain").classList.contains("on")?view.gain:1);
  const claim=viewEvidence(node,view);
  $("meaning").title=ioDetail(node,view.rid,claim);
  const fact=picture.depthGray?depthHint(channel):claim&&ioFact(claim);
  $("meaning").textContent=[node.materials?.[view.rid],!delta&&!highlight&&!view.unwritten&&fact,view.comparisonNote,view.channels?.[channel]].filter(Boolean).join(" · ");
  pressed($("delta"),delta);pressed($("highlightMode"),highlight);
  pressed($("meshMode"),mesh);pressed($("cumulative"),!delta&&!highlight&&!mesh);
  $("stage").classList.toggle("isolated",delta);
  $("stage").classList.toggle("highlighted",highlight);
  $("base").hidden=mesh;
  $("meshCanvas").hidden=$("meshCaption").hidden=!mesh;
  $("noChange").hidden=!(delta||highlight)||marking||!!view.change.planes[channel][1];
  if(delta||highlight){
    const text=effectFocus.changeText(view);
    $("noChange").firstChild.nodeValue=text.empty;
    const count=view.change.planes[channel][1];
    $("meaning").textContent=[tr("Since E","较 E")+(view.deltaFrom??view.before),effectFocus.label(node,view,channel)+" "+text.label+" "+quantity(count,"pixel"," 像素"),$("meaning").textContent].filter(Boolean).join(" · ");
  }else if(mesh){
    const [l,t,r,b]=meshExtent(node.mesh,!!view.flipY).map(Math.round);
    const triInfo=quantity(node.mesh.triangles,"triangle"," 三角形");
    $("meaning").textContent=tr("Post-VS projection · ","VS 后投影 · ")+triInfo+" · x "+l+"–"+r+", y "+t+"–"+b+tr(" · Dashed line: RT bounds"," · 虚线框为 RT 边界");
  }
  $("toggleMark").querySelector("span").textContent=marking?tr("Hide tools","收起工具"):tr("Annotate","标记");
  $("toggleMark").disabled=picture.ms>1||mesh;
  $("pens").hidden=!marking||mesh;
  pressed($("compare"),comparing);
  $("toggleMark").setAttribute("aria-pressed",String(marking));
  $("compare").querySelector("span").textContent=comparing?tr("Exit comparison","退出对比"):tr("Compare","滑动对比");
  for(const id of ["before","slider","bar","leftLabel","rightLabel"])$(id).hidden=!comparing;
  $("ink").style.pointerEvents=marking?"auto":"none";$("ink").hidden=comparing||mesh;
  $("leftLabel").textContent="A · E"+view.before;$("rightLabel").textContent="B · E"+node.eid;
  adjust();redraw();
  if(mesh){
    const c=$("meshCanvas");c.getContext("2d").clearRect(0,0,c.width,c.height);
    renderMesh(node,view,rev).catch(err=>{if(rev===revision)notify(tr("Cannot show projected geometry: ","无法显示几何投影：")+err.message)});
    return;
  }
  function showImage(id,pic){
    paint($(id),pic,channel,rev).catch(error=>{
      if(rev!==revision)return;
      const c=$(id);c.getContext("2d").clearRect(0,0,c.width,c.height);
      notify("E"+pic.eid+" · "+channel+tr(" unavailable: "," 显示失败：")+error.message);
    });
  }
  showImage("base",picture);
  if(comparing)showImage("before",images[view.previous]);
}
function adjust(){
  const ratio=Number($("slider").value)/10;
  $("bar").style.left=ratio+"%";$("before").style.clipPath="inset(0 "+(100-ratio)+"% 0 0)";
}
$("slider").oninput=adjust;
$("delta").onclick=()=>{lookMode="delta";comparing=false;refresh()};
$("highlightMode").onclick=()=>{lookMode="highlight";comparing=false;refresh()};
$("meshMode").onclick=()=>{lookMode="mesh";comparing=false;marking=false;refresh()};
$("cumulative").onclick=()=>{lookMode="all";comparing=false;refresh()};
$("gain").onclick=()=>{pressed($("gain"),!$("gain").classList.contains("on"));refresh()};
$("toggleMark").onclick=()=>{
  marking=!marking;comparing=false;refresh();
  if(marking&&$("location").getBoundingClientRect().bottom>$("scroll").getBoundingClientRect().bottom)
    $("media").scrollIntoView({block:"start"});
};
$("compare").onclick=()=>{comparing=!comparing;marking=false;refresh()};
const ink=$("ink");
const kinds={ellipse:tr("Ellipse","画圈"),arrow:tr("Arrow","箭头"),pen:tr("Pen","画笔"),point:tr("Point","取点")};
function choosePen(key){
  pen=key;
  for(const b of $("penKinds").children)pressed(b,b.textContent===kinds[key]);
}
for(const [k,name] of Object.entries(kinds)){
  const button=btn(name,()=>choosePen(k));button.prepend(icon(k));$("penKinds").append(button);
}
choosePen(pen);
function drawMark(ctx,mark) {
  const w=ink.width,h=ink.height,p=mark.points.map(([u,v])=>[u*w,v*h]);
  const [x,y]=p[0],[a,b]=p.at(-1);
  const unit=w/Math.max(ink.getBoundingClientRect().width,1);
  ctx.lineJoin=ctx.lineCap="round";ctx.beginPath();
  if(mark.tool==="ellipse")ctx.ellipse((x+a)/2,(y+b)/2,Math.abs(a-x)/2,Math.abs(b-y)/2,0,0,2*Math.PI);
  if(mark.tool==="point") {
    ctx.arc(x,y,7*unit,0,2*Math.PI);ctx.moveTo(x,y);ctx.lineTo(x+.02,y);
  }
  if(mark.tool==="pen"){ctx.moveTo(x,y);for(const [u,v] of p)ctx.lineTo(u,v)}
  if(mark.tool==="arrow"){
    const angle=Math.atan2(b-y,a-x),length=16*unit;
    ctx.moveTo(x,y);ctx.lineTo(a,b);
    for(const turn of [-.45,.45]){ctx.moveTo(a,b);ctx.lineTo(a-length*Math.cos(angle+turn),b-length*Math.sin(angle+turn))}
  }
  ctx.lineWidth=5*unit;ctx.strokeStyle="#17141ac9";ctx.stroke();
  ctx.lineWidth=2.8*unit;ctx.strokeStyle="#ffce52";ctx.stroke();
}
function redraw() {
  const ctx=ink.getContext("2d");ctx.clearRect(0,0,ink.width,ink.height);
  for(const s of strokes)drawMark(ctx,s);
  if(drawing)drawMark(ctx,drawing);
  $("undo").disabled=$("clear").disabled=!strokes.length;
  $("saveMark").hidden=$("savePic").hidden=!strokes.length||comparing||lookMode==="mesh";
  $("copy").title=strokes.length?tr("Copy texture and pixel coordinates for ","复制纹理和 ")+quantity(strokes.length,"mark"," 处标记的像素坐标"):tr("Copy capture name, event, texture and channel","复制捕获名、事件、纹理和通道");
  $("fallback").hidden=true;
}
function pixel([u,v]){
  const {width,height}=picture;
  const x=Math.min(width-1,Math.floor(u*width)),y=Math.min(height-1,Math.floor(v*height));
  return [x,view.flipY?height-1-y:y];
}
function position(e){
  const r=ink.getBoundingClientRect(),unit=v=>Math.min(1,Math.max(0,v));
  const p=[unit((e.clientX-r.left)/r.width),unit((e.clientY-r.top)/r.height)];
  const [x,y]=pixel(p);
  $("coords").textContent="x "+x+"   y "+y;return p;
}
ink.onpointerdown=e=>{
  if(!marking||e.button!==0||drawing)return;
  if(strokes.length>=12)return notify(tr("Up to 12 marks per image","单张图最多标记 12 处"));
  ink.setPointerCapture(e.pointerId);const p=position(e);
  drawing={tool:pen,points:pen==="point"||pen==="pen"?[p]:[p,p]};redraw();
};
ink.onpointermove=e=>{
  const p=position(e);if(!drawing||!ink.hasPointerCapture(e.pointerId))return;
  const points=drawing.points;
  if(drawing.tool==="pen"&&points.length<2048)points.push(p);
  else points[points.length-1]=p;
  redraw();
};
ink.onpointerup=e=>{
  if(!drawing||!ink.hasPointerCapture(e.pointerId))return;
  ink.onpointermove(e);
  const p=drawing.points,[u,v]=p.at(-1);
  if(drawing.tool!=="point"&&p.every(([x,y])=>Math.abs(u-x)*ink.width<1&&Math.abs(v-y)*ink.height<1))
    drawing={tool:"point",points:[[u,v]]};
  strokes.push(drawing);drawing=null;redraw();
};
ink.onlostpointercapture=ink.onpointercancel=()=>{drawing=null;redraw()};
$("undo").onclick=()=>{strokes.pop();redraw()};
$("clear").onclick=()=>{strokes=[];redraw()};
function selectionJSON(){
  return JSON.stringify({schema:"rdc-mark/1",capture:data.capture,eid:node.eid,rid:view.rid,
    width:picture.width,height:picture.height,mip:0,slice:0,sample:0,origin:"top-left",
    flipY:!!view.flipY,channel,marks:strokes});
}
function locationMark({tool,points}){
  const xy=p=>"("+pixel(p).join(", ")+")";
  if(tool==="point")return tr("Point ","取点 ")+xy(points[0]);
  if(tool==="arrow")return tr("Arrow ","箭头 ")+xy(points[0])+" → "+xy(points.at(-1));
  const xs=points.map(p=>p[0]),ys=points.map(p=>p[1]);
  const a=[Math.min(...xs),Math.min(...ys)],b=[Math.max(...xs),Math.max(...ys)];
  const center=a.map((v,i)=>(v+b[i])/2);
  return kinds[tool]+tr(" bounds ","范围 ")+xy(a)+" – "+xy(b)+tr(", center ","，中心 ")+xy(center);
}
$("copy").onclick=()=>{
  const mesh=lookMode==="mesh"&&!!node.mesh&&view.role!=="input"&&!comparing;
  const lines=[[data.capture.name,idLabel(node),view.label,view.rid,mesh?tr("Geometry","几何投影"):effectFocus.label(node,view,channel),picture.width+"×"+picture.height].join(" · ")];
  if(comparing)lines.push(tr("Compare EID ","对比 EID ")+view.before+" → "+node.eid);
  else if(mesh){
    const [l,t,r,b]=meshExtent(node.mesh,!!view.flipY).map(Math.round);
    lines.push(tr("Post-VS projection · ","VS 后投影 · ")+quantity(node.mesh.triangles,"triangle"," 三角形")+" · x "+l+"–"+r+", y "+t+"–"+b);
  }
  else if((lookMode==="delta"||lookMode==="highlight")&&view.change)lines.push(effectFocus.changeText(view).label+" EID "+(view.deltaFrom??view.before)+" → "+node.eid+" · "+quantity(view.change.planes[channel][1],"pixel"," 像素"));
  if(strokes.length&&!comparing&&!mesh)lines.push(tr("Original texture pixels, origin (0, 0) at top left:","原纹理像素，左上角为 (0, 0)："),...strokes.map(locationMark));
  copyLocation(lines.join("\n"),$("fallback"));
};
$("saveMark").onclick=()=>save(new Blob([selectionJSON()],{type:"application/json"}),fileStem+"-E"+node.eid+"-mark.json");
$("savePic").onclick=()=>{
  const c=document.createElement("canvas");c.width=ink.width;c.height=ink.height;
  const ctx=c.getContext("2d");ctx.drawImage($("base"),0,0);ctx.drawImage(ink,0,0);
  toPng(c,fileStem+"-E"+node.eid+"-"+channel+"-marked");
};
new ResizeObserver(()=>{if(ink.clientWidth&&strokes.length&&!comparing)redraw()}).observe(ink);
