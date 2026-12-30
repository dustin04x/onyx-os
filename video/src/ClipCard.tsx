import React from 'react';
import {AbsoluteFill, Img, Sequence, interpolate, staticFile, useCurrentFrame} from 'remotion';
import {Video} from '@remotion/media';
import {COLORS} from './theme';

/**
 * A real terminal recording (or its final still) inside a rounded frame.
 * The still sits underneath so the panel holds the last frame after the video
 * sequence ends, with an optional fade to the still and slow push-in zoom.
 */
export const ClipCard: React.FC<{
  src: string;
  still: string;
  width: number;
  height: number;
  startAt?: number;
  videoFrames?: number;
  playbackRate?: number;
  fadeOutAt?: number;
  fadeOutDuration?: number;
  zoomFrom?: number;
  zoomTo?: number;
  zoomStart?: number;
  zoomEnd?: number;
  transformOrigin?: string;
  style?: React.CSSProperties;
  children?: React.ReactNode;
}> = ({
  src,
  still,
  width,
  height,
  startAt = 0,
  videoFrames = 900,
  playbackRate = 1,
  fadeOutAt,
  fadeOutDuration = 18,
  zoomFrom = 1,
  zoomTo = 1,
  zoomStart = 0,
  zoomEnd = 300,
  transformOrigin = '50% 50%',
  style,
  children,
}) => {
  const frame = useCurrentFrame();
  const videoOpacity =
    fadeOutAt === undefined
      ? 1
      : interpolate(frame, [fadeOutAt, fadeOutAt + fadeOutDuration], [1, 0], {
          extrapolateLeft: 'clamp',
          extrapolateRight: 'clamp',
        });
  const scale = interpolate(frame, [zoomStart, zoomEnd], [zoomFrom, zoomTo], {
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });
  const mediaStyle: React.CSSProperties = {
    width: '100%',
    height: '100%',
    objectFit: 'cover',
    display: 'block',
    transform: `scale(${scale})`,
    transformOrigin,
  };
  return (
    <div
      style={{
        position: 'relative',
        width,
        height,
        borderRadius: 16,
        overflow: 'hidden',
        background: '#141414',
        border: `1px solid ${COLORS.darkLine}`,
        boxShadow:
          '0 44px 84px -36px rgba(24,22,18,0.58), 0 8px 24px -14px rgba(24,22,18,0.32)',
        flexShrink: 0,
        ...style,
      }}
    >
      <AbsoluteFill>
        <Img src={staticFile(still)} style={mediaStyle} />
      </AbsoluteFill>
      <AbsoluteFill style={{opacity: videoOpacity}}>
        <Sequence from={startAt} durationInFrames={videoFrames}>
          <Video
            src={staticFile(src)}
            muted
            playbackRate={playbackRate}
            style={mediaStyle}
          />
        </Sequence>
      </AbsoluteFill>
      {children}
    </div>
  );
};
