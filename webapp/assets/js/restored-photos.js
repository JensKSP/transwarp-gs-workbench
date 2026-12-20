// Display calibration for the five AI reconstructions. The source JPEG coordinates
// remain the reference for the API, clickers, schematic and original-photo mode.
(function (root) {
  "use strict";

  // Normalized centers in the displayed landscape PNGs, keyed by photo_id and refdes.
  const centers = {
    1: {
      CB_C1: [0.355, 0.452],
      CB_C2: [0.355, 0.647],
      CB_C3: [0.509, 0.552],
      CB_C4: [0.658, 0.452],
      CB_C5: [0.658, 0.647],
      CR1: [0.278, 0.145],
      DATA: [0.43554, 0.64641],
      J1: [0.398, 0.15],
      J2: [0.85, 0.403],
      J5: [0.323, 0.837],
      ROM: [0.58241, 0.64641],
      TAG1: [0.43554, 0.45028],
      TAG2: [0.58241, 0.45028],
      U1: [0.05295, 0.30387],
      U2: [0.0907, 0.30387],
      U3: [0.13674, 0.30387],
      U4: [0.18508, 0.30387],
      U5: [0.21961, 0.30387],
      U6: [0.07459, 0.47238],
      U7: [0.12339, 0.47238],
      U8: [0.18278, 0.47238],
      U9: [0.07459, 0.63674],
      U10: [0.12339, 0.63674],
      U11: [0.18278, 0.63674],
      U12: [0.07459, 0.79972],
      U13: [0.12339, 0.79972],
      U14: [0.17127, 0.79972],
      U15: [0.28131, 0.39779],
      U19: [0.30709, 0.65884],
      U22: [0.53821, 0.23895],
      U23: [0.57413, 0.23895],
      U24: [0.61142, 0.23619],
      U25: [0.65101, 0.23619],
      U26: [0.68923, 0.23619],
      U27: [0.72606, 0.23619],
      U28: [0.80249, 0.20442],
      U29: [0.80249, 0.30939],
      U30: [0.87799, 0.18785],
      U31: [0.87799, 0.29834],
      U32: [0.91483, 0.18785],
      U33: [0.91483, 0.29834],
      U34: [0.95856, 0.18508],
      U37: [0.73527, 0.49586],
      U38: [0.81768, 0.49724],
      U39: [0.93416, 0.49724],
      U40: [0.73527, 0.64088],
      U41: [0.81768, 0.60635],
      U42: [0.93416, 0.60635],
      U43: [0.81768, 0.71685],
      U44: [0.93416, 0.71685],
    },
    2: {
      CR1: [0.285, 0.148],
      J1: [0.406, 0.15],
      J2: [0.85, 0.4],
      J3: [0.523, 0.451],
      J4: [0.523, 0.629],
      J5: [0.33, 0.838],
      J6: [0.523, 0.813],
      R5: [0.558, 0.317],
      U1: [0.05322, 0.3042],
      U2: [0.09132, 0.3042],
      U3: [0.13669, 0.3042],
      U4: [0.18431, 0.3042],
      U5: [0.21961, 0.3042],
      U6: [0.07115, 0.46387],
      U7: [0.12381, 0.46387],
      U8: [0.18207, 0.46387],
      U9: [0.07115, 0.63529],
      U10: [0.12381, 0.63529],
      U11: [0.18207, 0.63529],
      U12: [0.07115, 0.79832],
      U13: [0.12381, 0.79832],
      U14: [0.17255, 0.79832],
      U15: [0.28235, 0.39832],
      U16: [0.36751, 0.32101],
      U17: [0.41625, 0.32101],
      U18: [0.41625, 0.51261],
      U19: [0.30868, 0.65882],
      U20: [0.35574, 0.65882],
      U21: [0.41625, 0.65882],
      U22: [0.53838, 0.23697],
      U23: [0.57479, 0.23697],
      U24: [0.61232, 0.23697],
      U25: [0.65154, 0.23697],
      U26: [0.69076, 0.23697],
      U27: [0.72605, 0.23697],
      U28: [0.80224, 0.20504],
      U29: [0.80224, 0.30756],
      U30: [0.88123, 0.18487],
      U31: [0.88123, 0.29748],
      U32: [0.91877, 0.18487],
      U33: [0.91877, 0.29748],
      U34: [0.96022, 0.18487],
      U35: [0.63978, 0.4521],
      U36: [0.68291, 0.4521],
      U37: [0.73557, 0.49748],
      U38: [0.81905, 0.49748],
      U39: [0.93782, 0.49748],
      U40: [0.73557, 0.63866],
      U41: [0.81905, 0.6084],
      U42: [0.93782, 0.6084],
      U43: [0.81905, 0.72269],
      U44: [0.93782, 0.72269],
      U64: [0.65546, 0.66387],
    },
    3: {
      J1: [0.605, 0.142],
      J5: [0.679, 0.845],
      U45: [0.95641, 0.30256],
      U46: [0.9188, 0.30256],
      U47: [0.87009, 0.30256],
      U48: [0.82308, 0.30256],
      U49: [0.93761, 0.47692],
      U50: [0.88547, 0.47692],
      U51: [0.93761, 0.63846],
      U52: [0.88547, 0.63846],
      U53: [0.93761, 0.79231],
      U54: [0.88547, 0.79231],
      U55: [0.64359, 0.32308],
      U56: [0.59231, 0.32308],
      U57: [0.70342, 0.67179],
      U58: [0.65043, 0.67179],
      U59: [0.59316, 0.67179],
      U60: [0.12222, 0.17436],
      U61: [0.08376, 0.17436],
      U62: [0.12222, 0.3],
      U63: [0.08376, 0.3],
    },
    4: {
      CB_C1: [0.048, 0.271],
      CB_C2: [0.048, 0.572],
      CB_C3: [0.491, 0.423],
      CB_C4: [0.937, 0.271],
      CB_C5: [0.937, 0.572],
      DATA: [0.27, 0.575],
      ROM: [0.71, 0.575],
      TAG1: [0.27, 0.275],
      TAG2: [0.71, 0.275],
    },
    5: {
      H1: [0.485, 0.294],
      H2: [0.485, 0.563],
      H3: [0.485, 0.842],
    },
  };

  // Vertical scale and left/top margins for parts without a measured center.
  const framing = {
    1: [0.911, 0.009, 0.067],
    2: [0.89, 0, 0.057],
    3: [0.899, 0, 0.051],
    4: [1, 0, 0],
    5: [1, 0, 0],
  };

  function project(source) {
    // All points on a package must move together, including its body and pin 1.
    const offsets = new Map();
    const key = (row) => row.photo_id + ":" + row.refdes;
    for (const body of source.photoPositions) {
      const center = centers[body.photo_id]?.[body.refdes];
      if (!center) continue;
      const [scale] = framing[body.photo_id];
      offsets.set(key(body), [center[0] - body.x, center[1] - body.y * scale]);
    }

    function transform(row) {
      const frame = framing[row.photo_id];
      if (!frame) return row;
      const [scale, left, top] = frame;
      const [dx, dy] = offsets.get(key(row)) || [left, top];
      const result = { ...row, x: row.x + dx, y: row.y * scale + dy };
      if (row.bbox_x1 != null) {
        result.bbox_x1 = row.bbox_x1 + dx;
        result.bbox_x2 = row.bbox_x2 + dx;
        result.bbox_y1 = row.bbox_y1 * scale + dy;
        result.bbox_y2 = row.bbox_y2 * scale + dy;
      }
      return result;
    }

    return {
      photoPositions: source.photoPositions.map(transform),
      photoPin1Positions: source.photoPin1Positions.map(transform),
      photoPinPositions: source.photoPinPositions.map(transform),
    };
  }

  // The JPEG and PNG have different margins. Keep the closest package or
  // pin at its screen offset from the middle, independent of the selection.
  function comparisonView(photoId, source, sets, { width, height, x, y }) {
    const center = { x: 0.5 - x / width, y: 0.5 - y / height };
    const view = { width, x: 0, y: 0, original: center, restored: center };
    let nearest = Infinity;
    for (const key of ["photoPositions", "photoPinPositions"]) {
      // project() preserves the row order, including repeated pin numbers.
      sets[source]?.[key].forEach((point, index) => {
        if (Number(point.photo_id) !== photoId) return;
        const offsetX = x + (point.x - 0.5) * width;
        const offsetY = y + (point.y - 0.5) * height;
        const distance = Math.hypot(offsetX, offsetY);
        if (distance >= nearest) return;
        nearest = distance;
        view.x = offsetX;
        view.y = offsetY;
        view.original = sets.original[key][index];
        view.restored = sets.restored[key][index];
      });
    }
    return view;
  }

  root.TwgsRestoredPhotos = { project, comparisonView };
})(globalThis);
