import { useEffect, useRef, useState } from "react";
import * as THREE from "three";
import { OrbitControls } from "three/examples/jsm/controls/OrbitControls.js";
import { STLLoader } from "three/examples/jsm/loaders/STLLoader.js";
import URDFLoader, { type URDFRobot } from "urdf-loader";
import { live, type Pose } from "./api";
import { toUrdf } from "./pose";

export type View = "auto" | "front" | "side" | "top";

const VIEWS: Record<View, [number, number, number]> = {
  auto: [0.56, 0.4, 0.56],
  front: [0.02, 0.2, 0.96],
  side: [0.84, 0.18, 0.12],
  top: [0.02, 0.96, 0.119],
};
const TARGET = new THREE.Vector3(0.02, 0.15, 0.1);
const PAN = { x: 0.0208, z: 0.0231 }; // 底座轉軸；手臂的正前方是 +Z
const TIP = new THREE.Vector3(-0.0079, -0.0002, -0.0981); // 官方的夾爪尖端位置
const TRAIL = 240;

interface Props {
  /** 半透明的參考手臂：校正的目標姿勢、主控臂、動作預覽。 */
  ghost: (() => Pose | null) | null;
  view: View;
  onTip: (cm: { out: number; side: number; up: number } | null) => void;
}

function show(robot: URDFRobot, shown: Pose, target: Pose, ease: number) {
  for (const [m, v] of Object.entries(target)) shown[m] = (shown[m] ?? v) + (v - (shown[m] ?? v)) * ease;
  robot.setJointValues(toUrdf(shown));
}

export function Arm3D({ ghost, view, onTip }: Props) {
  const host = useRef<HTMLDivElement>(null);
  const ghostRef = useRef(ghost);
  ghostRef.current = ghost;
  const tipRef = useRef(onTip);
  tipRef.current = onTip;
  const goTo = useRef<((v: View) => void) | null>(null);
  const [status, setStatus] = useState<"loading" | "ready" | "failed">("loading");

  useEffect(() => {
    const el = host.current!;
    let renderer: THREE.WebGLRenderer;
    try {
      renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true });
    } catch {
      setStatus("failed");
      return;
    }
    renderer.setPixelRatio(Math.min(devicePixelRatio, 2));
    renderer.shadowMap.enabled = true;
    renderer.shadowMap.type = THREE.PCFSoftShadowMap;
    renderer.toneMapping = THREE.ACESFilmicToneMapping;
    el.appendChild(renderer.domElement);

    const scene = new THREE.Scene();
    const camera = new THREE.PerspectiveCamera(38, 1, 0.01, 10);
    camera.position.set(...VIEWS.auto);
    const controls = new OrbitControls(camera, renderer.domElement);
    controls.target.copy(TARGET);
    controls.enableDamping = true;
    controls.minDistance = 0.25;
    controls.maxDistance = 1.6;
    controls.maxPolarAngle = Math.PI / 2 - 0.02;

    scene.add(new THREE.HemisphereLight(0xe6f4ff, 0x33454c, 2.0));
    const sun = new THREE.DirectionalLight(0xffffff, 2.8);
    sun.position.set(0.5, 1, 0.45);
    sun.castShadow = true;
    sun.shadow.mapSize.set(2048, 2048);
    Object.assign(sun.shadow.camera, { left: -0.5, right: 0.5, top: 0.5, bottom: -0.5, near: 0.1, far: 3 });
    sun.shadow.bias = -0.0006;
    scene.add(sun);

    const floor = new THREE.Mesh(new THREE.CircleGeometry(0.62, 96), new THREE.ShadowMaterial({ opacity: 0.38 }));
    floor.rotation.x = -Math.PI / 2;
    floor.position.set(PAN.x, 0, PAN.z);
    floor.receiveShadow = true;
    scene.add(floor);
    // 同心圓刻度：每圈 10 公分，看得出夾爪伸了多遠
    for (let r = 1; r <= 5; r++) {
      const ring = new THREE.Mesh(
        new THREE.RingGeometry(r * 0.1 - 0.0007, r * 0.1 + 0.0007, 128),
        new THREE.MeshBasicMaterial({ color: 0x8fc3cf, transparent: true, opacity: 0.34, side: THREE.DoubleSide }),
      );
      ring.rotation.x = -Math.PI / 2;
      ring.position.set(PAN.x, 0.0004, PAN.z);
      scene.add(ring);
    }

    const trail = new THREE.BufferGeometry();
    const points = new Float32Array(TRAIL * 3);
    const colors = new Float32Array(TRAIL * 4).fill(1);
    trail.setAttribute("position", new THREE.BufferAttribute(points, 3));
    trail.setAttribute("color", new THREE.BufferAttribute(colors, 4));
    const line = new THREE.Line(
      trail,
      new THREE.LineBasicMaterial({ vertexColors: true, transparent: true, depthWrite: false }),
    );
    line.frustumCulled = false;
    trail.setDrawRange(0, 0);
    const dots = new THREE.Points(
      trail,
      new THREE.PointsMaterial({ size: 0.0055, vertexColors: true, transparent: true, depthWrite: false }),
    );
    dots.frustumCulled = false;
    scene.add(line, dots);
    let count = 0;

    let robot: URDFRobot | null = null;
    let twin: URDFRobot | null = null;
    let twinBase: THREE.Object3D[] = [];
    let disposed = false;

    const manager = new THREE.LoadingManager();
    manager.onError = () => !disposed && setStatus("failed");
    const loader = new URDFLoader(manager);
    loader.packages = { so_arm_description: "/studio-model" };
    loader.loadMeshCb = (path, m, done) =>
      new STLLoader(m).load(
        path,
        (geometry) => done(new THREE.Mesh(geometry, new THREE.MeshStandardMaterial())),
        undefined,
        (e) => done(new THREE.Object3D(), e as Error),
      );
    loader.load("/studio-model/urdf/so101_new_calib.urdf", (loaded) => {
      if (disposed) return;
      robot = loaded;
      robot.rotation.x = -Math.PI / 2;
      scene.add(robot);
    });
    manager.onLoad = () => {
      if (disposed || !robot) return;
      twin = robot.clone() as URDFRobot;
      const glass = new THREE.MeshStandardMaterial({
        color: 0x6fe0f2,
        transparent: true,
        opacity: 0.34,
        depthWrite: false,
        roughness: 0.4,
      });
      twinBase = twin.children.filter((o) => "isURDFVisual" in o);
      twin.traverse((o) => {
        if (o instanceof THREE.Mesh) o.material = glass;
      });
      twin.visible = false;
      scene.add(twin);
      robot.traverse((o) => {
        if (!(o instanceof THREE.Mesh)) return;
        o.castShadow = o.receiveShadow = true;
        const old = o.material as THREE.MeshPhongMaterial;
        const printed = old.color.r > 0.5;
        o.material = new THREE.MeshStandardMaterial({
          color: printed ? 0xffb020 : 0x22292d,
          roughness: printed ? 0.62 : 0.4,
          metalness: printed ? 0 : 0.25,
        });
      });
      setStatus("ready");
    };

    let flight: { from: THREE.Vector3; to: THREE.Vector3; t: number } | null = null;
    goTo.current = (v) => {
      flight = { from: camera.position.clone(), to: new THREE.Vector3(...VIEWS[v]), t: 0 };
    };
    controls.addEventListener("start", () => (flight = null));

    const resize = new ResizeObserver(() => {
      const { clientWidth: w, clientHeight: h } = el;
      if (!w || !h) return;
      renderer.setSize(w, h);
      camera.aspect = w / h;
      camera.fov = camera.aspect < 1.1 ? 52 : 38;
      camera.updateProjectionMatrix();
    });
    resize.observe(el);

    const shown: Pose = {};
    const shownGhost: Pose = {};
    const tip = new THREE.Vector3();
    let last = performance.now();
    let tipSent = 0;
    let slow = 0;
    let quality = 2;
    renderer.setAnimationLoop((now) => {
      // 電腦跟不上就降畫質、少畫幾張，不能讓 3D 拖慢停止鍵
      if (quality === 0 && now - last < 150) return;
      slow = now - last > 70 ? slow + 1 : Math.max(0, slow - 1);
      if (slow > 12 && quality > 0) {
        quality--;
        slow = 0;
        renderer.setPixelRatio(quality ? 1 : 0.5);
        sun.castShadow = quality > 0;
      }
      const dt = Math.min(0.1, (now - last) / 1000);
      last = now;
      const ease = 1 - Math.exp(-dt * 22);
      if (flight) {
        flight.t = Math.min(1, flight.t + dt * 1.8);
        const s = flight.t * flight.t * (3 - 2 * flight.t);
        camera.position.lerpVectors(flight.from, flight.to, s);
        if (flight.t >= 1) flight = null;
      }
      const pose = live().pose.follower ?? live().pose.leader;
      if (robot) {
        // 連上了但還沒校正：不知道真正的姿勢，就不要畫一支假的
        robot.visible = pose !== undefined || live().mode === "off";
        show(robot, shown, pose ?? REST, ease);
        robot.updateMatrixWorld(true);
        const gripper = robot.links.gripper;
        if (gripper) {
          tip.copy(TIP).applyMatrix4(gripper.matrixWorld);
          const i = Math.max(0, count - 1) * 3;
          const far = count ? Math.hypot(tip.x - points[i], tip.y - points[i + 1], tip.z - points[i + 2]) : 1;
          if (count && far > 0.06) count = 0; // 跳太遠（剛連線、斷線）就重新畫
          if (pose && far > 0.0015) {
            if (count === TRAIL) points.copyWithin(0, 3);
            else count++;
            tip.toArray(points, (count - 1) * 3);
            for (let k = 0; k < count; k++) colors.set([0.44, 0.88, 0.95, (k / count) ** 1.4], k * 4);
            trail.setDrawRange(0, count);
            trail.attributes.position.needsUpdate = trail.attributes.color.needsUpdate = true;
          }
          if (now - tipSent > 120) {
            tipSent = now;
            tipRef.current(pose ? { out: (tip.z - PAN.z) * 100, side: (tip.x - PAN.x) * 100, up: tip.y * 100 } : null);
          }
        }
      }
      if (twin) {
        const g = ghostRef.current?.() ?? null;
        twin.visible = g !== null;
        for (const part of twinBase) part.visible = !robot?.visible; // 兩支共用底座，不要疊在一起
        if (g) show(twin, shownGhost, g, ease);
      }
      controls.update();
      renderer.render(scene, camera);
    });

    return () => {
      disposed = true;
      renderer.setAnimationLoop(null);
      resize.disconnect();
      controls.dispose();
      renderer.dispose();
      renderer.domElement.remove();
    };
  }, []);

  useEffect(() => goTo.current?.(view), [view]);

  return (
    <div className="arm3d" ref={host} role="img" aria-label="手臂的即時 3D 畫面">
      {status === "loading" && <p className="arm3d-note">正在載入 3D 手臂…</p>}
      {status === "failed" && <p className="arm3d-note">3D 畫面載入失敗，不影響操作。重新整理頁面再試一次。</p>}
    </div>
  );
}

const REST: Pose = {
  shoulder_pan: 0,
  shoulder_lift: -95,
  elbow_flex: 85,
  wrist_flex: 60,
  wrist_roll: 0,
  gripper: 5,
};
