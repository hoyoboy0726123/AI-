import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { AiPanel, CameraWall, type AiCameras } from "./AiPanel";
import { Arm3D, type View } from "./Arm3D";
import { JOINTS, live, MOVING, studio, useLive, type MotionDetail, type Pose } from "./api";
import { ArmPanel } from "./ArmPanel";
import { MIDDLE, poseAt } from "./pose";
import { useUpdate } from "./update";
import { ActContext, Boundary, Dialog, type Act, type Ask } from "./ui";

export function App() {
  const [tab, setTab] = useState<"arm" | "ai">("arm");
  const [view, setView] = useState<View>("auto");
  const [preview, setPreview] = useState<MotionDetail | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [ask, setAsk] = useState<Ask | null>(null);
  const [cameras, setCameras] = useState<AiCameras>([]);
  const [tip, setTip] = useState<{ out: number; side: number; up: number } | null>(null);
  const previewStart = useRef(0);

  const s = useLive((x) => ({
    mode: x.mode,
    online: x.online,
    lelab: x.lelab,
    calibrating: x.calibration?.role ?? null,
    ready: Object.values(x.arms).length > 0 && Object.values(x.arms).every((a) => a.calibrated),
    needsCalibration: Object.values(x.arms).some((a) => !a.calibrated),
  }));
  const moving = MOVING.includes(s.mode);

  const act: Act = useCallback(async (job) => {
    setError(null);
    try {
      return await job();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
      return undefined;
    }
  }, []);

  const stop = useCallback(() => {
    // 用手教或主控臂教的時候，停止＝錄好了，不會白錄
    if (live().mode === "recording") act(() => studio("/record/finish", { save: true }));
    else act(() => studio("/stop", {}));
  }, [act]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const typing = e.target instanceof HTMLElement && e.target.matches("input, textarea, select");
      if (e.code !== "Space" || typing || (!MOVING.includes(live().mode) && !live().lelab)) return;
      e.preventDefault();
      if (!e.repeat) stop();
    };
    window.addEventListener("keydown", onKey, { capture: true });
    return () => window.removeEventListener("keydown", onKey, { capture: true });
  }, [stop]);

  useEffect(() => {
    if (moving || s.mode === "off") setPreview(null);
  }, [moving, s.mode]);

  const ghost = useMemo<(() => Pose | null) | null>(() => {
    if (preview) {
      previewStart.current = performance.now();
      return () => poseAt(preview, ((performance.now() - previewStart.current) / 1000) % (preview.duration + 0.8));
    }
    if (s.needsCalibration && s.mode === "idle") return () => MIDDLE;
    if (s.mode === "teleop" || s.mode === "recording") return () => live().pose.leader ?? null;
    return null;
  }, [preview, s.needsCalibration, s.mode]);

  const update = useUpdate(act, setAsk);
  const context = useMemo(() => ({ act, ask: setAsk }), [act]);
  const showCameras = s.lelab === "錄 AI 資料" && cameras.length > 0;

  return (
    <ActContext.Provider value={context}>
      <div className="app">
        <header>
          <h1>
            <svg viewBox="0 0 32 32" aria-hidden="true">
              <path d="M7 26h11M12 26V15l10-7" />
              <circle cx="24" cy="7" r="3.4" />
            </svg>
            手臂工作室
          </h1>
          <nav aria-label="主要功能">
            <button aria-current={tab === "arm"} onClick={() => setTab("arm")}>
              教手臂動作
            </button>
            <button aria-current={tab === "ai"} onClick={() => setTab("ai")}>
              訓練 AI
            </button>
            <a href="/" target="_blank" rel="noreferrer" title="打開完整的 LeLab，所有進階設定都在那裡">
              進階功能
            </a>
          </nav>
          {update.badge}
          <Health />
        </header>

        <main>
          <section className="stage" aria-label="手臂畫面">
            <Boundary>
              <Arm3D ghost={ghost} view={view} onTip={setTip} />
            </Boundary>
            {showCameras && <CameraWall cameras={cameras} />}
            <div className="stage-top">
              <ModeBadge preview={preview !== null} />
              <div className="views" role="group" aria-label="視角">
                {(["auto", "front", "side", "top"] as View[]).map((v) => (
                  <button key={v} aria-pressed={view === v} onClick={() => setView(v)}>
                    {{ auto: "立體", front: "正面", side: "側面", top: "上面" }[v]}
                  </button>
                ))}
              </div>
            </div>
            {tip && (
              <dl className="tip" title="夾爪尖端的位置，以底座中心為準。地上每一圈是 10 公分。">
                <div>
                  <dt>離桌面</dt>
                  <dd>{tip.up.toFixed(1)}</dd>
                </div>
                <div>
                  <dt>往前伸</dt>
                  <dd>{tip.out.toFixed(1)}</dd>
                </div>
                <div>
                  <dt>{Math.abs(tip.side) < 0.5 ? "左右置中" : tip.side > 0 ? "偏左" : "偏右"}</dt>
                  <dd>{Math.abs(tip.side).toFixed(1)}</dd>
                </div>
                <span>公分</span>
              </dl>
            )}
            <Gauges />
          </section>

          <aside aria-label="操作">
            {!s.online && (
              <p className="notice danger" role="alert">
                和手臂工作室的程式斷線了，正在重新連線。手臂如果還在動，請直接關掉執行臂的電源。
              </p>
            )}
            {error && (
              <p className="notice warn" role="alert">
                {error}
                <button onClick={() => setError(null)}>知道了</button>
              </p>
            )}
            {update.result}
            <ServerNotice />
            <Boundary key={tab}>
              {tab === "arm" ? (
                <ArmPanel preview={preview} setPreview={setPreview} />
              ) : (
                <AiPanel onCameras={setCameras} />
              )}
            </Boundary>
            {update.footer}
          </aside>
        </main>

        {(moving || s.lelab) && (
          <button className="stop" onClick={stop}>
            <b>{s.mode === "recording" ? "錄好了，停止" : "停止"}</b>
            <span>{s.mode === "recording" ? "會自動存檔，也可以按空白鍵" : "也可以按空白鍵"}</span>
          </button>
        )}
        {ask && <Dialog ask={ask} close={() => setAsk(null)} />}
      </div>
    </ActContext.Provider>
  );
}

function ServerNotice() {
  const notice = useLive((x) => x.notice);
  if (!notice) return null;
  return (
    <p className={`notice ${notice.level}`} role={notice.level === "danger" ? "alert" : "status"}>
      {notice.text}
      <button onClick={() => studio("/dismiss", {}).catch(() => {})}>知道了</button>
    </p>
  );
}

function ModeBadge({ preview }: { preview: boolean }) {
  const s = useLive((x) => ({
    mode: x.mode,
    phase: x.phase,
    virtual: x.virtual,
    lelab: x.lelab,
    playing: x.playing,
    seconds: x.recording?.seconds,
  }));
  let text = {
    off: "還沒連線",
    idle: "手臂放鬆中，可以用手移動",
    holding: "手臂撐住中",
    calibrating: "校正中",
    teleop: "遙控中",
    recording: "錄製中",
    playing: "播放中",
    jog: "滑桿操作中",
  }[s.mode];
  if (s.phase === "syncing") text = "執行臂正在慢慢追上主控臂…";
  else if (s.mode === "recording") text = `錄製中 ${(s.seconds ?? 0).toFixed(1)} 秒`;
  if (s.mode === "playing" && s.playing)
    text =
      s.phase === "approach"
        ? `慢慢移到「${s.playing.name}」的起點…`
        : `播放「${s.playing.name}」${s.playing.loops === 1 ? "" : `，第 ${s.playing.loop} 次`}`;
  if (s.lelab) text = `正在${s.lelab}`;
  if (preview) text = "預覽中：半透明的手臂會示範，真的手臂不會動";
  const tone = s.mode === "recording" ? "rec" : MOVING.includes(s.mode) || s.lelab ? "run" : s.mode;
  return (
    <div className={`badge ${tone}`} role="status">
      <i />
      {text}
      {s.virtual && <em>體驗模式</em>}
      {s.mode === "playing" && s.phase === "running" && <progress value={s.playing?.progress ?? 0} />}
    </div>
  );
}

function Health() {
  const s = useLive((x) => {
    const side = x.telemetry.follower ?? x.telemetry.leader;
    if (!side) return null;
    const all = Object.entries(side);
    const [hotId, hot] = all.reduce((a, b) => (b[1].temperature > a[1].temperature ? b : a));
    return {
      hot: hot.temperature,
      where: JOINTS.find((j) => j.id === hotId)?.name,
      volts: Math.min(...all.map(([, v]) => v.voltage)),
      follower: x.telemetry.follower !== undefined,
    };
  });
  if (!s) return <div className="health" />;
  const heat = s.hot >= 60 ? "太燙" : s.hot >= 50 ? "偏熱" : "正常";
  const low = s.follower && s.volts < 10.5;
  return (
    <div className="health">
      <span className={s.hot >= 60 ? "bad" : s.hot >= 50 ? "meh" : ""} title={`最熱的是${s.where}`}>
        溫度{heat} <b>{s.hot.toFixed(0)}°C</b>
      </span>
      <span className={low ? "bad" : ""}>
        電壓{low ? "偏低" : "正常"} <b>{s.volts.toFixed(1)}V</b>
      </span>
    </div>
  );
}

function Gauges() {
  const pose = useLive((x) => x.pose.follower ?? x.pose.leader ?? null);
  const temps = useLive((x) => {
    const t = x.telemetry.follower ?? x.telemetry.leader;
    return t ? Object.fromEntries(Object.entries(t).map(([m, v]) => [m, v.temperature])) : null;
  });
  if (!pose) return null;
  return (
    <ul className="gauges" aria-label="每個關節的位置">
      {JOINTS.map((j) => {
        const v = pose[j.id] ?? 0;
        const f = Math.min(1, Math.max(0, (v - j.min) / (j.max - j.min)));
        const zero = j.id === "gripper" ? 0 : (0 - j.min) / (j.max - j.min);
        return (
          <li key={j.id}>
            <span>{j.name}</span>
            <b>
              {Math.round(v)}
              {j.id === "gripper" ? "%" : "°"}
            </b>
            <div className="bar">
              <i style={{ left: `${Math.min(f, zero) * 100}%`, width: `${Math.abs(f - zero) * 100}%` }} />
              <u style={{ left: `${f * 100}%` }} />
            </div>
            <small className={(temps?.[j.id] ?? 0) >= 50 ? "hot" : ""}>{temps ? `${temps[j.id]}°C` : ""}</small>
          </li>
        );
      })}
    </ul>
  );
}
