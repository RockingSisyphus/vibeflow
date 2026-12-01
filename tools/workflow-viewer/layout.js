/* Hierarchical placement of data-driven cards with bundled ELK. */
"use strict";
window.VFLayout=(()=>{
  async function flowLayout(elk,graph){
    // Lay out disconnected branches independently, then preserve their source order.
    // Size-based component packing otherwise swaps entries when a Nodeset grows.
    const adjacent=new Map(graph.children.map(n=>[n.id,new Set()]));
    for(const edge of graph.edges){
      const from=edge.sources[0],to=edge.targets[0];
      adjacent.get(from).add(to);adjacent.get(to).add(from);
    }
    const remaining=new Set(adjacent.keys()),components=[];
    for(const node of graph.children){
      if(!remaining.delete(node.id))continue;
      const ids=new Set([node.id]),queue=[node.id];
      for(const id of queue)for(const next of adjacent.get(id))if(remaining.delete(next)){ids.add(next);queue.push(next);}
      components.push({children:graph.children.filter(n=>ids.has(n.id)),edges:graph.edges.filter(e=>ids.has(e.sources[0]))});
    }
    if(components.length<2)return elk.layout(graph);
    const parts=await Promise.all(components.map((component,i)=>elk.layout({...graph,id:graph.id+"-"+i,...component})));
    const horizontal=["DOWN","UP"].includes(graph.layoutOptions["elk.direction"]),gap=48;
    const result={children:[],edges:[],width:0,height:0};let offset=0;
    for(const part of parts){
      const x=horizontal?offset:0,y=horizontal?0:offset;
      const shift=point=>{point.x+=x;point.y+=y;};
      for(const node of part.children){shift(node);result.children.push(node);}
      for(const edge of part.edges||[]){
        for(const section of edge.sections||[]){shift(section.startPoint);shift(section.endPoint);for(const point of section.bendPoints||[])shift(point);}
        for(const label of edge.labels||[])shift(label);
        result.edges.push(edge);
      }
      result.width=Math.max(result.width,x+part.width);result.height=Math.max(result.height,y+part.height);
      offset+=(horizontal?part.width:part.height)+gap;
    }
    return result;
  }
  function drawingRoutes(edgeInfo,values,prefix){
    const groups=new Map(),byEdge=new Map(),junctions=[];
    const paths=new Map(values.map(item=>[item.id,item.path]));
    edgeInfo.forEach((info,index)=>{
      info.key=prefix+"/@edge/"+index;
      info.sourcePath=paths.get(info.facts.from);
      info.targetPath=paths.get(info.facts.to);
      const condition=info.facts.condition;
      if(!info.scheduled||!condition||info.kind!=="parallel")return;
      const signature=JSON.stringify([info.facts.from,condition.key,condition.operator,condition.literal]);
      if(!groups.has(signature))groups.set(signature,[]);
      groups.get(signature).push(info);
    });
    const routes=new Map(),edges=[];
    function add(from,to,info,lines,condition,arrow){
      const id="route"+edges.length;
      const labelLines=lines.flatMap(line=>VFShapes.wrap(line,300,12));
      routes.set(id,{from,to,info,labelLines,condition,arrow});
      edges.push({id,sources:[from],targets:[to],...(labelLines.length?{labels:[{
        id:"label"+id,text:labelLines.join("\n"),width:Math.max(...labelLines.map(t=>VFShapes.width(t)))+16,height:labelLines.length*18+12,
      }]}:{})});
    }
    const occupied=new Set(paths.keys());
    for(const branches of groups.values()){
      if(new Set(branches.map(info=>info.facts.to)).size<2)continue;
      const index=junctions.length;
      let junction="@dispatch/"+index;
      while(occupied.has(junction))junction+="@";
      occupied.add(junction);
      junctions.push({id:junction,width:8,height:8});
      const first=branches[0],{from,when}=first.facts;
      const info={key:prefix+"/@dispatch/"+index,facts:{from,when},sourcePath:first.sourcePath,
        kind:"conditional",label:"条件并发分发",lines:["条件："+when],branches};
      add(from,junction,info,info.lines,true,false);
      for(const branch of branches){
        byEdge.set(branch,junction);
        branch.groupKey=info.key;
      }
    }
    for(const info of edgeInfo){
      const junction=byEdge.get(info);
      add(junction||info.facts.from,info.facts.to,info,junction?info.branchLines:info.lines,
        !junction&&info.hasCondition,true);
    }
    return {routes,edges,junctions};
  }
  return {async body(context,key,prefix="",ancestors=[],override=null,entity="call",localPrefix=[]){
  const {data,state,elk}=context;
  if(!elk)throw new Error("离线 ELK 布局资源缺失。");
  const body=override||data.bodies[key];if(!body)throw new Error("缺少图定义 "+key);
  if(ancestors.includes(key)&&body.kind!=="workflow")throw new Error("Nodeset 定义形成递归："+ancestors.concat(key).join(" → "));
  const architecture=body.architecture||data.architecture;
  const nodeRules=body.kind==="link-target"?null:data.node_rules?.[body.kind==="workflow"?"workflow":key];
  const facts=Array.isArray(body.facts.nodes)?body.facts.nodes:Object.values(body.facts.nodes||{});
  const values=await Promise.all(facts.map(async original=>{
    const localPath=original.link_target?localPrefix:[...localPrefix,original.id];
    const pathKey=JSON.stringify(localPath);
    const expansion=VFModel.childExpansion(original,architecture,data.bodies);
    const canExpand=Boolean(expansion&&!expansion.reason);
    const actions=original.link_target?[]:(architecture.workflow_operations?.[pathKey]?.actions||[]);
    const operations=actions.map(action=>{
      if(action.operation!=="call"||!action.workflow)return action;
      const {entry}=VFModel.workflowTarget(action.workflow,data.workflow_graphs,true);
      return entry?{...action,workflow:{...action.workflow,entry}}:action;
    });
    const facts={...original,...(original.link_target?{}:architecture.call_execution?.[pathKey]),...nodeRules?.[original.id],source:original.source??body.facts.source,
      preview_operations:operations,preview_expandable:canExpand,
      preview_expansion_reason:expansion?.reason};
    const segment=encodeURIComponent(facts.id),path=entity==="resource"?facts.id:prefix?prefix+"/"+segment:segment,card=VFShapes.measure(facts,architecture);
    facts.preview_presentation=card.presentation;
    const item={id:facts.id,path,localPath,body,architecture,facts,card,width:card.width,height:card.height};
    if(state.expanded.has(path)&&canExpand){
      const childPrefix=path;
      item.inner=await VFLayout.body(context,expansion.key,childPrefix,ancestors.concat(key),null,"call",localPath);
      item.width=Math.max(360,item.inner.width+40);
      item.header=VFShapes.groupHeader(facts,architecture,item.width);
      item.height=item.header.height+item.inner.height+40;
    }
    return item;
  }));
  const {routes,edges,junctions}=drawingRoutes(VFModel.graphEdges(body.facts,architecture),values,prefix);
  const specification={id:"root",layoutOptions:{"elk.algorithm":"layered","elk.direction":body.direction||"DOWN",
    "elk.edgeRouting":"ORTHOGONAL","elk.spacing.nodeNode":"48","elk.layered.spacing.nodeNodeBetweenLayers":"82",
    "elk.spacing.edgeNode":"24","elk.padding":"[top=24,left=24,bottom=24,right=24]"},
    children:[...values.map(v=>({id:v.id,width:v.width,height:v.height})),...junctions],edges};
  const graph=await (entity==="resource"?elk.layout(specification):flowLayout(elk,specification));
  const positions=new Map(graph.children.map(item=>[item.id,item]));
  return {width:graph.width||40,height:graph.height||40,values:values.map(v=>Object.assign(v,positions.get(v.id))),
    junctions:new Map(junctions.map(({id})=>[id,positions.get(id)])),edges:graph.edges||[],routes,entity};
}};})();
