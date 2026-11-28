// Local coordination client for Node.js and browser hosts. No lifecycle owner.
export class WorkflowCoordinationError extends Error {
  constructor(code, message) { super(message); this.code = code; }
}

export function defaultEntryName(descriptor) {
  const names = Object.keys(descriptor?.entries || {});
  return descriptor?.default_entry || (names.length === 1 ? names[0] : undefined);
}

export function portable(value) {
  const visit = item => {
    if(typeof item === "number" && (!Number.isFinite(item) || Number.isInteger(item) && !Number.isSafeInteger(item)))
      throw new TypeError("message numbers must be finite and cross-language safe; encode large integers as strings");
    if(item && typeof item === "object") {
      if(!Array.isArray(item) && Object.getPrototypeOf(item)!==Object.prototype && Object.getPrototypeOf(item)!==null)
        throw new TypeError("message values must be ordinary JSON");
      for(const child of Object.values(item))visit(child);
    } else if(!["string","number","boolean"].includes(typeof item) && item!==null)
      throw new TypeError("message values must be ordinary JSON");
  };
  visit(value);
  return JSON.parse(JSON.stringify(value));
}

export function errorRecord(error, ancestors = new Set()) {
  const result = {code:error?.code || error?.name || 'Error', message:String(error)};
  if (ancestors.has(error)) return {...result, recursive:true};
  const next = new Set(ancestors); next.add(error);
  if (error?.workflowCalls) result.workflow_calls = error.workflowCalls;
  if (error?.cause) result.cause = errorRecord(error.cause, next);
  const executionErrors = [...(Array.isArray(error?.errors) ? error.errors : []), ...(error?.executionErrors || [])];
  if (executionErrors.length) result.errors = executionErrors.map(item => errorRecord(item, next));
  if (error?.cleanupErrors) result.cleanup_errors = error.cleanupErrors.map(item => errorRecord(item, next));
  return result;
}
function mergeCleanupError(primary, cleanup) {
  if (primary == null) return cleanup;
  const record = typeof primary === 'object' && !Array.isArray(primary) ? primary : {cause:primary};
  return {...record, cleanup_errors:[...(record.cleanup_errors || []), cleanup]};
}

export class WorkflowClient {
  static async open(url, {id=null, workflow=null, onStop=null, entry}={}) {
    const client = new WorkflowClient(url);
    const pid = globalThis.process?.pid;
    const registered = await client.request("register", {id, workflow, stop_supported:Boolean(onStop),
      ...(entry === undefined ? {} : {entry}),
      ...(typeof pid === "number" ? {pid} : {})});
    client.id=registered.id;client.inputs=registered.inputs;client.entry=registered.entry;client.workflow=registered.workflow;
    if(onStop)client.watching=client.watch(onStop);
    return client;
  }
  constructor(url) {
    this.url=url.replace(/\/$/,"");this.pending=Promise.resolve();this.errors=[];
    this.closed=false;this.controller=new AbortController();
  }
  async request(operation, value, signal) {
    signal?.throwIfAborted();
    // Only the readiness poll is cancellable. A take must return the message
    // if the service has already transferred it to this client.
    const response=await fetch(this.url+"/"+operation,{method:"POST",
      headers:{"Content-Type":"application/json"},body:JSON.stringify(portable(value)),
      signal: operation === "receive" ? undefined : signal});
    const result=await response.json();
    if(result.error)throw new WorkflowCoordinationError(result.error.code,result.error.message);
    return result.value;
  }
  async watch(stop) {
    try {
      while(!this.closed) {
        const state=await this.request("control",{id:this.id},this.controller.signal);
        if(state.stop){await stop();return;}
        if(state.ended)return;
      }
    } catch(error) { if(!this.closed)this.errors.push(error); }
  }
  send(id, port, payload) {
    if(this.closed||this.finishing)throw new WorkflowCoordinationError("VF_INSTANCE_ENDED",this.id);
    const value=portable({id,sender:this.id,port,payload});
    this.pending=this.pending.then(()=>this.request("send",value)).catch(error=>{this.errors.push(error);});
  }
  async flush() {await this.pending;if(this.errors.length)throw this.errors[0];}
  async poll(operation, id, {port,timeout,signal}={}) {
    const deadline=timeout==null?Infinity:Date.now()+timeout*1000;
    while(true) {
      signal?.throwIfAborted();
      if(this.closed)throw new WorkflowCoordinationError("VF_INSTANCE_ENDED",this.id);
      const value={id,poll:Math.max(0,Math.min(.25,(deadline-Date.now())/1000))};if(port!==undefined)value.port=port;
      const result=await this.request(operation,value,signal);
      if(!result.pending)return result;
      if(Date.now()>=deadline)throw new WorkflowCoordinationError("VF_WAIT_TIMEOUT",id);
    }
  }
  async call(workflow, {launch,inputs={},timeout,signal}={}) {
    workflow={...workflow,root:workflow?.root||this.workflow?.root||""};
    const launched=await this.request("call",{sender:this.id,workflow,launch,inputs},signal);
    return this.poll("ready",launched.id,{timeout,signal});
  }
  wait(id, options={}) {return this.poll("wait",id,options);}
  async receive(port="default", {timeout,signal}={}) {
    const deadline = timeout == null ? Infinity : Date.now() + timeout * 1000;
    while (true) {
      if (timeout !== 0) {
        await this.poll("receive_ready", this.id, {port, timeout: Math.max(0, deadline - Date.now()) / 1000, signal});
      }
      if (this.closed) throw new WorkflowCoordinationError("VF_INSTANCE_ENDED", this.id);
      const result = await this.request("receive", {id:this.id, port}, signal);
      if (!result.pending) return result;
      signal?.throwIfAborted();
      if (Date.now() >= deadline) throw new WorkflowCoordinationError("VF_WAIT_TIMEOUT", this.id);
    }
  }
  async kill(id, options={}) {await this.request("kill",{id,...(options.workflow?{workflow:{...options.workflow,root:options.workflow.root||this.workflow?.root||""}}:{})},options.signal);return this.wait(id,options);}
  session() {
    return {
      call:(request,context={})=>this.call(request.workflow,{...request,signal:context.signal}),
      wait:(request,context={})=>this.wait(request.id,{...request,signal:context.signal}),
      send:request=>{this.send(request.id,request.port||"default",request.payload);return null;},
      receive:(request,context={})=>this.receive(request.port||"default",{...request,signal:context.signal}),
      kill:(request,context={})=>this.kill(request.id,{...request,signal:context.signal}),
    };
  }
  finish(options={}) {
    if(!this.finishing)this.finishing=this.complete(options);
    return this.finishing;
  }
  async complete({state="succeeded",outputs=null,error=null}={}) {
    if(this.closed)return;
    try {
      let deliveryError;
      try {await this.flush();}catch(failure){deliveryError=failure;state="failed";
        error=mergeCleanupError(error,{...errorRecord(failure),code:failure.code||"VF_DELIVERY_FAILED"});}
      let payload={id:this.id,state,outputs,error};
      try {payload=portable(payload);}
      catch(failure){deliveryError ||= failure;payload={id:this.id,state:"failed",outputs:null,
        error:mergeCleanupError(error,{code:"VF_RESULT_NOT_JSON",message:String(failure)})};}
      const result=await this.request("complete",payload);
      if(deliveryError)throw deliveryError;
      return result;
    } finally {this.closed=true;this.controller.abort();}
  }
}
