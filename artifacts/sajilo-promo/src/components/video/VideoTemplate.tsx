import { useEffect, useRef } from 'react';
import { VideoCanvas, VideoPausedContext, useVideoPlayer } from '@/lib/video';
import { AnimatePresence, motion } from 'framer-motion';
import { Scene1 } from './video_scenes/Scene1';
import { Scene2 } from './video_scenes/Scene2';
import { Scene3 } from './video_scenes/Scene3';
import { Scene4 } from './video_scenes/Scene4';
import { Scene5 } from './video_scenes/Scene5';
import './film.css';

export const SCENE_DURATIONS = {
  locality: 4500,
  services: 5000,
  booking: 5500,
  tracking: 5500,
  contact: 4500,
};
const VIDEO_ASPECT_RATIO = '9:16' as const;
const SCENES = { locality: Scene1, services: Scene2, booking: Scene3, tracking: Scene4, contact: Scene5 };
const SCENE_START_SEC: Record<string, number> = {};
let cumulativeMs = 0;
for (const [key, duration] of Object.entries(SCENE_DURATIONS)) {
  SCENE_START_SEC[key] = cumulativeMs / 1000;
  cumulativeMs += duration;
}

export default function VideoTemplate({
  durations = SCENE_DURATIONS, loop = true, paused = false, muted = false, onSceneChange,
}: {
  durations?: Record<string, number>;
  loop?: boolean;
  paused?: boolean;
  muted?: boolean;
  onSceneChange?: (key: string) => void;
} = {}) {
  const { currentSceneKey } = useVideoPlayer({ durations, loop, paused });
  const baseSceneKey = currentSceneKey.replace(/_r[12]$/, '') as keyof typeof SCENES;
  const sceneIndex = Object.keys(SCENE_DURATIONS).indexOf(baseSceneKey);
  const Scene = SCENES[baseSceneKey];
  const audioRef = useRef<HTMLAudioElement>(null);
  const lastSceneKey = useRef<string | null>(null);
  useEffect(() => { onSceneChange?.(currentSceneKey); }, [currentSceneKey, onSceneChange]);
  useEffect(() => {
    const audio = audioRef.current;
    if (!audio) return;
    audio.volume = 0.45;
    if (paused) { audio.pause(); return; }
    if (lastSceneKey.current !== currentSceneKey) {
      lastSceneKey.current = currentSceneKey;
      const target = SCENE_START_SEC[baseSceneKey] ?? 0;
      if (Math.abs(audio.currentTime - target) > 0.18) audio.currentTime = target;
    }
    audio.play().catch(() => {});
  }, [currentSceneKey, baseSceneKey, muted, paused]);
  // A user gesture can unlock browser audio when unmuted autoplay was blocked.
  useEffect(() => {
    const unlock = () => { if (!paused) audioRef.current?.play().catch(() => {}); };
    window.addEventListener('pointerup', unlock);
    return () => window.removeEventListener('pointerup', unlock);
  }, [paused]);
  return (
    <VideoPausedContext.Provider value={paused}>
    <VideoCanvas aspectRatio={VIDEO_ASPECT_RATIO} className="film">
      <motion.div className="camera" initial={false} animate={{ scale: 1.015, rotate: sceneIndex % 2 === 0 ? 0 : 0.4 }} transition={{ duration: 1 }}>
        <AnimatePresence mode="sync">
          {Scene && <Scene key={currentSceneKey} />}
        </AnimatePresence>
      </motion.div>
      <audio ref={audioRef} src={`${import.meta.env.BASE_URL}audio/bg_music.mp3`} preload="auto" autoPlay muted={muted} />
    </VideoCanvas>
    </VideoPausedContext.Provider>
  );
}