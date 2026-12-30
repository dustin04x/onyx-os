import React from 'react';
import {interpolate, useCurrentFrame} from 'remotion';
import {COLORS, FONTS} from '../theme';
import {
  Body,
  Callout,
  Card,
  Chip,
  Dot,
  Eyebrow,
  fadeSide,
  fadeUp,
  Headline,
  linear,
  SceneShell,
} from '../ui';

const GUEST_ITEMS = [
  ['Limine', 'boots the higher-half kernel'],
  ['Kernel', 'GDT / TSS / IDT · paging · PIC + PIT'],
  ['Ring 3', 'one init process · int 0x80 syscalls'],
  ['VFS', 'read-only, module-backed /hello.txt'],
];

const HOST_ITEMS = [
  ['UI', 'seven Textual panels'],
  ['Controller', 'async state machine'],
  ['Target', 'memory · registers · breakpoints'],
  ['RSP', 'codec + loopback transport'],
];

const PACKETS = ['g', 'm', 'P', 'Z2', 's', 'c'];

export const Picture: React.FC<{duration: number}> = ({duration}) => {
  const frame = useCurrentFrame();
  const wire = linear(frame, 70, 60);
  const packetWindow = Math.max(0, frame - 110);
  const flow = linear(frame, 110, duration - 140);
  const pulse = 0.55 + Math.sin(frame * 0.08) * 0.18;

  return (
    <SceneShell duration={duration}>
      <div style={{display: 'flex', alignItems: 'flex-end', justifyContent: 'space-between'}}>
        <div>
          <div style={fadeUp(frame, 4)}>
            <Eyebrow>The big picture</Eyebrow>
          </div>
          <div style={{marginTop: 16, ...fadeUp(frame, 14)}}>
            <Headline size={62}>Two halves. One loopback wire.</Headline>
          </div>
        </div>
        <div style={{...fadeUp(frame, 28), maxWidth: 430, paddingBottom: 8}}>
          <Body size={22} style={{color: COLORS.muted, textAlign: 'right'}}>
            No GDB subprocess. The Python client speaks GDB Remote Serial
            Protocol directly to QEMU's built-in stub.
          </Body>
        </div>
      </div>

      <div
        style={{
          position: 'relative',
          marginTop: 56,
          height: 600,
        }}
      >
        {/* Guest card */}
        <Card
          tone="dark"
          padding={34}
          style={{
            position: 'absolute',
            left: 0,
            top: 16,
            width: 600,
            height: 540,
            ...fadeSide(frame, 24, 40, 'left'),
          }}
        >
          <div style={{display: 'flex', alignItems: 'center', justifyContent: 'space-between'}}>
            <div>
              <div
                style={{
                  fontFamily: FONTS.mono,
                  fontSize: 14,
                  letterSpacing: 2.4,
                  color: COLORS.terracotta,
                }}
              >
                QEMU GUEST
              </div>
              <div
                style={{
                  fontFamily: FONTS.display,
                  fontSize: 40,
                  fontWeight: 700,
                  color: COLORS.cream,
                  marginTop: 8,
                }}
              >
                BAREMETAL: ONYX
              </div>
            </div>
            <div
              style={{
                width: 64,
                height: 64,
                borderRadius: 16,
                border: `1px solid ${COLORS.darkLine}`,
                background: COLORS.darkAlt,
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'center',
                position: 'relative',
              }}
            >
              <div
                style={{
                  width: 18,
                  height: 18,
                  borderRadius: '50%',
                  background: COLORS.terracotta,
                  boxShadow: `0 0 0 9px rgba(217,119,87,${pulse * 0.25})`,
                }}
              />
            </div>
          </div>
          <div style={{marginTop: 28, display: 'grid', gap: 14}}>
            {GUEST_ITEMS.map(([k, v], i) => {
              const p = ease(frame, 44 + i * 10);
              return (
                <div
                  key={k}
                  style={{
                    display: 'flex',
                    alignItems: 'center',
                    gap: 16,
                    padding: '14px 16px',
                    borderRadius: 12,
                    background: 'rgba(255,255,255,0.035)',
                    border: `1px solid ${COLORS.darkLine}`,
                    opacity: p,
                    transform: `translateY(${(1 - p) * 14}px)`,
                  }}
                >
                  <span
                    style={{
                      fontFamily: FONTS.mono,
                      fontSize: 15,
                      fontWeight: 600,
                      color: COLORS.terracotta,
                      width: 96,
                    }}
                  >
                    {k}
                  </span>
                  <span
                    style={{
                      fontFamily: FONTS.mono,
                      fontSize: 15,
                      color: COLORS.cream,
                    }}
                  >
                    {v}
                  </span>
                </div>
              );
            })}
          </div>
          <div
            style={{
              position: 'absolute',
              left: 34,
              bottom: 26,
              right: 34,
              display: 'flex',
              justifyContent: 'space-between',
              fontFamily: FONTS.mono,
              fontSize: 13,
              color: COLORS.creamMuted,
              borderTop: `1px solid ${COLORS.darkLine}`,
              paddingTop: 14,
            }}
          >
            <span>single vCPU · TCG default</span>
            <span>serial → build/logs/serial.log</span>
          </div>
        </Card>

        {/* Wire */}
        <div
          style={{
            position: 'absolute',
            left: 626,
            width: 620,
            top: 272,
          }}
        >
          <div
            style={{
              display: 'flex',
              alignItems: 'center',
              gap: 4,
              height: 60,
            }}
          >
            <div style={{width: 14, height: 2, background: COLORS.line}} />
            <div style={{flex: 1, position: 'relative', height: 60}}>
              <div
                style={{
                  position: 'absolute',
                  left: 0,
                  right: 0,
                  top: 29,
                  height: 2,
                  background: `linear-gradient(to right, ${COLORS.line}, ${COLORS.terracotta} ${wire * 100}%, ${COLORS.line} ${wire * 100}%)`,
                }}
              />
              {PACKETS.map((packet, i) => {
                const phase = ((packetWindow * 0.007 + i * 0.17) % 1) * 1;
                const left = 24 + phase * 520;
                const dir = i % 2 === 0 ? 1 : -1;
                const start = 110 + i * 18;
                const appear = ease(frame, start, 22);
                const x = dir === 1 ? left : 620 - left;
                return (
                  <div
                    key={`${packet}-${i}`}
                    style={{
                      position: 'absolute',
                      left: x,
                      top: 10,
                      transform: `translateX(-50%) translateY(${dir === 1 ? -2 : 42}px)`,
                      opacity: appear * (0.55 + 0.35 * Math.sin(flow * Math.PI * 4 + i)),
                    }}
                  >
                    <div
                      style={{
                        padding: '5px 11px',
                        borderRadius: 8,
                        background: COLORS.card,
                        border: `1px solid rgba(217,119,87,0.45)`,
                        fontFamily: FONTS.mono,
                        fontSize: 15,
                        fontWeight: 600,
                        color: COLORS.terracottaDeep,
                        boxShadow: '0 8px 16px -10px rgba(30,25,18,0.35)',
                      }}
                    >
                      {packet}
                    </div>
                  </div>
                );
              })}
            </div>
            <div style={{width: 14, height: 2, background: COLORS.line}} />
          </div>
          <div
            style={{
              marginTop: 22,
              textAlign: 'center',
              ...fadeUp(frame, 76),
            }}
          >
            <div
              style={{
                display: 'inline-flex',
                alignItems: 'center',
                gap: 10,
                padding: '9px 16px',
                borderRadius: 999,
                background: COLORS.terracottaSoft,
                border: '1px solid rgba(217,119,87,0.32)',
                fontFamily: FONTS.mono,
                fontSize: 15,
                color: COLORS.terracottaDeep,
                fontWeight: 600,
              }}
            >
              <Dot color={COLORS.terracotta} size={8} />
              127.0.0.1:1234 · raw RSP
            </div>
            <div
              style={{
                marginTop: 14,
                fontFamily: FONTS.mono,
                fontSize: 13,
                color: COLORS.muted,
                letterSpacing: 0.6,
              }}
            >
              g · m · P · Z2 · s · c · 0x03
            </div>
          </div>
        </div>

        {/* Host card */}
        <Card
          padding={34}
          style={{
            position: 'absolute',
            right: 0,
            top: 16,
            width: 600,
            height: 540,
            ...fadeSide(frame, 36, 40, 'right'),
          }}
        >
          <div style={{display: 'flex', alignItems: 'center', justifyContent: 'space-between'}}>
            <div>
              <div
                style={{
                  fontFamily: FONTS.mono,
                  fontSize: 14,
                  letterSpacing: 2.4,
                  color: COLORS.terracottaDeep,
                }}
              >
                HOST DEBUGGER
              </div>
              <div
                style={{
                  fontFamily: FONTS.display,
                  fontSize: 40,
                  fontWeight: 700,
                  color: COLORS.ink,
                  marginTop: 8,
                }}
              >
                Python · Textual TUI
              </div>
            </div>
            <div
              style={{
                width: 64,
                height: 64,
                borderRadius: 16,
                border: `1px solid ${COLORS.line}`,
                background: COLORS.bgAlt,
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'center',
              }}
            >
              <div
                style={{
                  width: 26,
                  height: 20,
                  borderRadius: 4,
                  border: `2px solid ${COLORS.terracottaDeep}`,
                  position: 'relative',
                }}
              >
                <div
                  style={{
                    position: 'absolute',
                    left: 3,
                    top: 4,
                    right: 8,
                    height: 2,
                    background: COLORS.terracottaDeep,
                  }}
                />
                <div
                  style={{
                    position: 'absolute',
                    left: 3,
                    top: 9,
                    right: 4,
                    height: 2,
                    background: COLORS.terracottaDeep,
                    opacity: 0.6,
                  }}
                />
              </div>
            </div>
          </div>
          <div style={{marginTop: 28, display: 'grid', gap: 14}}>
            {HOST_ITEMS.map(([k, v], i) => {
              const p = ease(frame, 54 + i * 10);
              return (
                <div
                  key={k}
                  style={{
                    display: 'flex',
                    alignItems: 'center',
                    gap: 16,
                    padding: '14px 16px',
                    borderRadius: 12,
                    background: COLORS.bgAlt,
                    border: `1px solid ${COLORS.line}`,
                    opacity: p,
                    transform: `translateY(${(1 - p) * 14}px)`,
                  }}
                >
                  <span
                    style={{
                      fontFamily: FONTS.mono,
                      fontSize: 15,
                      fontWeight: 600,
                      color: COLORS.terracottaDeep,
                      width: 96,
                    }}
                  >
                    {k}
                  </span>
                  <span
                    style={{
                      fontFamily: FONTS.mono,
                      fontSize: 15,
                      color: COLORS.inkSoft,
                    }}
                  >
                    {v}
                  </span>
                </div>
              );
            })}
          </div>
          <div
            style={{
              position: 'absolute',
              left: 34,
              bottom: 26,
              right: 34,
              display: 'flex',
              justifyContent: 'space-between',
              fontFamily: FONTS.mono,
              fontSize: 13,
              color: COLORS.muted,
              borderTop: `1px solid ${COLORS.line}`,
              paddingTop: 14,
            }}
          >
            <span>.venv/bin/python -m baremetal_onyx</span>
            <span>no mocks in production</span>
          </div>
        </Card>
      </div>

      <div
        style={{
          position: 'absolute',
          left: 96,
          right: 96,
          bottom: 118,
          display: 'flex',
          justifyContent: 'center',
          ...fadeUp(frame, 96),
        }}
      >
        <Callout
          style={{fontSize: 18, background: 'rgba(251,250,246,0.95)'}}
          marker="RSP"
        >
          Requests and replies are plain text packets. Every value shown comes
          from the live target or the kernel ELF.
        </Callout>
      </div>
    </SceneShell>
  );
};

const ease = (frame: number, start: number, dur = 24) => {
  const p = interpolate(frame, [start, start + dur], [0, 1], {
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });
  return 1 - Math.pow(1 - p, 3);
};
