from vibeflow.targets.python.sdk import node

@node(id="selection.node", contract={}, rulesets=[], node_type="selection.boundary")
class Boundary:
    def run_pure(self, inputs, params):
        return {}


@node(id="selection.inheriting", node_type="selection.boundary", contract={})
class InheritingBoundary(Boundary):
    pass
