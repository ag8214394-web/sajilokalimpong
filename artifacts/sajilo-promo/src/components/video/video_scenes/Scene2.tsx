import { useState } from 'react';
import { AnimatePresence, motion } from 'framer-motion';
import { Sparkles, Wrench, Zap } from 'lucide-react';
import { useSceneTimer } from '@/lib/video';
import { EASE, SPRING } from '../Brand';

const TRADES = [{ name: 'Plumbing', Icon: Wrench }, { name: 'Electrician', Icon: Zap }, { name: 'Home Cleaning', Icon: Sparkles }];

export function Scene2() {
  const [trade, setTrade] = useState(0);
  useSceneTimer([{ time: 1550, callback: () => setTrade(1) }, { time: 2950, callback: () => setTrade(2) }]);
  const { Icon, name } = TRADES[trade];
  return <motion.section className="shot services-shot" data-scene="services" initial={{ clipPath: 'circle(18% at 50% 63%)', scale: 1.15 }} animate={{ clipPath: 'circle(120% at 50% 63%)', scale: 1 }} exit={{ scale: 0.92, opacity: 0, rotate: -3 }} transition={{ duration: 0.55, ease: EASE }}>
    <div className="split-field" />
    <div className="service-heading"><p className="eyebrow">SAJILO SERVICES</p><h2>Help for<br /><em>your home.</em></h2></div>
    <motion.div className="tool-disc" initial={{ rotate: -12, scale: 1.18 }} animate={{ rotate: [-12, 0, 0, 5], scale: [1.18, 1, 1, 0.93] }} transition={{ duration: 5, times: [0, 0.13, 0.84, 1], ease: EASE }}>
      <div className="disc-rule" />
      <AnimatePresence mode="sync"><motion.div className="tool" key={trade} initial={{ scale: 0.65, opacity: 0, rotate: -35 }} animate={{ scale: 1, opacity: 1, rotate: 0 }} exit={{ scale: 1.3, opacity: 0, rotate: 35 }} transition={SPRING}><Icon strokeWidth={1.15} /></motion.div></AnimatePresence>
      <motion.div className="tool-orbit" animate={{ rotate: 360 }} transition={{ duration: 9, repeat: Infinity, ease: 'linear' }}><span /></motion.div>
    </motion.div>
    <div className="trade-name"><AnimatePresence mode="sync"><motion.h3 key={trade} initial={{ opacity: 0, y: 18 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0, y: -16 }} transition={{ duration: 0.3 }}>{name}</motion.h3></AnimatePresence></div>
    <motion.p className="service-caption" initial={{ opacity: 0 }} animate={{ opacity: 1 }} transition={{ delay: 3.8 }}>Find local services on Sajilo</motion.p>
  </motion.section>;
}