import { Component, createContext, useContext, useEffect, useRef, useState, type ReactNode } from "react";

export type Act = <T>(job: () => Promise<T>) => Promise<T | undefined>;

export interface Ask {
  title: string;
  body: ReactNode;
  confirm: string;
  /** 按下確定後先倒數幾秒，讓人把手放好。 */
  countdown?: number;
  danger?: boolean;
  run: () => unknown;
}

export const ActContext = createContext<{ act: Act; ask: (a: Ask) => void }>({
  act: async () => undefined,
  ask: () => {},
});
export const useAct = () => useContext(ActContext);

export function Dialog({ ask, close }: { ask: Ask; close: () => void }) {
  const ref = useRef<HTMLDialogElement>(null);
  const [left, setLeft] = useState<number | null>(null);
  useEffect(() => ref.current?.showModal(), []);
  useEffect(() => {
    if (left === null) return;
    if (left === 0) {
      close();
      ask.run();
      return;
    }
    const t = setTimeout(() => setLeft(left - 1), 1000);
    return () => clearTimeout(t);
  }, [left, ask, close]);
  return (
    <dialog ref={ref} onClose={close}>
      <h2>{ask.title}</h2>
      {left === null ? <div>{ask.body}</div> : <p className="count">{left || "開始"}</p>}
      <menu>
        <button onClick={close}>取消</button>
        {left === null && (
          <button className={ask.danger ? "primary red" : "primary"} autoFocus onClick={() => setLeft(ask.countdown ?? 0)}>
            {ask.confirm}
          </button>
        )}
      </menu>
    </dialog>
  );
}

/** 某一塊畫面出錯時只換掉那一塊，停止鍵和 3D 畫面要一直在。 */
export class Boundary extends Component<{ children: ReactNode }, { failed: boolean }> {
  state = { failed: false };
  static getDerivedStateFromError() {
    return { failed: true };
  }
  render() {
    if (!this.state.failed) return this.props.children;
    return (
      <p className="notice warn" role="alert">
        這個區塊出了點問題，手臂不受影響。
        <button onClick={() => this.setState({ failed: false })}>重新打開</button>
      </p>
    );
  }
}
