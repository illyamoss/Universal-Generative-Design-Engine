import { describe, expect, it, vi } from "vitest";
import * as THREE from "three";
import { disposeObject, loadPreviews, revisionPreviews, workspaceRevision } from "./scene";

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
      { id: "first", preview_artifact_id: "a" },
      { id: "second", preview_artifact_id: "b" },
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
});

describe("complete scene ownership", () => {
  it("loads and identifies all requested objects", async () => {
    const load = vi.fn(() =>
      Promise.resolve(new THREE.Mesh(new THREE.BoxGeometry(), new THREE.MeshBasicMaterial())),
    );
    const group = await loadPreviews(
      [
        { id: "first", preview_artifact_id: "a" },
        { id: "second", preview_artifact_id: "b" },
      ],
      load,
    );
    expect(load.mock.calls.length).toBe(2);
    expect(group.children.map((child) => child.name)).toEqual(["first", "second"]);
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
          { id: "first", preview_artifact_id: "a" },
          { id: "second", preview_artifact_id: "b" },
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
