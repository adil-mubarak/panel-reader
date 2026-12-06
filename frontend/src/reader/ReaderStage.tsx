import { MouseEvent, PointerEvent, useEffect, useLayoutEffect, useRef, useState } from "react";
import { FocusFrame, calculateCamera } from "./engine/camera";
import { FrameOverlay } from "./debug/FrameOverlay";
import { Icon } from "../ui/Icon";
import { classifySwipe, type Side } from "./reader-input";

export interface ReaderPage { number: number; width: number; height: number; image_url: string; frames: FocusFrame[] }

interface Props {
  title: string; page: ReaderPage; mode: "page" | "panel"; panelIndex: number; showDebug: boolean;
  zoom: number; pan: { x: number; y: number }; fit: "page" | "width"; frameDuration: number; pageDuration: number;
  /** Right-to-left reading: only changes the tap-zone labels; App maps visual sides to steps. */
  rtl: boolean;
  onZoom: (value: number) => void; onPan: (value: { x: number; y: number }) => void;
  /** Tap zone or swipe toward a visual side (-1 = left, 1 = right). */
  onStep: (side: Side) => void;
  /** A tap on the middle of the stage (not a drag, not a tap zone). */
  onTap: (pointerType: string) => void;
  onFailure: (message: string) => void;
}

/** Pointer travel (CSS px) before a press counts as a drag rather than a tap. */
const DRAG_SLOP = 8;

export function ReaderStage(props: Props) {
  const stageRef = useRef<HTMLElement>(null);
  const drag = useRef<{ id: number; x: number; y: number; originX: number; originY: number } | null>(null);
  const gesture = useRef<{ id: number; x: number; y: number; time: number; originX: number; originY: number; moved: boolean; multiTouch: boolean; onTapZone: boolean } | null>(null);
  const pointers = useRef(new Set<number>());
  const suppressClick = useRef(false);
  const propsRef = useRef(props);
  propsRef.current = props;
  const [viewport, setViewport] = useState({ width: 0, height: 0 });
  const [chromeInsets, setChromeInsets] = useState({ top: 0, bottom: 0 });
  const [previous, setPrevious] = useState<ReaderPage | null>(null);
  const currentRef = useRef(props.page);
  const frames = props.page.frames.filter((frame) => frame.isEnabled).sort((a, b) => a.order - b.order);
  const focus = frames[props.panelIndex] ?? fallbackFrame();

  useLayoutEffect(() => {
    if (currentRef.current.image_url === props.page.image_url) return;
    setPrevious(currentRef.current);
    currentRef.current = props.page;
    const timer = window.setTimeout(() => setPrevious(null), props.pageDuration + 40);
    return () => window.clearTimeout(timer);
  }, [props.page, props.pageDuration]);

  useEffect(() => {
    const stage = stageRef.current;
    if (!stage) return;
    const observer = new ResizeObserver(([entry]) => setViewport({ width: entry.contentRect.width, height: entry.contentRect.height }));
    observer.observe(stage);
    return () => observer.disconnect();
  }, []);

  // Measure the reader chrome (top bar and dock) that overlays this stage.
  useEffect(() => {
    const shell = stageRef.current?.closest(".reader-shell");
    const top = shell?.querySelector<HTMLElement>(".r-top") ?? null;
    const bottom = shell?.querySelector<HTMLElement>(".r-bottom") ?? null;
    const measure = () => setChromeInsets((current) => {
      const next = { top: top?.offsetHeight ?? 0, bottom: bottom?.offsetHeight ?? 0 };
      return current.top === next.top && current.bottom === next.bottom ? current : next;
    });
    measure();
    const observer = new ResizeObserver(measure);
    if (top) observer.observe(top);
    if (bottom) observer.observe(bottom);
    return () => observer.disconnect();
  }, []);

  // The reader's top bar and dock overlay the stage. Fit the frame into the band between them so
  // neither covers it. Their layout height does not change when they auto-hide (they only slide
  // out), so the camera stays still when the chrome hides or reappears.
  const visible = { width: viewport.width, height: Math.max(1, viewport.height - chromeInsets.top - chromeInsets.bottom) };
  const padding = Math.min(48, visible.width * .04, visible.height * .04);
  const fitted = props.mode === "panel"
    ? calculateCamera({ viewportWidth: visible.width, viewportHeight: visible.height, pageWidth: props.page.width, pageHeight: props.page.height, frame: focus, padding, maxScale: 8 })
    : fitCamera(props.page, visible, padding, props.fit);
  const base = { ...fitted, y: fitted.y + chromeInsets.top };
  const scale = base.scale * props.zoom;
  const transform = `translate3d(${base.x + props.pan.x}px, ${base.y + props.pan.y}px, 0) scale(${scale})`;

  // Native, non-passive listener: React's onWheel is passive, so preventDefault there cannot stop the
  // browser from scrolling or, with Ctrl held, zooming the whole page.
  useEffect(() => {
    const stage = stageRef.current;
    if (!stage) return;
    function wheel(event: globalThis.WheelEvent) {
      event.preventDefault();
      const current = propsRef.current;
      if (event.ctrlKey || event.metaKey) {
        // Ctrl+wheel and trackpad pinch (which browsers report as Ctrl+wheel). Line-mode deltas are
        // scaled to pixels and each event is capped so one mouse notch is a moderate step.
        const delta = Math.max(-50, Math.min(50, event.deltaY * (event.deltaMode === 1 ? 16 : 1)));
        current.onZoom(current.zoom * Math.exp(-delta * .006));
        return;
      }
      // Plain wheel: unchanged behaviour (zoom).
      current.onZoom(current.zoom * Math.exp(-event.deltaY * .0015));
    }
    stage.addEventListener("wheel", wheel, { passive: false });
    return () => stage.removeEventListener("wheel", wheel);
  }, []);

  function pointerDown(event: PointerEvent) {
    pointers.current.add(event.pointerId);
    if (pointers.current.size > 1) {
      // Second finger: a pinch, never a pan or a swipe.
      drag.current = null;
      if (gesture.current) gesture.current.multiTouch = true;
      return;
    }
    if (event.button !== 0) return;
    suppressClick.current = false;
    event.currentTarget.setPointerCapture(event.pointerId);
    drag.current = { id: event.pointerId, x: event.clientX, y: event.clientY, originX: props.pan.x, originY: props.pan.y };
    gesture.current = { id: event.pointerId, x: event.clientX, y: event.clientY, time: event.timeStamp, originX: props.pan.x, originY: props.pan.y, moved: false, multiTouch: false, onTapZone: !!(event.target as Element).closest(".tap-zone") };
  }
  function pointerMove(event: PointerEvent) {
    const current = gesture.current;
    if (current && current.id === event.pointerId && !current.moved && Math.hypot(event.clientX - current.x, event.clientY - current.y) > DRAG_SLOP) current.moved = true;
    if (!drag.current || drag.current.id !== event.pointerId) return;
    props.onPan({ x: drag.current.originX + event.clientX - drag.current.x, y: drag.current.originY + event.clientY - drag.current.y });
  }
  function pointerEnd(event: PointerEvent, cancelled: boolean) {
    pointers.current.delete(event.pointerId);
    if (drag.current?.id === event.pointerId) drag.current = null;
    const current = gesture.current;
    if (!current || current.id !== event.pointerId) return;
    gesture.current = null;
    if (cancelled) return;
    if (current.moved || current.multiTouch) {
      // A drag never also activates the tap zone it started on.
      suppressClick.current = true;
      const side = classifySwipe({
        dx: event.clientX - current.x, dy: event.clientY - current.y, dt: event.timeStamp - current.time,
        width: stageRef.current?.clientWidth ?? 0, zoomed: props.zoom > 1.01, multiTouch: current.multiTouch,
      });
      if (side) {
        // A swipe is navigation, not a pan: put the page back where the drag started.
        props.onPan({ x: current.originX, y: current.originY });
        props.onStep(side);
      }
      return;
    }
    if (!current.onTapZone) props.onTap(event.pointerType);
  }
  function clickCapture(event: MouseEvent) {
    if (!suppressClick.current) return;
    suppressClick.current = false;
    event.preventDefault();
    event.stopPropagation();
  }

  return <section className={`interactive-stage ${props.mode}-stage`} ref={stageRef} onPointerDown={pointerDown} onPointerMove={pointerMove} onPointerUp={(event) => pointerEnd(event, false)} onPointerCancel={(event) => pointerEnd(event, true)} onClickCapture={clickCapture}>
    {previous && <div className="reader-layer outgoing"><img src={previous.image_url} alt="" /></div>}
    <div className={`reader-layer current${previous ? " entering" : ""}`} style={{ width: props.page.width, height: props.page.height, transform, transitionDuration: `${props.mode === "panel" ? props.frameDuration : 0}ms`, animationDuration: `${props.pageDuration}ms` }}>
      <img src={props.page.image_url} alt={`${props.title}, page ${props.page.number}`} draggable={false} onError={() => props.onFailure(`Page ${props.page.number} could not be displayed.`)} />
      {props.mode === "panel" && focus.maskOpacity > 0 && focus.frameType !== "full_page" && <FrameMask frame={focus} page={props.page} />}
      {props.mode === "panel" && props.showDebug && <FrameOverlay frames={frames} selected={props.panelIndex} />}
    </div>
    {/* Visual sides: with right-to-left reading the left zone goes forward. */}
    <button className="tap-zone previous-zone" aria-label={props.rtl ? "Next" : "Previous"} onClick={() => props.onStep(-1)}><span className="side-nav glass"><Icon name="back" /></span></button>
    <button className="tap-zone next-zone" aria-label={props.rtl ? "Previous" : "Next"} onClick={() => props.onStep(1)}><span className="side-nav glass"><Icon name="next" /></span></button>
    {props.mode === "panel" && <div className="frame-indicator">{String(props.panelIndex + 1).padStart(2, "0")} / {String(frames.length).padStart(2, "0")}</div>}
  </section>;
}

function fitCamera(page: ReaderPage, viewport: { width: number; height: number }, padding: number, fit: "page" | "width") {
  const scale = fit === "width" ? (viewport.width - padding * 2) / page.width : Math.min((viewport.width - padding * 2) / page.width, (viewport.height - padding * 2) / page.height);
  return { scale, x: (viewport.width - page.width * scale) / 2, y: (viewport.height - page.height * scale) / 2 };
}
function fallbackFrame(): FocusFrame { return { name: "Full page", order: 1, shapeType: "rectangle", frameType: "full_page", x: 0, y: 0, width: 1, height: 1, polygon: [], fitMode: "contain", paddingPercent: 2, maskOpacity: 0, transitionDurationMs: 0, easing: "linear", source: "manual", isEnabled: true }; }
function FrameMask({ frame, page }: { frame: FocusFrame; page: ReaderPage }) {
  const id = `reader-mask-${page.number}-${frame.id ?? frame.order}`;
  const hole = frame.shapeType === "polygon" ? <polygon points={frame.polygon.map((p) => `${p.x * page.width},${p.y * page.height}`).join(" ")} fill="black" /> : <rect x={frame.x * page.width} y={frame.y * page.height} width={frame.width * page.width} height={frame.height * page.height} fill="black" />;
  return <svg className="active-frame-mask" viewBox={`0 0 ${page.width} ${page.height}`}><defs><mask id={id}><rect width={page.width} height={page.height} fill="white" />{hole}</mask></defs><rect width={page.width} height={page.height} fill={`rgba(0,0,0,${frame.maskOpacity})`} mask={`url(#${id})`} /></svg>;
}
