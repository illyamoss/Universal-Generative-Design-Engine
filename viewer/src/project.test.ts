import { describe, expect, it } from "vitest";
import { parseModelTree } from "./project";

describe("canonical project tree", () => {
  const group = {
    id: "frame",
    name: "Frame",
    kind: "assembly",
    parent_id: null,
    definition_id: null,
    path: ["Frame"],
    appearance: null,
  };
  const arm = {
    id: "arm",
    name: "Front arm",
    kind: "part",
    parent_id: "frame",
    definition_id: null,
    path: ["Frame", "Front arm"],
    appearance: { color: "#445566" },
  };
  it("retains part identity, name, hierarchy and explicit appearance", () => {
    expect(
      parseModelTree({ workspace_id: "ws", revision_id: "rev", nodes: [group, arm] }, "ws", "rev"),
    ).toEqual([group, arm]);
  });
  it("rejects foreign revisions, cycles, duplicate IDs and malformed appearance", () => {
    const wrap = (nodes: unknown[]) => ({ workspace_id: "ws", revision_id: "rev", nodes });
    for (const value of [
      wrap([group, { ...arm, parent_id: "missing" }]),
      wrap([{ ...group, parent_id: "frame" }]),
      wrap([arm, arm]),
      wrap([group, { ...arm, appearance: { color: "invalid" } }]),
      { ...wrap([group]), revision_id: "old" },
    ]) {
      expect(() => parseModelTree(value, "ws", "rev")).toThrow();
    }
  });
});
