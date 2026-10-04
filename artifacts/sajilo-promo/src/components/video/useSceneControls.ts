import { useCallback, useMemo, useState } from 'react';

export function stripRepeatSuffix(key: string) {
  return key.replace(/_r[12]$/, '');
}

export function useSceneControls(baseDurations: Record<string, number>) {
  const sceneKeys = useMemo(() => Object.keys(baseDurations), [baseDurations]);
  const [activeIndex, setActiveIndex] = useState(0);
  const [locked, setLocked] = useState(false);
  const [paused, setPaused] = useState(false);
  const [mountKey, setMountKey] = useState(0);
  const [tick, setTick] = useState(0);
  const durations = useMemo(() => {
    const key = sceneKeys[activeIndex];
    if (locked) return { [`${key}_r1`]: baseDurations[key], [`${key}_r2`]: baseDurations[key] };
    const rotated: Record<string, number> = {};
    for (let i = 0; i < sceneKeys.length; i++) {
      const k = sceneKeys[(activeIndex + i) % sceneKeys.length];
      rotated[k] = baseDurations[k];
    }
    return rotated;
  }, [activeIndex, locked, baseDurations, sceneKeys]);
  const onSceneChange = useCallback((key: string) => {
    const index = sceneKeys.indexOf(stripRepeatSuffix(key));
    if (index >= 0) setActiveIndex(index);
    setTick(t => t + 1);
  }, [sceneKeys]);
  const jumpTo = useCallback((index: number) => {
    setActiveIndex(index);
    setPaused(false);
    setMountKey(k => k + 1);
    setTick(t => t + 1);
  }, []);
  const toggleLock = useCallback(() => {
    setLocked(v => !v);
    setPaused(false);
    setMountKey(k => k + 1);
    setTick(t => t + 1);
  }, []);
  const togglePause = useCallback(() => setPaused(v => !v), []);
  return {
    sceneKeys, activeIndex, locked, paused, mountKey, tick, durations,
    activeDuration: baseDurations[sceneKeys[activeIndex]],
    activeStartTime: sceneKeys.slice(0, activeIndex).reduce((t, k) => t + baseDurations[k], 0),
    totalDuration: Object.values(baseDurations).reduce((t, d) => t + d, 0),
    onSceneChange, jumpTo, toggleLock, togglePause,
  };
}