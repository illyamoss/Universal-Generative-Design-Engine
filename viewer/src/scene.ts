import * as THREE from "three";

export interface PreviewReference {
  id: string;
  preview_artifact_id: string;
}

function record(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function identifier(value: unknown): value is string {
  return typeof value === "string" && value.length > 0;
}

export function workspaceRevision(value: unknown, workspaceId: string): string {
  if (!record(value) || value.workspace_id !== workspaceId || !identifier(value.main_revision)) {
    throw new Error("Workspace response is invalid");
  }
  return value.main_revision;
}

export function revisionPreviews(
  value: unknown,
  workspaceId: string,
  revisionId: string,
): PreviewReference[] {
  if (
    !record(value) ||
    value.workspace_id !== workspaceId ||
    value.revision_id !== revisionId ||
    !record(value.document) ||
    !Array.isArray(value.document.objects) ||
    value.document.objects.length > 64
  ) {
    throw new Error("Revision response is invalid");
  }
  const seen = new Set<string>();
  return value.document.objects.map((item: unknown) => {
    if (
      !record(item) ||
      !identifier(item.id) ||
      !identifier(item.preview_artifact_id) ||
      seen.has(item.id)
    ) {
      throw new Error("Revision object references are invalid");
    }
    seen.add(item.id);
    return { id: item.id, preview_artifact_id: item.preview_artifact_id };
  });
}

export function disposeObject(root: THREE.Object3D): void {
  const geometries = new Set<THREE.BufferGeometry>();
  const materials = new Set<THREE.Material>();
  const textures = new Set<THREE.Texture>();
  root.traverse((node) => {
    if (node instanceof THREE.Mesh) {
      geometries.add(node.geometry);
      const nodeMaterials: THREE.Material[] = Array.isArray(node.material)
        ? node.material
        : [node.material];
      for (const material of nodeMaterials) materials.add(material);
    }
  });
  for (const material of materials) {
    const values: unknown[] = Object.values(material);
    for (const value of values) if (value instanceof THREE.Texture) textures.add(value);
    material.dispose();
  }
  for (const texture of textures) texture.dispose();
  for (const geometry of geometries) geometry.dispose();
  root.removeFromParent();
  root.clear();
}

export async function loadPreviews(
  objects: PreviewReference[],
  load: (artifactId: string) => Promise<THREE.Object3D>,
): Promise<THREE.Group> {
  if (objects.length === 0) throw new Error("This workspace has no geometry yet");
  const group = new THREE.Group();
  try {
    // Bound simultaneous native asset decoding and retain all-or-nothing scene replacement.
    for (const object of objects) {
      const preview = await load(object.preview_artifact_id);
      preview.name = object.id;
      group.add(preview);
    }
    return group;
  } catch (error) {
    disposeObject(group);
    throw error;
  }
}
