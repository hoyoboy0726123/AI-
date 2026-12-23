import { useCallback, useEffect, useState } from "react";
import { call, useLive } from "./api";
import { clock, trainingSteps } from "./pose";
import { useAct } from "./ui";

/** 錄製時要顯示的攝影機名稱。 */
export type AiCameras = string[];

interface Camera {
  index: number;
  name: string;
}
interface CameraSpec {
  type: "opencv";
  camera_index: number;
  width: number;
  height: number;
  fps: number;
}
interface RecordStatus {
  recording_active: boolean;
  current_phase: string;
  current_episode?: number;
  total_episodes?: number;
  saved_episodes?: number;
  phase_elapsed_seconds?: number;
  phase_time_limit_s?: number;
  error?: string;
}
interface Job {
  id: string;
  name: string;
  state: "running" | "done" | "failed" | "interrupted";
  runner: string;
  config: { dataset_repo_id: string };
  metrics: { current_step: number; total_steps: number; eta_seconds: number | null };
  error_message: string | null;
}
interface Dataset {
  repo_id: string;
}

interface DatasetInfo {
  total_frames: number;
  total_episodes: number;
  episodes: { tasks: string[] }[];
}

const CAMERA_KEY = "arm-studio-cameras";
const CAMERA_NAMES = { front: "桌面攝影機", wrist: "手腕攝影機" } as const;
type CamName = keyof typeof CAMERA_NAMES;
type Picks = Partial<Record<CamName, number>>;

const spec = (index: number, width = 640, height = 480): CameraSpec => ({
  type: "opencv",
  camera_index: index,
  width,
  height,
  fps: 30,
});

const loadPicks = (): Picks => {
  try {
    return JSON.parse(localStorage.getItem(CAMERA_KEY) ?? "{}");
  } catch {
    return {};
  }
};

/** LeLab 有些端點失敗時也回 200，錯誤寫在 message 裡。 */
async function lelab<T extends object>(path: string, body: unknown = {}): Promise<T> {
  const r = await call<T & { success?: boolean; message?: string }>(path, body);
  if (r.success === false) throw new Error(r.message ?? "沒有成功，請再試一次。");
  return r;
}

/** 每隔一段時間重新抓一次。 */
function usePoll<T>(path: string, ms: number, active = true): [T | null, () => void] {
  const [data, setData] = useState<T | null>(null);
  const load = useCallback(() => {
    call<T>(path)
      .then(setData)
      .catch(() => {});
  }, [path]);
  useEffect(() => {
    load();
    if (!active) return;
    const t = setInterval(load, ms);
    return () => clearInterval(t);
  }, [load, ms, active]);
  return [data, load];
}

export function AiPanel({ onCameras }: { onCameras: (c: AiCameras) => void }) {
  const [step, setStep] = useState<"record" | "train" | "run">("record");
  const [picks, setPicks] = useState<Picks>(loadPicks);
  const s = useLive((x) => ({ lelab: x.lelab, virtual: x.virtual, mode: x.mode, boards: x.boards, arms: x.arms }));
  const choose = (p: Picks) => {
    setPicks(p);
    localStorage.setItem(CAMERA_KEY, JSON.stringify(p));
  };
  useEffect(() => onCameras(Object.keys(picks).filter((k) => picks[k as CamName] !== undefined)), [picks, onCameras]);

  if (s.lelab === "錄 AI 資料") return <RecordingNow />;
  if (s.lelab === "讓 AI 操作") return <RunningNow />;
  const both = s.arms.follower?.calibrated && s.arms.leader?.calibrated && !s.virtual;
  return (
    <>
      <div className="steps" role="tablist" aria-label="訓練 AI 的步驟">
        {(
          [
            ["record", "1", "錄示範"],
            ["train", "2", "訓練"],
            ["run", "3", "讓 AI 操作"],
          ] as const
        ).map(([id, n, label]) => (
          <button key={id} role="tab" aria-selected={step === id} onClick={() => setStep(id)}>
            <i>{n}</i>
            {label}
          </button>
        ))}
      </div>
      {step === "record" && <RecordForm picks={picks} choose={choose} ready={!!both} />}
      {step === "train" && <TrainForm />}
      {step === "run" && (
        <RunForm picks={picks} choose={choose} ready={!!s.arms.follower?.calibrated && !s.virtual} />
      )}
      <p className="soft">
        「教手臂動作」是照原樣重播，東西要放在同一個位置。AI 會看攝影機，東西稍微移位也做得到，但要先錄很多次示範。
      </p>
    </>
  );
}

function NotReady({ need }: { need: string }) {
  return <p className="notice info">先到「教手臂動作」連上{need}，完成校正，再回來這裡。</p>;
}

function Cameras({ picks, choose }: { picks: Picks; choose: (p: Picks) => void }) {
  const [found, setFound] = useState<Camera[] | null>(null);
  const [round, setRound] = useState(0);
  useEffect(() => {
    setFound(null);
    call<{ cameras: Camera[] }>("/available-cameras")
      .then((r) => setFound(r.cameras))
      .catch(() => setFound([]));
  }, [round]);
  const set = (index: number, name: CamName | "") => {
    const next: Picks = {};
    for (const [k, v] of Object.entries(picks)) if (v !== index && k !== name) next[k as CamName] = v;
    if (name) next[name] = index;
    choose(next);
  };
  return (
    <fieldset>
      <legend>攝影機</legend>
      {found === null && <p className="soft">正在找攝影機…</p>}
      {found?.length === 0 && <p className="soft">沒有找到攝影機。插上之後按「重新找」。</p>}
      <div className="cams">
        {found?.map((c) => (
          <label key={c.index}>
            <img
              src={`/studio-api/cameras/${c.index}/snapshot?${round}`}
              alt={`${c.name} 現在的畫面`}
              onError={(e) => (e.currentTarget.style.visibility = "hidden")}
            />
            <select
              aria-label={`${c.name} 的用途`}
              value={(Object.keys(picks) as CamName[]).find((k) => picks[k] === c.index) ?? ""}
              onChange={(e) => set(c.index, e.target.value as CamName | "")}
            >
              <option value="">不使用</option>
              <option value="front">{CAMERA_NAMES.front}</option>
              <option value="wrist">{CAMERA_NAMES.wrist}</option>
            </select>
          </label>
        ))}
      </div>
      <button type="button" onClick={() => setRound((r) => r + 1)}>
        重新找
      </button>
    </fieldset>
  );
}

const slug = () => `task_${new Date().toISOString().slice(5, 10).replace("-", "")}`;

function RecordForm({ picks, choose, ready }: { picks: Picks; choose: (p: Picks) => void; ready: boolean }) {
  const { act, ask } = useAct();
  const s = useLive((x) => ({ boards: x.boards, torque: x.torque }));
  const [task, setTask] = useState("");
  const [count, setCount] = useState(10);
  const [seconds, setSeconds] = useState(20);
  if (!ready) return <NotReady need="執行臂和主控臂" />;
  const used = Object.entries(picks).filter(([, i]) => i !== undefined) as [CamName, number][];
  const start = () =>
    ask({
      title: `要錄 ${count} 次示範`,
      body: `每次最多 ${seconds} 秒，中間有 10 秒讓你把東西擺回去。開始後執行臂會馬上跟到主控臂的姿勢，請先把兩支手臂擺成差不多的樣子，把周圍的東西移開，手放在執行臂的電源旁邊。`,
      confirm: "準備好了，開始",
      run: () =>
        act(() =>
          lelab("/start-recording", {
            leader_port: s.boards.leader!.port,
            follower_port: s.boards.follower!.port,
            leader_config: s.boards.leader!.config,
            follower_config: s.boards.follower!.config,
            dataset_repo_id: slug(),
            single_task: task.trim(),
            num_episodes: count,
            episode_time_s: seconds,
            reset_time_s: 10,
            fps: 30,
            cameras: Object.fromEntries(used.map(([n, i]) => [n, spec(i)])),
          }),
        ),
    });
  return (
    <section className="card">
      <h2>示範給 AI 看</h2>
      <label className="field">
        要教它做什麼？
        <input value={task} placeholder="例如：把方塊放進盒子" maxLength={120} onChange={(e) => setTask(e.target.value)} />
      </label>
      <div className="two">
        <label className="field">
          示範幾次
          <input type="number" min={1} max={200} value={count} onChange={(e) => setCount(+e.target.value)} />
        </label>
        <label className="field">
          每次最多幾秒
          <input type="number" min={3} max={300} value={seconds} onChange={(e) => setSeconds(+e.target.value)} />
        </label>
      </div>
      <Cameras picks={picks} choose={choose} />
      {s.torque && <p className="notice info">手臂還在出力。先到「教手臂動作」按「放鬆手臂」。</p>}
      <button
        className="primary big"
        disabled={!task.trim() || !used.length || s.torque || !(count >= 1) || !(seconds >= 3)}
        onClick={start}
      >
        開始錄示範
      </button>
      <p className="soft">
        {!used.length ? "至少要選一支攝影機。" : "第一次可以先錄 10 次試試看，正式訓練建議 50 次左右，每次把東西放在稍微不同的位置。"}
      </p>
    </section>
  );
}

export function CameraWall({ cameras }: { cameras: AiCameras }) {
  return (
    <div className="wall">
      {cameras.map((c) => (
        <figure key={c}>
          <img src={`/camera-feed/${c}`} alt={CAMERA_NAMES[c as CamName] ?? c} />
          <figcaption>{CAMERA_NAMES[c as CamName] ?? c}</figcaption>
        </figure>
      ))}
    </div>
  );
}

function RecordingNow() {
  const { act } = useAct();
  const [r] = usePoll<RecordStatus>("/recording-status", 500);
  if (!r) return null;
  const left = Math.max(0, (r.phase_time_limit_s ?? 0) - (r.phase_elapsed_seconds ?? 0));
  const recording = r.current_phase === "recording";
  return (
    <section className="card">
      <h2>
        {recording
          ? `第 ${r.current_episode} 次示範，開始做`
          : r.current_phase === "resetting"
            ? "把東西擺回去"
            : "準備中，請稍等…"}
      </h2>
      {r.phase_time_limit_s !== undefined && <p className={`count ${recording ? "rec" : ""}`}>{clock(left)}</p>}
      <p>
        已經存好 {r.saved_episodes ?? 0} 次，總共要 {r.total_episodes ?? 0} 次。
      </p>
      <progress className="wide" value={r.saved_episodes ?? 0} max={r.total_episodes || 1} />
      <div className="row">
        <button className="primary" onClick={() => act(() => lelab("/recording-exit-early"))}>
          {recording ? "這次做完了" : "擺好了，下一次"}
        </button>
        <button disabled={!recording} onClick={() => act(() => lelab("/recording-rerecord-episode"))}>
          這次失誤，重錄
        </button>
      </div>
      <p className="soft">按下面的「停止」會結束錄製，已經存好的示範會保留。結束時手臂會放鬆，請先扶著。</p>
    </section>
  );
}

function TrainForm() {
  const { act } = useAct();
  const [datasets] = usePoll<Dataset[]>("/datasets?scope=local", 15000);
  const [jobList, reload] = usePoll<{ jobs: Job[] }>("/jobs?limit=30", 3000);
  const jobs = jobList?.jobs;
  const [gpu] = usePoll<{ cuda_available: boolean; mismatch: boolean }>("/system/cuda-status", 60000);
  const [picked, setPicked] = useState("");
  const [info, setInfo] = useState<DatasetInfo | null>(null);
  const local = datasets ?? [];
  const dataset = picked || local[0]?.repo_id || "";
  useEffect(() => {
    setInfo(null);
    if (!dataset) return;
    let live = true;
    call<DatasetInfo & { success: boolean }>(
      `/dataset-episodes?repo_id=${encodeURIComponent(dataset)}`,
    )
      .then((r) => live && r.success && setInfo(r))
      .catch(() => {});
    return () => {
      live = false;
    };
  }, [dataset]);
  const running = jobs?.find((j) => j.state === "running" && j.runner === "local");
  const steps = info ? trainingSteps(info.total_frames) : 0;
  const start = () =>
    act(async () => {
      await call("/jobs/training", {
        target: { runner: "local" },
        config: {
          dataset_repo_id: dataset,
          policy_type: "act",
          steps,
          batch_size: 8,
          save_freq: Math.max(500, Math.round(steps / 5)),
        },
      });
      reload();
    });
  return (
    <section className="card">
      <h2>讓 AI 學這些示範</h2>
      {running ? (
        <JobProgress job={running} reload={reload} />
      ) : local.length === 0 ? (
        <p>還沒有示範。先完成第 1 步「錄示範」。</p>
      ) : (
        <>
          <label className="field">
            用哪一批示範
            <select value={dataset} onChange={(e) => setPicked(e.target.value)}>
              {local.map((d) => (
                <option key={d.repo_id}>{d.repo_id}</option>
              ))}
            </select>
          </label>
          {info && (
            <p>
              這批有 {info.total_episodes} 次示範
              {info.episodes[0]?.tasks[0] && `，教的是「${info.episodes[0].tasks[0]}」`}。程式會自動訓練 {steps.toLocaleString()} 步，大約是把示範看 7 遍。
            </p>
          )}
          {info && info.total_episodes < 20 && (
            <p className="notice info">示範有點少，AI 可能學不好。可以先試試看，之後再補錄。</p>
          )}
          {gpu && !gpu.cuda_available && (
            <p className="notice warn">
              {gpu.mismatch
                ? "電腦有顯示卡，但目前用不到，訓練會非常慢。照手冊 S-06 重裝後再訓練。"
                : "這台電腦沒有可用的 NVIDIA 顯示卡，訓練會非常慢。"}
            </p>
          )}
          <button className="primary big" disabled={!info} onClick={start}>
            開始訓練
          </button>
          <p className="soft">訓練時手臂不會動，可以去做別的事，但電腦不要關機或睡眠。</p>
        </>
      )}
      {jobs
        ?.filter((j) => j !== running)
        .slice(0, 5)
        .map((j) => (
          <p key={j.id} className="job">
            <b>{j.config.dataset_repo_id || j.name}</b>
            <span className={j.state}>
              {{ done: "訓練完成", failed: "失敗", interrupted: "中途停止", running: "訓練中" }[j.state]}
            </span>
          </p>
        ))}
    </section>
  );
}

function JobProgress({ job, reload }: { job: Job; reload: () => void }) {
  const { act, ask } = useAct();
  const { current_step: now, total_steps: total, eta_seconds: eta } = job.metrics;
  return (
    <>
      <p>
        正在學「{job.config.dataset_repo_id}」
        {total > 0 && `，${Math.floor((now / total) * 100)}%`}
        {eta ? `，大約還要 ${eta > 90 ? `${Math.round(eta / 60)} 分鐘` : "1 分鐘"}` : ""}
      </p>
      <progress className="wide" value={now} max={total || 1} />
      <div className="row">
        <button
          onClick={() =>
            ask({
              title: "停止訓練？",
              body: "已經存檔的進度會保留，但這次訓練不能接著跑。",
              confirm: "停止訓練",
              danger: true,
              run: () => act(() => call(`/jobs/${job.id}/stop`, {})).then(reload),
            })
          }
        >
          停止訓練
        </button>
        <a href={`/training/${job.id}`} target="_blank" rel="noreferrer">
          看詳細曲線
        </a>
      </div>
    </>
  );
}

interface Checkpoint {
  step: number;
  ref: string;
}

function RunForm({ picks, choose, ready }: { picks: Picks; choose: (p: Picks) => void; ready: boolean }) {
  const { act, ask } = useAct();
  const s = useLive((x) => ({ follower: x.boards.follower, torque: x.torque }));
  const [jobList] = usePoll<{ jobs: Job[] }>("/jobs?limit=30", 10000);
  const [last] = usePoll<{ exited?: boolean; error?: string | null; hint?: string | null }>("/inference-status", 0, false);
  const [picked, setPicked] = useState("");
  const [seconds, setSeconds] = useState(20);
  const [model, setModel] = useState<{
    ref: string;
    cameras: Record<string, { width: number; height: number }>;
    task: boolean;
  } | null>(null);
  const [task, setTask] = useState("");
  const usable = jobList?.jobs.filter((j) => j.state !== "running") ?? [];
  const id = picked || usable[0]?.id || "";
  useEffect(() => {
    setModel(null);
    if (!id) return;
    let live = true;
    (async () => {
      const { checkpoints } = await call<{ checkpoints: Checkpoint[] }>(`/jobs/${id}/checkpoints`);
      const best = checkpoints.reduce<Checkpoint | null>((a, b) => (!a || b.step > a.step ? b : a), null);
      if (!best) return;
      const c = await call<{
        image_features: Record<string, { width: number; height: number }>;
        requires_task: boolean;
      }>(`/jobs/${id}/checkpoints/${best.step}/policy-config`);
      if (live) setModel({ ref: best.ref, cameras: c.image_features, task: c.requires_task });
    })().catch(() => {});
    return () => {
      live = false;
    };
  }, [id]);
  if (!ready) return <NotReady need="執行臂" />;
  const needed = model ? Object.keys(model.cameras) : [];
  const missing = needed.filter((n) => picks[n as CamName] === undefined);
  const strange = missing.filter((n) => !(n in CAMERA_NAMES));
  const start = () =>
    ask({
      title: "接下來手臂由 AI 控制",
      body: `它會自己動 ${seconds} 秒，動作可能和你想的不一樣。把周圍的東西移開，手放在執行臂的電源旁邊，不對勁就按空白鍵或關電源。結束時手臂會放鬆掉下來。`,
      confirm: "開始",
      run: () =>
        act(() =>
          lelab("/start-inference", {
            follower_port: s.follower!.port,
            follower_config: s.follower!.config,
            policy_ref: model!.ref,
            task: task.trim(),
            duration_s: seconds,
            cameras: Object.fromEntries(
              needed.map((n) => [n, spec(picks[n as CamName]!, model!.cameras[n].width, model!.cameras[n].height)]),
            ),
          }),
        ),
    });
  return (
    <section className="card">
      <h2>讓 AI 自己做</h2>
      {last?.exited && last.error && <p className="notice warn">上次沒有跑成功：{last.hint || last.error}</p>}
      {usable.length === 0 ? (
        <p>還沒有訓練好的 AI。先完成第 2 步「訓練」。</p>
      ) : (
        <>
          <label className="field">
            用哪一個 AI
            <select value={id} onChange={(e) => setPicked(e.target.value)}>
              {usable.map((j) => (
                <option key={j.id} value={j.id}>
                  {j.config.dataset_repo_id || j.name}
                </option>
              ))}
            </select>
          </label>
          {!model && <p className="soft">正在讀取這個 AI… 如果一直沒出現，可能是訓練太早停止，還沒有存檔。</p>}
          {model?.task && (
            <label className="field">
              要它做什麼？
              <input value={task} onChange={(e) => setTask(e.target.value)} />
            </label>
          )}
          <label className="field">
            讓它動幾秒
            <input type="number" min={5} max={600} value={seconds} onChange={(e) => setSeconds(+e.target.value)} />
          </label>
          <Cameras picks={picks} choose={choose} />
          {strange.length > 0 ? (
            <p className="notice warn">
              這個 AI 用的攝影機名稱是「{strange.join("、")}」，這裡選不到，請到「進階功能」執行。
            </p>
          ) : (
            missing.length > 0 && (
              <p className="notice info">
                這個 AI 需要{missing.map((n) => CAMERA_NAMES[n as CamName]).join("和")}，請在上面選好。
              </p>
            )
          )}
          {s.torque && <p className="notice info">手臂還在出力。先到「教手臂動作」按「放鬆手臂」。</p>}
          <button
            className="primary big"
            disabled={!model || missing.length > 0 || s.torque || !(seconds >= 5) || (model.task && !task.trim())}
            onClick={start}
          >
            開始
          </button>
          <p className="soft">第一次先用 20 秒以內，確認它的動作安全再加長。</p>
        </>
      )}
    </section>
  );
}

function RunningNow() {
  const [r] = usePoll<{ rollout_started_at: number | null; rollout_elapsed_s: number; duration_s: number }>(
    "/inference-status",
    500,
  );
  const started = r?.rollout_started_at;
  return (
    <section className="card">
      <h2>{started ? "AI 正在操作" : "正在把 AI 叫醒…"}</h2>
      <p className="count">{started ? clock(Math.max(0, r!.duration_s - r!.rollout_elapsed_s)) : "…"}</p>
      <p>不對勁就按下面的停止、空白鍵，或直接關執行臂的電源。停止後手臂會放鬆，請扶著。</p>
    </section>
  );
}
