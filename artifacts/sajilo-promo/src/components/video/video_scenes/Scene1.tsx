import { motion } from 'framer-motion';
import { MapPin } from 'lucide-react';
import { Brand, EASE, Ring, SPRING } from '../Brand';

export function Scene1() {
  return <motion.section className="shot locality" data-scene="locality" initial={{ opacity: 1 }} exit={{ opacity: 0, scale: 1.14, transition: { duration: 0.55 } }}>
    <svg className="hills" viewBox="0 0 600 600" fill="none" aria-hidden="true">
      {[0, 1, 2].map((i) => <motion.path key={i} d={`M-40 ${340 + i * 60} Q140 ${110 + i * 45} 310 ${340 + i * 55} T650 ${300 + i * 55}`} stroke={i === 0 ? '#eba33a' : '#f7efe1'} strokeOpacity={i === 0 ? 0.65 : 0.13} strokeWidth="2" initial={{ pathLength: 0 }} animate={{ pathLength: 1 }} transition={{ delay: 0.45 + i * 0.35, duration: 2 }} />)}
    </svg>
    <div className="opening-copy">
      <motion.p className="eyebrow" initial={{ letterSpacing: '0.3em' }} animate={{ letterSpacing: '0.15em' }} transition={{ duration: 0.5 }}>KALIMPONG</motion.p>
      <motion.p className="location-sub" initial={{ opacity: 0, y: 8 }} animate={{ opacity: 1, y: 0 }} transition={{ delay: 0.5 }}>West Bengal, India</motion.p>
      <h1><motion.span initial={{ clipPath: 'inset(0 0 100% 0)' }} animate={{ clipPath: 'inset(0 0 0% 0)' }} transition={{ delay: 0.95, duration: 0.6, ease: EASE }}>The right<br />hands.</motion.span><motion.em initial={{ opacity: 0, y: 18 }} animate={{ opacity: 1, y: 0 }} transition={{ delay: 1.5, duration: 0.5 }}>One lane away.</motion.em></h1>
    </div>
    <motion.div className="pin-hero" initial={{ scale: 0.75, rotate: -8 }} animate={{ scale: [0.75, 1.05, 1, 1, 1.5], rotate: [-8, 3, 0, 0, 8] }} transition={{ duration: 4.5, times: [0, 0.12, 0.24, 0.8, 1], ease: EASE }}>
      <Ring delay={0.25} /><Ring delay={0.9} /><MapPin strokeWidth={1.3} />
      <motion.div className="pin-dot" initial={{ scale: 0 }} animate={{ scale: 1 }} transition={{ delay: 0.3, ...SPRING }} />
    </motion.div>
    <motion.div className="opening-brand" initial={{ opacity: 0, y: 15 }} animate={{ opacity: 1, y: 0 }} transition={{ delay: 2.05 }}><Brand /></motion.div>
  </motion.section>;
}