import assert from "node:assert/strict";
import test from "node:test";
import "../assets/js/restored-photos.js";

const { comparisonView, project } = globalThis.TwgsRestoredPhotos;
const near = (a, b) => assert.ok(Math.abs(a - b) < 1e-8, `${a} vs ${b}`);

test("a package, pin and pin 1 arrow move together without changing source coordinates", () => {
  const part = { photo_id: 2, refdes: "U36", x: 0.68, y: 0.45 };
  const pin = { ...part, x: 0.67, y: 0.40, pin_number: "1" };
  const source = {
    photoPositions: [
      { ...part, bbox_x1: 0.67, bbox_x2: 0.69, bbox_y1: 0.4, bbox_y2: 0.5 },
    ],
    photoPin1Positions: [{ ...pin, anchor: "arrow_90" }],
    photoPinPositions: [pin],
  };
  const original = structuredClone(source);
  const projected = project(source);
  assert.deepEqual(source, original);
  const [body] = projected.photoPositions;
  const [dot] = projected.photoPinPositions;
  const [arrow] = projected.photoPin1Positions;
  near(body.x, 0.68291);
  near(body.y, 0.4521);
  near(body.bbox_x1, dot.x);
  near(body.bbox_y1, dot.y);
  near(dot.x, arrow.x);
  near(dot.y, arrow.y);
  assert.equal(arrow.anchor, "arrow_90");
});

test("photo-specific registration also handles an unmeasured part", () => {
  const positions = [1, 2, 3, 4, 5].map((photo_id) => ({
    photo_id, refdes: "R9", x: 0.40, y: 0.25,
  }));
  const mapped = project({
    photoPositions: positions, photoPin1Positions: [], photoPinPositions: [],
  }).photoPositions;
  near(mapped[0].x, 0.409);
  near(mapped[1].y, 0.2795);
  near(mapped[2].y, 0.27575);
  assert.deepEqual(mapped.slice(3), positions.slice(3));
});

test("comparison keeps a nearby pin at its screen offset in either direction", () => {
  const body = { photo_id: 1, refdes: "U28", x: 0.79, y: 0.15 };
  const pin = { ...body, x: 0.75, y: 0.11, pin_number: "1" };
  const original = {
    photoPositions: [{ ...pin, photo_id: 2 }, body],
    photoPinPositions: [pin],
    photoPin1Positions: [],
  };
  const sets = { original, restored: project(original) };
  for (const source of ["original", "restored"]) {
    const [point] = sets[source].photoPinPositions;
    const width = 12600;
    const height = width * (source === "original" ? 1876 / 6447 : 724 / 2172);
    const view = comparisonView(1, source, sets, {
      width, height, x: (0.5 - point.x) * width + 15, y: (0.5 - point.y) * height - 23,
    });
    assert.equal(view.width, width);
    near(view.x, 15);
    near(view.y, -23);
    assert.equal(view.original, pin);
    assert.equal(view.restored, sets.restored.photoPinPositions[0]);
  }
});

test("comparison uses the normalized viewport center before marker data arrives", () => {
  const view = comparisonView(0, "restored", {}, { width: 4000, height: 1300, x: 600, y: -130 });
  near(view.original.x, 0.35);
  near(view.original.y, 0.6);
  assert.deepEqual(view.restored, view.original);
});
