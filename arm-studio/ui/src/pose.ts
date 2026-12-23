import type { MotionDetail, Pose } from "./api";

const JAW_MIN = -0.174533;
const JAW_MAX = 1.74533;

const URDF_NAMES: Record<string, string> = {
  shoulder_pan: "Rotation",
  shoulder_lift: "Pitch",
  elbow_flex: "Elbow",
  wrist_flex: "Wrist_Pitch",
  wrist_roll: "Wrist_Roll",
  gripper: "Jaw",
};

export const MIDDLE: Pose = {
  shoulder_pan: 0,
  shoulder_lift: 0,
  elbow_flex: 0,
  wrist_flex: 0,
  wrist_roll: 0,
  gripper: 50,
};

/** 馬達的角度（度、夾爪百分比）換成 3D 模型的關節角度（弧度）。 */
export function toUrdf(pose: Pose): Record<string, number> {
  const out: Record<string, number> = {};
  for (const [motor, value] of Object.entries(pose)) {
    out[URDF_NAMES[motor]] =
      motor === "gripper" ? JAW_MIN + (value / 100) * (JAW_MAX - JAW_MIN) : (value * Math.PI) / 180;
  }
  return out;
}

/** 動作在第 t 秒的姿勢，兩格之間線性內插。 */
export function poseAt(motion: MotionDetail, t: number): Pose {
  const { times, frames, motors } = motion;
  let i = 1;
  let high = times.length - 1;
  while (i < high) {
    const mid = (i + high) >> 1;
    if (times[mid] < t) i = mid + 1;
    else high = mid;
  }
  const span = times[i] - times[i - 1];
  const u = span > 0 ? Math.min(1, Math.max(0, (t - times[i - 1]) / span)) : 0;
  return Object.fromEntries(motors.map((m, k) => [m, frames[i - 1][k] + (frames[i][k] - frames[i - 1][k]) * u]));
}

export function clock(seconds: number): string {
  const s = Math.max(0, Math.round(seconds));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
}

/** 建議的訓練步數：資料大約看 7 遍（官方建議 5 到 10 遍）。 */
export function trainingSteps(totalFrames: number, batch = 8): number {
  return Math.max(1000, Math.round((totalFrames / batch) * 7 / 100) * 100);
}
