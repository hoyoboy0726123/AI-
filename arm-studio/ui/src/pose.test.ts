import { expect, it } from "vitest";
import type { MotionDetail } from "./api";
import { clock, poseAt, toUrdf, trainingSteps } from "./pose";

it("converts degrees and gripper percent to URDF radians", () => {
  const u = toUrdf({ shoulder_pan: 90, gripper: 0 });
  expect(u.Rotation).toBeCloseTo(Math.PI / 2);
  expect(u.Jaw).toBeCloseTo(-0.1745, 3);
});

it("interpolates a motion and holds both ends", () => {
  const m = { times: [0, 1, 2], frames: [[0], [10], [30]], motors: ["shoulder_pan"] } as unknown as MotionDetail;
  expect(poseAt(m, -1).shoulder_pan).toBe(0);
  expect(poseAt(m, 0.5).shoulder_pan).toBe(5);
  expect(poseAt(m, 1.5).shoulder_pan).toBe(20);
  expect(poseAt(m, 9).shoulder_pan).toBe(30);
});

it("formats time and suggests training steps", () => {
  expect(clock(65.2)).toBe("1:05");
  expect(trainingSteps(30000)).toBe(26300);
  expect(trainingSteps(10)).toBe(1000);
});
