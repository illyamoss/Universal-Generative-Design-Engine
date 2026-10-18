import * as THREE from "three";

export interface PreviewReference {
  id: string;
  label: string;
  preview_artifact_id: string;
}

export interface RevisionNode {
  revision_id: string;
  parent_id: string | null;
  sequence: number;
}

export interface RevisionHistory {
  workspace_id: string;
  pointers: Record<string, string>;
  revisions: RevisionNode[];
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
    return {
      id: item.id,
      label: identifier(item.label) ? item.label : item.id,
      preview_artifact_id: item.preview_artifact_id,
    };
  });
}

export function revisionHistory(value: unknown, workspaceId: string): RevisionHistory {
  if (
    !record(value) ||
    value.workspace_id !== workspaceId ||
    !record(value.pointers) ||
    !identifier(value.pointers.main) ||
    !Array.isArray(value.revisions)
  ) {
    throw new Error("Revision history response is invalid");
  }
  const pointers: Record<string, string> = {};
  for (const [name, revisionId] of Object.entries(value.pointers)) {
    if (!identifier(name) || !identifier(revisionId)) {
      throw new Error("Revision pointers are invalid");
    }
    pointers[name] = revisionId;
  }
  const seen = new Set<string>();
  let previousSequence = 0;
  const revisions = value.revisions.map((item: unknown): RevisionNode => {
    if (
      !record(item) ||
      !identifier(item.revision_id) ||
      (item.parent_id !== null && (!identifier(item.parent_id) || !seen.has(item.parent_id))) ||
      typeof item.sequence !== "number" ||
      !Number.isSafeInteger(item.sequence) ||
      item.sequence <= previousSequence ||
      seen.has(item.revision_id)
    ) {
      throw new Error("Revision history entries are invalid");
    }
    previousSequence = item.sequence;
    seen.add(item.revision_id);
    return {
      revision_id: item.revision_id,
      parent_id: item.parent_id,
      sequence: item.sequence,
    };
  });
  if (
    revisions.length === 0 ||
    revisions.some((item) => item.parent_id && !seen.has(item.parent_id))
  ) {
    throw new Error("Revision history contains a missing parent");
  }
  if (Object.values(pointers).some((revisionId) => !seen.has(revisionId))) {
    throw new Error("Revision pointer targets an unknown revision");
  }
  return { workspace_id: workspaceId, pointers, revisions };
}

export function previewPartForIntersection(
  hit: THREE.Intersection,
  previewRoot: THREE.Object3D,
): THREE.Object3D | null {
  let part: THREE.Object3D = hit.object;
  while (part.parent && part.parent !== previewRoot) part = part.parent;
  return part.parent === previewRoot ? part : null;
}

/** Temporarily makes the current preview see-through while retaining its original materials. */
export class XRayMode {
  private root: THREE.Object3D | null = null;
  private enabled = false;
  private readonly originals = new Map<THREE.Mesh, THREE.Material | THREE.Material[]>();
  private readonly translucent = new Map<THREE.Mesh, THREE.Material | THREE.Material[]>();

  setRoot(root: THREE.Object3D | null): void {
    this.restoreMaterials();
    this.root = root;
    if (this.enabled) this.applyMaterials();
  }

  setEnabled(enabled: boolean): void {
    if (this.enabled === enabled) return;
    this.enabled = enabled;
    if (enabled) this.applyMaterials();
    else this.restoreMaterials();
  }

  get isEnabled(): boolean {
    return this.enabled;
  }

  dispose(): void {
    this.restoreMaterials();
    this.root = null;
    this.enabled = false;
  }

  private applyMaterials(): void {
    if (!this.root) return;
    this.root.traverse((node) => {
      if (!(node instanceof THREE.Mesh) || this.originals.has(node)) return;
      const original = node.material;
      const materials = Array.isArray(original) ? original : [original];
      const translucent = materials.map((material) => {
        const clone = material.clone();
        clone.transparent = true;
        clone.opacity = Math.min(clone.opacity, 0.28);
        clone.depthWrite = false;
        clone.needsUpdate = true;
        return clone;
      });
      this.originals.set(node, original);
      this.translucent.set(node, Array.isArray(original) ? translucent : translucent[0]!);
      node.material = this.translucent.get(node)!;
    });
  }

  private restoreMaterials(): void {
    for (const [mesh, original] of this.originals) {
      mesh.material = original;
      const translucent = this.translucent.get(mesh);
      for (const material of Array.isArray(translucent)
        ? translucent
        : translucent
          ? [translucent]
          : [])
        material.dispose();
    }
    this.originals.clear();
    this.translucent.clear();
  }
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
      preview.userData.previewLabel = object.label;
      group.add(preview);
    }
    return group;
  } catch (error) {
    disposeObject(group);
    throw error;
  }
}
