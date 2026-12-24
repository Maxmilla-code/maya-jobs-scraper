// One job as a sheet of notebook paper. It handles three gestures and their animations:
//   - swipe right / left  -> save / skip: drag the card, release past a distance or speed
//   - double-click or double-tap -> "turn the page": a 3D flip from the left edge
//   - single tap          -> expand or collapse the full description
// Buttons and keyboard shortcuts live in App.jsx and call the same onSave / onSkip / onNext, with
// `turn` telling this component which exit animation to play.
import { useEffect, useRef, useState } from 'react';
import { motion, useIsPresent, useMotionValue, useTransform } from 'framer-motion';
import { SOURCE_CREDITS, fitBadges, jobMeta, postedTitle } from '../lib/format.js';

const SWIPE_DISTANCE = 120; // px dragged before a release counts as a swipe
const SWIPE_VELOCITY = 600; // px/s: a short fast flick also counts
const DOUBLE_TAP_MS = 280; // two taps within this window turn the page; a lone tap waits this long, then expands
const LONG_DESCRIPTION = 320; // characters; shorter descriptions get no "Read the full description" button

// The page turn carries its own perspective and only while it runs, so a card at rest renders
// `transform: none` and its ruled lines are not drawn on a 3D layer. Perspective 0 is left out
// of the transform, and it must be set instantly: animating it up from 0 distorts the card.
const PERSPECTIVE = 1800;
const turning = { transformPerspective: PERSPECTIVE, backfaceVisibility: 'hidden' };
const instant = { duration: 0 };

// `turn` is how the deck moved: skip / save (swipe), next (page flip), back (flip backwards).
const variants = {
  enter: (turn) =>
    turn === 'back'
      ? { ...turning, rotateY: -110, originX: 0, opacity: 0.4, zIndex: 2 }
      : turn === 'next'
        ? { opacity: 1, zIndex: 0 }
        : { scale: 0.96, opacity: 0, zIndex: 0 },
  center: {
    x: 0,
    rotateY: 0,
    scale: 1,
    opacity: 1,
    zIndex: 1,
    transition: { duration: 0.4, ease: [0.2, 0.7, 0.3, 1] },
    transitionEnd: { originX: 0.5, transformPerspective: 0, backfaceVisibility: 'visible' },
  },
  exit: (turn) => {
    switch (turn) {
      case 'skip':
        return { x: -640, opacity: 0, zIndex: 2, transition: { duration: 0.35, ease: 'easeIn' } };
      case 'save':
        return { x: 640, opacity: 0, zIndex: 2, transition: { duration: 0.35, ease: 'easeIn' } };
      case 'next':
        return {
          ...turning,
          rotateY: -110,
          originX: 0,
          opacity: 0.2,
          zIndex: 2,
          transition: { duration: 0.45, ease: 'easeIn', transformPerspective: instant, originX: instant },
        };
      default:
        return { opacity: 0, scale: 0.97, zIndex: 0, transition: { duration: 0.3 } };
    }
  },
};

/**
 * @param {object} job one entry of jobs.json
 * @param {string} status "new" | "saved" | "skipped" | "applied"; a stamp is drawn when it is not "new"
 * @param {number} position 1-based position in the deck ("Job N of M")
 * @param {number} total deck size
 * @param {string} turn how the deck last moved ('skip' | 'save' | 'next' | 'back'); picks the animation variant
 */
export default function JobCard({ job, status, position, total, turn, onSkip, onSave, onNext }) {
  const [expanded, setExpanded] = useState(false);
  // False while AnimatePresence is playing this card's exit; the card then ignores clicks and drags.
  const isPresent = useIsPresent();
  // The card follows the pointer in x; rotation and the green/grey tint are derived from that one value.
  const x = useMotionValue(0);
  const rotate = useTransform(x, [-300, 300], [-15, 15]);
  const skipTint = useTransform(x, [-160, 0], [0.5, 0]);
  const saveTint = useTransform(x, [0, 160], [0, 0.5]);
  const tapTimer = useRef(null);
  const lastTap = useRef(0);

  useEffect(() => () => clearTimeout(tapTimer.current), []);

  // A release counts as a swipe if the card went far enough or was flicked fast enough.
  const handleDragEnd = (_event, info) => {
    if (info.offset.x > SWIPE_DISTANCE || info.velocity.x > SWIPE_VELOCITY) onSave();
    else if (info.offset.x < -SWIPE_DISTANCE || info.velocity.x < -SWIPE_VELOCITY) onSkip();
  };

  // One handler for mouse and touch: a second tap within DOUBLE_TAP_MS turns the page,
  // a lone tap toggles the full description once the window has passed.
  const handleTap = (event) => {
    if (event.target.closest('a, button')) return;
    const now = Date.now();
    if (now - lastTap.current < DOUBLE_TAP_MS) {
      clearTimeout(tapTimer.current);
      lastTap.current = 0;
      onNext();
      return;
    }
    lastTap.current = now;
    clearTimeout(tapTimer.current);
    tapTimer.current = setTimeout(() => setExpanded((open) => !open), DOUBLE_TAP_MS);
  };

  const credit = SOURCE_CREDITS[job.source] ?? { label: job.source, url: null };
  const hasMore = (job.description_full || '').length > LONG_DESCRIPTION;
  const meta = jobMeta(job);
  const badges = fitBadges(job);
  const reasons = (job.fit_reasons || []).slice(0, 2);

  return (
    <motion.article
      className="paper card"
      custom={turn}
      variants={variants}
      initial="enter"
      animate="center"
      exit="exit"
      style={{ x, rotate, pointerEvents: isPresent ? 'auto' : 'none' }}
      drag={isPresent ? 'x' : false}
      dragSnapToOrigin
      dragElastic={0.9}
      onDragEnd={handleDragEnd}
      onTap={handleTap}
      aria-label={`${job.company}: ${job.title}. Job ${position} of ${total}`}
      aria-live="polite"
    >
      <motion.div className="tint tint-skip" style={{ opacity: skipTint }} aria-hidden="true" />
      <motion.div className="tint tint-save" style={{ opacity: saveTint }} aria-hidden="true" />
      {status !== 'new' && <span className={`stamp stamp-${status}`}>{status}</span>}

      <h2 className="company">{job.company}</h2>
      <h3 className="title">{job.title}</h3>
      {meta && <p className="meta" title={postedTitle(job)}>{meta}</p>}
      {badges.length > 0 && (
        <p className="badges">
          {badges.map((badge) => (
            <span key={badge.key} className={`badge badge-${badge.tone}`}>{badge.label}</span>
          ))}
          <span className="fit-score" title="Fit score out of 100">fit {job.fit_score}</span>
        </p>
      )}
      {reasons.length > 0 && <p className="reasons">{reasons.join(' · ')}</p>}

      <p className={expanded ? 'description expanded' : 'description'}>
        {expanded ? job.description_full : job.description}
      </p>
      {hasMore && (
        <button type="button" className="more" onClick={() => setExpanded((open) => !open)} aria-expanded={expanded}>
          {expanded ? 'Show less' : 'Read the full description'}
        </button>
      )}

      <p className="apply-row">
        <a className="apply" href={job.apply_url} target="_blank" rel="noopener noreferrer">
          Apply here
        </a>
        <span className="credit">
          via{' '}
          {credit.url ? (
            <a href={credit.url} target="_blank" rel="noopener noreferrer">{credit.label}</a>
          ) : (
            credit.label
          )}
        </span>
      </p>

      <footer className="page-number">Job {position} of {total}</footer>
    </motion.article>
  );
}
