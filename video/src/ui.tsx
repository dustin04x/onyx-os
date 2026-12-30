import React from 'react';
import {
  AbsoluteFill,
  Easing,
  Img,
  Sequence,
  interpolate,
  spring,
  staticFile,
  useCurrentFrame,
  useVideoConfig,
} from 'remotion';
import {Video} from '@remotion/media';
import {COLORS, FONTS, SCENES, TOTAL_FRAMES} from './theme';

export const clamp = (v: number, min = 0, max = 1) =>
  Math.max(min, Math.min(max, v));

export const ease = (frame: number, start: number, duration: number) =>
  interpolate(frame, [start, start + duration], [0, 1], {
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
    easing: Easing.out(Easing.cubic),
  });

export const linear = (frame: number, start: number, duration: number) =>
  interpolate(frame, [start, start + duration], [0, 1], {
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });

export const fadeUp = (
  frame: number,
  delay: number,
  duration = 24,
  distance = 26,
): React.CSSProperties => {
  const p = ease(frame, delay, duration);
  return {
    opacity: p,
    transform: `translateY(${(1 - p) * distance}px)`,
  };
};

export const fadeSide = (
  frame: number,
  delay: number,
  distance = 34,
  direction: 'left' | 'right' = 'left',
  duration = 28,
): React.CSSProperties => {
  const p = ease(frame, delay, duration);
  return {
    opacity: p,
    transform: `translateX(${(1 - p) * distance * (direction === 'left' ? -1 : 1)}px)`,
  };
};

export const pop = (
  frame: number,
  delay: number,
  fps: number,
  stiffness = 150,
): React.CSSProperties => {
  const s = spring({
    frame: Math.max(0, frame - delay),
    fps,
    config: {damping: 200, stiffness, mass: 0.7},
  });
  return {
    opacity: clamp(s * 1.4),
    transform: `scale(${0.94 + s * 0.06})`,
  };
};

export const Background: React.FC = () => {
  const frame = useCurrentFrame();
  const drift = (frame * 0.06) % 36;
  return (
    <AbsoluteFill style={{backgroundColor: COLORS.bg}}>
      <AbsoluteFill
        style={{
          background:
            'radial-gradient(1200px 700px at 18% -8%, rgba(217,119,87,0.10), transparent 65%), radial-gradient(1100px 750px at 96% 108%, rgba(90,123,88,0.08), transparent 60%)',
        }}
      />
      <AbsoluteFill
        style={{
          backgroundImage: `radial-gradient(circle, rgba(30,29,27,0.13) 1px, transparent 1.2px)`,
          backgroundSize: '36px 36px',
          backgroundPosition: `${drift}px ${drift}px`,
          opacity: 0.55,
        }}
      />
      {/* keep the lower subtitle safe zone calm and uncluttered */}
      <AbsoluteFill
        style={{
          background:
            'linear-gradient(to bottom, rgba(245,242,235,0) 76%, rgba(245,242,235,0.94) 88%, #F5F2EB 94%)',
        }}
      />
    </AbsoluteFill>
  );
};

export const Chrome: React.FC = () => {
  const frame = useCurrentFrame();
  const scene =
    SCENES.find(
      (s) => frame >= s.from && frame < s.from + s.duration,
    ) ?? SCENES[SCENES.length - 1];
  const index = SCENES.findIndex((s) => s.id === scene.id) + 1;
  const progress = clamp(frame / (TOTAL_FRAMES - 1));
  const sinceScene = frame - scene.from;
  const chapterOpacity = interpolate(
    sinceScene,
    [0, 10, scene.duration - 10, scene.duration],
    [0, 1, 1, 0.75],
    {extrapolateLeft: 'clamp', extrapolateRight: 'clamp'},
  );
  return (
    <AbsoluteFill style={{pointerEvents: 'none'}}>
      <div
        style={{
          position: 'absolute',
          left: 96,
          right: 96,
          top: 42,
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          fontFamily: FONTS.mono,
        }}
      >
        <div style={{display: 'flex', alignItems: 'center', gap: 14}}>
          <div
            style={{
              width: 13,
              height: 13,
              borderRadius: 4,
              background: COLORS.terracotta,
              boxShadow: '0 0 0 4px rgba(217,119,87,0.16)',
            }}
          />
          <span
            style={{
              color: COLORS.ink,
              fontSize: 17,
              letterSpacing: 2.2,
              fontWeight: 600,
            }}
          >
            BAREMETAL: ONYX
          </span>
        </div>
        <div
          style={{
            display: 'flex',
            alignItems: 'center',
            gap: 16,
            fontSize: 15,
            letterSpacing: 2.4,
            color: COLORS.muted,
            opacity: chapterOpacity,
          }}
        >
          <span>
            {String(index).padStart(2, '0')} / {String(SCENES.length).padStart(2, '0')}
          </span>
          <span style={{color: COLORS.line}}>·</span>
          <span>{scene.chapter.toUpperCase()}</span>
        </div>
      </div>
      <div
        style={{
          position: 'absolute',
          left: 96,
          right: 96,
          top: 84,
          height: 1,
          background: COLORS.line,
        }}
      >
        <div
          style={{
            height: 2,
            marginTop: -0.5,
            width: `${progress * 100}%`,
            background: COLORS.terracotta,
            opacity: 0.85,
          }}
        />
      </div>
    </AbsoluteFill>
  );
};

export const SceneShell: React.FC<{
  duration: number;
  children: React.ReactNode;
}> = ({duration, children}) => {
  const frame = useCurrentFrame();
  const opacity = interpolate(
    frame,
    [0, 12, duration - 14, duration],
    [0, 1, 1, 0],
    {extrapolateLeft: 'clamp', extrapolateRight: 'clamp'},
  );
  const lift = interpolate(frame, [0, 16], [10, 0], {
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
    easing: Easing.out(Easing.cubic),
  });
  return (
    <AbsoluteFill
      style={{
        opacity,
        transform: `translateY(${lift}px)`,
        padding: '118px 96px 142px',
        boxSizing: 'border-box',
      }}
    >
      {children}
    </AbsoluteFill>
  );
};

export const Eyebrow: React.FC<{
  children: React.ReactNode;
  style?: React.CSSProperties;
}> = ({children, style}) => (
  <div
    style={{
      fontFamily: FONTS.mono,
      fontSize: 16,
      fontWeight: 600,
      letterSpacing: 3,
      textTransform: 'uppercase',
      color: COLORS.terracottaDeep,
      display: 'flex',
      alignItems: 'center',
      gap: 14,
      ...style,
    }}
  >
    <span
      style={{
        display: 'inline-block',
        width: 34,
        height: 2,
        background: COLORS.terracotta,
      }}
    />
    {children}
  </div>
);

export const Headline: React.FC<{
  children: React.ReactNode;
  size?: number;
  style?: React.CSSProperties;
}> = ({children, size = 66, style}) => (
  <div
    style={{
      fontFamily: FONTS.display,
      fontWeight: 700,
      fontSize: size,
      lineHeight: 1.07,
      letterSpacing: -1.6,
      color: COLORS.ink,
      ...style,
    }}
  >
    {children}
  </div>
);

export const Body: React.FC<{
  children: React.ReactNode;
  size?: number;
  style?: React.CSSProperties;
}> = ({children, size = 25, style}) => (
  <div
    style={{
      fontFamily: FONTS.sans,
      fontSize: size,
      lineHeight: 1.45,
      color: COLORS.inkSoft,
      fontWeight: 430,
      ...style,
    }}
  >
    {children}
  </div>
);

export const Mono: React.FC<{
  children: React.ReactNode;
  size?: number;
  color?: string;
  style?: React.CSSProperties;
}> = ({children, size = 18, color = COLORS.inkSoft, style}) => (
  <span
    style={{
      fontFamily: FONTS.mono,
      fontSize: size,
      color,
      ...style,
    }}
  >
    {children}
  </span>
);

export const Card: React.FC<{
  children: React.ReactNode;
  style?: React.CSSProperties;
  tone?: 'light' | 'dark' | 'accent';
  padding?: number | string;
}> = ({children, style, tone = 'light', padding = 30}) => {
  const tones = {
    light: {
      background: COLORS.card,
      border: `1px solid ${COLORS.line}`,
      color: COLORS.ink,
    },
    dark: {
      background: COLORS.dark,
      border: `1px solid ${COLORS.darkLine}`,
      color: COLORS.cream,
    },
    accent: {
      background: COLORS.terracottaSoft,
      border: `1px solid rgba(217,119,87,0.32)`,
      color: COLORS.ink,
    },
  } as const;
  return (
    <div
      style={{
        borderRadius: 20,
        padding,
        boxSizing: 'border-box',
        boxShadow: '0 24px 50px -34px rgba(35,30,22,0.35)',
        ...tones[tone],
        ...style,
      }}
    >
      {children}
    </div>
  );
};

export const Chip: React.FC<{
  children: React.ReactNode;
  tone?: 'neutral' | 'accent' | 'green' | 'dark';
  style?: React.CSSProperties;
}> = ({children, tone = 'neutral', style}) => {
  const tones = {
    neutral: {
      background: COLORS.bgAlt,
      color: COLORS.inkSoft,
      border: `1px solid ${COLORS.line}`,
    },
    accent: {
      background: COLORS.terracottaSoft,
      color: COLORS.terracottaDeep,
      border: `1px solid rgba(217,119,87,0.35)`,
    },
    green: {
      background: COLORS.greenSoft,
      color: COLORS.green,
      border: `1px solid rgba(90,123,88,0.35)`,
    },
    dark: {
      background: COLORS.darkAlt,
      color: COLORS.cream,
      border: `1px solid ${COLORS.darkLine}`,
    },
  } as const;
  return (
    <span
      style={{
        display: 'inline-flex',
        alignItems: 'center',
        gap: 8,
        padding: '8px 14px',
        borderRadius: 999,
        fontFamily: FONTS.mono,
        fontSize: 16,
        fontWeight: 500,
        whiteSpace: 'nowrap',
        ...tones[tone],
        ...style,
      }}
    >
      {children}
    </span>
  );
};

export const Dot: React.FC<{color?: string; size?: number}> = ({
  color = COLORS.terracotta,
  size = 9,
}) => (
  <span
    style={{
      display: 'inline-block',
      width: size,
      height: size,
      borderRadius: '50%',
      background: color,
      flexShrink: 0,
    }}
  />
);

export const Connector: React.FC<{
  progress: number;
  color?: string;
  dashed?: boolean;
  height?: number;
}> = ({progress, color = COLORS.terracotta, dashed = false, height = 2}) => (
  <div style={{position: 'relative', height, width: '100%'}}>
    <div
      style={{
        position: 'absolute',
        inset: 0,
        background: dashed
          ? `repeating-linear-gradient(90deg, ${COLORS.line} 0 8px, transparent 8px 15px)`
          : COLORS.line,
      }}
    />
    <div
      style={{
        position: 'absolute',
        left: 0,
        top: 0,
        bottom: 0,
        width: `${clamp(progress) * 100}%`,
        background: color,
        borderRadius: 2,
      }}
    />
  </div>
);

export const Footage: React.FC<{
  src: string;
  kind?: 'video' | 'still';
  playbackRate?: number;
  startAt?: number;
  videoFrames?: number;
  style?: React.CSSProperties;
  muted?: boolean;
}> = ({
  src,
  kind = 'still',
  playbackRate = 1,
  startAt = 0,
  videoFrames = 900,
  style,
}) => {
  return (
    <div
      style={{
        position: 'relative',
        borderRadius: 14,
        overflow: 'hidden',
        background: '#141414',
        border: `1px solid ${COLORS.darkLine}`,
        boxShadow:
          '0 42px 80px -34px rgba(24,22,18,0.55), 0 8px 24px -14px rgba(24,22,18,0.35)',
        ...style,
      }}
    >
      {kind === 'video' ? (
        <Sequence from={startAt} durationInFrames={videoFrames}>
          <Video
            src={staticFile(src)}
            muted
            playbackRate={playbackRate}
            style={{
              width: '100%',
              height: '100%',
              objectFit: 'cover',
              display: 'block',
            }}
          />
        </Sequence>
      ) : (
        <Img
          src={staticFile(src)}
          style={{
            width: '100%',
            height: '100%',
            objectFit: 'cover',
            display: 'block',
          }}
        />
      )}
    </div>
  );
};

export const Callout: React.FC<{
  children: React.ReactNode;
  style?: React.CSSProperties;
  marker?: string;
}> = ({children, style, marker}) => (
  <div
    style={{
      display: 'flex',
      alignItems: 'flex-start',
      gap: 12,
      padding: '12px 16px',
      borderRadius: 12,
      background: 'rgba(251,250,246,0.94)',
      border: `1px solid ${COLORS.line}`,
      boxShadow: '0 12px 26px -18px rgba(30,25,18,0.4)',
      fontFamily: FONTS.sans,
      fontSize: 18,
      lineHeight: 1.35,
      color: COLORS.inkSoft,
      ...style,
    }}
  >
    {marker ? (
      <span
        style={{
          fontFamily: FONTS.mono,
          fontSize: 14,
          fontWeight: 600,
          color: COLORS.terracottaDeep,
          background: COLORS.terracottaSoft,
          borderRadius: 6,
          padding: '2px 7px',
          marginTop: 1,
          flexShrink: 0,
        }}
      >
        {marker}
      </span>
    ) : null}
    <div>{children}</div>
  </div>
);

export const KeyCap: React.FC<{
  children: React.ReactNode;
  active?: boolean;
}> = ({children, active = false}) => (
  <span
    style={{
      fontFamily: FONTS.mono,
      fontSize: 15,
      fontWeight: 600,
      minWidth: 26,
      textAlign: 'center',
      padding: '4px 8px',
      borderRadius: 7,
      background: active ? COLORS.terracotta : COLORS.card,
      color: active ? '#ffffff' : COLORS.inkSoft,
      border: `1px solid ${active ? COLORS.terracottaDeep : COLORS.line}`,
      boxShadow: active
        ? '0 6px 12px -6px rgba(217,119,87,0.7)'
        : '0 2px 0 rgba(30,29,27,0.06)',
      display: 'inline-block',
      lineHeight: 1.2,
    }}
  >
    {children}
  </span>
);

export const useSceneFps = () => useVideoConfig().fps;
