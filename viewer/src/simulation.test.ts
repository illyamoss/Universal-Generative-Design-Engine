import { describe, expect, it } from "vitest";
import { Vector3 } from "three";
import { interpolatePose, parseSurface, poseMatrix } from "./simulation";

describe("simulation boundaries", () => {
  const surface = {
    coordinate_unit: "m",
    positions: [0, 0, 0, 0.02, 0, 0, 0, 0.01, 0],
    triangles: [0, 1, 2],
    fields: { NDTEMP: { components: 1, values: [300, 310, 320] } },
  };
  it("preserves SI coordinates and field values", () => {
    expect(parseSurface(surface).fields.NDTEMP?.values).toEqual([300, 310, 320]);
  });
  it("rejects mismatched topology, units and incomplete fields", () => {
    expect(() => parseSurface({ ...surface, coordinate_unit: "mm" })).toThrow();
    expect(() => parseSurface({ ...surface, triangles: [0, 1, 8] })).toThrow();
    expect(() =>
      parseSurface({ ...surface, fields: { P: { components: 1, values: [1] } } }),
    ).toThrow();
  });
  it("converts native millimeter translations and preserves rotation", () => {
    const matrix = poseMatrix([
      [0, -1, 0, 20],
      [1, 0, 0, 30],
      [0, 0, 1, 5],
    ]);
    const position = new Vector3(0.01, 0, 0).applyMatrix4(matrix);
    expect(position.x).toBeCloseTo(0.02);
    expect(position.y).toBeCloseTo(0.04);
    expect(position.z).toBeCloseTo(0.005);
    expect(() => poseMatrix([[0, 0, 0, NaN]])).toThrow();
    const middle = interpolatePose(
      [
        [1, 0, 0, 0],
        [0, 1, 0, 0],
        [0, 0, 1, 0],
      ],
      [
        [0, -1, 0, 20],
        [1, 0, 0, 0],
        [0, 0, 1, 0],
      ],
      0.5,
    );
    const halfway = new Vector3(0.01, 0, 0).applyMatrix4(middle);
    expect(halfway.x).toBeCloseTo(0.01 + 0.01 / Math.sqrt(2));
    expect(halfway.y).toBeCloseTo(0.01 / Math.sqrt(2));
  });
});
