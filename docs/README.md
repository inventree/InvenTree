# InvenTree Documentation

[![Documentation Status](https://readthedocs.org/projects/inventree/badge/?version=latest)](https://inventree.readthedocs.io/en/latest/?badge=latest)

This repository hosts the [official documentation](https://docs.inventree.org/) for [InvenTree](https://github.com/inventree/inventree), an open source inventory management system.

## Prerequisites

InvenTree uses [Zensical](https://zensical.org/) to convert [Markdown](https://zensical.org/docs/authoring/markdown/) format `.md` files into HTML suitable for viewing in a web browser. The site configuration is in `docs/mkdocs.yml` (Zensical reads the mkdocs configuration format).

!!! info "Prerequisites"
    To build and serve this documentation locally (e.g. for development), you will need:

    * Python 3 installed on your system.
    * An existing InvenTree installation containing the virtual environment that was created during installation.

    These instructions assume you followed the [InvenTree bare metal installation instructions](./docs/start/install.md), so you'll have an `inventree` user, a home directory at `/home/inventree`, the InvenTree source code cloned from [GitHub](https://github.com/inventree/inventree) into `/home/inventree/src`, and a virtual environment at `/home/inventree/env`.  If you installed InvenTree some other way, this might vary, and you'll have to adjust these instructions accordingly.

!!! warning "Your InvenTree install will be updated!"
    Some of the commands that follow will make changes to your install, for example, by running any pending database migrations.  There's a small risk this may cause issues with your existing installation.  If you can't risk this, consider setting up a separate InvenTree installation specifically for documentation development.

## Building the documentation locally

To build the documentation locally, run these commands as the `inventree` user:

```bash
cd /home/inventree
source env/bin/activate
```

!!! info "(env) prefix"
    The shell prompt should now display the `(env)` prefix, showing that you are operating within the context of the python virtual environment

You can now install the additional packages needed to build the documentation:

```bash
cd src
pip install --require-hashes -r docs/requirements.txt
```

## Schema generation

Building the documentation requires extracting the API schema (and settings definitions) from the source code. The API reference pages in `docs/docs/api/schema/` are generated from this schema and are not tracked in git.

!!! tip
    This command is only required when building the documentation for the first time, or when changes have been made to the API schema.

```bash
invoke build-docs
```

You will see output similar to this (truncated for brevity):
```
Running InvenTree database migrations...
Exporting definitions...
Exporting settings definition to '/home/inventree/src/docs/generated/inventree_settings.json'...
Exported InvenTree settings definitions to '/home/inventree/src/docs/generated/inventree_settings.json'
Exported InvenTree tag definitions to '/home/inventree/src/docs/generated/inventree_tags.yml'
Exported InvenTree filter definitions to '/home/inventree/src/docs/generated/inventree_filters.yml'
Exported InvenTree report context definitions to '/home/inventree/src/docs/generated/inventree_report_context.json'
Exporting definitions complete
Exporting schema file to '/home/inventree/src/docs/generated/schema.yml'

Schema export completed: /home/inventree/src/docs/generated/schema.yml
Documentation build complete, but zensical build not requested
```

To generate the schema files *and* build the static HTML site (in `docs/site/`), including the post-build checks that all settings are documented, run:

```bash
invoke build-docs --build
```

## Viewing the documentation

Generate the HTML files from the markdown source files, and start the zensical webpage server:

```bash
zensical serve -a localhost:8080 -f docs/mkdocs.yml
```

You can then point your web browser at http://localhost:8080/

Alternatively, you can use the `invoke` command:

```bash
invoke dev.docs-server
```

If you need to, use the `-a` option after `zensical serve` or `invoke` to set the address and port.  Run `invoke dev.docs-server --help` for details.

### Source File Links

Links to source files (via the `sourcefile` and `sourcedir` macros) are checked against the `master` branch on GitHub. A local build therefore fails if the documentation links to a file which only exists on your branch. To skip the GitHub check (files must still exist in your local checkout), set the `INVENTREE_DOCS_SKIP_LINK_CHECK` environment variable, or use the `--skip-link-check` option:

```bash
INVENTREE_DOCS_SKIP_LINK_CHECK=true zensical serve -a localhost:8080 -f docs/mkdocs.yml
invoke dev.docs-server --skip-link-check
invoke build-docs --build --skip-link-check
```

## Editing the Documentation Files

Once the server is running, it will monitor the documentation files for changes, and regenerate the HTML pages as required.  Refresh your web browser to see the changes.

### Admonitions

"Admonition" blocks can be added to the documentation source as follows:
```
!!! info "This is the admonition block title"
    This is the admonition block content
```

Refer to the [reference documentation](https://squidfunk.github.io/mkdocs-material/reference/admonitions/) to customize the admonition block to the use-case (eg. warning, missing, info, etc.).

### Internal Links

Links to internal documentation pages **must** use relative pathing, otherwise the link will be broken by the readthedocs URL formatting.

Also, linking to an internal page must use the `.md` suffix!

For example, to link to the page `/part/views` from `/stock/stocktake`, the link must be formed as follows:

```
Click [here](../part/views.md)
```

*Formatting the link as follows:*

```
Click [here](/part/views)
```

*will result in a broken link.*

### Images

Images are served from the `./docs/assets/images` folder and can be added as follows:

```
{{ image("image_name.png", base="subfolder", title="Image title") }}
```

See the `image` macro in `./docs/main.py` for more information.

### Icons

Icons can be rendered (using the [tabler icon set](https://tabler.io/icons)) as follows:

```
{{ icon("brand-github", color="red")}}
```

See the `icon` macro in `./docs/main.py` for more information.

### Invoke Commands

Commands which use the `invoke` tool **must** be added with one of the macros below, rather than typed out directly. The macros check the command against `tasks.py`, and the documentation build fails if the task (or any of its options) does not exist. The command is only checked, not executed.

To display a single command, use the `invoke` macro within a code block or inline code. The installation method can be provided as the second argument, to add the required prefix:

| Macro | Output |
| --- | --- |
| `{{ invoke("backup") }}` | `invoke backup` |
| `{{ invoke("backup", "docker") }}` | `docker compose run --rm inventree-server invoke backup` |
| `{{ invoke("backup", "installer") }}` | `sudo inventree run invoke backup` |

To display a set of tabs, showing the command for each installation method (Docker, Package Installer and Bare Metal), use the `invoke_tabs` macro. It must be placed on its own line - not indented, and not within a code block or inline code:

```
{{ invoke_tabs("backup") }}
```

If any of the tabs require additional information, write out the tabs in full, and use the `invoke` macro for the command within each tab.

See the `invoke` and `invoke_tabs` macros in `./docs/main.py` for more information.

### Global variables

Refer to the [reference documentation](https://squidfunk.github.io/mkdocs-material/reference/variables/#using-custom-variables) to find out how to add global variables to the documentation site.

Global variables should be added in the `# Global Variables` section of the `mkdocs.yml` configuration file.

## Credits

This documentation is built with [Zensical](https://zensical.org/), from the team behind [Material for MkDocs](https://github.com/squidfunk/mkdocs-material)
