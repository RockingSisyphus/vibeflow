from vibeflow.targets.python.sdk import node
from ..base_lib.helper import calculate
@node(node_type='vibeflow.type.terminal', id="layout.start", contract={})
class Start:
    def run_pure(self, inputs, params):
        return {}
@node(node_type='vibeflow.type.terminal', id="layout.end", contract={})
class End:
    def run_pure(self, inputs, params):
        return {}
@node(node_type='vibeflow.type.process', id="layout.step", base_libs=["layout.helper"],
      contract={"provides":[{"key":"result", "type":"number", "display_name":"Result"}],
                "output_semantics":{"result":["The calculated fixture value."]}},
      presentation={"fill":"#d6eaff", "stroke":"#425a78", "text":"#172b45", "shape":"rounded"})
class Step:
    def run_pure(self, inputs, params):
        return {"result": calculate(1)}
@node(node_type='vibeflow.type.process', id="layout.step_right", base_libs=["layout.helper"],
      contract={"provides":[{"key":"right_result", "type":"number", "display_name":"Right result"}],
                "output_semantics":{"right_result":["A separately named calculated fixture value."]}},
      presentation={"fill":"#d6eaff", "stroke":"#425a78", "text":"#172b45", "shape":"rounded"})
class Right:
    def run_pure(self, inputs, params):
        return {"right_result": calculate(2)}
