import { motion } from 'framer-motion';
import { Phone } from 'lucide-react';
import { EASE, Ring } from '../Brand';

export function Scene5() {
  return <motion.section className="shot contact-shot" data-scene="contact" initial={{ clipPath: 'circle(22% at 32% 72%)' }} animate={{ clipPath: 'circle(130% at 32% 72%)' }} exit={{ opacity: 0, scale: 1.07 }} transition={{ duration: 0.6, ease: EASE }}>
    <motion.div className="final-mark" initial={{ rotate: -12, scale: 0.85 }} animate={{ rotate: [-12, 0, 0, 7], scale: [0.85, 1, 1, 1.13] }} transition={{ duration: 4.5, times: [0, 0.16, 0.82, 1], ease: EASE }}><Ring delay={3.0} /><img src={`${import.meta.env.BASE_URL}favicon.svg`} alt="Sajilo house mark" /></motion.div>
    <motion.h1 className="final-wordmark" initial={{ clipPath: 'inset(0 0 100% 0)' }} animate={{ clipPath: 'inset(0 0 0% 0)' }} transition={{ duration: 0.45 }}>Sajilo</motion.h1>
    <motion.p className="final-tagline" initial={{ opacity: 0, y: 12 }} animate={{ opacity: 1, y: 0 }} transition={{ delay: 0.45 }}>Local help.<br />Made easier.</motion.p>
    <motion.div className="helpline" initial={{ opacity: 0 }} animate={{ opacity: 1 }} transition={{ delay: 1.25 }}><p><Phone /> HELP LINE</p><motion.strong initial={{ y: 15, opacity: 0 }} animate={{ y: 0, opacity: 1 }} transition={{ delay: 1.5, duration: 0.4 }}>9641272924</motion.strong><motion.div className="contact-rule" initial={{ scaleX: 0 }} animate={{ scaleX: 1 }} transition={{ delay: 2, duration: 0.7, ease: EASE }} /></motion.div>
    <motion.p className="final-location" initial={{ opacity: 0 }} animate={{ opacity: 1 }} transition={{ delay: 0.9 }}>KALIMPONG<br /><span>WEST BENGAL · INDIA</span></motion.p>
  </motion.section>;
}