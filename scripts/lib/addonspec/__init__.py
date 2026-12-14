"""The add-on manifest code the Hermes bootstraps run, mounted read-only at
/bootstrap/addonspec beside /bootstrap/addon_manifest.py, which imports it.

Standard library only, since it runs on the image's python3. Host-only add-on
code (compose_text, addon_view, addon_cli, addon_store) stays flat in
scripts/lib, and no module here imports it at module level.

    rules     constants: field sets, name rules, stack-owned values
    model     accessors over a parsed manifest; imports rules
    validate  manifest validation and addons/ loading; imports rules, model
    instances the instance store, key files, instance URLs and resolve_instance;
              imports rules, model, validate
    plans     the plans and cron fence the bootstraps read; imports all of the above
"""
