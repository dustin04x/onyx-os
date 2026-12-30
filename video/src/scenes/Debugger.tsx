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
  KeyCap,
  Mono,
  SceneShell,
} from '../ui';

const PANELS = [
  ['1', 'DISASSEMBLY'],
  ['2', 'CONTROL FLOW'],
  ['3', 'REGISTERS'],
  ['4', 'SYMBOLS'],
  ['5', 'MEMORY'],
  ['6', 'VARIABLES'],
  ['7', 'WATCHPOINTS'],
];

const KEYS = [
  {key: 'm', label: 'memory', from: 7.4, to: 9.0},
  {key: 't', label: 'watch', from: 10.0, to: 11.5},
  {key: 's', label: 'step', from: 11.7, to: 13.2},
  {key: 's', label: 'step', from: 13.3, to: 14.8},
  {key: 'c', label: 'continue', from: 14.9, to: 16.4},
  {key: 'p', label: 'pause', from: 16.5, to: 18.0},
  {key: 'q', label: 'quit', from: 18.1, to: 21.0},
];

const CALLOUTS = [
  {
    marker: 'm',
    reveal: 9.0,
    text: (
      <>
        <Mono size={14}>m workload_loop</Mono> changes the memory panel view only;
        the disassembly cursor stays put.
      </>
    ),
  },
  {
    marker: 't',
    reveal: 11.0,
    text: (
      <>
        <Mono size={14}>t</Mono> toggles an 8-byte hardware write watchpoint at the
        disassembly cursor — shown armed, not hit.
      </>
    ),
  },
  {
    marker: 'STALE',
    reveal: 15.3,
    text: (
      <>
        While the target runs, data dims and is marked stale. The UI never
        pretends old values are live.
      </>
    ),
  },
  {
    marker: 'q',
    reveal: 18.4,
    text: (
      <>
        <Mono size={14}>q</Mono> exits the debugger; the <Mono size={14}>run_debug.sh</Mono>{' '}
        trap kills QEMU cleanly.
      </>
    ),
  },
];

export const Debugger: React.FC<{duration: number}> = ({duration}) => {
  const frame = useCurrentFrame();
  // Video begins at frame 30 and plays at 0.65x, so its source time in seconds
  // is (frame - 30) * 0.65 / 30.
  const clipT = Math.max(0, (frame - 30) * 0.021667);
  const clipPlaying = frame >= 30 && frame < 940;
  const revealPulse = 0.6 + Math.sin(frame * 0.1) * 0.25;

  let activePanel = 1;
  if (frame >= 950) {
    activePanel = 1 + (Math.floor((frame - 950) / 92) % PANELS.length);
  } else if (clipT >= 7.4 && clipT < 10.0) {
    activePanel = 5;
  } else if (clipT >= 10.0 && clipT < 11.7) {
    activePanel = 7;
  } else if (clipT >= 11.7) {
    activePanel = 3;
  }

  let activeCallout = -1;
  CALLOUTS.forEach((c, i) => {
    if (clipT >= c.reveal) activeCallout = i;
  });
  if (frame >= 950) {
    activeCallout = Math.floor((frame - 950) / 160) % CALLOUTS.length;
  }

  return (
    <SceneShell duration={duration}>
      <div style={{display: 'flex', alignItems: 'flex-end', justifyContent: 'space-between'}}>
        <div>
          <div style={fadeUp(frame, 4)}>
            <Eyebrow>Live debugger</Eyebrow>
          </div>
          <div style={{marginTop: 12, ...fadeUp(frame, 14)}}>
            <Headline size={50}>Seven panels. Real target data.</Headline>
          </div>
        </div>
        <div style={{...fadeUp(frame, 24), maxWidth: 540, paddingBottom: 4}}>
          <Body size={18} style={{color: COLORS.muted, textAlign: 'right'}}>
            Real terminal recording at 0.65×. Every stop, register, symbol and
            memory byte comes from the live QEMU target.
          </Body>
        </div>
      </div>

      <div style={{display: 'flex', gap: 30, marginTop: 20}}>
        <div style={fadeUp(frame, 32, 28, 22)}>
          <ClipCard
            src="assets/debugger.mp4"
            still="assets/stills/debugger-mid.png"
            width={984}
            height={615}
            startAt={30}
            videoFrames={915}
            playbackRate={0.65}
            fadeOutAt={915}
            fadeOutDuration={22}
          >
            <div
              style={{
                position: 'absolute',
                top: 14,
                right: 16,
                display: 'flex',
                alignItems: 'center',
                gap: 7,
                padding: '5px 11px',
                borderRadius: 999,
                background: 'rgba(20,19,18,0.78)',
                border: `1px solid ${COLORS.darkLine}`,
              }}
            >
              <span
                style={{
                  width: 7,
                  height: 7,
                  borderRadius: '50%',
                  background: clipPlaying ? COLORS.terracotta : COLORS.creamMuted,
                  opacity: clipPlaying ? revealPulse : 0.8,
                  display: 'inline-block',
                }}
              />
              <Mono size={11} color={COLORS.creamMuted} style={{letterSpacing: 1.4}}>
                {clipPlaying ? 'REAL TARGET · make debug' : 'CAPTURED STATE'}
              </Mono>
            </div>
          </ClipCard>
        </div>

        <div style={{flex: 1, display: 'flex', flexDirection: 'column', gap: 12}}>
          <Card padding={16} style={fadeUp(frame, 48, 24, 16)}>
            <div
              style={{
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'space-between',
                marginBottom: 8,
              }}
            >
              <Mono
                size={12}
                color={COLORS.terracottaDeep}
                style={{letterSpacing: 2, fontWeight: 600}}
              >
                SEVEN PANELS
              </Mono>
              <Mono size={11} color={COLORS.muted}>
                keys 1–7 · Tab
              </Mono>
            </div>
            <div style={{display: 'grid', gridTemplateColumns: '1fr 1fr', gap: '4px 10px'}}>
              {PANELS.map(([num, name]) => {
                const active = Number(num) === activePanel;
                return (
                  <div
                    key={num}
                    style={{
                      display: 'flex',
                      alignItems: 'center',
                      gap: 8,
                      padding: '4px 8px',
                      borderRadius: 7,
                      background: active ? COLORS.terracottaSoft : 'transparent',
                      border: `1px solid ${active ? 'rgba(217,119,87,0.4)' : 'transparent'}`,
                    }}
                  >
                    <span
                      style={{
                        fontFamily: FONTS.mono,
                        fontSize: 11,
                        fontWeight: 600,
                        color: active ? COLORS.terracottaDeep : COLORS.faint,
                        width: 12,
                      }}
                    >
                      {num}
                    </span>
                    <span
                      style={{
                        fontFamily: FONTS.mono,
                        fontSize: 12.5,
                        fontWeight: active ? 700 : 500,
                        letterSpacing: 0.4,
                        color: active ? COLORS.ink : COLORS.muted,
                      }}
                    >
                      {name}
                    </span>
                  </div>
                );
              })}
            </div>
          </Card>

          <Card padding={16} style={fadeUp(frame, 60, 24, 16)}>
            <Mono
              size={12}
              color={COLORS.terracottaDeep}
              style={{letterSpacing: 2, fontWeight: 600}}
            >
              KEYS IN THIS TAKE
            </Mono>
            <div
              style={{
                marginTop: 10,
                display: 'flex',
                justifyContent: 'space-between',
                gap: 6,
              }}
            >
              {KEYS.map((k, i) => {
                const active = clipT >= k.from && clipT < k.to;
                return (
                  <div
                    key={`${k.key}-${i}`}
                    style={{
                      display: 'flex',
                      flexDirection: 'column',
                      alignItems: 'center',
                      gap: 5,
                      opacity: frame < 30 ? 0.4 : 1,
                    }}
                  >
                    <KeyCap active={active}>{k.key}</KeyCap>
                    <span
                      style={{
                        fontFamily: FONTS.mono,
                        fontSize: 10.5,
                        color: active ? COLORS.terracottaDeep : COLORS.muted,
                        fontWeight: active ? 600 : 400,
                      }}
                    >
                      {k.label}
                    </span>
                  </div>
                );
              })}
            </div>
          </Card>

          <div style={{display: 'flex', flexDirection: 'column', gap: 10, marginTop: 2}}>
            {CALLOUTS.map((c, i) => {
              const revealFrame = 30 + (c.reveal / 0.65) * 30;
              const p = interpolate(frame, [revealFrame, revealFrame + 18], [0, 1], {
                extrapolateLeft: 'clamp',
                extrapolateRight: 'clamp',
              });
              const active = i === activeCallout;
              return (
                <div
                  key={c.marker}
                  style={{
                    opacity: p,
                    transform: `translateY(${(1 - p) * 14}px)`,
                  }}
                >
                  <Callout
                    marker={c.marker}
                    style={{
                      padding: '10px 13px',
                      fontSize: 15.5,
                      borderColor: active
                        ? 'rgba(217,119,87,0.55)'
                        : COLORS.line,
                      boxShadow: active
                        ? '0 14px 30px -20px rgba(217,119,87,0.55)'
                        : '0 10px 22px -18px rgba(30,25,18,0.35)',
                      background: active
                        ? 'rgba(251,250,246,0.99)'
                        : 'rgba(251,250,246,0.9)',
                    }}
                  >
                    {c.text}
                  </Callout>
                </div>
              );
            })}
          </div>

          <div style={{display: 'flex', alignItems: 'center', gap: 8, marginTop: 'auto', paddingBottom: 2}}>
            <Dot color={COLORS.muted} size={8} />
            <Mono size={11.5} color={COLORS.muted}>
              Dimmed + STALE while running — never old values posing as live.
            </Mono>
          </div>
        </div>
      </div>
    </SceneShell>
  );
};
