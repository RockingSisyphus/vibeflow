/* Flow, resource and declared-workflow views over the common card renderer. */
"use strict";
window.VFViews=({getData,getEntry=()=>"",getVisible,getEdgeFacts,isCurrent,elk,node,layoutBody,factsNodes,empty,showInfo})=>{
  let sequence=0;
  function arrows(group){
    const defs=node("defs"),ids={};
    for(const [kind,color] of [["flow","#37352f"],["parallel","#006d77"],["conditional","#623da2"],["possible","#9a5b12"],["data","#716c60"],["relation","#47453e"]]){
      const id="arrow-"+(++sequence);ids[kind]=id;
      const marker=node("marker",{id,viewBox:"0 0 10 10",refX:9,refY:5,markerWidth:7,markerHeight:7,orient:"auto"});
      marker.append(node("path",{d:kind==="data"?"M1 1 L9 5 L1 9":"M0 0 L10 5 L0 10 Z",fill:kind==="data"?"none":color,stroke:color,"stroke-width":1.3}));defs.append(marker);
    }
    group.append(defs);return ids;
  }
  function connection(group,points,info,edgeId,markers,attributes={},arrow=true){
    const d=points.map((p,i)=>(i?"L":"M")+p.x+" "+p.y).join(" ");
    const path=node("path",{d,class:"edge-line edge-"+info.kind,
      "data-edge-id":edgeId,"data-edge-kind":info.kind,...attributes});
    if(arrow)path.setAttribute("marker-end",`url(#${markers[info.kind]})`);
    if(info.kind==="data")path.setAttribute("stroke-dasharray","7 5");
    group.append(path,node("path",{d,class:"edge-hit","data-edge-id":edgeId,"data-edge-kind":info.kind}));
    const hint=node("title",Array.from(new Set([info.label,...info.lines])).join("\n"));path.append(hint);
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
      const {from,to,info,labelLines,condition,arrow}=layout.routes.get(edge.id);
      const edgeId="edge-"+(++sequence);getEdgeFacts().set(edgeId,info);
      const attributes={"data-from":info.sourcePath,...(info.branches?
        {"data-dispatch-when":info.facts.when}:{"data-to":info.targetPath})};
      for(const section of edge.sections||[]){
        const points=[section.startPoint,...(section.bendPoints||[]),section.endPoint].map(p=>({...p}));
        points[0]=endpoint(from,points[1]);points[points.length-1]=endpoint(to,points[points.length-2]);
        connection(group,points,info,edgeId,markers,attributes,arrow);
      }
      if(info.branches){
        const point=endpoint(to);
        junctions.push(node("circle",{cx:point.x,cy:point.y,r:4,class:"dispatch-junction","data-edge-id":edgeId}));
      }
      const position=edge.labels?.[0];
      if(position){const g=node("g",{"data-edge-id":edgeId,"data-edge-kind":info.kind});g.append(node("rect",{x:position.x,y:position.y,width:position.width,height:position.height,class:"edge-label-background"+(condition?" edge-label-conditioned":"")}));
        labelLines.forEach((line,i)=>g.append(node("text",{x:position.x+8,y:position.y+19+i*18,class:"edge-label"},line)));labels.push(g);}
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
    const layout=await layoutBody(key);if(!isCurrent(token))return null;return drawBody(layout);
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
      if(facts.relation){const point=p[Math.floor(p.length/2)];group.append(node("text",{x:point.x+7,y:point.y-7,class:"edge-label","data-edge-id":edgeId},facts.relation));}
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
    const result=await cards([...values.values()],links.map(l=>({...l,from:l.from_root+":"+l.from_workflow,to:l.to_root+":"+l.to_workflow,relation:[l.kind,l.label||l.from_call_path].filter(Boolean).join(" · ")})),token);
    if(!isCurrent(token))return null;
    showInfo("显式 workflow 关联",{links,说明:"声明仅用于展示；不推断调度关系或真实父子运行。"});
    return result;
  }
  return {drawFlow,drawResources,drawLinks};
};
