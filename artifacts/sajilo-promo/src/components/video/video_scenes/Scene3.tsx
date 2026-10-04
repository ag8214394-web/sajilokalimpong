import { motion } from 'framer-motion';
import { MapPin } from 'lucide-react';
import { EASE, Ring } from '../Brand';

export function Scene3() {
  return <motion.section className="shot booking-shot" data-scene="booking" initial={{ opacity: 0.9, clipPath: 'circle(24% at 50% 57%)' }} animate={{ opacity: 1, clipPath: 'circle(120% at 50% 57%)' }} exit={{ opacity: 0, scale: 1.18 }} transition={{ duration: 0.6, ease: EASE }}>
    <div className="booking-heading"><p className="eyebrow">LOCAL SERVICES, LESS HASSLE</p><motion.h2 initial={{ opacity: 0, y: 12 }} animate={{ opacity: 1, y: 0 }} transition={{ delay: 0.15 }}>Choose.<br />Pin. Request.</motion.h2><motion.p className="location-sub" initial={{ opacity: 0 }} animate={{ opacity: 1 }} transition={{ delay: 0.7 }}>Kalimpong, West Bengal, India</motion.p></div>
    <motion.div className="device" initial={{ scale: 1.3, rotate: 7 }} animate={{ scale: [1.3, 1, 1, 1.2], rotate: [7, -2, -2, 1] }} transition={{ duration: 5.5, times: [0, 0.14, 0.82, 1], ease: EASE }}>
      <div className="device-notch" /><div className="device-screen"><img src={`${import.meta.env.BASE_URL}images/sajilo-screen.jpg`} alt="Actual Sajilo homepage" />
      <motion.div className="map-tile" initial={{ scaleY: 0, opacity: 0 }} animate={{ scaleY: 1, opacity: 1 }} transition={{ delay: 2, duration: 0.5, ease: EASE }}>
        <svg viewBox="0 0 300 180" className="street-map" aria-hidden="true"><rect width="300" height="180" fill="#e9e2d2" /><path d="M-20 135Q80 60 330 120M40-20Q160 60 100 200M180-20Q190 95 300 180" stroke="#fffaf0" strokeWidth="19" fill="none" /><path d="M-20 135Q80 60 330 120M40-20Q160 60 100 200M180-20Q190 95 300 180" stroke="#b8ad97" strokeWidth="1" fill="none" /></svg>
        <motion.div className="map-pin" initial={{ y: -30, opacity: 0 }} animate={{ y: 0, opacity: 1 }} transition={{ delay: 2.5 }}><Ring delay={2.5} /><MapPin fill="#a3213b" color="#fffaf0" strokeWidth={1.5} /></motion.div>
        <p>Place your location pin</p>
      </motion.div></div>
      <motion.div className="request-note" initial={{ opacity: 0, y: 10 }} animate={{ opacity: 1, y: 0 }} transition={{ delay: 3.45 }}>Request your service</motion.div>
    </motion.div>
  </motion.section>;
}