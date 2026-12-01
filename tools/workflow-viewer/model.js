/* Protocol and graph projection. Architecture facts are the only semantic input. */
"use strict";
window.VFModel = (()=>{
  function entryEdges(facts,active){
    const edges=[],indexByOriginal=new Map();
    (facts.edges||[]).forEach((edge,index)=>{
      if(!active.has(edge.from)||!active.has(edge.to))return;
      indexByOriginal.set(index,edges.length);
      edges.push(edge);
    });
    const dispatch_pairs=(facts.dispatch_pairs||[])
      .filter(([left,right])=>indexByOriginal.has(left)&&indexByOriginal.has(right))
      .map(([left,right,kind])=>[indexByOriginal.get(left),indexByOriginal.get(right),kind]);
    return {edges,dispatch_pairs};
  }

  function bodies(architecture,workflow={}) {
    const result={};
    const key="workflow",body={key,architecture,identity:workflow,kind:"workflow",facts:architecture.workflow||{nodes:[],edges:[]},direction:"DOWN"};
    result[key]=body;
    for(const [name,entry] of Object.entries(body.facts.entries||{})){
      const active=new Set(entry.nodes||[]),nodes=Array.isArray(body.facts.nodes)?body.facts.nodes:Object.values(body.facts.nodes||{});
      const entryKey="entry:"+encodeURIComponent(name);
      result[entryKey]={...body,key:entryKey,facts:{...body.facts,selected_entry:name,nodes:nodes.filter(n=>active.has(n.id)),
        ...entryEdges(body.facts,active),inputs:entry.inputs,outputs:entry.outputs}};
    }
    for(const [name,definition] of Object.entries(architecture.nodeset_types||{}))if(definition.body){
      const childKey="nodeset:"+name;
      result[childKey]={key:childKey,architecture,identity:workflow,kind:"nodeset",facts:definition.body,direction:"DOWN"};
    }
    for(const [name,facts] of Object.entries(architecture.linked_nodes||{})){
      const key="node:"+name;
      result[key]={key,architecture,identity:workflow,kind:"node",facts,direction:"DOWN"};
    }
    for(const [name,definition] of Object.entries(architecture.nodeset_types||{})){
      const key="link-target:"+name;
      const card={id:"target",definition_id:name,kind:"nodeset",link_target:true,status:definition.status,
        role:{display_name:definition.display_name,description:definition.description},
        invokes:{kind:"nodeset",target:name},source:definition.source,
        requires:definition.requires,provides:definition.provides,rulesets:definition.rulesets,
        presentation:{values:{shape:"fr-rect"},sources:{}}};
      result[key]={key,architecture,identity:workflow,kind:"link-target",facts:{nodes:[card],edges:[]},direction:"DOWN"};
    }
    const resources=architecture.implementation_graph||{};
    result.resources={facts:{nodes:Object.entries(resources.resources||{}).map(([id,facts])=>({...facts,resource_id:facts.id,id})),
      edges:(resources.relations||[]).filter(e=>resources.resources?.[e.from]&&resources.resources?.[e.to])},direction:"RIGHT"};
    return result;
  }
  function childExpansion(facts,architecture,all){
    if(!facts.invokes)return null;
    const target=facts.invokes.target;
    const wrap=facts.link?.kind==="nodeset";
    const key=(wrap?"link-target:":facts.invokes.kind+":")+target;
    const definition=architecture.nodeset_types?.[target];
    const collapsed=!wrap&&definition?.expand===false;
    const available=all[key]?.facts.nodes?.length>0;
    return {key,reason:collapsed?"已配置折叠":available?"":"暂无内部定义"};
  }
  function workflowTarget(ref,graphs={},selectDefault=false){
    const id=ref.root+":"+ref.path,target=graphs[id]?.architecture?.workflow,names=Object.keys(target?.entries||{});
    const entry=ref.entry||(selectDefault?(target?.default_entry||(names.length===1?names[0]:"")):"");
    return {id,entry,error:graphs[id]?.error||(selectDefault&&names.length>1&&!entry?"多入口且无默认值；请配置 workflow.entry":"")};
  }
  function workflowOptions(architecture,localPath,graphs={}){
    const actions=architecture.workflow_operations?.[JSON.stringify(localPath)]?.actions||[];
    const result=new Map();
    for(const action of actions){
      const refs=action.workflow?[action.workflow]:action.expected_workflows||[];
      for(const ref of refs){
        const {id,entry,error}=workflowTarget(ref,graphs,["call","invoke_sync"].includes(action.operation)),key=id+"|"+entry;
        result.set(key,{id,entry,workflow:ref,
          label:id+(entry?" · 入口 "+entry:"")+(action.expected_workflows?" · 预期交互":""),error});
      }
    }
    return [...result.values()];
  }

  function resourceView(body,kinds){
    const selected=new Set(kinds),resources=body.facts.nodes;
    const packages=new Set(resources.filter(r=>r.kind==="plugin_declaration").map(r=>r.resource_id));
    const nodes=resources.filter(r=>selected.has(r.kind)&&!(r.kind==="base_lib"&&r.owner?.kind==="plugin")&&!(r.kind==="plugin"&&packages.has(r.plugin_id)));
    const ids=new Set(nodes.map(r=>r.id));
    return {...body,facts:{nodes,edges:body.facts.edges.filter(e=>ids.has(e.from)&&ids.has(e.to))}};
  }
  function operationLabel(action){
    if(action.planned&&action.operation==="call")return "计划启动 workflow";
    if(action.operation==="call")return action.wait===true?"启动 workflow · 等待结束":"启动 workflow · 不等待结束";
    return ({invoke_sync:"同步调用 workflow · 当前调用返回",wait:"等待实例结束",send:"发送消息 · 不等待处理",receive:"接收消息 · 等待",kill:"停止实例 · 确认终态"})[action.operation]||action.operation;
  }
  function workflowOperation(actions){
    const operations=new Set(actions.map(a=>a.operation));
    const primary=[...operations].filter(op=>op!=="wait"),visible=primary.length?primary:[...operations];
    return visible.length===1?visible[0]:visible.length?"multiple":"";
  }
  function operationTitle(action){
    const name=({invoke_sync:"同步调用",call:action.wait?"启动并等待":"启动",kill:"停止",send:"发送",receive:"接收",wait:"等待结束"})[action.operation]||action.operation;
    return action.operation.toUpperCase()+" · "+name;
  }
  function nodeInfo(facts,architecture={}) {
    const nodeDefinition=architecture.node_definitions?.[facts.definition_id]||null;
    const nodeType=architecture.node_types?.[facts.node_type||nodeDefinition?.node_type]||null;
    const definition=facts.invokes&&!facts.link?architecture.nodeset_types?.[facts.invokes.target]||null:null;
    const resource=architecture.implementation_graph?.resources?.["node:"+facts.definition_id]||null;
    const definitionInfo=nodeDefinition?.info||nodeDefinition||{},contract=facts.contract||nodeDefinition?.contract||resource?.contract||{};
    const status=[facts.status,facts.invokes?.target_status,definition?.status].includes("planned")?"planned":facts.status||"implemented";
    return {call:facts,nodeDefinition,nodeType,definitionInfo,definition,resource,
      status,plannedBehavior:facts.planned_behavior??definition?.planned_behavior,
      expandable:Boolean(facts.preview_expandable),
      description:facts.role?.description||facts.description||facts.info?.description||definitionInfo.description||definition?.description||"",
      contract,config:nodeDefinition?.config||{schema:contract.params_schema||{},defaults:contract.params_defaults||{}}};
  }
  function edgeInfo(facts,nodes=[],architecture={},topology={}) {
    const source=nodes.find(n=>n.id===facts.from),target=nodes.find(n=>n.id===facts.to);
    const scheduled=facts.schedule===true,transfer=facts.transfer===true,hasRoles=typeof facts.schedule==="boolean";
    const classification=facts.dispatch;
    const hasCondition=Boolean(facts.when);
    const join=scheduled&&target?.join_policy==="all"&&(topology.incoming?.get(facts.to)?.size||0)>1;
    const kind=facts.relation?"relation":!scheduled&&transfer?"data":
      classification==="exclusive"?"conditional":classification==="possible"?"possible":classification==="parallel"||join?"parallel":
      scheduled&&hasCondition?"conditional":"flow";
    const dispatchLabel=({exclusive:"互斥分流",possible:"可能同时触发",parallel:"并发分发"})[classification]||"";
    const joinLabel=join?(topology.allEntries?"按入口等待有效分支汇合":"等待全部分支汇合"):"";
    const labels=[dispatchLabel,joinLabel].filter(Boolean);
    const transfers=transfer?facts.transfers.map(({provider,requirement})=>({
      provider:source.provides.find(port=>port.key===provider),
      requirement:target.requires.find(port=>port.type===requirement)
    })):[];
    const roleLabels=scheduled?["流程主线",...(transfer?["允许数据传递"]:[])]:transfer?["仅传递数据"]:[];
    const dataLines=transfers.slice(0,2).map(({provider,requirement})=>
      (provider.display_name||provider.key||provider.type)+" → "+(requirement.display_name||requirement.as||requirement.type)+" ["+provider.type+"]");
    if(transfers.length>2)dataLines.push("另有 "+(transfers.length-2)+" 项数据契约");
    const lines=[...(kind==="data"?["仅传递数据"]:labels),...(hasCondition?["条件："+facts.when]:[]),...(facts.relation?[facts.relation]:[]),...dataLines];
    return {facts,source,target,sourceInfo:source?nodeInfo(source,architecture):null,targetInfo:target?nodeInfo(target,architecture):null,
      hasRoles,roleLabels,scheduled,transfer,kind,hasCondition,transfers,lines,branchLines:[...(joinLabel?[joinLabel]:[]),...dataLines],
      label:kind==="data"?"仅传递数据":labels.length?labels.join(" · "):kind==="relation"?"资源 / workflow 关系":
        kind==="conditional"?"条件触发":"正常流程"};
  }
  function graphEdges(body,architecture={}) {
    const nodes=Array.isArray(body.nodes)?body.nodes:Object.values(body.nodes||{}),topology={incoming:new Map(),allEntries:Object.keys(body.entries||{}).length&&!body.selected_entry};
    const edges=body.edges||[];
    for(const edge of edges)if(edge.schedule===true){
      if(!topology.incoming.has(edge.to))topology.incoming.set(edge.to,new Set());topology.incoming.get(edge.to).add(edge.from);
    }
    const related=edges.map(()=>[]);
    for(const [left,right,kind] of body.dispatch_pairs||[]){
      related[left].push({edge:edges[right],kind});
      related[right].push({edge:edges[left],kind});
    }
    return edges.map((edge,index)=>({...edgeInfo(edge,nodes,architecture,topology),dispatchPeers:related[index]}));
  }
  function loadScript(url,catalog=null) {
    return new Promise((resolve,reject)=>{
      const script=document.createElement("script");script.previewRecords=catalog;
      script.src=url+(url.includes("?")?"&":"?")+"load="+Date.now()+Math.random();
      const finish=action=>{window.removeEventListener("error",failure);script.remove();action();};
      const failure=event=>{if(event.filename===script.src)finish(()=>reject(new Error(event.message)));};
      window.addEventListener("error",failure);script.onload=()=>finish(resolve);
      script.onerror=()=>finish(()=>reject(new Error("无法加载 "+url)));document.head.append(script);
    });
  }
  return {bodies,childExpansion,workflowTarget,workflowOptions,resourceView,operationLabel,workflowOperation,operationTitle,nodeInfo,edgeInfo,graphEdges,loadScript};
})();
