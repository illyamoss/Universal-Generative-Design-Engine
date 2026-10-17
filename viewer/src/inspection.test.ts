import { describe, expect, it } from "vitest";
import * as THREE from "three";
import { setObjectVisibility } from "./inspection";

describe("inspection object controls", () => {
  it("isolates the selected object and restores shared material transparency", () => {
    const model = new THREE.Group();
    const material = new THREE.MeshStandardMaterial();
    const first = new THREE.Mesh(new THREE.BoxGeometry(), material);
    first.name = "first";
    const second = new THREE.Mesh(new THREE.BoxGeometry(), material);
    second.name = "second";
    model.add(first, second);
    setObjectVisibility(model, "second", true, 0.4);
    expect(first.visible).toBe(false);
    expect(second.visible).toBe(true);
    expect(material.opacity).toBe(0.4);
    expect(material.transparent).toBe(true);
    setObjectVisibility(model, "", false, 1);
    expect(first.visible).toBe(true);
    expect(second.visible).toBe(true);
    expect(material.opacity).toBe(1);
    expect(material.transparent).toBe(false);
    expect(material.depthWrite).toBe(true);
    first.geometry.dispose();
    second.geometry.dispose();
    material.dispose();
  });
});
