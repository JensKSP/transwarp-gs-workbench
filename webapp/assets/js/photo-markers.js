(function attachTwgsPhotoMarkers(root) {
  "use strict";

  function text(value) {
    return value == null ? "" : String(value);
  }

  function numberOrNull(value) {
    if (value === null || value === undefined || text(value).trim() === "") return null;
    const number = Number(value);
    return Number.isFinite(number) ? number : null;
  }

  function positiveNumberOrNull(value) {
    const number = numberOrNull(value);
    return number !== null && number > 0 ? number : null;
  }

  function clamp(value, min, max) {
    return Math.max(min, Math.min(max, value));
  }

  function assetWidth(options = {}) {
    return (
      positiveNumberOrNull(options.assetWidth) ||
      positiveNumberOrNull(options.width) ||
      positiveNumberOrNull(options.asset?.width) ||
      positiveNumberOrNull(options.asset?.width_px) ||
      positiveNumberOrNull(options.position?.width_px) ||
      0
    );
  }

  function assetHeight(options = {}) {
    return (
      positiveNumberOrNull(options.assetHeight) ||
      positiveNumberOrNull(options.height) ||
      positiveNumberOrNull(options.asset?.height) ||
      positiveNumberOrNull(options.asset?.height_px) ||
      positiveNumberOrNull(options.position?.height_px) ||
      0
    );
  }

  function coordinateToPixels(value, limit) {
    const number = numberOrNull(value);
    const extent = positiveNumberOrNull(limit);
    if (number === null || extent === null) return null;
    return Math.abs(number) <= 1 ? number * extent : number;
  }

  function derivedPhotoHitboxSize(refdes, category = "") {
    const normalizedCategory = text(category);
    const normalizedRefdes = text(refdes);
    if (normalizedCategory === "connector") return { width: 420, height: 180 };
    if (normalizedCategory === "ic") return { width: 280, height: 170 };
    if (normalizedCategory === "oscillator") return { width: 180, height: 115 };
    if (normalizedCategory === "transistor") return { width: 130, height: 105 };
    if (normalizedCategory === "diode") return { width: 120, height: 75 };
    if (normalizedCategory === "resistor") return { width: 110, height: 65 };
    if (normalizedCategory === "capacitor") return { width: 120, height: 80 };
    if (normalizedCategory === "trace_cut") return { width: 70, height: 70 };
    if (/^U\d+/i.test(normalizedRefdes)) return { width: 280, height: 170 };
    if (/^R\d+/i.test(normalizedRefdes)) return { width: 110, height: 65 };
    if (/^C\d+/i.test(normalizedRefdes)) return { width: 120, height: 80 };
    return { width: 120, height: 85 };
  }

  function photoHitboxForPosition(position, options = {}) {
    const row = position || {};
    const savedRaw = ["bbox_x1", "bbox_y1", "bbox_x2", "bbox_y2"].map((key) => row[key]);
    const hasSavedBox = savedRaw.every(
      (value) => value !== null && value !== undefined && text(value).trim() !== ""
    );
    const saved = savedRaw.map((value) => Number(value));
    if (hasSavedBox && saved.every(Number.isFinite)) {
      return {
        x1: Math.min(saved[0], saved[2]),
        y1: Math.min(saved[1], saved[3]),
        x2: Math.max(saved[0], saved[2]),
        y2: Math.max(saved[1], saved[3]),
        derived: false,
      };
    }

    const centerX = numberOrNull(row.x);
    const centerY = numberOrNull(row.y);
    const width = assetWidth({ ...options, position: row });
    const height = assetHeight({ ...options, position: row });
    if (centerX === null || centerY === null || width <= 0 || height <= 0) return null;

    const component = options.component || {};
    const category = text(row.category || component.category);
    const size = derivedPhotoHitboxSize(row.refdes, category);
    const halfWidth = size.width / width / 2;
    const halfHeight = size.height / height / 2;
    return {
      x1: Math.max(0, centerX - halfWidth),
      y1: Math.max(0, centerY - halfHeight),
      x2: Math.min(1, centerX + halfWidth),
      y2: Math.min(1, centerY + halfHeight),
      derived: true,
    };
  }

  function photoBoxToViewerRect(box, viewport = {}) {
    if (!box) return null;
    const stageWidth = positiveNumberOrNull(viewport.stageWidth);
    const stageHeight = positiveNumberOrNull(viewport.stageHeight);
    const imageWidth = positiveNumberOrNull(viewport.imageWidth);
    const imageHeight = positiveNumberOrNull(viewport.imageHeight);
    const scale = positiveNumberOrNull(viewport.scale) || 1;
    if (stageWidth === null || stageHeight === null || imageWidth === null || imageHeight === null)
      return null;
    const renderedWidth = imageWidth * scale;
    const renderedHeight = imageHeight * scale;
    const offsetX = numberOrNull(viewport.x) || 0;
    const offsetY = numberOrNull(viewport.y) || 0;
    return {
      left: stageWidth / 2 + offsetX + (box.x1 - 0.5) * renderedWidth,
      top: stageHeight / 2 + offsetY + (box.y1 - 0.5) * renderedHeight,
      width: Math.max(1, (box.x2 - box.x1) * renderedWidth),
      height: Math.max(1, (box.y2 - box.y1) * renderedHeight),
    };
  }

  function photoBoxToAssetRect(box, asset = {}) {
    const width = assetWidth({ asset });
    const height = assetHeight({ asset });
    if (!box || width <= 0 || height <= 0) return null;
    return {
      left: box.x1 * width,
      top: box.y1 * height,
      width: Math.max(1, (box.x2 - box.x1) * width),
      height: Math.max(1, (box.y2 - box.y1) * height),
    };
  }

  function markerRadius(width, height) {
    return Math.min(6, Math.max(2, Math.min(width, height) * 0.08));
  }

  function applyPhotoComponentMarkerRect(marker, rect) {
    if (!marker || !rect) return false;
    const radius = markerRadius(rect.width, rect.height);
    marker.style.left = `${rect.left}px`;
    marker.style.top = `${rect.top}px`;
    marker.style.setProperty("--photo-marker-width", `${rect.width}px`);
    marker.style.setProperty("--photo-marker-height", `${rect.height}px`);
    marker.style.setProperty("--photo-marker-radius", `${radius}px`);
    return true;
  }

  function photoComponentMarkerSpec(position, options = {}) {
    const box = photoHitboxForPosition(position, options);
    if (!box) return null;
    const rect = options.viewport
      ? photoBoxToViewerRect(box, options.viewport)
      : photoBoxToAssetRect(box, options.asset || position);
    if (!rect) return null;
    return {
      kind: "component",
      refdes: text(position?.refdes),
      box,
      rect,
      className: options.selected ? "photo-marker selected" : "photo-marker other",
    };
  }

  function applyPhotoComponentMarkerGeometry(marker, position, options = {}) {
    const spec = photoComponentMarkerSpec(position, options);
    if (!spec) return false;
    marker.className = spec.className;
    if (spec.refdes) marker.dataset.refdes = spec.refdes;
    return applyPhotoComponentMarkerRect(marker, spec.rect);
  }

  function pin1ArrowRotation(anchor) {
    const match = /^arrow_(0|90|180|270)$/.exec(text(anchor));
    return match ? Number(match[1]) : 0;
  }

  function rotatePhotoMarkerPoint(point, degrees) {
    const radians = (degrees * Math.PI) / 180;
    const cos = Math.cos(radians);
    const sin = Math.sin(radians);
    return {
      x: point.x * cos - point.y * sin,
      y: point.x * sin + point.y * cos,
    };
  }

  function pin1ArrowStyle(anchor) {
    const rotation = pin1ArrowRotation(anchor);
    const baseLabel = { x: 32, y: -26 };
    const label = rotatePhotoMarkerPoint(baseLabel, rotation);
    const labelDistance = Math.hypot(label.x, label.y) || 1;
    const vector = {
      x: label.x / labelDistance,
      y: label.y / labelDistance,
    };
    const targetGap = 6;
    const arrowLength = 24;
    const start = {
      x: vector.x * (targetGap + arrowLength),
      y: vector.y * (targetGap + arrowLength),
    };
    const tip = {
      x: vector.x * targetGap,
      y: vector.y * targetGap,
    };
    const angle = (Math.atan2(-vector.y, -vector.x) * 180) / Math.PI;
    return {
      "--pin1-arrow-start-x": `${start.x}px`,
      "--pin1-arrow-start-y": `${start.y}px`,
      "--pin1-arrow-tip-x": `${tip.x}px`,
      "--pin1-arrow-tip-y": `${tip.y}px`,
      "--pin1-arrow-length": `${arrowLength}px`,
      "--pin1-arrow-angle": `${angle}deg`,
      "--pin1-label-x": `${label.x}px`,
      "--pin1-label-y": `${label.y}px`,
    };
  }

  function applyStyleProperties(element, properties) {
    Object.entries(properties || {}).forEach(([key, value]) => {
      element.style.setProperty(key, value);
    });
  }

  function applyPin1ArrowGeometry(marker, anchor) {
    if (!marker) return;
    applyStyleProperties(marker, pin1ArrowStyle(anchor));
  }

  function photoCropBounds(boxes, asset = {}, options = {}) {
    const width = assetWidth({ asset });
    const height = assetHeight({ asset });
    if (!boxes.length || width <= 0 || height <= 0) {
      return { x1: 0, y1: 0, x2: width || 1, y2: height || 1 };
    }
    const padding = positiveNumberOrNull(options.paddingPx) || 26;
    const minWidth = positiveNumberOrNull(options.minWidthPx) || 190;
    const minHeight = positiveNumberOrNull(options.minHeightPx) || 130;
    let x1 = Infinity;
    let y1 = Infinity;
    let x2 = -Infinity;
    let y2 = -Infinity;
    boxes.forEach((box) => {
      x1 = Math.min(x1, box.x1 * width - padding);
      y1 = Math.min(y1, box.y1 * height - padding);
      x2 = Math.max(x2, box.x2 * width + padding);
      y2 = Math.max(y2, box.y2 * height + padding);
    });
    if (x2 - x1 < minWidth) {
      const center = (x1 + x2) / 2;
      x1 = center - minWidth / 2;
      x2 = center + minWidth / 2;
    }
    if (y2 - y1 < minHeight) {
      const center = (y1 + y2) / 2;
      y1 = center - minHeight / 2;
      y2 = center + minHeight / 2;
    }
    return {
      x1: clamp(x1, 0, width),
      y1: clamp(y1, 0, height),
      x2: clamp(x2, 0, width),
      y2: clamp(y2, 0, height),
    };
  }

  function fitCropSurface(crop, surface, bounds, asset = {}) {
    const width = assetWidth({ asset });
    const height = assetHeight({ asset });
    if (!crop || !surface || width <= 0 || height <= 0) return;
    const rect = crop.getBoundingClientRect();
    if (!rect.width || !rect.height) return;
    const cropWidth = Math.max(1, bounds.x2 - bounds.x1);
    const cropHeight = Math.max(1, bounds.y2 - bounds.y1);
    const scale = Math.max(rect.width / cropWidth, rect.height / cropHeight);
    const x = (rect.width - cropWidth * scale) / 2 - bounds.x1 * scale;
    const y = (rect.height - cropHeight * scale) / 2 - bounds.y1 * scale;
    surface.style.setProperty("--twgs-photo-width", `${width}px`);
    surface.style.setProperty("--twgs-photo-height", `${height}px`);
    surface.style.transform = `translate(${x}px, ${y}px) scale(${scale})`;
  }

  function createPhotoCrop(asset, markerSpecs = [], options = {}) {
    const crop = document.createElement("div");
    crop.className = "twgs-photo-crop";
    const surface = document.createElement("div");
    surface.className = "twgs-photo-crop-surface";
    crop.appendChild(surface);

    const width = assetWidth({ asset });
    const height = assetHeight({ asset });
    surface.style.setProperty("--twgs-photo-width", `${width}px`);
    surface.style.setProperty("--twgs-photo-height", `${height}px`);

    const image = document.createElement("img");
    image.className = "twgs-photo-crop-image";
    image.alt = text(asset.title || asset.view_name || "Board photo");
    image.src = text(asset.url);
    surface.appendChild(image);

    const boxes = [];
    markerSpecs.forEach((spec) => {
      if (!spec || spec.kind === "component") {
        const position = spec?.position || spec;
        const markerSpec = photoComponentMarkerSpec(position, {
          asset,
          component: spec?.component,
          selected: spec?.selected !== false,
        });
        if (!markerSpec) return;
        boxes.push(markerSpec.box);
        const marker = document.createElement("div");
        marker.className = markerSpec.className;
        marker.title = text(spec?.title || `${markerSpec.refdes} body`);
        if (markerSpec.refdes) marker.dataset.refdes = markerSpec.refdes;
        applyPhotoComponentMarkerRect(marker, markerSpec.rect);
        surface.appendChild(marker);
        return;
      }
      if (spec.kind === "pin1") {
        const x = coordinateToPixels(spec.position?.x ?? spec.x, width);
        const y = coordinateToPixels(spec.position?.y ?? spec.y, height);
        if (x === null || y === null) return;
        const marker = document.createElement("div");
        marker.className = "photo-pin1-marker selected";
        marker.title = text(spec.title || "Pin 1");
        marker.style.left = `${x}px`;
        marker.style.top = `${y}px`;
        applyPin1ArrowGeometry(marker, spec.position?.anchor ?? spec.anchor);
        marker.innerHTML =
          '<span class="pin1-label">1</span><span class="pin1-arrow-line"></span><span class="pin1-arrow-head"></span>';
        surface.appendChild(marker);
      }
    });

    const bounds = photoCropBounds(boxes, asset, options);
    const resize = () => fitCropSurface(crop, surface, bounds, asset);
    if (typeof ResizeObserver !== "undefined") {
      const observer = new ResizeObserver(resize);
      observer.observe(crop);
      crop.twgsPhotoMarkerResizeObserver = observer;
    }
    requestAnimationFrame(resize);
    image.addEventListener("load", resize, { once: true });
    return crop;
  }

  const api = {
    coordinateToPixels,
    derivedPhotoHitboxSize,
    photoHitboxForPosition,
    photoBoxToViewerRect,
    photoBoxToAssetRect,
    photoComponentMarkerSpec,
    applyPhotoComponentMarkerRect,
    applyPhotoComponentMarkerGeometry,
    pin1ArrowRotation,
    rotatePhotoMarkerPoint,
    pin1ArrowStyle,
    applyPin1ArrowGeometry,
    photoCropBounds,
    fitCropSurface,
    createPhotoCrop,
  };

  root.TwgsPhotoMarkers = api;
  if (typeof module !== "undefined" && module.exports) module.exports = api;
})(typeof globalThis !== "undefined" ? globalThis : window);
