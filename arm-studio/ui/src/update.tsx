import { useCallback, useEffect, useState } from "react";
import { studio } from "./api";
import type { Act, Ask } from "./ui";

interface UpdateStatus {
  current: string;
  latest: string | null;
  notes: string[];
  /** 這次有沒有連到 GitHub。 */
  reached: boolean;
  /** 不能自動更新的原因；null 就是可以。 */
  manual: string | null;
  last: { ok: boolean; text: string } | null;
}

const HOUR = 3600_000;
const MANUAL = "https://hoyoboy0726123.github.io/AI-/so101/#s01";

/** 有沒有新版本、更新按鈕，和上一次更新的結果。 */
export function useUpdate(act: Act, ask: (a: Ask) => void) {
  const [s, setS] = useState<UpdateStatus | null>(null);
  const [checked, setChecked] = useState<string | null>(null);

  useEffect(() => {
    // 查不到就安靜，不要打擾正在用手臂的人
    const look = () => studio<UpdateStatus>("/update").then(setS, () => {});
    look();
    const t = setInterval(look, HOUR);
    return () => clearInterval(t);
  }, []);

  const start = useCallback(async () => {
    if (await act(() => studio("/update/start", {}))) location.href = "/studio/offline.html";
  }, [act]);

  const checkNow = async () => {
    setChecked("正在檢查…");
    const next = await studio<UpdateStatus>("/update?force=true").catch(() => null);
    if (next) setS(next);
    setChecked(!next?.reached ? "連不到 GitHub，晚點再試。" : next.latest ? `有新版本 ${next.latest}。` : "已經是最新版。");
  };

  const open = () =>
    s?.latest &&
    ask({
      title: `更新到 ${s.latest} 版？`,
      body: (
        <>
          <ul className="notes">
            {s.notes.map((n) => (
              <li key={n}>{n}</li>
            ))}
          </ul>
          {s.manual ? (
            <p>
              這台電腦要手動更新：{s.manual}請照
              <a href={MANUAL} target="_blank" rel="noreferrer">
                手冊 S-01
              </a>
              的「怎麼更新」做。
            </p>
          ) : (
            <p>大約要幾分鐘，這段時間不能操作手臂。錄好的動作和校正都會保留，更新完會自動打開。</p>
          )}
        </>
      ),
      confirm: s.manual ? "知道了" : "現在更新",
      run: s.manual ? () => {} : start,
    });

  return {
    badge: s?.latest && (
      <button className="new-version" onClick={open}>
        有新版本 {s.latest}
      </button>
    ),
    result: s?.last && (
      <p className={`notice ${s.last.ok ? "good" : "warn"}`} role="status">
        {s.last.text}
        <button
          onClick={() => {
            setS({ ...s, last: null });
            studio("/update/seen", {}).catch(() => {});
          }}
        >
          知道了
        </button>
      </p>
    ),
    footer: s && (
      <p className="soft version">
        目前是 {s.current} 版。{checked ?? ""}
        <button className="plain" disabled={checked === "正在檢查…"} onClick={checkNow}>
          檢查更新
        </button>
      </p>
    ),
  };
}
