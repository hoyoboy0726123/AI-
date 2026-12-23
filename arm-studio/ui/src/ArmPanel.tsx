import { useCallback, useEffect, useRef, useState } from "react";
import {
  JOINTS,
  live,
  studio,
  useLive,
  type MotionDetail,
  type MotionInfo,
  type Pose,
  type Role,
} from "./api";
import { useAct } from "./ui";

const ROLE = { follower: "執行臂", leader: "主控臂" } as const;

interface Props {
  preview: MotionDetail | null;
  setPreview: (m: MotionDetail | null) => void;
}

export function ArmPanel(props: Props) {
  const s = useLive((x) => ({
    mode: x.mode,
    lelab: x.lelab,
    uncalibrated: (["follower", "leader"] as Role[]).find((r) => x.arms[r] && !x.arms[r]!.calibrated) ?? null,
  }));
  if (s.lelab)
    return (
      <section className="card">
        <h2>手臂正在{s.lelab}</h2>
        <p>結束之後，回到這裡按「連線」就能繼續教動作。</p>
      </section>
    );
  if (s.mode === "off") return <Connect />;
  if (s.mode === "calibrating") return <Calibrating />;
  if (s.uncalibrated) return <CalibrateIntro role={s.uncalibrated} />;
  return <Teach {...props} />;
}

function Connect() {
  const { act } = useAct();
  const s = useLive((x) => ({ connecting: x.connecting, problems: x.problems, danger: x.danger }));
  return (
    <section className="card">
      <h2>先把手臂連上</h2>
      <p>USB 線插到電腦，手臂的電源也接上，然後按下面這顆。其他的它會自己找。</p>
      {s.danger && (
        <p className="notice danger" role="alert">
          {s.danger}
        </p>
      )}
      <button className="primary big" disabled={s.connecting} onClick={() => act(() => studio("/connect", {}))}>
        {s.connecting ? "正在找手臂…" : s.danger || s.problems.length ? "再試一次" : "連線"}
      </button>
      {s.problems.map((p) => (
        <p key={p} className="notice warn" role="alert">
          {p}
        </p>
      ))}
      <p className="soft">連線的時候手臂不會動。</p>
      <hr />
      <button className="plain" disabled={s.connecting} onClick={() => act(() => studio("/connect", { virtual: true }))}>
        手邊沒有手臂？先用虛擬手臂體驗
      </button>
    </section>
  );
}

function CalibrateIntro({ role }: { role: Role }) {
  const { act } = useAct();
  return (
    <section className="card">
      <h2>校正{ROLE[role]}</h2>
      <p>第一次使用要讓程式認識每個關節能轉多遠，之後就不用再做了。</p>
      <ol>
        <li>
          用手把手臂扶成左邊<b className="glass">半透明手臂</b>的樣子：每個關節都在正中間，夾爪開一半。
        </li>
        <li>扶好以後按下面的按鈕。</li>
      </ol>
      <button className="primary big" onClick={() => act(() => studio("/calibrate/start", { role }))}>
        擺好了，開始校正
      </button>
      <p className="soft">校正全程手臂都不會出力，請一直用手扶著。</p>
      <ArmsRow />
    </section>
  );
}

function Calibrating() {
  const { act } = useAct();
  const cal = useLive((x) => x.calibration);
  if (!cal) return null;
  const values = JOINTS.map((j) => cal.progress[j.id] ?? 0);
  const done = values.every((v) => v >= 1);
  const next = JOINTS.find((_, i) => values[i] < 1);
  return (
    <section className="card">
      <h2>校正{ROLE[cal.role]}：把每個關節轉到兩端</h2>
      <p>{done ? "全部完成了，做得很好！" : `一次一個，慢慢推到底再推到另一邊。現在先轉「${next!.name}」。`}</p>
      <ul className="ranges">
        {JOINTS.map((j, i) => (
          <li key={j.id} className={values[i] >= 1 ? "ok" : j === next ? "now" : ""}>
            <span>{j.name}</span>
            <progress value={values[i]} aria-label={j.name} />
            <b>{values[i] >= 1 ? "完成" : `${Math.floor(values[i] * 100)}%`}</b>
          </li>
        ))}
      </ul>
      <button className="primary big" disabled={!done} onClick={() => act(() => studio("/calibrate/finish", {}))}>
        完成校正
      </button>
      <div className="row">
        <button onClick={() => act(() => studio("/stop", {}))}>取消</button>
        {!done && values.every((v) => v >= 0.54) && (
          <button onClick={() => act(() => studio("/calibrate/finish", { force: true }))}>已經推到底了，就用這樣</button>
        )}
      </div>
    </section>
  );
}

function ArmsRow() {
  const { act, ask } = useAct();
  const s = useLive((x) => ({ arms: x.arms, boards: x.boards, virtual: x.virtual, guessed: x.guessed, torque: x.torque, mode: x.mode }));
  const roles = (["follower", "leader"] as Role[]).filter((r) => s.arms[r]);
  const idle = s.mode === "idle";
  return (
    <details className="arms" open={s.guessed || undefined}>
      <summary>
        {s.virtual ? "虛擬手臂" : roles.map((r) => ROLE[r]).join("、")}已連上
        {!s.virtual && roles.length === 1 && `（沒找到${ROLE[roles[0] === "follower" ? "leader" : "follower"]}）`}
      </summary>
      {s.guessed && <p className="notice warn">兩支手臂的電壓一樣，分不出誰是誰。如果認反了，請按「對調」。</p>}
      {roles.map((r) => (
        <div className="row" key={r}>
          <span>
            {ROLE[r]} {s.boards[r]?.port} {s.boards[r]?.voltage ? `${s.boards[r]!.voltage!.toFixed(1)}V` : ""}
          </span>
          <button
            disabled={!idle}
            onClick={() =>
              ask({
                title: `重新校正${ROLE[r]}？`,
                body: "原本的校正會被新的取代（會留一份備份）。先把每個關節擺在正中間、用手扶好。",
                confirm: "擺好了，開始",
                run: () => act(() => studio("/calibrate/start", { role: r })),
              })
            }
          >
            重新校正
          </button>
        </div>
      ))}
      <div className="row">
        {!s.virtual && (
          <button disabled={!idle} onClick={() => act(() => studio("/connect", { swap: true }))}>
            對調執行臂和主控臂
          </button>
        )}
        <button disabled={s.torque} onClick={() => act(() => studio("/disconnect", {}))}>
          中斷連線
        </button>
      </div>
      {!idle && <p className="soft">先按「放鬆」，才能重新校正或中斷連線。</p>}
    </details>
  );
}

function Teach({ preview, setPreview }: Props) {
  const { act, ask } = useAct();
  const s = useLive((x) => ({
    mode: x.mode,
    phase: x.phase,
    virtual: x.virtual,
    follower: x.arms.follower?.calibrated ?? false,
    leader: x.arms.leader?.calibrated ?? false,
    source: x.recording?.source,
    playing: x.playing?.id,
  }));
  const [motions, setMotions] = useState<MotionInfo[] | null>(null);
  const [fresh, setFresh] = useState<string | null>(null);
  const known = useRef<Set<string> | null>(null);

  const reload = useCallback(async () => {
    const list = await studio<MotionInfo[]>("/motions").catch(() => null);
    if (!list) return;
    const added = known.current && list.find((m) => !known.current!.has(m.id));
    if (added) setFresh(added.id);
    known.current = new Set(list.map((m) => m.id));
    setMotions(list);
  }, []);
  useEffect(() => void reload(), [reload, s.mode]);

  const quiet = s.mode === "idle" || s.mode === "holding";

  const byHand = () => {
    const start = () => act(() => studio("/record/start", { source: "hand" }));
    if (s.virtual) return void start();
    ask({
      title: "先用手扶住手臂",
      body: "按下開始後會倒數 3 秒，接著手臂會完全放鬆，沒扶著會掉下來。扶著它，慢慢做一次你要的動作。",
      confirm: "我扶好了，開始",
      countdown: 3,
      run: start,
    });
  };
  const byLeader = () =>
    ask({
      title: "執行臂會跟著主控臂動",
      body: "執行臂會先慢慢移到和主控臂一樣的姿勢，追上以後才開始錄。先把周圍的東西移開，手放在執行臂的電源旁邊。",
      confirm: "準備好了，開始",
      run: () => act(() => studio("/record/start", { source: "leader" })),
    });
  const teleop = () =>
    ask({
      title: "執行臂會跟著主控臂動",
      body: "這是純遙控，不會錄下來。先把周圍的東西移開，手放在執行臂的電源旁邊。",
      confirm: "開始遙控",
      run: () => act(() => studio("/teleop/start", {})),
    });

  if (!s.follower)
    return (
      <section className="card">
        <h2>還缺執行臂</h2>
        <p>現在只找到主控臂。接上執行臂的 USB 和 12V 電源，再重新連線。</p>
        <button className="primary big" onClick={() => act(() => studio("/connect", {}))}>
          重新連線
        </button>
        <ArmsRow />
      </section>
    );

  return (
    <>
      <section className="card">
        {s.mode === "recording" ? (
          <>
            <h2>{s.phase === "syncing" ? "等執行臂追上來…" : "正在錄，慢慢做動作"}</h2>
            <p>
              {s.source === "hand"
                ? "扶著手臂做完動作後，按下面的停止。手臂會自己撐住，手就可以放開。"
                : "用主控臂帶著執行臂做動作，做完按下面的停止。"}
            </p>
            <button onClick={() => act(() => studio("/record/finish", { save: false }))}>這次不要，重來</button>
            {s.virtual && s.source === "hand" && <Sliders to="/virtual/place" note="體驗模式：拖拉滑桿，代替用手扳動手臂。" />}
          </>
        ) : s.mode === "jog" ? (
          <Sliders to="/jog" note="拖拉滑桿，手臂會慢慢移過去。" />
        ) : s.mode === "teleop" ? (
          <>
            <h2>遙控中</h2>
            <p>移動主控臂，執行臂會跟著動。</p>
          </>
        ) : s.mode === "playing" ? (
          <>
            <h2>手臂正在做動作</h2>
            <p>有任何不對勁，按下面的停止或空白鍵。</p>
          </>
        ) : (
          <>
            <h2>教它一個新動作</h2>
            <div className="teach">
              <button className="primary" onClick={byHand}>
                <HandIcon />
                <b>用手教</b>
                <span>直接扳動手臂</span>
              </button>
              <button className="primary" disabled={!s.leader} onClick={byLeader}>
                <LeaderIcon />
                <b>用主控臂教</b>
                <span>{s.leader ? "拿把手遙控" : "還沒連上主控臂"}</span>
              </button>
            </div>
            <div className="row">
              <button disabled={!s.leader} onClick={teleop}>
                只遙控不錄
              </button>
              <button onClick={() => act(() => studio("/jog", { pose: {} }))}>用滑桿操作</button>
              {s.mode === "holding" && (
                <button
                  className="relax"
                  onClick={() =>
                    ask({
                      title: "先用手扶住手臂",
                      body: "放鬆之後手臂會掉下來。扶好它，再按下面的按鈕。",
                      confirm: "我扶好了，放鬆",
                      countdown: s.virtual ? 0 : 2,
                      run: () => act(() => studio("/relax", {})),
                    })
                  }
                >
                  放鬆手臂
                </button>
              )}
            </div>
          </>
        )}
      </section>

      <section className="card">
        <h2>我的動作</h2>
        {motions?.length === 0 && <p className="soft">還沒有動作。教它第一個吧，錄完會出現在這裡。</p>}
        <ul className="motions">
          {motions?.map((m) => (
            <MotionRow
              key={m.id}
              motion={m}
              fresh={m.id === fresh}
              enabled={quiet}
              playing={s.playing === m.id}
              previewing={preview?.id === m.id}
              setPreview={setPreview}
              reload={reload}
            />
          ))}
        </ul>
      </section>
      <ArmsRow />
    </>
  );
}

interface RowProps {
  motion: MotionInfo;
  fresh: boolean;
  enabled: boolean;
  playing: boolean;
  previewing: boolean;
  setPreview: (m: MotionDetail | null) => void;
  reload: () => Promise<void>;
}

function MotionRow({ motion, fresh, enabled, playing, previewing, setPreview, reload }: RowProps) {
  const { act, ask } = useAct();
  const [speed, setSpeed] = useState(0.5);
  const [loops, setLoops] = useState(1);
  const [name, setName] = useState(motion.name);
  useEffect(() => setName(motion.name), [motion.name]);

  const rename = () => {
    const next = name.trim();
    if (!next || next === motion.name) return setName(motion.name);
    act(() => studio(`/motions/${motion.id}`, { name: next }, "PATCH")).then(reload);
  };
  const play = () => {
    const run = () => {
      setPreview(null);
      act(() => studio(`/motions/${motion.id}/play`, { speed, loops }));
    };
    if (live().virtual) return run();
    ask({
      title: `讓手臂做「${motion.name}」`,
      body: `手臂會先慢慢移到動作的起點，再用${speed === 1 ? "原本的" : ` ${speed} 倍`}速度做${
        loops === 0 ? "，一直重複到你按停止" : ` ${loops} 次`
      }。先把周圍的東西移開，手放在執行臂的電源旁邊。`,
      confirm: "開始",
      run,
    });
  };
  return (
    <li className={`${fresh ? "fresh" : ""} ${playing ? "playing" : ""}`}>
      <div className="motion-head">
        <input
          value={name}
          maxLength={40}
          aria-label="動作名稱"
          onChange={(e) => setName(e.target.value)}
          onBlur={rename}
          onKeyDown={(e) => e.key === "Enter" && e.currentTarget.blur()}
        />
        <small>
          {motion.duration.toFixed(1)} 秒，{motion.source === "hand" ? "用手教" : "主控臂教"}
        </small>
      </div>
      <div className="motion-play">
        <button className="primary" disabled={!enabled} onClick={play}>
          播放
        </button>
        <select aria-label="速度" value={speed} onChange={(e) => setSpeed(+e.target.value)}>
          <option value={0.25}>很慢</option>
          <option value={0.5}>慢</option>
          <option value={1}>原速</option>
          <option value={1.5}>快</option>
        </select>
        <select aria-label="次數" value={loops} onChange={(e) => setLoops(+e.target.value)}>
          <option value={1}>1 次</option>
          <option value={3}>3 次</option>
          <option value={10}>10 次</option>
          <option value={0}>一直重複</option>
        </select>
        <button
          aria-pressed={previewing}
          disabled={!enabled}
          onClick={async () => {
            if (previewing) return setPreview(null);
            const detail = await act(() => studio<MotionDetail>(`/motions/${motion.id}`));
            if (detail) setPreview(detail);
          }}
        >
          {previewing ? "停止預覽" : "預覽"}
        </button>
        <button
          className="quiet"
          disabled={playing}
          onClick={() =>
            ask({
              title: `刪除「${motion.name}」？`,
              body: "刪掉就救不回來了。",
              confirm: "刪除",
              danger: true,
              run: () => act(() => studio(`/motions/${motion.id}`, undefined, "DELETE")).then(reload),
            })
          }
        >
          刪除
        </button>
      </div>
    </li>
  );
}

function Sliders({ to, note }: { to: string; note: string }) {
  const { act } = useAct();
  const [pose, setPose] = useState<Pose>(() => ({ ...(live().pose.follower ?? {}) }));
  const pending = useRef<Pose | null>(null);
  useEffect(() => {
    // 拖拉時一秒最多送 20 次
    const t = setInterval(() => {
      if (!pending.current) return;
      const next = pending.current;
      pending.current = null;
      act(() => studio(to, { pose: next }));
    }, 50);
    return () => clearInterval(t);
  }, [act, to]);
  return (
    <div className="sliders">
      <p>{note}</p>
      {JOINTS.map((j) => (
        <label key={j.id}>
          <span>{j.name}</span>
          <input
            type="range"
            min={j.min}
            max={j.max}
            step={1}
            value={pose[j.id] ?? 0}
            onChange={(e) => {
              const v = +e.target.value;
              setPose((p) => ({ ...p, [j.id]: v }));
              pending.current = { ...pending.current, [j.id]: v };
            }}
          />
          <b>
            {Math.round(pose[j.id] ?? 0)}
            {j.id === "gripper" ? "%" : "°"}
          </b>
        </label>
      ))}
    </div>
  );
}

const HandIcon = () => (
  <svg viewBox="0 0 24 24" aria-hidden="true">
    <path d="M8 13V5.5a1.5 1.5 0 0 1 3 0V11m0-1.5v-5a1.5 1.5 0 0 1 3 0V11m0-4.500a1.5 1.5 0 0 1 3 0V12m0-2.500a1.500 1.500 0 0 1 3 0V15a6.500 6.500 0 0 1-6.500 6.500h-1.200a6.500 6.500 0 0 1-5.200-2.600L4 14.500a1.600 1.600 0 0 1 2.500-2L8 14" />
  </svg>
);
const LeaderIcon = () => (
  <svg viewBox="0 0 24 24" aria-hidden="true">
    <path d="M3 21h8M7 21v-7l6-5m0 0 5 3m-5-3a1.500 1.500 0 1 0-1.500-1.500M18 12v5m-2 0h4" />
    <circle cx="7" cy="13.500" r="1.500" />
  </svg>
);
