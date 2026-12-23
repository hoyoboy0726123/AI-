import { useRef, useSyncExternalStore } from "react";

export type Role = "follower" | "leader";
export type Pose = Record<string, number>;
export type Mode =
  | "off"
  | "idle"
  | "holding"
  | "calibrating"
  | "teleop"
  | "recording"
  | "playing"
  | "jog";

export interface LiveState {
  mode: Mode;
  phase: string;
  virtual: boolean;
  torque: boolean;
  notice: { level: "info" | "good" | "warn" | "danger"; text: string } | null;
  pose: Partial<Record<Role, Pose>>;
  telemetry: Partial<Record<Role, Record<string, { voltage: number; temperature: number }>>>;
  arms: Partial<Record<Role, { calibrated: boolean }>>;
  recording?: { source: "hand" | "leader"; seconds: number };
  playing?: { id: string; name: string; loop: number; loops: number; progress: number };
  calibration?: { role: Role; progress: Record<string, number> };
  connecting: boolean;
  lelab: string | null;
  problems: string[];
  danger: string | null;
  guessed: boolean;
  boards: Partial<Record<Role, { port: string; voltage: number | null; config: string }>>;
  /** 畫面和程式之間的連線還在不在（前端自己加的）。 */
  online: boolean;
}

export interface Joint {
  id: string;
  name: string;
  min: number;
  max: number;
}

export interface MotionInfo {
  id: string;
  name: string;
  created: number;
  source: "hand" | "leader";
  duration: number;
}

export interface MotionDetail extends MotionInfo {
  times: number[];
  frames: number[][];
  motors: string[];
}

export const MOVING: Mode[] = ["teleop", "recording", "playing", "jog"];

export const JOINTS: Joint[] = [
  { id: "shoulder_pan", name: "底座旋轉", min: -110, max: 110 },
  { id: "shoulder_lift", name: "大臂", min: -100, max: 100 },
  { id: "elbow_flex", name: "手肘", min: -100, max: 90 },
  { id: "wrist_flex", name: "手腕上下", min: -95, max: 95 },
  { id: "wrist_roll", name: "手腕旋轉", min: -160, max: 160 },
  { id: "gripper", name: "夾爪", min: 0, max: 100 },
];

/** 呼叫後端。失敗時丟出的訊息已經是可以直接給使用者看的中文。 */
export async function call<T = LiveState>(path: string, body?: unknown, method?: string): Promise<T> {
  let response: Response;
  try {
    response = await fetch(path, {
      method: method ?? (body === undefined ? "GET" : "POST"),
      headers: body === undefined ? undefined : { "content-type": "application/json" },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
  } catch {
    throw new Error("連不到手臂工作室的程式。看看黑色視窗還在不在，關掉的話重新執行 armstudio。");
  }
  const data = await response.json().catch(() => null);
  if (!response.ok) {
    const detail = data?.detail;
    throw new Error(typeof detail === "string" ? detail : `程式回報錯誤（${response.status}）。`);
  }
  return data as T;
}

export const studio = <T = LiveState>(path: string, body?: unknown, method?: string) =>
  call<T>(`/studio-api${path}`, body, method);

// ---- 即時狀態 ----

const EMPTY: LiveState = {
  mode: "off",
  phase: "",
  virtual: false,
  torque: false,
  notice: null,
  pose: {},
  telemetry: {},
  arms: {},
  connecting: false,
  lelab: null,
  problems: [],
  danger: null,
  guessed: false,
  boards: {},
  online: false,
};

let current = EMPTY;
const listeners = new Set<() => void>();
const publish = (next: LiveState) => {
  current = next;
  listeners.forEach((l) => l());
};

export const live = () => current;

export function openLive() {
  const url = `${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/studio-api/live`;
  let last = 0;
  const connect = () => {
    const ws = new WebSocket(url);
    ws.onmessage = (e) => {
      last = Date.now();
      publish({ ...JSON.parse(e.data), online: true });
    };
    ws.onclose = () => {
      publish({ ...current, online: false });
      setTimeout(connect, 1000);
    };
  };
  connect();
  setInterval(() => {
    if (current.online && Date.now() - last > 2000) publish({ ...current, online: false });
  }, 1000);
}

/** 訂閱一部分狀態；內容沒變就不重畫（狀態一秒來 30 次）。 */
export function useLive<T>(pick: (s: LiveState) => T): T {
  const cache = useRef<{ text: string; value: T } | null>(null);
  return useSyncExternalStore(
    (listener) => {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
    () => {
      const value = pick(current);
      const text = JSON.stringify(value) ?? "";
      if (cache.current?.text !== text) cache.current = { text, value };
      return cache.current.value;
    },
  );
}
