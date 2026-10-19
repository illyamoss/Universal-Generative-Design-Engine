import * as THREE from "three";
import { RectAreaLightUniformsLib } from "three/addons/lights/RectAreaLightUniformsLib.js";
import { EffectComposer } from "three/addons/postprocessing/EffectComposer.js";
import { OutlinePass } from "three/addons/postprocessing/OutlinePass.js";
import { OutputPass } from "three/addons/postprocessing/OutputPass.js";
import { RenderPass } from "three/addons/postprocessing/RenderPass.js";
import { disposeObject } from "./scene";

export type Theme = "light" | "dark";

const palettes = {
  light: { background: 0xededed },
  dark: { background: 0x1a1a1a },
};

/** Give unstyled engine previews a neutral finish; authored GLB materials remain untouched. */
export function applyDefaultFinish(root: THREE.Object3D, color = "#718397"): void {
  const replaced = new Set<THREE.Material>();
  const finish = new THREE.MeshPhysicalMaterial({
    color,
    metalness: 0.18,
    roughness: 0.34,
    clearcoat: 0.16,
    clearcoatRoughness: 0.35,
  });
  let flatFinish: THREE.MeshPhysicalMaterial | undefined;
  root.traverse((node) => {
    if (!(node instanceof THREE.Mesh)) return;
    for (const material of Array.isArray(node.material) ? node.material : [node.material])
      replaced.add(material);
    if (node.geometry.hasAttribute("normal")) node.material = finish;
    else {
      flatFinish ??= finish.clone();
      flatFinish.flatShading = true;
      node.material = flatFinish;
    }
  });
  if (flatFinish && !root.getObjectsByProperty("material", finish).length) finish.dispose();
  const textures = new Set<THREE.Texture>();
  for (const material of replaced) {
    for (const value of Object.values(material))
      if (value instanceof THREE.Texture) textures.add(value);
    material.dispose();
  }
  for (const texture of textures) texture.dispose();
}

function studioEnvironment(): THREE.DataTexture {
  const canvas = document.createElement("canvas");
  canvas.width = 1024;
  canvas.height = 512;
  const context = canvas.getContext("2d");
  if (!context) throw new Error("Studio lighting could not be created");
  const gradient = context.createLinearGradient(0, 0, 0, 512);
  gradient.addColorStop(0, "#dfe6ef");
  gradient.addColorStop(0.45, "#919cab");
  gradient.addColorStop(1, "#343d4a");
  context.fillStyle = gradient;
  context.fillRect(0, 0, 1024, 512);
  for (const [x, width] of [
    [120, 100],
    [650, 180],
  ] as const) {
    context.fillStyle = "#ffffff";
    context.fillRect(x, 80, width, 190);
  }
  const pixels = context.getImageData(0, 0, 1024, 512).data;
  const data = new Float32Array(pixels.length);
  const color = new THREE.Color();
  for (let index = 0; index < pixels.length; index += 4) {
    color.setRGB(
      pixels[index]! / 255,
      pixels[index + 1]! / 255,
      pixels[index + 2]! / 255,
      THREE.SRGBColorSpace,
    );
    if (pixels[index] === 255) color.multiplyScalar(3);
    data.set([color.r, color.g, color.b, 1], index);
  }
  const texture = new THREE.DataTexture(data, 1024, 512, THREE.RGBAFormat, THREE.FloatType);
  texture.mapping = THREE.EquirectangularReflectionMapping;
  texture.flipY = true;
  texture.needsUpdate = true;
  return texture;
}

/** Owns preview lighting and derived stage geometry; never changes the design model. */
export class Studio {
  private readonly environment = studioEnvironment();
  private readonly key = new THREE.DirectionalLight(0xfff8f0, 2.2);
  private readonly softbox = new THREE.RectAreaLight(0xffffff, 1.8, 1, 1);
  private readonly fill = new THREE.HemisphereLight(0xe5edfa, 0x7a8492, 0.9);
  private readonly composer: EffectComposer;
  private readonly outline: OutlinePass;
  private floor: THREE.Mesh<THREE.PlaneGeometry, THREE.ShadowMaterial> | null = null;
  private diagonal = 1;
  private readonly center = new THREE.Vector3();
  private theme: Theme = "light";

  constructor(
    private readonly renderer: THREE.WebGLRenderer,
    private readonly scene: THREE.Scene,
    private readonly camera: THREE.PerspectiveCamera,
    indicator: HTMLElement,
  ) {
    indicator.textContent = "Studio preview";
    RectAreaLightUniformsLib.init();
    renderer.toneMapping = THREE.ACESFilmicToneMapping;
    renderer.toneMappingExposure = 1;
    renderer.shadowMap.enabled = true;
    renderer.shadowMap.type = THREE.VSMShadowMap;
    this.key.castShadow = true;
    this.key.shadow.mapSize.set(2048, 2048);
    this.key.shadow.bias = -0.00002;
    this.key.shadow.radius = 12;
    this.key.shadow.blurSamples = 16;
    this.scene.environment = this.environment;
    this.scene.environmentIntensity = 0.45;
    this.scene.environmentRotation.x = Math.PI / 2;
    this.scene.add(this.key, this.key.target, this.softbox, this.fill);
    this.composer = new EffectComposer(renderer);
    this.composer.addPass(new RenderPass(scene, camera));
    this.outline = new OutlinePass(new THREE.Vector2(1, 1), scene, camera);
    this.outline.edgeStrength = 3;
    this.outline.edgeThickness = 1.5;
    this.outline.pulsePeriod = 0;
    this.outline.visibleEdgeColor.set(0x3d7cad);
    this.outline.hiddenEdgeColor.set(0x8bb4d3);
    this.composer.addPass(this.outline);
    this.composer.addPass(new OutputPass());
    this.setTheme("light");
  }

  resize(width: number, height: number): void {
    this.composer.setSize(width, height);
  }

  highlight(object: THREE.Object3D | THREE.Object3D[] | null): void {
    this.outline.selectedObjects = Array.isArray(object) ? object : object ? [object] : [];
  }

  setTheme(theme: Theme): void {
    this.theme = theme;
    // Additive edges wash out on a pale floor; alpha blending retains their original hue.
    this.outline.overlayMaterial.blending =
      theme === "light" ? THREE.NormalBlending : THREE.AdditiveBlending;
    // Transparent output preserves the exact system-theme CSS background through
    // the tone-mapped postprocessing pipeline; lighting still affects the model.
    this.scene.background = null;
    this.renderer.setClearColor(0x000000, 0);
    this.scene.fog = new THREE.Fog(
      palettes[theme].background,
      this.diagonal * 6,
      this.diagonal * 24,
    );
    if (this.floor) this.floor.material.opacity = theme === "light" ? 0.12 : 0.22;
    this.cameraChanged();
  }

  stage(bounds: THREE.Box3, diagonal: number): void {
    if (this.floor) {
      this.floor.removeFromParent();
      disposeObject(this.floor);
    }
    this.diagonal = diagonal;
    const center = bounds.getCenter(this.center);
    this.floor = new THREE.Mesh(
      new THREE.PlaneGeometry(diagonal * 64, diagonal * 64),
      new THREE.ShadowMaterial({
        opacity: this.theme === "light" ? 0.12 : 0.22,
        depthWrite: false,
      }),
    );
    this.floor.name = "Preview stage";
    // Lower the presentation plane instead of translating authoritative geometry.
    this.floor.position.set(center.x, center.y, bounds.min.z - diagonal * 0.42);
    this.floor.receiveShadow = true;
    this.scene.add(this.floor);
    this.setTheme(this.theme);
    this.key.position.copy(center).add(new THREE.Vector3(-2, -3, 5).multiplyScalar(diagonal));
    this.key.target.position.copy(center);
    const shadow = this.key.shadow.camera;
    shadow.left = shadow.bottom = -diagonal * 3;
    shadow.right = shadow.top = diagonal * 3;
    shadow.near = diagonal * 0.01;
    shadow.far = diagonal * 12;
    shadow.updateProjectionMatrix();
    this.key.shadow.normalBias = diagonal * 0.001;
    this.softbox.position.copy(center).add(new THREE.Vector3(2, 1, 3).multiplyScalar(diagonal));
    this.softbox.width = diagonal * 3;
    this.softbox.height = diagonal * 2;
    this.softbox.lookAt(center);
  }

  cameraChanged(): void {
    if (!this.floor) return;
    const distance = this.camera.position.distanceTo(this.center);
    const extent = Math.max(this.diagonal * 64, distance * 16);
    this.floor.scale.setScalar(extent / (this.diagonal * 64));
    this.floor.position.x = this.camera.position.x;
    this.floor.position.y = this.camera.position.y;
    if (this.scene.fog instanceof THREE.Fog) {
      this.scene.fog.near = Math.max(this.diagonal * 6, distance * 2);
      this.scene.fog.far = Math.max(this.diagonal * 24, distance * 6);
    }
  }

  render(): void {
    this.composer.render();
  }

  dispose(): void {
    if (this.floor) disposeObject(this.floor);
    this.environment.dispose();
    this.scene.remove(this.key, this.key.target, this.softbox, this.fill);
    this.key.shadow.map?.dispose();
    this.outline.dispose();
    this.composer.dispose();
  }
}
