"""Business Node declarations discovered under project/root nodes/."""

def node(*, id: str, node_type: str, contract, source=None, link_adapter=False, async_dispatch="thread", **options):
    """Declare a class implementing run_pure; source enables delayed binding."""
    from vibeflow.targets.python.sdk.resources import _decorator
    options = {"id": id, "node_type": node_type, "contract": contract,
               "display_name": id, "description": id, "version": "1.0.0", **options}
    if link_adapter is not False:
        options["link_adapter"] = link_adapter
    attach = _decorator("node", options, source)
    if async_dispatch not in ("thread", "pool", "inline"):
        raise ValueError("async_dispatch must be thread, pool or inline")
    if source is not None:
        if async_dispatch != "thread":
            raise ValueError("declare async_dispatch on the actual Python implementation")
        return attach

    def declare(implementation):
        if link_adapter:
            for name in ("link_inputs", "link_outputs"):
                if not callable(getattr(implementation, name, None)):
                    raise TypeError(f"Node {id!r} must implement {name}")
        if async_dispatch != "thread":
            from inspect import iscoroutinefunction
            if iscoroutinefunction(implementation.run_pure):
                raise ValueError("async_dispatch applies only to synchronous run_pure")
            implementation.__vibeflow_async_dispatch__ = async_dispatch
        return attach(implementation)

    return declare
