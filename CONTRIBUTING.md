# Contributing

Corrections to the board data are as welcome as code. For a small fix, open a
pull request. For a larger change, please open an issue first so we can agree
on the approach.

## Report a problem

Use the **Wrong board data** form for a connection, label or marker that does
not match the card, and say how you checked it. Use **Software problem** for the
build, server, viewers, API or MCP tools. Report security problems
[privately](SECURITY.md).

## Make a change

1. Set up the project with the [quick start](README.md#quick-start).
2. Find the right source in [How the Workbench is built](README.md#how-the-workbench-is-built).
   [Editing the board model](docs/editing.md) covers the schematic, catalog and
   photo markers. Generated files stay out of Git.
3. Add or update a test when you change behavior.
4. Run `make check`. Add `make lint` if you changed the web interface and
   `make lint-python` if you changed Python code. If you changed a viewer, also
   run `make browser`. It needs a Chromium-family browser.

The web interface must keep working in Chrome 49 and Firefox 52 on Windows XP. After any
change to it, also run `make browser` with `TWGS_OLD_BROWSER=chrome49` and with
`TWGS_OLD_BROWSER=firefox52`. See [Old browsers](docs/editing.md#old-browsers).
[AGENTS.md](AGENTS.md) holds the same rules for AI agents.

GitHub runs all of these on every pull request, including `make browser` with both simulated
old browsers. It also builds and starts the Docker image and scans the Git history for secrets
with [gitleaks](https://github.com/gitleaks/gitleaks). Once a month it checks the outside links.
Run `python3 tools/check_links.py` to check them yourself.

Please follow the [code of conduct](CODE_OF_CONDUCT.md).

Dependency updates need matching license records, or `make check` fails. This
includes Dependabot pull requests. Follow
[Credits and dependency updates](docs/editing.md#credits-and-dependency-updates).

## Versions

The Workbench has one version number, `__version__` in [webapp/\_\_init\_\_.py](webapp/__init__.py).
**About / Imprint**, the REST API and the MCP server show it. Raise it in the pull request that prepares
a release, and describe the changes in the [changelog](CHANGELOG.md):

- **1.0.1** for corrections to the board data, the program or the manual
- **1.1.0** for new functions
- **2.0.0** if something that worked before stops working, such as a REST API address,
  an MCP tool or a supported browser

After the merge, tag the commit on `main` with the same number, for example `v1.0.0`.

## Keep these out of the repository

- Manuals, datasheets, ROM images, GAL files and the original schematic PDF.
  Link to the publisher or to [ReActiveMicro](https://wiki.reactivemicro.com/TransWarp_GS).
- Repair logs, captures and measurements from an individual card.
- Photos or drawings you do not have permission to share.

## Licensing

By contributing code, you agree to license it under the [MIT license](LICENSE).
The photographs, schematic and KiCad footprints in [third-party](third-party/README.md)
keep their own terms. Put material from someone else there and record its source,
license and any changes you made.
