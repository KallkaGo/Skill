function renderGraph(report, width, offset=0) {
  const {nodes, images, mode} = report;
  const compact = width < 760, catalog = mode === "overview";
  const margin = compact ? 12 : 32, pad = compact ? 14 : 20;
  const gap = catalog ? 8 : compact ? 14 : 18;
  const css = getComputedStyle(document.documentElement);
  const tone = key => css.getPropertyValue("--" + key).trim();
  const sans = tone("sans"), mono = tone("mono");
  const ink = tone("ink"), body = tone("body"), quiet = tone("quiet");
  const accent = tone("accent"), copper = tone("copper"), sheet = tone("sheet");
  const short = rid => rid.replace(/^ResourceId::/, "#");

  function add(parent, tag, attrs) {
    const el = document.createElementNS("http://www.w3.org/2000/svg", tag);
    for (const [key, value] of Object.entries(attrs)) el.setAttribute(key, value);
    if (parent) parent.appendChild(el);
    return el;
  }
  const svg = add(null, "svg", {width, "font-family":sans, stroke:"none", fill:ink, lang:document.documentElement.lang});
  const background = add(svg, "rect", {width, x:0, y:0, fill:tone("desk")});
  const wires = add(svg, "g", {fill:"none", "stroke-width":2});

  // Only measure glyphs here. All visible text stays selectable SVG text.
  const metrics = document.createElement("canvas").getContext("2d");
  const measure = str => metrics.measureText(str).width;
  const clean = s => s.replace(/[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]/gu, "�");
  const tokens = s => s.match(/[（(「《【]*(?:[#\w][\w.:/#%-]*|.)[，。、：；！？）)」》】,.;:!?]*/gsu) || [];
  function paragraph(parent, value, x, y, max, size, fill, weight = 400, family = sans) {
    if (!value) return y;
    const text = add(parent, "text", {fill, "font-family":family, "font-size":size, "font-weight":weight});
    const lineHeight = Math.round(size * 1.5);
    metrics.font = weight + " " + size + "px " + family;
    function put(line) {
      add(text, "tspan", {x, y:y + Math.round(size * 1.1)}).textContent = line;
      y += lineHeight;
    }
    // Wrap resource + producer as a unit. Split only oversized tokens by code point.
    const separator = Array.isArray(value) ? "\u2003" : "";
    const parts = separator ? [value.map(clean)] : clean(value).split(/\r\n?|\n/).map(tokens);
    for (const words of parts) {
      let line = "";
      for (const word of words) {
        if (line && measure(line + separator + word) > max) {
          put(line);
          line = "";
        }
        if (!line && measure(word) > max) {
          for (const ch of word) {
            if (measure(line + ch) > max) { put(line); line = ""; }
            line += ch;
          }
        } else line += (line ? separator : "") + word;
      }
      put(line);
    }
    return y;
  }

  // Fan-out from one producer shares a trunk, with a branch at each consumer.
  const positions = new Map(nodes.map((n, i) => [n.eid, i]));
  const lanes = [], routes = [], destinations = nodes.map(()=>new Set());
  nodes.forEach((node, end) => {
    for (const link of node.links || []) {
      const start = positions.get(link.from);
      if (start !== undefined) destinations[start].add(end);
    }
  });
  destinations.forEach((ends, start) => {
    if (!ends.size) return;
    let lane = 0;
    while (lanes[lane] > start) lane++;
    lanes[lane] = Math.max(...ends);
    routes.push({start, ends, lane});
  });
  function arrow(x, y) {
    add(svg, "path", {d:`M${x} ${y} l-9 -5 v10 Z`, fill:accent});
  }
  function legend(x, y) {
    add(svg, "path", {d:`M${x} ${y} h30`, stroke:tone("node"), "stroke-width":2, "stroke-dasharray":"4 4"});
    paragraph(svg, tr("Order","执行顺序"), x + 38, y - 11, 70, 14, quiet);
    if (routes.length) {
      add(svg, "path", {d:`M${x + 118} ${y} h25`, stroke:accent, "stroke-width":2});
      arrow(x + 150, y);
      paragraph(svg, tr("Data flow","资源依赖"), x + 158, y - 11, 70, 14, quiet);
    }
  }

  const inner = width - 2 * margin;
  const info = catalog ? tr("Event index","事件目录") : report.capture.name;
  const count = catalog ? quantity(nodes.length,"group"," 个分组") : quantity(nodes.length,"stage"," 个阶段");
  const legendWidth = routes.length ? 216 : 96;
  let y = paragraph(svg, tr("FrameTrace  /  ","帧迹  /  ") + info + "  ·  " + count, margin, margin,
    inner - (compact ? 0 : legendWidth + 24), 15, copper, 500);
  if (!compact) legend(width - margin - legendWidth, margin + 11);
  y = paragraph(svg, report.title, margin, y + 7, inner, compact ? 23 : 29, ink, 650);
  if (report.summary) y = paragraph(svg, report.summary, margin, y + 6, inner, compact ? 15 : 17, body);
  if (compact) { legend(margin, y + 22); y += 34; }
  y += compact ? 16 : 26;

  const pitch = Math.min(compact ? 6 : 12, (compact ? 30 : 86) / Math.max(1, lanes.length - 1));
  wires.setAttribute("stroke-width", compact && lanes.length > 5 ? 1 : 1.6);
  const markerX = margin + (routes.length ? 16 + Math.round((lanes.length - 1) * pitch) : 0);
  const markerWidth = Math.max(32, String(offset + nodes.length).length * 9 + 12);
  const cardX = markerX + markerWidth + (compact ? 8 : 14);
  const cardWidth = width - margin - cardX;
  const left = cardX + pad, contentWidth = cardWidth - pad * 2;
  const centers = [];

  nodes.forEach((node, index) => {
    const group = add(svg, "g", {"data-eid":node.eid});
    if(node.chapter && node.chapter !== nodes[index-1]?.chapter) {
      y=paragraph(svg,node.chapter,cardX,y+(index?13:0),cardWidth,compact?17:20,copper,600)+12;
    }
    const top = y, inset = catalog ? 12 : pad;
    const center = top + inset + 14;
    centers.push(center);
    const card = add(group, "rect", {x:cardX, y, width:cardWidth, rx:12, fill:sheet, stroke:tone("line")});
    add(group, "rect", {x:markerX, y:center - 14, width:markerWidth, height:28, rx:8, fill:sheet, stroke:tone("line")});
    const number = add(group, "text", {x:markerX + markerWidth / 2, y:center + 5, "text-anchor":"middle",
      "font-family":mono, "font-size":15, "font-weight":600, fill:quiet});
    number.textContent = String(offset + index + 1).padStart(2, "0");
    const view = effectFocus.initial(node), rgb = view && images?.[view.key]?.rgb;
    const hasImage = rgb?.startsWith("data:image/png;base64,");
    const imageWidth = compact ? Math.min(contentWidth, 320) : Math.round(width * .2);
    const mainWidth = contentWidth - (hasImage && !compact ? imageWidth + 24 : 0);
    function thumbnail(x, start) {
      const height = Math.round(imageWidth * 9 / 16);
      add(group, "image", {href:rgb, x, y:start, width:imageWidth, height, preserveAspectRatio:"xMidYMid meet"});
      const inputs = node.views.filter(v=>v.role==="input").length;
      const caption = [view.label,view.rid && short(view.rid),view.gain && tr("Gain ×","亮度 ×")+view.gain,
        inputs ? tr("Inputs: ","输入 ")+inputs+tr(" / Outputs: "," / 输出 ")+(node.views.length-inputs) :
        node.views.length>1 && tr("Outputs: ","输出 ")+node.views.length].filter(Boolean).join(" · ");
      return paragraph(group, caption, x, start + height + 5, imageWidth, 14, quiet);
    }

    const eid = "EID " + node.eid;
    const range = node.range && node.range[0] !== node.range[1] ? tr("Range ","区间 ") + node.range.join(" – ") : "";
    const metaSize = compact ? 14 : 15;
    y += inset;
    const contentTop = y;
    const split = catalog && !compact;
    const headingWidth = split ? Math.floor(mainWidth * .45) : mainWidth;
    y = paragraph(group, node.title, left, y, headingWidth, compact || catalog ? 18 : 21, ink, 650);
    const metaTop = y + 2;
    y = paragraph(group, eid, left, metaTop, headingWidth, metaSize, copper, 500, mono);
    if (range) {
      metrics.font = "500 " + metaSize + "px " + mono;
      const offset = Math.ceil(measure(eid)) + 16;
      metrics.font = metaSize + "px " + sans;
      const beside = measure(range) + offset <= headingWidth;
      y = paragraph(group, range, beside ? left + offset : left, beside ? metaTop : y,
        beside ? headingWidth - offset : headingWidth, metaSize, quiet);
    }
    if(node.ops?.length){
      const total=type=>node.ops.filter(op=>op.type===type).length;
      const lines=["Draw","Dispatch","Copy","Clear"].filter(type=>total(type)).map(type=>type+" "+total(type));
      const zero=node.ops.filter(op=>op.empty).length;
      if(zero)lines.push(tr("Zero work: ","其中零工作量 ")+zero);
      if(lines.length)y=paragraph(group,lines.join(" · "),left,y+4,mainWidth,14,quiet);
    }
    if (compact && hasImage) y = thumbnail(left + (contentWidth - imageWidth) / 2, y + 12);
    if (split) {
      const offset = headingWidth + 16;
      y = Math.max(y, paragraph(group, node.note, left + offset, contentTop + 2, mainWidth - offset, 16, body));
    } else if (node.note) {
      y = paragraph(group, node.note, left, y + (catalog ? 3 : 10), Math.min(mainWidth, 900), compact ? 15 : 16, body);
    }

    const reads = new Map((node.reads || []).map(rid => [rid, []]));
    for (const {rid, from} of node.links || []) {
      if (!reads.has(rid)) reads.set(rid, []);
      reads.get(rid).push("E" + from);
    }
    const inputs = Array.from(reads, ([rid, sources]) => short(rid) + (sources.length ? tr(" (from ","（来自 ") + sources.join(listSeparator) + tr(")","）") : ""));
    const outputs = (node.writes || []).map(short);
    if (inputs.length || outputs.length) y += 12;
    for (const [label, ids] of [[tr("In","输入"), inputs], [tr("Out","输出"), outputs]]) {
      if (!ids.length) continue;
      paragraph(group, label, left, y, 36, metaSize, quiet);
      y = paragraph(group, ids, left + 44, y, mainWidth - 44, metaSize, body);
    }
    if (!compact && hasImage) y = Math.max(y, thumbnail(left + contentWidth - imageWidth, contentTop));
    y += inset;
    card.setAttribute("height", y - top);
    y += gap;
  });

  if (centers.length > 1) {
    const x = markerX + markerWidth / 2;
    add(wires, "path", {d:`M${x} ${centers[0]} V${centers[centers.length - 1]}`, stroke:tone("node"), "stroke-dasharray":"4 5"});
  }
  for (const {start, ends, lane} of routes) {
    const x = markerX - 16 - Math.round(lane * pitch);
    const a = centers[start] + 6, last = Math.max(...ends);
    add(wires, "path", {d:`M${markerX} ${a} H${x + 6} q-6 0 -6 6 V${centers[last] - 12}`, stroke:accent});
    for (const end of ends) {
      const b = centers[end] - 6;
      const branch = end === last ? `M${x} ${b-6} q0 6 6 6` : `M${x} ${b}`;
      add(wires, "path", {d:branch+` H${markerX - 6}`, stroke:accent});
      if (end !== last) add(wires,"circle",{cx:x,cy:b,r:2.8,fill:accent});
      arrow(markerX, b);
    }
  }
  const height = y + margin - (nodes.length ? gap : 0);
  background.setAttribute("height", height);
  svg.setAttribute("height", height);
  svg.setAttribute("viewBox", `0 0 ${width} ${height}`);
  return svg;
}

// Only the standalone event directory and region report use this view.
function standaloneChart(){
  const mode=btn("",()=>showOverview(pane.hidden)),kind=quick?tr("Overview ","概览"):tr("Region ","局部");
  mode.id="switchMode";mode.setAttribute("aria-label",kind+tr("chart","长图"));
  const label=el("span",tr("chart","长图"));label.prepend(el("span",kind,"shorten"));
  mode.append(icon("picture"),label);$("modes").append(mode);
  const svg=btn("SVG",()=>exportGraph("svg")),png=btn("PNG",()=>exportGraph("png"));
  svg.id="saveSvg";png.id="export";svg.title=tr("Download vector chart","下载矢量长图");png.title=tr("Download high-resolution PNG","下载高清 PNG");
  svg.setAttribute("aria-label",tr("Export flow chart as SVG","导出流程图 SVG"));png.setAttribute("aria-label",tr("Export flow chart as PNG","导出流程图 PNG"));
  svg.prepend(icon("download"),el("span",tr("Export","导出")));
  $("theme").after(el("span","","split"),svg,png);
  const tools=el("div","");tools.id="graphTools";tools.setAttribute("aria-label",tr("Chart zoom","长图缩放"));
  for(const [id,text,name] of [["zoomOut","−",tr("Zoom out","缩小")],["zoomFit","100%",tr("Fit width","适应宽度")],["zoomIn","+",tr("Zoom in","放大")]]){
    const b=el("button",text);b.id=id;b.title=name;b.setAttribute("aria-label",name);tools.append(b);
  }
  $("overview").after(tools);
  const chartCache=new Map(), pane=$("overview");
  let chartRevision=0, zoom=1, layoutWidth=0;
  function graphData(report) {
    if(chartCache.has(report))return chartCache.get(report);
    const task=(async()=>{
      // Only the captured textures are raster; text, shapes and edges remain SVG.
      const thumbs={},c=document.createElement("canvas");
      for(const n of report.nodes){
        const view=effectFocus.initial(n);
        if(!view||thumbs[view.key])continue;
        const img=await loadImage(report.images[view.key].rgb);
        const ratio=Math.min(1,560/img.width,340/img.height);
        c.width=Math.max(1,Math.round(img.width*ratio));c.height=Math.max(1,Math.round(img.height*ratio));
        const ctx=c.getContext("2d");ctx.imageSmoothingQuality="high";
        if(view.gain)ctx.filter="brightness("+view.gain+")";
        if(view.flipY){ctx.translate(0,c.height);ctx.scale(1,-1)}
        ctx.drawImage(img,0,0,c.width,c.height);
        thumbs[view.key]={rgb:c.toDataURL("image/png"),width:c.width,height:c.height};
      }
      return {...report,images:thumbs};
    })();
    chartCache.set(report,task);
    task.catch(()=>chartCache.delete(report));
    return task;
  }
  function scaleGraph(value){
    const svg=pane.querySelector("svg");
    if(!svg)return;
    const x=(pane.scrollLeft+pane.clientWidth/2)/zoom,y=(pane.scrollTop+pane.clientHeight/2)/zoom;
    zoom=Math.min(3,Math.max(.75,value));
    svg.style.width=Math.round(svg.viewBox.baseVal.width*zoom)+"px";svg.style.height="auto";
    $("zoomFit").textContent=Math.round(zoom*100)+"%";
    $("zoomIn").disabled=zoom===3;$("zoomOut").disabled=zoom===.75;
    pane.scrollTop=y*zoom-pane.clientHeight/2;pane.scrollLeft=x*zoom-pane.clientWidth/2;
  }
  $("zoomIn").onclick=()=>scaleGraph(zoom+.25);
  $("zoomOut").onclick=()=>scaleGraph(zoom-.25);
  $("zoomFit").onclick=()=>scaleGraph(1);
  async function drawGraph(){
    const rev=++chartRevision,report=data;
    layoutWidth=pane.clientWidth;
    try{
      const prepared=await graphData(report);
      if(rev!==chartRevision||pane.hidden)return;
      const ratio=pane.scrollTop/Math.max(pane.scrollHeight,1);
      const svg=renderGraph(prepared,Math.max(320,Math.min(1200,layoutWidth)));
      for(const g of svg.querySelectorAll("[data-eid]")){
        const eid=Number(g.dataset.eid);
        g.setAttribute("role","button");g.setAttribute("tabindex","0");
        const open=()=>{
          if(document.getSelection().toString())return;
          choose(byEid.get(eid));
        };
        g.onclick=open;
        g.onkeydown=e=>{if(e.key==="Enter"||e.key===" "){e.preventDefault();open()}};
      }
      pane.replaceChildren(svg);scaleGraph(zoom);pane.scrollTop=ratio*pane.scrollHeight;
    }catch(error){
      if(rev===chartRevision)pane.replaceChildren(el("p",tr("Cannot display chart: ","无法显示长图：")+error.message,"sub"));
    }
  }
  new ResizeObserver(()=>{if(!pane.hidden&&layoutWidth!==pane.clientWidth)drawGraph()}).observe(pane);
  function svgBlob(svg){
    return new Blob([new XMLSerializer().serializeToString(svg)],{type:"image/svg+xml;charset=utf-8"});
  }
  async function exportGraph(format){
    const report=data;
    const stem=fileStem+({overview:"-overview",region:"-focus"}[report.mode]);
    $("saveSvg").disabled=$("export").disabled=true;
    try{
      const prepared=await graphData(report);
      if(format==="svg")return save(svgBlob(renderGraph(prepared,1200)),stem+".svg");
      // Bound the bitmap allocation for large captures; the SVG is never paged.
      const limit=32,pages=Math.ceil(prepared.nodes.length/limit);
      for(let page=0;page<pages;page++){
        const nodes=prepared.nodes.slice(page*limit,(page+1)*limit);
        const title=prepared.title+(pages>1?"  ·  "+(page+1)+" / "+pages:"");
        const svg=renderGraph({...prepared,nodes,title},1200,page*limit);
        const size=svg.viewBox.baseVal,scale=Math.min(2,15000/size.height);
        const canvas=document.createElement("canvas");
        canvas.width=Math.round(size.width*scale);canvas.height=Math.round(size.height*scale);
        svg.setAttribute("width",canvas.width);svg.setAttribute("height",canvas.height);
        const url=URL.createObjectURL(svgBlob(svg));
        try{
          const img=await loadImage(url);
          canvas.getContext("2d").drawImage(img,0,0,canvas.width,canvas.height);
          const blob=await new Promise(resolve=>canvas.toBlob(resolve,"image/png"));
          save(blob,stem+(pages>1?"-"+(page+1):"")+".png");
        }finally{URL.revokeObjectURL(url)}
      }
    }catch(error){notify(tr("Export failed: ","导出失败：")+error.message)}
    finally{$("saveSvg").disabled=$("export").disabled=false}
  }
  return {draw:drawGraph,toggle(show){
    pressed(mode,show);
    if(show){
      if(narrow.matches)sidebar(false);
      zoom=1;pane.replaceChildren(el("p",tr("Preparing vector chart…","正在准备矢量长图…"),"sub"));
      pane.scrollTop=0;drawGraph();
    }else{
      chartRevision++;pane.replaceChildren();
    }
  }};
}
