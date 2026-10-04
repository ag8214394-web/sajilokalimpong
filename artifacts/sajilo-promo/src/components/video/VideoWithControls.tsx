import { useCallback, useEffect, useRef, useState } from 'react';
import { ChevronDown, ChevronUp, Pause, Play, Repeat, Volume2, VolumeX } from 'lucide-react';
import VideoTemplate, { SCENE_DURATIONS } from './VideoTemplate';
import { useSceneControls } from './useSceneControls';
import './controls.css';

const SCENE_DETAILS: Record<string, { title: string; filePath: string }> = {
  locality: { title: 'Kalimpong', filePath: 'src/components/video/video_scenes/Scene1.tsx' },
  services: { title: 'Home services', filePath: 'src/components/video/video_scenes/Scene2.tsx' },
  booking: { title: 'Request a service', filePath: 'src/components/video/video_scenes/Scene3.tsx' },
  tracking: { title: 'Booking tracking', filePath: 'src/components/video/video_scenes/Scene4.tsx' },
  contact: { title: 'Sajilo helpline', filePath: 'src/components/video/video_scenes/Scene5.tsx' },
};
function formatTime(ms: number) {
  const seconds = Math.max(0, Math.floor(ms / 1000));
  return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, '0')}`;
}
type PlaybackProps = {
  sceneKeys: string[]; activeIndex: number; activeDuration: number;
  activeStartTime: number; totalDuration: number; tick: number; paused: boolean;
  onJumpTo: (index: number) => void;
};
function PlaybackStatus({ sceneKeys, activeIndex, activeDuration, activeStartTime, totalDuration, tick, paused, onJumpTo }: PlaybackProps) {
  const [elapsed, setElapsed] = useState(0);
  const elapsedBase = useRef(0);
  useEffect(() => { setElapsed(0); elapsedBase.current = 0; }, [tick]);
  useEffect(() => {
    if (paused) return;
    const start = performance.now();
    const id = window.setInterval(() => setElapsed(elapsedBase.current + performance.now() - start), 60);
    return () => {
      window.clearInterval(id);
      elapsedBase.current += performance.now() - start;
    };
  }, [tick, paused]);
  const progress = Math.min(1, elapsed / activeDuration);
  const totalElapsed = Math.min(totalDuration, activeStartTime + Math.min(elapsed, activeDuration));
  return <>
    <div className="scene-segments">{sceneKeys.map((key, i) => <button key={key} aria-label={`Jump to scene ${i + 1}`} title={SCENE_DETAILS[key].title} aria-current={i === activeIndex ? 'true' : undefined} onClick={() => onJumpTo(i)}><span style={{ width: `${i === activeIndex ? progress * 100 : 0}%` }} /></button>)}</div>
    <span className="scene-count">{activeIndex + 1}/{sceneKeys.length}</span>
    <span className="playback-time" role="timer" aria-label={`Playback time ${formatTime(totalElapsed)} of ${formatTime(totalDuration)}`}>{formatTime(totalElapsed)} / {formatTime(totalDuration)}</span>
  </>;
}

export default function VideoWithControls() {
  const controls = useSceneControls(SCENE_DURATIONS);
  const { sceneKeys, paused, locked, mountKey, durations, onSceneChange, jumpTo, toggleLock, togglePause } = controls;
  const [muted, setMuted] = useState(false);
  const [collapsed, setCollapsed] = useState(false);
  const [hovering, setHovering] = useState(false);
  const [tapPinned, setTapPinned] = useState(false);
  const sensorRef = useRef<HTMLDivElement>(null);
  const isIframed = typeof window !== 'undefined' && window.self !== window.top;
  const handleJumpTo = useCallback((index: number) => {
    jumpTo(index);
    const details = SCENE_DETAILS[sceneKeys[index]];
    if (!details?.filePath) return;
    window.parent.postMessage({ type: 'REPLIT_VIDEO_SCENE_SELECTED', payload: { sceneIndex: index, sceneCount: sceneKeys.length, sceneTitle: details.title, filePath: details.filePath, lineNumber: 1 } }, '*');
  }, [jumpTo, sceneKeys]);
  useEffect(() => {
    if (!paused) return;
    const frozen = document.getAnimations().filter(a => a.playState === 'running');
    frozen.forEach(a => a.pause());
    return () => frozen.forEach(a => a.play());
  }, [paused]);
  useEffect(() => {
    if (!(collapsed && tapPinned)) return;
    const outside = (e: PointerEvent) => {
      if (e.pointerType !== 'mouse' && sensorRef.current && !sensorRef.current.contains(e.target as Node)) setTapPinned(false);
    };
    document.addEventListener('pointerdown', outside);
    return () => document.removeEventListener('pointerdown', outside);
  }, [collapsed, tapPinned]);
  const toggleCollapsed = () => {
    if (!collapsed) { setHovering(false); setTapPinned(false); }
    setCollapsed(v => !v);
  };
  if (!isIframed) return <VideoTemplate />;
  const barVisible = !collapsed || hovering || tapPinned;
  return <div className="preview-wrapper">
    <VideoTemplate key={mountKey} durations={durations} loop paused={paused} muted={muted} onSceneChange={onSceneChange} />
    <div ref={sensorRef} className="controls-sensor" onPointerEnter={e => { if (e.pointerType === 'mouse') setHovering(true); }} onPointerLeave={e => { if (e.pointerType === 'mouse') setHovering(false); }} onPointerDown={e => { if (e.pointerType !== 'mouse' && collapsed) setTapPinned(true); }}>
      <div className="controls-filler" aria-hidden="true" />
      <div className={`control-bar ${barVisible ? 'visible' : ''}`} aria-hidden={!barVisible}>
        <button onClick={togglePause} title={paused ? 'Play' : 'Pause'} aria-label={paused ? 'Play' : 'Pause'}>{paused ? <Play /> : <Pause />}</button>
        <button onClick={toggleLock} aria-pressed={locked} title="Loop current scene" aria-label={locked ? 'Loop current scene: on' : 'Loop current scene: off'}>{<Repeat />}</button>
        <button onClick={() => setMuted(v => !v)} title={muted ? 'Unmute music' : 'Mute music'} aria-label={muted ? 'Unmute music' : 'Mute music'} aria-pressed={muted}>{muted ? <VolumeX /> : <Volume2 />}</button>
        <span className="controls-divider" />
        <PlaybackStatus {...controls} onJumpTo={handleJumpTo} />
        <button onClick={toggleCollapsed} aria-expanded={!collapsed} aria-label={collapsed ? 'Show controls' : 'Hide controls'} title={collapsed ? 'Show controls' : 'Hide controls'}>{collapsed ? <ChevronUp /> : <ChevronDown />}</button>
      </div>
    </div>
  </div>;
}