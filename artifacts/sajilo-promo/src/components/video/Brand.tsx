import { motion } from 'framer-motion';

export const EASE = [0.22, 1, 0.36, 1] as const;
export const SPRING = { type: 'spring' as const, stiffness: 320, damping: 22 };

export function Brand({ large = false }: { large?: boolean }) {
  return <div className={`brand-lockup ${large ? 'large' : ''}`}><span className="house-mark"><img src={`${import.meta.env.BASE_URL}favicon.svg`} alt="" /></span><span>Sajilo</span></div>;
}

export function Ring({ delay = 0, className = '' }: { delay?: number; className?: string }) {
  return <motion.div className={`ripple ${className}`} initial={{ opacity: 0.7, scale: 0.5 }} animate={{ opacity: [0.7, 0.35, 0], scale: [0.5, 1.15, 1.65] }} transition={{ duration: 1.5, delay, repeat: Infinity, repeatDelay: 0.4, ease: EASE }} />;
}