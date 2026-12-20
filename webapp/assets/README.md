# Workbench assets

Edit the full-resolution cache-board JPEGs in `photos/`, the main-board JPEGs in
[`third-party`](../../third-party/reactivemicro/photos/) and the marker coordinates in
[`../data/catalog/`](../data/catalog/). Use the same image dimensions and orientation to keep
existing overlays aligned. See the [build instructions](../../README.md) to regenerate previews,
schematic layers, net overlays and footprints.

The browser shows the AI restorations in `photos/*.png` by default. Choose **Original
photograph** in Photos to inspect the calibrated JPEG. Store the PNGs in landscape
without an orientation tag, because some viewers ignore it. The viewer projects the
original marker coordinates onto the restored images using the per-view centers in
[restored-photos.js](js/restored-photos.js). These overlays are approximate. Use the
original photos and schematic to verify part numbers, pin positions and traces.
