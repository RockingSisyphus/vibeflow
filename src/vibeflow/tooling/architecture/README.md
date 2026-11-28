<!-- vibeflow-directory-purpose -->
# Architecture facts and documents

This package owns the common workflow projection, project index, resource implementation relationships, document serialization/checking and workflow relation projection. It consumes operation-local inventory and prepared Target facts; it does not discover or execute business implementations, evaluate Rules, compile graphs or launch workflows.

Target presentation adapters provide declarations, source locations, prepared graph access and resource facts. `workflow.py` assembles their common graph and Nodeset records. `project.py` joins inventory with registered architecture documents and effective node references. `documents.py` owns JSONC and explicit freshness checks. The preview exporter projects saved project documents and publishes snapshots; browser rendering stays in `tools/workflow-viewer`.

`graph_facts.py` projects resolved edges and execution locks for the exported documents and diagrams. The topology summary reads just the nodes and their direct connections.

The project overview lists only immediate project directories and their purposes. Each registered root separately lists workflow filenames, relative paths, descriptions, entries and architecture documents; ordinary root subdirectories are not recursively catalogued in this document. Inventory discovery and resource usage still keep the scope required for governance.

Known planned coordination calls retain declaration/configuration intent as `planned` operation facts, without evaluating Rules or granting runtime permissions. Core supplies their call identities and inherited configuration scopes.
