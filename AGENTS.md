# Instructions for AI agents

Read [Contributing](CONTRIBUTING.md) first. These are the rules that are easy to miss.

## Windows XP is a requirement

The Workbench must work in **Chrome 49** and **Firefox 52**, the last versions for Windows XP.
Technicians use it on an old computer beside the Apple IIgs. This applies to every change of
the web interface, including small ones:

- A change that breaks one of the two browsers is not finished, even if it works in a current one.
- Do not drop these browsers, raise the minimum versions or remove the code for them to make
  a change easier. Ask the owner first.
- Keep every view usable on a screen of 1024 × 600.

Read [Old browsers](docs/editing.md#old-browsers) before you change `webapp/index.html`,
`webapp/assets/js/` or `webapp/assets/css/`. In short:

- Write `index.html`, `photo-markers.js`, `restored-photos.js` and `photo-markers.css` for
  current browsers. `make old-browsers` converts them. Never edit `webapp/assets/old-browsers/`.
- A new script or stylesheet reaches old browsers only if you add it to the conversion in
  `webapp/build_old_browsers.mjs`.
- The conversion replaces syntax, not browser functions. Add a function that Chrome 49 or
  Firefox 52 lacks to `webapp/assets/js/old-browsers.js`, and write that file in ES5.
- Set `display` in the same CSS rule as `gap` or `grid-template-columns`.
- Do not load libraries, fonts or styles from other servers.

The server runs on a current computer, so Python code does not need to support Windows XP.

## Python is enough to run it

`make dev` must work with Python alone. Node.js is only for tests, linters and the files for
old browsers.

## Before you call a change finished

Run `make check`. After a change to the web interface, also run:

```sh
make lint
make old-browsers
node --test webapp/tests/*.test.mjs
make browser
make browser TWGS_OLD_BROWSER=chrome49
make browser TWGS_OLD_BROWSER=firefox52
```

The last two are a simulation and miss errors of the real browser engines. GitHub runs the same
commands, so a green pull request does not show either that the real browsers work. Say in the
pull request which checks you ran and whether you tried the real browsers. Windows XP itself has
not been tested yet, so do not claim that it has.

## Version

`webapp/__init__.py` holds the only version number. See [Versions](CONTRIBUTING.md#versions).
