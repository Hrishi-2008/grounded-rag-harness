import React from 'react';
import { Sparkles } from 'lucide-react';
import overviewHeroImg from '../assets/illustrations/overview-hero.webp';
import ingestUploadImg from '../assets/illustrations/ingest-upload.webp';
import queryEmptyImg from '../assets/illustrations/query-empty.webp';
import abstainImg from '../assets/illustrations/abstain.webp';
import aclDeniedImg from '../assets/illustrations/acl-denied.webp';
import corpusArchiveImg from '../assets/illustrations/corpus-archive.webp';
import evidenceGateImg from '../assets/illustrations/evidence-gate.webp';
import contractsHandoverImg from '../assets/illustrations/contracts-handover.webp';
import auditEmptyImg from '../assets/illustrations/audit-empty.webp';
import landingHeroImg from '../assets/illustrations/landing-hero.webp';
import landingSecurityImg from '../assets/illustrations/landing-security.webp';
import ownerAImg from '../assets/illustrations/owner-a.webp';
import ownerBImg from '../assets/illustrations/owner-b.webp';
import ownerCImg from '../assets/illustrations/owner-c.webp';
import ownerDImg from '../assets/illustrations/owner-d.webp';
import ownerEImg from '../assets/illustrations/owner-e.webp';

export type IllustrationName =
  | 'overview-hero'
  | 'ingest-upload'
  | 'query-empty'
  | 'abstain'
  | 'acl-denied'
  | 'corpus-archive'
  | 'evidence-gate'
  | 'contracts-handover'
  | 'audit-empty'
  | 'landing-hero'
  | 'landing-security';

const ILLUSTRATION_MAP: Record<IllustrationName, string> = {
  'overview-hero': overviewHeroImg,
  'ingest-upload': ingestUploadImg,
  'query-empty': queryEmptyImg,
  abstain: abstainImg,
  'acl-denied': aclDeniedImg,
  'corpus-archive': corpusArchiveImg,
  'evidence-gate': evidenceGateImg,
  'contracts-handover': contractsHandoverImg,
  'audit-empty': auditEmptyImg,
  'landing-hero': landingHeroImg,
  'landing-security': landingSecurityImg,
};

const OWNER_PORTRAIT_MAP: Record<'A' | 'B' | 'C' | 'D' | 'E', string> = {
  A: ownerAImg,
  B: ownerBImg,
  C: ownerCImg,
  D: ownerDImg,
  E: ownerEImg,
};

interface IllustrationProps {
  name: IllustrationName;
  alt?: string;
  decorative?: boolean;
  className?: string;
  maxWidth?: number;
}

export const Illustration: React.FC<IllustrationProps> = ({
  name,
  alt = '',
  decorative = false,
  className = '',
  maxWidth = 280,
}) => {
  const src = ILLUSTRATION_MAP[name];

  if (!src) {
    return (
      <div
        className={`illustration-fallback ${className}`.trim()}
        aria-hidden={decorative || undefined}
        role={decorative ? undefined : 'img'}
        aria-label={decorative ? undefined : alt}
      >
        <Sparkles size={28} strokeWidth={1.75} />
      </div>
    );
  }

  return (
    <div
      className={`illustration-slot ${className}`.trim()}
      style={{ maxWidth, width: '100%' }}
      aria-hidden={decorative || undefined}
    >
      <img
        src={src}
        alt={decorative ? '' : alt}
        className="illustration-img"
        loading="lazy"
        decoding="async"
        draggable={false}
      />
    </div>
  );
};

/** Editorial ink-and-lime portrait avatar matching the illustration family for component owners (A–E). */
export const OwnerPortrait: React.FC<{ id: 'A' | 'B' | 'C' | 'D' | 'E' }> = ({ id }) => {
  const src = OWNER_PORTRAIT_MAP[id];
  return (
    <img
      src={src}
      alt=""
      aria-hidden="true"
      className="owner-portrait-img"
      width={58}
      height={58}
      loading="lazy"
      decoding="async"
      draggable={false}
    />
  );
};
