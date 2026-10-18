import { describe, expect, it, vi } from "vitest";
import * as THREE from "three";
import {
  disposeObject,
  loadPreviews,
  previewPartForIntersection,
  revisionHistory,
  revisionPreviews,
  workspaceRevision,
  XRayMode,
} from "./scene";

describe("revision identity and preview references", () => {
  it("accepts matching identity and every object reference", () => {
    expect(workspaceRevision({ workspace_id: "ws", main_revision: "rev" }, "ws")).toBe("rev");
    expect(
      revisionPreviews(
        {
          workspace_id: "ws",
          revision_id: "rev",
          document: {
            objects: [
              { id: "first", preview_artifact_id: "a" },
              { id: "second", preview_artifact_id: "b" },
            ],
          },
        },
        "ws",
        "rev",
      ),
    ).toEqual([
      { id: "first", label: "first", preview_artifact_id: "a" },
      { id: "second", label: "second", preview_artifact_id: "b" },
    ]);
  });

  it("rejects mismatched identity and malformed responses", () => {
    expect(() =>
      workspaceRevision({ workspace_id: "other", main_revision: "rev" }, "ws"),
    ).toThrow();
    for (const value of [null, {}, { workspace_id: "ws", main_revision: 42 }]) {
      expect(() => workspaceRevision(value, "ws")).toThrow();
    }
    for (const value of [
      null,
      { workspace_id: "other", revision_id: "rev", document: { objects: [] } },
      { workspace_id: "ws", revision_id: "old", document: { objects: [] } },
      { workspace_id: "ws", revision_id: "rev", document: { objects: [{ id: "a" }] } },
      {
        workspace_id: "ws",
        revision_id: "rev",
        document: {
          objects: [
            { id: "same", preview_artifact_id: "a" },
            { id: "same", preview_artifact_id: "b" },
          ],
        },
      },
    ])
      expect(() => revisionPreviews(value, "ws", "rev")).toThrow();
  });

  it("validates the full revision tree and its named pointer heads", () => {
    const value = {
      workspace_id: "ws",
      pointers: { main: "rev-3", alternate: "rev-4" },
      revisions: [
        { revision_id: "rev-1", parent_id: null, sequence: 1 },
        { revision_id: "rev-2", parent_id: "rev-1", sequence: 2 },
        { revision_id: "rev-3", parent_id: "rev-2", sequence: 3 },
        { revision_id: "rev-4", parent_id: "rev-1", sequence: 4 },
      ],
    };
    expect(revisionHistory(value, "ws")).toEqual(value);
    for (const malformed of [
      { ...value, workspace_id: "other" },
      { ...value, pointers: { main: "missing" } },
      { ...value, revisions: [...value.revisions, value.revisions[0]] },
      {
        ...value,
        revisions: [
          value.revisions[0],
          { revision_id: "orphan", parent_id: "missing", sequence: 2 },
        ],
      },
    ]) {
      expect(() => revisionHistory(malformed, "ws")).toThrow();
    }
  });
});

describe("complete scene ownership", () => {
  it("loads and identifies all requested objects", async () => {
    const load = vi.fn(() =>
      Promise.resolve(new THREE.Mesh(new THREE.BoxGeometry(), new THREE.MeshBasicMaterial())),
    );
    const group = await loadPreviews(
      [
        { id: "first", label: "First part", preview_artifact_id: "a" },
        { id: "second", label: "Second part", preview_artifact_id: "b" },
      ],
      load,
    );
    expect(load.mock.calls.length).toBe(2);
    expect(group.children.map((child) => child.name)).toEqual(["first", "second"]);
    expect(group.children.map((child) => child.userData.previewLabel)).toEqual([
      "First part",
      "Second part",
    ]);
    disposeObject(group);
  });

  it("disposes earlier objects if a later preview fails", async () => {
    const geometry = new THREE.BoxGeometry();
    const material = new THREE.MeshBasicMaterial();
    const geometryDispose = vi.spyOn(geometry, "dispose");
    const materialDispose = vi.spyOn(material, "dispose");
    const load = vi
      .fn<(id: string) => Promise<THREE.Object3D>>()
      .mockResolvedValueOnce(new THREE.Mesh(geometry, material))
      .mockRejectedValueOnce(new Error("missing second preview"));
    await expect(
      loadPreviews(
        [
          { id: "first", label: "First part", preview_artifact_id: "a" },
          { id: "second", label: "Second part", preview_artifact_id: "b" },
        ],
        load,
      ),
    ).rejects.toThrow("missing second preview");
    expect(geometryDispose).toHaveBeenCalledOnce();
    expect(materialDispose).toHaveBeenCalledOnce();
  });

  it("releases shared geometry, materials, and textures once", () => {
    const geometry = new THREE.BoxGeometry();
    const texture = new THREE.Texture();
    const material = new THREE.MeshStandardMaterial({ map: texture });
    const root = new THREE.Group();
    root.add(new THREE.Mesh(geometry, material), new THREE.Mesh(geometry, material));
    const geometryDispose = vi.spyOn(geometry, "dispose");
    const materialDispose = vi.spyOn(material, "dispose");
    const textureDispose = vi.spyOn(texture, "dispose");
    disposeObject(root);
    expect(root.children).toHaveLength(0);
    expect(geometryDispose).toHaveBeenCalledOnce();
    expect(materialDispose).toHaveBeenCalledOnce();
    expect(textureDispose).toHaveBeenCalledOnce();
  });
});

describe("preview interaction", () => {
  it("resolves a mesh hit to its object-level preview root", () => {
    const root = new THREE.Group();
    const part = new THREE.Group();
    const nested = new THREE.Group();
    const mesh = new THREE.Mesh(new THREE.BoxGeometry(), new THREE.MeshBasicMaterial());
    root.add(part);
    part.add(nested);
    nested.add(mesh);
    const hit = { distance: 0, point: new THREE.Vector3(), object: mesh };

    expect(previewPartForIntersection(hit, root)).toBe(part);
    expect(previewPartForIntersection(hit, new THREE.Group())).toBeNull();
    disposeObject(root);
  });

  it("restores authored materials when X-ray is disabled or the preview changes", () => {
    const original = new THREE.MeshPhysicalMaterial({ opacity: 0.8, color: "#315d9c" });
    const firstMesh = new THREE.Mesh(new THREE.BoxGeometry(), original);
    const first = new THREE.Group();
    first.add(firstMesh);
    const secondMaterial = new THREE.MeshStandardMaterial();
    const secondMesh = new THREE.Mesh(new THREE.SphereGeometry(), secondMaterial);
    const second = new THREE.Group();
    second.add(secondMesh);
    const xray = new XRayMode();

    xray.setRoot(first);
    xray.setEnabled(true);
    const translucent = firstMesh.material;
    expect(translucent).not.toBe(original);
    if (Array.isArray(translucent)) throw new Error("Expected one X-ray material");
    expect(translucent.transparent).toBe(true);
    expect(translucent.opacity).toBe(0.28);
    expect(translucent.depthWrite).toBe(false);

    xray.setRoot(second);
    expect(firstMesh.material).toBe(original);
    expect(original.color.getHexString()).toBe("315d9c");
    expect(secondMesh.material).not.toBe(secondMaterial);
    xray.setEnabled(false);
    expect(secondMesh.material).toBe(secondMaterial);
    xray.dispose();
    disposeObject(first);
    disposeObject(second);
  });
});
