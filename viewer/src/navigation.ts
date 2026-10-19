import { OrbitControls } from "three/addons/controls/OrbitControls.js";

/** Map pixel-based trackpad gestures onto OrbitControls' public keyboard channel. */
export function trackpadNavigation(canvas: HTMLCanvasElement, controls: OrbitControls): () => void {
  const commands = document.createElement("div");
  controls.listenToKeyEvents(commands);
  const wheel = (event: WheelEvent): void => {
    // Browsers expose two-finger scrolling as pixel wheel events and pinching as
    // Ctrl+wheel. Line/page wheel events keep conventional mouse-wheel zoom.
    if (
      event.deltaMode !== WheelEvent.DOM_DELTA_PIXEL ||
      event.ctrlKey ||
      event.altKey ||
      !controls.enabled
    )
      return;
    event.preventDefault();
    event.stopImmediatePropagation();
    const rotateSpeed = controls.keyRotateSpeed;
    const panSpeed = controls.keyPanSpeed;
    try {
      for (const [delta, positive, negative] of [
        [event.deltaX, controls.keys.LEFT, controls.keys.RIGHT],
        [event.deltaY, controls.keys.UP, controls.keys.BOTTOM],
      ] as const) {
        if (!delta) continue;
        controls.keyRotateSpeed = Math.abs(delta) * controls.rotateSpeed;
        controls.keyPanSpeed = Math.abs(delta) * controls.panSpeed;
        commands.dispatchEvent(
          new KeyboardEvent("keydown", {
            code: delta > 0 ? positive : negative,
            ctrlKey: !event.shiftKey,
            cancelable: true,
          }),
        );
      }
    } finally {
      controls.keyRotateSpeed = rotateSpeed;
      controls.keyPanSpeed = panSpeed;
    }
  };
  canvas.addEventListener("wheel", wheel, { capture: true, passive: false });
  return () => {
    canvas.removeEventListener("wheel", wheel, true);
    controls.stopListenToKeyEvents();
  };
}
