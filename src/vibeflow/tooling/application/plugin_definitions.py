"""Route trusted bootstrap to the Application owning the selected root."""
from vibeflow.tooling.application.project_targets import target_application


def load_plugin_definition(source, *, owner, workspace, node_command, loading_context=None):
    application = target_application(owner.project_target, "plugin_definitions")
    return application.load_plugin_definition(source, owner=owner, workspace=workspace, node_command=node_command, loading_context=loading_context)


def attach_plugin_definitions(catalog, definitions):
    from vibeflow.targets.shared.bindings import attach_native_bindings
    attach_native_bindings(catalog, (value for values in definitions.values() for value in values))
    for target, values in definitions.items():
        if target == "project":
            continue
        application = target_application(target, "plugin_definitions")
        attach = getattr(application, "attach_definitions", None)
        if attach is not None:
            attach(catalog, values)


def normalize_contributions(contribution, bindings, *, owner, workspace):
    application = target_application(owner.project_target, "plugin_definitions")
    normalize = getattr(application, "normalize_contributions", None)
    return normalize(contribution, bindings, owner=owner, workspace=workspace) if normalize else contribution


def load_builtin_definitions(target):
    if target == "project":
        from vibeflow.targets.shared.rule_support.plugin import project_plugin
        return (project_plugin(),)
    return target_application(target, "plugin_definitions").load_builtin_definitions()


def plugin_source_paths(definition, contribution, *, owner, workspace, package, node_command, syntax_cache=None):
    application = target_application(owner.project_target, "plugin_definitions")
    return application.plugin_source_paths(definition, contribution, owner=owner, workspace=workspace,
                                           package=package, node_command=node_command, syntax_cache=syntax_cache)
