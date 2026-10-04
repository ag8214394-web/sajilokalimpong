import { useState } from 'react';
import { motion } from 'framer-motion';
import { Check, ShieldCheck } from 'lucide-react';
import { useSceneTimer } from '@/lib/video';
import { EASE, SPRING } from '../Brand';

const STATES = ['Pending', 'Approved', 'Accepted', 'Completed'];
export function Scene4() {
  const [active, setActive] = useState(0);
  useSceneTimer([{ time: 1700, callback: () => setActive(1) }, { time: 2900, callback: () => setActive(2) }, { time: 4000, callback: () => setActive(3) }]);
  return <motion.section className="shot tracking-shot" data-scene="tracking" initial={{ clipPath: 'circle(22% at 37% 46%)' }} animate={{ clipPath: 'circle(130% at 37% 46%)' }} exit={{ opacity: 0, scale: 1.12, rotate: 2 }} transition={{ duration: 0.6, ease: EASE }}>
    <div className="tracking-heading"><motion.div className="approval-label" initial={{ opacity: 0 }} animate={{ opacity: 1 }} transition={{ delay: 0.15 }}><ShieldCheck />Owner-approved providers.</motion.div><motion.h2 initial={{ opacity: 0, y: 12 }} animate={{ opacity: 1, y: 0 }} transition={{ delay: 0.7 }}>Track your<br /><em>booking.</em></motion.h2></div>
    <motion.div className="status-trail" animate={{ scale: [1, 1, 1.08], y: [0, 0, -6] }} transition={{ duration: 5.5, times: [0, 0.82, 1], ease: EASE }}>
      <div className="trail-line"><motion.div animate={{ height: `${active / 3 * 100}%` }} transition={{ duration: 0.6, ease: EASE }} /></div>
      {STATES.map((state, i) => <div className={`status-row ${i <= active ? 'active' : ''}`} key={state}><motion.div className="status-node" animate={{ scale: i === active ? [1, 1.15, 1] : 1, backgroundColor: i <= active ? (i === 3 ? '#2f6b4f' : '#a3213b') : '#f7efe1' }} transition={SPRING}>{i <= active ? <Check strokeWidth={2.5} /> : <span />}</motion.div><div><h3>{state}</h3><p>{['Request submitted', 'Owner assigns a provider', 'Provider accepts the job', 'Provider marks the job done'][i]}</p></div></div>)}
    </motion.div>
    <motion.p className="illustration-note" initial={{ opacity: 0 }} animate={{ opacity: 1 }} transition={{ delay: 1 }}>Booking flow illustration</motion.p>
  </motion.section>;
}