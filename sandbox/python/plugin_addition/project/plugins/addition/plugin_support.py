import sys

class Compiler:
    def __init__(self, label):
        self.label = label

    def after_compile(self, graph, compiled):
        print(f"Prepared addition workflow ({self.label})", file=sys.stderr)

class Runtime:
    def __init__(self, label):
        self.label = label

    def after_run(self, state, trace):
        print(f"Addition complete ({self.label})")

def compiler(context):
    return Compiler(context["config"]["label"])

def runtime(context):
    return Runtime(context["config"]["label"])
