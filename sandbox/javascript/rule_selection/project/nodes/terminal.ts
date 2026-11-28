import {defineNode} from "@vibeflow/plugin";
export const boundary = defineNode({"node_type":"selection.boundary",id:"selection.node", contract:{}, rulesets:[], run(){return {};}});
export const inheriting = defineNode({id:"selection.inheriting",node_type:"selection.boundary",contract:{},run(){return {};}});
