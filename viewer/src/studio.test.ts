import { describe, expect, it } from "vitest";
import * as THREE from "three";
import { applyDefaultFinish } from "./studio";

describe("default engineering finish", () => {
  it("lights missing-normal meshes with flat shading while preserving smooth normals and geometry", () => {
    const root = new THREE.Group();
    const flat = new THREE.Mesh(new THREE.BoxGeometry(2, 3, 4));
    flat.geometry.deleteAttribute("normal");
    const smooth = new THREE.Mesh(new THREE.SphereGeometry(1));
    root.add(flat, smooth);
    const before = new THREE.Box3().setFromObject(root);
    const normals = smooth.geometry.getAttribute("normal");
    applyDefaultFinish(root);
    if (
      !(flat.material instanceof THREE.MeshPhysicalMaterial) ||
      !(smooth.material instanceof THREE.MeshPhysicalMaterial)
    )
      throw new Error("Expected physical preview materials");
    expect(flat.material.flatShading).toBe(true);
    expect(smooth.material.flatShading).toBe(false);
    expect(smooth.geometry.getAttribute("normal")).toBe(normals);
    expect(new THREE.Box3().setFromObject(root).equals(before)).toBe(true);
  });
});
