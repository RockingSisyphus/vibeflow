/* Flow, resource and declared-workflow views over the common card renderer. */
"use strict";
window.VFViews=({getData,getEntry=()=>"",getVisible,getEdgeFacts,isCurrent,elk,node,layoutBody,factsNodes,empty,showInfo})=>{
  let sequence=0;
  function arrows(group){
    const defs=node("defs"),ids=new Map();
    group.append(defs);
    return style=>{
      if(!style.arrow||style.arrow==="none")return null;
      const key=JSON.stringify([style.arrow,style.stroke]);
      if(!ids.has(key)){
        const id="arrow-"+(++sequence),open=style.arrow==="open";
        const marker=node("marker",{id,viewBox:"0 0 10 10",refX:9,refY:5,markerWidth:7,markerHeight:7,orient:"auto"});
        marker.append(node("path",{d:open?"M1 1 L9 5 L1 9":"M0 0 L10 5 L0 10 Z",
          fill:open?"none":style.stroke,stroke:style.stroke,"stroke-width":1.3}));
        defs.append(marker);ids.set(key,id);
      }
      return ids.get(key);
    };
  }
  function connection(group,points,info,edgeId,markers,attributes={}){
    const d=points.map((p,i)=>(i?"L":"M")+p.x+" "+p.y).join(" "),style=info.style;
    const path=node("path",{d,class:"edge-line","data-edge-id":edgeId,"data-edge-kind":info.kind||"",
      stroke:style.stroke||"currentColor","stroke-width":style.width||2,"stroke-dasharray":(style.dash||[]).join(" "),...attributes});
    const marker=markers(style);
    if(marker)path.setAttribute("marker-end",`url(#${marker})`);
    group.append(path,node("path",{d,class:"edge-hit","data-edge-id":edgeId,"data-edge-kind":info.kind||""}));
    path.append(node("title",{},Array.from(new Set([info.label,...info.lines])).join("\n")));
  }
  function drawLabel(position, lines, info, edgeId) {
    const {x, y, width, height} = position;
    const group = node("g", {"data-edge-id":edgeId,"data-edge-kind":info.kind});
    group.append(node("rect", {x,y,width,height,class:"edge-label-background",
      fill:info.labelStyle?.fill||"#faf8f0",stroke:info.labelStyle?.stroke||"#d8d0be"}));
    lines.forEach((line,index)=>group.append(node("text", {x:x+8,y:y+19+index*18,class:"edge-label",
      fill:info.labelStyle?.text||"#4c473e"},line)));
    return group;
  }
  function labelAt(point, info, edgeId) {
    const lines = info.lines.flatMap(line=>VFShapes.wrap(line,300,12));
    if (!lines.length) return null;
    const width = Math.max(...lines.map(line=>VFShapes.width(line))) + 16;
    return drawLabel({x:point.x+7,y:point.y-9,width,height:lines.length*18+12},lines,info,edgeId);
  }
  function drawBody(layout,offsetX=0,offsetY=0,plannedAncestor=false) {
    const group=node("svg",{width:layout.width,height:layout.height,viewBox:`0 0 ${layout.width} ${layout.height}`});
    const markers=arrows(group);
    const items=new Map(layout.values.map(v=>[v.id,v]));
    const labels=[],junctions=[];
    function endpoint(id,toward){
      if(items.has(id))return VFShapes.connection(items.get(id),toward);
      const point=layout.junctions.get(id);
      return {x:point.x+point.width/2,y:point.y+point.height/2};
    }
    layout.edges.forEach(edge=>{
      const {from,to,info,labelLines}=layout.routes.get(edge.id);
      const edgeId="edge-"+(++sequence);getEdgeFacts().set(edgeId,info);
      const attributes={"data-from":info.sourcePath,...(info.branches?
        {"data-dispatch-when":info.facts.condition_text}:{"data-to":info.targetPath})};
      for(const section of edge.sections||[]){
        const points=[section.startPoint,...(section.bendPoints||[]),section.endPoint].map(p=>({...p}));
        points[0]=endpoint(from,points[1]);points[points.length-1]=endpoint(to,points[points.length-2]);
        connection(group,points,info,edgeId,markers,attributes);
      }
      if(info.branches){
        const point=endpoint(to);
        junctions.push(node("circle",{cx:point.x,cy:point.y,r:info.facts.presentation.junction.radius,fill:info.facts.presentation.junction.fill,class:"edge-junction","data-edge-id":edgeId}));
      }
      const position=edge.labels?.[0];
      if(position)labels.push(drawLabel(position,labelLines,info,edgeId));
    });
    group.append(...junctions,...labels);
    for(const item of layout.values){
      const attributes={transform:`translate(${item.x},${item.y})`};attributes[layout.entity==="resource"?"data-resource-id":"data-call-path"]=item.path;
      const planned=item.card.planned;
      if(planned){attributes["data-planned"]="true";if(!plannedAncestor)attributes.opacity="0.6";}
      const g=node("g",attributes);getVisible().set(item.path,{...item,x:item.x+offsetX,y:item.y+offsetY});
      if(item.inner){
        const values=item.card.values,shape=VFShapes.frameShape(item.card);
        g.append(VFShapes.expandableOutline(shape,item.width,item.height,values.stroke,planned));
        const shell=VFShapes.outline(shape,item.width,item.height);
        shell.setAttribute("class","call-boundary"+(planned?" planned-outline":""));
        shell.setAttribute("style",`fill:${values.fill||"#ece7d8"};stroke:${values.stroke||"#56534a"}`);
        g.append(shell);
        const header=node("g",{class:"group-header"});
        if(shape!=="rect"){
          const clipId="group-header-"+(++sequence);
          const clip=node("clipPath",{id:clipId});
          clip.append(VFShapes.outline(shape,item.width,item.height));
          group.querySelector("defs").append(clip);
          header.setAttribute("clip-path",`url(#${clipId})`);
        }
        header.append(node("rect",{width:item.width,height:item.header.height,fill:values.fill||"#f3efe3"}));
        for(const row of item.header.rows)header.append(node("text",{x:20,y:row.y,class:"card-"+row.kind,fill:values.text||"#24231f"},row.text));
        header.append(node("path",{d:`M0 ${item.header.height} H${item.width}`,stroke:values.stroke||"#56534a"}));
        g.append(header);
        const x=(item.width-item.inner.width)/2,y=item.header.height+20;
        const inside=drawBody(item.inner,offsetX+item.x+x,offsetY+item.y+y,plannedAncestor||planned);inside.setAttribute("transform",`translate(${x},${y})`);g.append(inside);}
      else {const card=VFShapes.draw(item.card,item.facts);if(planned)card.querySelector(".card-outline").classList.add("planned-outline");g.append(card);}
      group.append(g);
    }
    return group;
  }
  async function drawFlow(descriptor,token) {
    const data=getData();
    const body=data.bodies.workflow;if(!body)throw new Error("缺少流程数据");
    if(!factsNodes(body).length){empty(body.error||"当前 workflow 没有可显示节点。");return null;}
    const key=getEntry()?"entry:"+encodeURIComponent(getEntry()):"workflow";
    const layout=await layoutBody(key);if(!isCurrent(token))return null;
    const group=drawBody(layout),markers=arrows(group);
    const paths=new Map([...getVisible().values()].filter(item=>!item.facts.link_target)
      .map(item=>[JSON.stringify(item.localPath),item]));
    for(const facts of body.architecture.relations||[]){
      const source=paths.get(JSON.stringify(facts.from)),target=paths.get(JSON.stringify(facts.to));
      if(!source||!target)continue;
      const info=VFModel.edgeInfo(facts),id="relation-"+(++sequence);
      info.key=JSON.stringify([facts.edge_type,facts.from,facts.to]);
      info.sourcePath=source.path;info.targetPath=target.path;
      getEdgeFacts().set(id,info);
      const left=info.routing==="left";
      const start={x:left?source.x+12:source.x+source.width-12,y:source.y+source.header.height-8};
      const end={x:left?target.x:target.x+target.width,y:target.y+target.height/2};
      const bend=left?Math.min(start.x,end.x)-10:Math.max(start.x,end.x)+10;
      connection(group,[start,{x:bend,y:start.y},{x:bend,y:end.y},end],info,id,markers,
        {"data-from":source.path,"data-to":target.path});
      const label=labelAt({x:bend,y:(start.y+end.y)/2},info,id);
      if(label)group.append(label);
    }
    return group;
  }
  async function cards(values,relations,token) {
    if(!elk)throw new Error("离线 ELK 布局资源缺失。");
    if(!values.length){empty("当前 workflow 没有此类资源的展示事实。");return null;}
    const ids=new Set(values.map(v=>v.id));
    const edges=relations.filter(e=>ids.has(e.from)&&ids.has(e.to));
    const layout=await elk.layout({id:"resources",layoutOptions:{"elk.algorithm":"layered","elk.direction":"RIGHT","elk.spacing.nodeNode":"45"},
      children:values.map(v=>({id:v.id,width:280,height:92})),edges:edges.map((e,i)=>({id:String(i),sources:[e.from],targets:[e.to]}))});
    if(!isCurrent(token))return null;
    const group=node("g"),markers=arrows(group);
    for(const edge of layout.edges||[])for(const s of edge.sections||[]){
      const facts=edges[Number(edge.id)],edgeId="relation-"+(++sequence),info=VFModel.edgeInfo(facts);info.key="relation/"+edge.id;getEdgeFacts().set(edgeId,info);
      const p=[s.startPoint,...(s.bendPoints||[]),s.endPoint];
      connection(group,p,info,edgeId,markers);
      const label=labelAt(p[Math.floor(p.length/2)],info,edgeId);
      if(label)group.append(label);
    }
    for(const item of layout.children) {
      const facts=values.find(v=>v.id===item.id),g=node("g",{transform:`translate(${item.x},${item.y})`,"data-resource-id":facts.id});
      g.append(node("rect",{width:item.width,height:item.height,class:"resource-card"}));
      [facts.display_name||facts.label||facts.resource_id||facts.id,facts.kind||"",facts.source?.path||facts.source?.ref||facts.path||""].forEach((text,i)=>g.append(node("text",{x:14,y:25+i*23,class:"resource-text"},String(text).slice(0,42))));
      group.append(g);
      getVisible().set(facts.id,{...item,facts});
    }
    return group;
  }
  async function drawResources(descriptor,token) {
    const source=getData().bodies.resources;if(!source)throw new Error("缺少资源事实。");
    const body=VFModel.resourceView(source,descriptor.kinds);
    if(!body.facts.nodes.length){empty("当前 workflow 没有此类资源的展示事实。");return null;}
    const layout=await layoutBody("resources","",[],body,"resource");if(!isCurrent(token))return null;return drawBody(layout);
  }
  async function drawLinks(descriptor,token) {
    const data=getData();
    const links=data.links||[],values=new Map();
    for(const link of links) {
      const from=link.from_root+":"+link.from_workflow,to=link.to_root+":"+link.to_workflow;
      values.set(from,{id:from,kind:"workflow",path:link.from_workflow,workflow_root:link.from_root,workflow_path:link.from_workflow});values.set(to,{id:to,kind:"workflow",path:link.to_workflow,workflow_root:link.to_root,workflow_path:link.to_workflow});
    }
    if(!links.length){empty("没有显式 workflow 关联声明。");return null;}
    const result=await cards([...values.values()],links.map(l=>({...l,from:l.from_root+":"+l.from_workflow,to:l.to_root+":"+l.to_workflow,relation:l.kind})),token);
    if(!isCurrent(token))return null;
    showInfo("显式 workflow 关联",{links,说明:"声明仅用于展示；不推断调度关系或真实父子运行。"});
    return result;
  }
  return {drawFlow,drawResources,drawLinks};
};
