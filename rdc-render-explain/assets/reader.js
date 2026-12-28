// One row follows the effect. Resources, exact samples and the remaining
// draws stay in the inspector; both surfaces share the same selected event.
function materialName(n,rid){
  return n.materials?.[rid]?.split(/[：:]/,1)[0]||"";
}
const reader=(()=>{
  const report=reports.focus.mode==="region"&&!reports.focus.firstLook&&reports.focus.nodes.some(n=>n.story)
    ?reports.focus:null;
  const root=$("reader"),tab=$("readMode");
  function hide(){
    root.hidden=true;document.body.classList.remove("reading");pressed(tab,false);
  }
  if(!report)return {hide,updateDetail(){},inputUse(){}};
  tab.hidden=false;
  $("focus").querySelector("span").textContent="绘制详情";
  const groups=new Map(),stages=report.nodes;
  const index=new Map(stages.map(n=>[n.eid,n]));
  const groupOf=n=>groups.get(n.chapter||n.title);
  const anchor=n=>n.ops?.find(o=>o.eid===n.eid);
  const main=n=>{
    const all=(n.views||[]).filter(v=>v.role!=="input");
    const changed=v=>Object.values(v.change?.planes||{}).some(p=>p[1]>0);
    return all.find(v=>v.slot===0&&changed(v))||all.find(changed)||
      all.find(v=>v.slot===0&&!v.unwritten)||all.find(v=>!v.unwritten)||all[0];
  };
  for(const n of stages){
    const key=n.chapter||n.title;
    if(!groups.has(key))groups.set(key,{name:key,steps:[],lead:n});
    const g=groups.get(key);
    g.steps.push([n.eid,n.title,n.story?.slice(1).join("")||n.note]);
    if(n.guide)g.lead=n;
  }
  const chapters=Array.from(groups.values());
  for(const g of chapters){
    const guide=g.lead.guide;
    g.question=guide?.title||g.name;
    if(guide?.steps)g.steps=guide.steps;
  }
  const cover=index.get(report.start)||stages.at(-1);
  const spotlight=index.get(report.highlight);
  let current,section;
  const picker=el("label","","chapterMenu"),select=el("select","");
  select.setAttribute("aria-label","切换效果");
  select.add(new Option("成片与总览"));
  for(const g of chapters)select.add(new Option(g.name));
  select.onchange=()=>select.selectedIndex?read(chapters[select.selectedIndex-1]):overview();
  picker.append(icon("layers"),el("span","切换效果"),icon("next"),select);
  const file=el("span",report.title.split("·")[0].trim(),"briefName");
  $("modes").before(picker,file);

  function enter(n,g){
    if(!byEid||data!==report)activate(report,n);
    showOverview(false);sidebar(false,true);
    current=n;section=g;
    choose(n,Math.max(0,n.views?.indexOf(main(n))??0));
    document.body.classList.add("reading");
    $("scroll").hidden=true;root.hidden=false;
    pressed($("focus"),false);pressed(tab,true);
    select.selectedIndex=chapters.indexOf(g)+1;
    const page=el("div","","readPage");
    root.replaceChildren(page);root.scrollTop=0;
    return page;
  }
  function detail(){
    showOverview(false);
    sidebar(desiredDesktopOpen(),true);
    $("scroll").scrollTop=0;
  }
  function home(){
    if(spotlight)read(groupOf(spotlight),spotlight);
    else overview();
  }
  function overview(){
    const page=enter(cover,null),v=main(cover);
    page.append(el("h1",report.title));
    if(v){
      const img=textureThumb(v);
      img.alt=cover.title;img.className="readCover";page.append(img);
    }
    if(report.guideIntro||report.summary)page.append(el("p",report.guideIntro||report.summary,"readText"));
    const items=el("nav","","chapterIndex");
    for(const g of chapters){
      const b=btn(g.name,()=>read(g));b.title=g.question;
      items.append(b);
    }
    page.append(items);
  }
  function read(g,n=g.lead){
    const page=enter(n,g);
    // An inspector jump can land on a draw omitted from the short tour.
    const steps=g.steps.some(s=>s[0]===n.eid)?g.steps:
      [...g.steps,[n.eid,n.title,n.story?.slice(1).join("")||n.note]].sort((a,b)=>a[0]-b[0]);
    const pos=steps.findIndex(s=>s[0]===n.eid);
    page.append(el("h1",g.question));
    const line=el("nav","","lessonPath");
    line.setAttribute("aria-label","效果流程");
    if(steps.length>1){
      for(const [j,[eid,label]] of steps.entries()){
        const b=btn("",()=>read(g,index.get(eid)));
        b.append(el("span",String(j+1)),el("strong",label));
        b.setAttribute("aria-controls","lessonBody");pressed(b,j===pos);
        if(j){
          const wire=el("span","","linkLine");wire.append(icon("next"));
          line.append(wire);
        }
        line.append(b);
      }
      page.append(line);
      const active=line.querySelector(".on");
      if(active)line.scrollLeft=Math.max(0,active.offsetLeft-(line.clientWidth-active.offsetWidth)/2);
    }
    const body=el("section","","lessonBody");
    body.id="lessonBody";body.setAttribute("aria-live","polite");
    page.append(body);
    const v=main(n);
    const words=steps[pos][2];
    if(v)illustrate(body,n,v,g);
    const caption=el("div","","readCaption");
    caption.append(el("p",words,"readText"));
    const next=steps[pos+1],after=chapters[chapters.indexOf(g)+1];
    const onward=btn(next?"下一步":after?"下一效果":"看成片",
      ()=>next?read(g,index.get(next[0])):after?read(after):overview());
    onward.title=next?.[1]||after?.name||"成片与总览";
    onward.append(icon("next"));onward.className="primary";
    caption.append(onward);body.append(caption);
  }
  async function illustrate(body,n,v,g){
    const ch=effectFocus.channel(n,v),pic=images[v.key],depth=effectFocus.isDepth(n,v);
    const ref=index.get(g.lead.guide?.focus),rv=ref&&main(ref),rp=rv&&images[rv.key];
    const aligned=rp&&rp.width===pic.width&&rp.height===pic.height&&!!v.flipY===!!rv.flipY;
    const box=aligned?rv.focusBoxes?.[effectFocus.channel(ref,rv)]:v.focusBoxes?.[ch];
    const local=box&&(box[2]-box[0]<pic.width||box[3]-box[1]<pic.height);
    const [idx,count]=v.change?.planes?.[ch]||[];
    const ownStep=g===groupOf(n);
    const needsMask=(ownStep||depth)&&idx>=0&&count>0&&count<pic.width*pic.height;
    const figure=el("figure","","readFigure"),image=el("div","","effectImage");
    const tools=el("figcaption","","imageTools");
    figure.append(image,tools);body.append(figure);
    const matte=needsMask?data.masks?.[idx]:null;
    let preview;
    try{preview=await effectFocus.prepare(image,n,v,ch,images,matte)}
    catch{image.textContent="预览无法显示";return}
    if(!figure.isConnected)return;
    let wide=false,mark=depth&&preview.canMark;
    const frame=btn("",()=>{wide=!wide;paint()});
    const show=btn("",()=>{mark=!mark;updateMark()});
    if(ownStep&&preview.canMark)tools.append(show);
    else if(needsMask&&!preview.canMark)tools.append(el("span","变化图无法显示"));
    if(local)tools.append(frame);
    show.title="橙色表示"+effectFocus.label(n,v,ch)+"变化的位置";
    function updateMark(){
      preview.mark(mark);
      show.textContent=mark?"隐藏标记":"标出变化";
      pressed(show,mark);
    }
    function paint(){
      const area=local&&!wide?box:[0,0,pic.width,pic.height];
      frame.textContent=wide?"回到局部":"看全图";
      preview.frame(area,wide&&box);
      updateMark();
    }
    paint();
  }

  // Unmapped texture reads still appear in Flow, without a speculative code link.
  function inputUse(n,v){
    const bar=$("inputUse");bar.replaceChildren();
    if(data===report&&v.role==="input"){
      const op=anchor(n);
      for(const s of n.io?.inputs?.[v.rid]?.slots||[]){
        const p=shaderPrograms(op).find(p=>p.sid===s.sid&&p.stage===s.stage);
        const section=shaderSection(p,s.line);
        if(section)bar.append(btn(s.binding+" · 查看计算",()=>openShader(op,s.stage,section)));
      }
    }
    bar.hidden=!bar.childElementCount;
  }
  function updateDetail(n){
    $("storyLine")?.remove();
    if(data!==report||!n.story)return;
    const row=el("p",n.story.join(""));row.id="storyLine";
    $("note").before(row);
  }
  function sharedReadings(n){
    const op=anchor(n);
    for(const idx of op?.shaderRefs||[]){
      const p=report.shaderPrograms[idx];
      const match=m=>m.code.findIndex(c=>c.kind==="reading"&&c.sid===p.sid&&c.stage===p.stage);
      if(match(n)>=0)continue;
      const source=stages.find(m=>anchor(m)?.shaderRefs?.includes(idx)&&match(m)>=0);
      if(!source)continue;
      const link=btn(p.stage.toUpperCase()+" 共用算法 · 读 E"+source.eid+" 的解读",()=>{
        choose(source);
        const d=$("code").children[match(source)+1];
        const back=btn("返回 E"+n.eid,()=>choose(n));
        d.open=true;d.querySelector("summary").after(back);d.scrollIntoView({block:"start"});
      });
      link.title="只共用算法，参数以当前绘制为准";
      link.className="sharedReading";$("code").append(link);
    }
  }
  tab.onclick=()=>{
    if(data!==report||!byEid)return home();
    if(node===current)return section?read(section,node):overview();
    read(groupOf(node),node);
  };
  return {report,hide,home,detail,updateDetail,inputUse,sharedReadings};
})();
