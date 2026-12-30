import React from 'react';
import {interpolate, useCurrentFrame} from 'remotion';
import {ClipCard} from '../ClipCard';
import {COLORS, FONTS} from '../theme';
import {
  Body,
  Callout,
  Card,
  Chip,
  Dot,
  Eyebrow,
  fadeUp,
  Headline,
  Mono,
  SceneShell,
} from '../ui';

const MARKERS = [
  'serial boot OK',
  'Paging enabled',
  'timer IRQ ok',
  'VFS files',
  'ring3: init complete, status=42',
  'workload started',
];

const Tick: React.FC<{progress: number}> = ({progress}) => (
  <svg width={20} height={20} viewBox="0 0 20 20" style={{flexShrink: 0}}>
    <circle
      cx="10"
      cy="10"
      r="9"
      fill={progress > 0 ? COLORS.greenSoft : 'transparent'}
      stroke={progress > 0 ? COLORS.green : COLORS.line}
      strokeWidth="1.4"
    />
    <path
      d="M5.5 10.4 L8.6 13.3 L14.6 6.9"
      fill="none"
      stroke={COLORS.green}
      strokeWidth="1.9"
      strokeLinecap="round"
      strokeLinejoin="round"
      pathLength={1}
      strokeDasharray={1}
      strokeDashoffset={1 - Math.max(0, Math.min(1, progress))}
    />
  </svg>
);

export const Boot: React.FC<{duration: number}> = ({duration}) => {
  const frame = useCurrentFrame();
  // Real footage starts at frame 24; the log appears around 9s into the clip.
  const clipStart = 24;
  const logShownAt = clipStart + 9 * 30;
  const running = frame < logShownAt + 22;
  const waitProgress = interpolate(
    frame,
    [clipStart, logShownAt],
    [0, 1],
    {extrapolateLeft: 'clamp', extrapolateRight: 'clamp'},
  );
  const pulse = 0.5 + Math.sin(frame * 0.12) * 0.25;

  return (
    <SceneShell duration={duration}>
      <div style={{display: 'flex', alignItems: 'flex-end', justifyContent: 'space-between'}}>
        <div>
          <div style={fadeUp(frame, 4)}>
            <Eyebrow>Real serial boot</Eyebrow>
          </div>
          <div style={{marginTop: 14, ...fadeUp(frame, 14)}}>
            <Headline size={54}>The real kernel, booting for real.</Headline>
          </div>
        </div>
        <div style={{...fadeUp(frame, 24), paddingBottom: 6}}>
          <Chip tone="dark">make run-serial</Chip>
        </div>
      </div>

      <div style={{display: 'flex', gap: 34, marginTop: 26}}>
        <div style={fadeUp(frame, 34, 30, 24)}>
          <ClipCard
            src="assets/boot.mp4"
            still="assets/stills/boot-final.png"
            width={982}
            height={614}
            startAt={clipStart}
            videoFrames={372}
            fadeOutAt={clipStart + 372}
            fadeOutDuration={14}
            zoomFrom={1}
            zoomTo={1.24}
            zoomStart={logShownAt - 10}
            zoomEnd={logShownAt + 290}
            transformOrigin="0% 0%"
          />
        </div>

        <div style={{flex: 1, display: 'flex', flexDirection: 'column', gap: 14}}>
          <Card padding={18} style={fadeUp(frame, 48, 26, 18)}>
            <div style={{display: 'flex', alignItems: 'center', justifyContent: 'space-between'}}>
              <div style={{display: 'flex', alignItems: 'center', gap: 10}}>
                <span
                  style={{
                    width: 9,
                    height: 9,
                    borderRadius: '50%',
                    background: running ? COLORS.terracotta : COLORS.green,
                    opacity: running ? pulse : 1,
                    display: 'inline-block',
                  }}
                />
                <Mono size={14} color={COLORS.ink} style={{fontWeight: 600}}>
                  {running ? 'QEMU under bounded timeout' : 'captured log printed'}
                </Mono>
              </div>
              <Mono size={13} color={COLORS.muted}>
                {running ? 'build/logs/serial.log' : 'timeout 124 · expected'}
              </Mono>
            </div>
            <div
              style={{
                marginTop: 12,
                height: 6,
                borderRadius: 3,
                background: COLORS.lineSoft,
                overflow: 'hidden',
              }}
            >
              <div
                style={{
                  width: `${waitProgress * 100}%`,
                  height: '100%',
                  background: running ? COLORS.terracotta : COLORS.green,
                  borderRadius: 3,
                }}
              />
            </div>
          </Card>

          <Card padding={20} style={fadeUp(frame, 62, 26, 18)}>
            <div
              style={{
                display: 'flex',
                justifyContent: 'space-between',
                alignItems: 'center',
                marginBottom: 8,
              }}
            >
              <Mono size={13} color={COLORS.terracottaDeep} style={{letterSpacing: 2, fontWeight: 600}}>
                BOOT MARKERS
              </Mono>
              <Mono size={12} color={COLORS.muted}>
                required by make verify
              </Mono>
            </div>
            {MARKERS.map((marker, i) => {
              const tickAt = logShownAt + 8 + i * 12;
              const p = interpolate(frame, [tickAt, tickAt + 16], [0, 1], {
                extrapolateLeft: 'clamp',
                extrapolateRight: 'clamp',
              });
              return (
                <div
                  key={marker}
                  style={{
                    display: 'flex',
                    alignItems: 'center',
                    gap: 10,
                    padding: '8px 0',
                    borderTop: i === 0 ? 'none' : `1px solid ${COLORS.lineSoft}`,
                    opacity: 0.35 + p * 0.65,
                  }}
                >
                  <Tick progress={p} />
                  <Mono
                    size={14}
                    color={p > 0.5 ? COLORS.ink : COLORS.muted}
                    style={{fontWeight: p > 0.5 ? 600 : 400}}
                  >
                    {marker}
                  </Mono>
                </div>
              );
            })}
          </Card>

          <Callout marker="read" style={fadeUp(frame, 92, 26, 18)}>
            <span style={{fontSize: 16}}>
              The log is written to <Mono size={14}>build/logs/serial.log</Mono> during
              the run, then printed after the bounded run ends — not a live stream.
            </span>
          </Callout>
          <Callout marker="loop" style={fadeUp(frame, 108, 26, 18)}>
            <span style={{fontSize: 16}}>
              The kernel loops forever in <Mono size={14}>workload_loop</Mono>, so the
              timeout is the expected outcome, not an error.
            </span>
          </Callout>
        </div>
      </div>
    </SceneShell>
  );
};
