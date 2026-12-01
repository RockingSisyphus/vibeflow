"""Business Node declarations discovered under project/root nodes/."""

def node(*, id: str, node_type: str, contract, source=None, link_adapter=False, **options):
    """Declare a class implementing run_pure; source enables delayed binding."""
    from vibeflow.targets.python.sdk.resources import _decorator
    options = {"id": id, "node_type": node_type, "contract": contract,
               "display_name": id, "description": id, "version": "1.0.0", **options}
    if link_adapter is not False:
        options["link_adapter"] = link_adapter
    attach = _decorator("node", options, source)
    if source is not None or not link_adapter:
        return attach

    def attach_link(implementation):
        for name in ("link_inputs", "link_outputs"):
            if not callable(getattr(implementation, name, None)):
                raise TypeError(f"Node {id!r} must implement {name}")
        return attach(implementation)

    return attach_link
